"""SP4 拓扑连通性、骨架与区域语义 — 并查集 flood fill + 腔洞检测。

形式化：
- 连通分量：26 邻接 flood fill（并查集），O(W*H*D * alpha)
- 腔洞检测：从边界空气 flood fill 标记"外部"，剩余空气为腔洞
- 骨架类型：基于连通分量的尺寸比判定 block/pillar/slab/frame/mixed

纯函数设计：无副作用。
"""

from typing import List, Set

from .types import TopologySkeleton, VoxelField


class _UnionFind:
    """并查集，用于连通分量检测。"""

    def __init__(self, n: int):
        self.parent = list(range(n))
        self.rank = [0] * n

    def find(self, x: int) -> int:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return
        if self.rank[ra] < self.rank[rb]:
            ra, rb = rb, ra
        self.parent[rb] = ra
        if self.rank[ra] == self.rank[rb]:
            self.rank[ra] += 1


def _is_solid(field: VoxelField, x: int, y: int, z: int) -> bool:
    """判定 (x,y,z) 是否为实体方块。"""
    w, h, d = field.width, field.height, field.depth
    if not (0 <= x < w and 0 <= y < h and 0 <= z < d):
        return False
    idx = y * (w * d) + z * w + x
    return field.block_indices[idx] not in field.air_indices


def _linear_index(field: VoxelField, x: int, y: int, z: int) -> int:
    """全局一维索引。"""
    return y * (field.width * field.depth) + z * field.width + x


def _detect_components(field: VoxelField) -> List[int]:
    """检测实体方块的连通分量，返回每个分量的大小。"""
    w, h, d = field.width, field.height, field.depth
    total = w * h * d
    uf = _UnionFind(total)

    # 26 邻接方向
    neighbor_offsets = [
        (dx, dy, dz)
        for dx in (-1, 0, 1)
        for dy in (-1, 0, 1)
        for dz in (-1, 0, 1)
        if not (dx == 0 and dy == 0 and dz == 0)
    ]

    for y in range(h):
        for z in range(d):
            for x in range(w):
                if not _is_solid(field, x, y, z):
                    continue
                idx = _linear_index(field, x, y, z)
                for dx, dy, dz in neighbor_offsets:
                    nx, ny, nz = x + dx, y + dy, z + dz
                    if _is_solid(field, nx, ny, nz):
                        nidx = _linear_index(field, nx, ny, nz)
                        uf.union(idx, nidx)

    # 统计分量大小
    comp_sizes: dict = {}
    for y in range(h):
        for z in range(d):
            for x in range(w):
                if _is_solid(field, x, y, z):
                    root = uf.find(_linear_index(field, x, y, z))
                    comp_sizes[root] = comp_sizes.get(root, 0) + 1

    return sorted(comp_sizes.values(), reverse=True)


def _detect_cavities(field: VoxelField) -> int:
    """检测腔洞数（被实体完全包围的空气腔）。

    从边界空气做 flood fill 标记"外部"，
    未被标记的空气即为腔洞。
    """
    w, h, d = field.width, field.height, field.depth
    total = w * h * d

    # 外部空气标记
    external: Set[int] = set()
    queue: List[int] = []

    # 从 6 面边界的空气开始
    for x in range(w):
        for y in (0, h - 1) if h > 0 else []:
            for z in range(d):
                idx = _linear_index(field, x, y, z)
                if (
                    field.block_indices[idx] in field.air_indices
                    and idx not in external
                ):
                    external.add(idx)
                    queue.append(idx)
    for y in range(h):
        for z in range(d):
            for x in (0, w - 1) if w > 0 else []:
                idx = _linear_index(field, x, y, z)
                if (
                    field.block_indices[idx] in field.air_indices
                    and idx not in external
                ):
                    external.add(idx)
                    queue.append(idx)
    for x in range(w):
        for z in range(d):
            for y in (0, h - 1) if h > 0 else []:
                idx = _linear_index(field, x, y, z)
                if (
                    field.block_indices[idx] in field.air_indices
                    and idx not in external
                ):
                    external.add(idx)
                    queue.append(idx)
    for y in range(h):
        for x in range(w):
            for z in (0, d - 1) if d > 0 else []:
                idx = _linear_index(field, x, y, z)
                if (
                    field.block_indices[idx] in field.air_indices
                    and idx not in external
                ):
                    external.add(idx)
                    queue.append(idx)

    # 6 邻接 flood fill
    neighbor_deltas = [
        (1, 0, 0),
        (-1, 0, 0),
        (0, 1, 0),
        (0, -1, 0),
        (0, 0, 1),
        (0, 0, -1),
    ]

    while queue:
        idx = queue.pop()
        y = idx // (w * d)
        rem = idx % (w * d)
        z = rem // w
        x = rem % w
        for dx, dy, dz in neighbor_deltas:
            nx, ny, nz = x + dx, y + dy, z + dz
            if 0 <= nx < w and 0 <= ny < h and 0 <= nz < d:
                nidx = _linear_index(field, nx, ny, nz)
                if (
                    field.block_indices[nidx] in field.air_indices
                    and nidx not in external
                ):
                    external.add(nidx)
                    queue.append(nidx)

    # 统计腔洞数：未标记为外部的空气的连通分量数
    internal_air: Set[int] = set()
    for i in range(total):
        if (
            field.block_indices[i] in field.air_indices
            and i not in external
        ):
            internal_air.add(i)

    if not internal_air:
        return 0

    # 对内部空气做连通分量计数
    uf = _UnionFind(total)
    for idx in internal_air:
        y = idx // (w * d)
        rem = idx % (w * d)
        z = rem // w
        x = rem % w
        for dx, dy, dz in neighbor_deltas:
            nx, ny, nz = x + dx, y + dy, z + dz
            if 0 <= nx < w and 0 <= ny < h and 0 <= nz < d:
                nidx = _linear_index(field, nx, ny, nz)
                if nidx in internal_air:
                    uf.union(idx, nidx)

    roots = set()
    for idx in internal_air:
        roots.add(uf.find(idx))
    return len(roots)


def _classify_skeleton(
    comp_sizes: List[int], field: VoxelField
) -> str:
    """基于连通分量尺寸比判定骨架类型。

    - 单分量且占实体多数 -> block
    - 多分量但最大分量占比 > 0.7 -> pillar
    - 最大分量占比 0.3~0.7 -> frame
    - 最大分量占比 < 0.3 -> mixed
    - 建筑扁平（H <= 2） -> slab
    """
    if not comp_sizes:
        return "block"

    if field.height <= 2:
        return "slab"

    total_solid = sum(comp_sizes)
    max_ratio = comp_sizes[0] / total_solid if total_solid > 0 else 0

    if len(comp_sizes) == 1:
        return "block"
    if max_ratio > 0.7:
        return "pillar"
    if max_ratio > 0.3:
        return "frame"
    return "mixed"


def detect_topology(field: VoxelField) -> TopologySkeleton:
    """检测体素场的拓扑结构。

    Returns:
        TopologySkeleton(components, cavities, skeleton_type)

    容错边界：
    - 全空气 -> (0, 0, "block")
    - 单材质实心体 -> (1, 0, "block")
    """
    solid_count = sum(
        1 for bi in field.block_indices if bi not in field.air_indices
    )
    if solid_count == 0:
        return TopologySkeleton(0, 0, "block")

    comp_sizes = _detect_components(field)
    cavities = _detect_cavities(field)
    skeleton_type = _classify_skeleton(comp_sizes, field)

    return TopologySkeleton(
        components=len(comp_sizes),
        cavities=cavities,
        skeleton_type=skeleton_type,
    )


__all__ = ["detect_topology"]
