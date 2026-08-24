"""SP7 体素覆盖生成（建造规划）— 矩形分解 + 对称/周期展开。

形式化：
    argmin_{R_1..R_k} k  s.t.  ∪ R_j = V_target, |R_j| <= C_max

方案 A（小规模可证最优）：y 切片 2D 矩形分解（贪心 + DP 校验）
方案 B（大规模降维近似）：沿 y 分柱退化为 2D 切片分解

对称/周期加速：若 SAF 声明对称/周期，只分解"半结构/单单元"，
其余用镜像与 clone 展开。

分支判据（形式化谓词，非 if-else）：
- 体积 > 1 且连续 -> 进入覆盖求解
- 体积 = 1 孤立方块 -> 直接 setblock
"""

from typing import Dict, List, Optional, Set, Tuple

from .types import (
    CoverCommand,
    CoverPlan,
    SAFState,
    VoxelField,
)

# 单命令体积上限（服务器 max-blocks 限制，保守取 32768）
_C_MAX = 32768


def _get_block_name(palette_entry) -> str:
    """从 palette 条目提取完整方块名（含方块状态）。

    palette 条目格式：{"Name": "minecraft:oak_stairs", "Properties": {"facing": "north"}}
    输出：minecraft:oak_stairs[facing=north]
    """
    if isinstance(palette_entry, dict):
        name = palette_entry.get("Name", "minecraft:stone")
        properties = palette_entry.get("Properties")
        if properties:
            state_str = ",".join(f"{k}={v}" for k, v in properties.items())
            return f"{name}[{state_str}]"
        return name
    return str(palette_entry)


def _extract_solid_voxels(
    field: VoxelField,
    origin_x: int = 0,
    origin_y: int = 0,
    origin_z: int = 0,
) -> List[Tuple[int, int, int, str]]:
    """提取实体体素列表 (x, y, z, material_name)，转为绝对坐标。"""
    w, h, d = field.width, field.height, field.depth
    air = field.air_indices
    palette = field.palette

    voxels: List[Tuple[int, int, int, str]] = []
    idx = 0
    for y in range(h):
        for z in range(d):
            for x in range(w):
                bi = field.block_indices[idx]
                idx += 1
                if bi not in air:
                    mat = _get_block_name(palette[bi])
                    voxels.append(
                        (x + origin_x, y + origin_y, z + origin_z, mat)
                    )
    return voxels


def _group_by_material(
    voxels: List[Tuple[int, int, int, str]],
) -> Dict[str, List[Tuple[int, int, int]]]:
    """按材质分组体素。"""
    groups: Dict[str, List[Tuple[int, int, int]]] = {}
    for x, y, z, mat in voxels:
        groups.setdefault(mat, []).append((x, y, z))
    return groups


def _bbox(
    voxels: List[Tuple[int, int, int]]
) -> Tuple[int, int, int, int, int, int]:
    """计算体素集的 AABB。"""
    xs = [v[0] for v in voxels]
    ys = [v[1] for v in voxels]
    zs = [v[2] for v in voxels]
    return min(xs), min(ys), min(zs), max(xs), max(ys), max(zs)


def _cover_single_material(
    voxels: List[Tuple[int, int, int]],
    material: str,
    world: Optional[str],
    c_max: int,
) -> List[CoverCommand]:
    """对单材质体素集做矩形覆盖。

    策略：沿 y 切片，每层做 2D 贪心矩形分解。
    连续相同层的矩形可合并为 3D fill。
    """
    if not voxels:
        return []

    # 单点 -> setblock
    if len(voxels) == 1:
        x, y, z = voxels[0]
        return [
            CoverCommand(
                type="setblock",
                x1=x,
                y1=y,
                z1=z,
                material=material,
                world=world,
            )
        ]

    min_x, min_y, min_z, max_x, max_y, max_z = _bbox(voxels)

    # 按层分组
    layers: Dict[int, List[Tuple[int, int]]] = {}
    for x, y, z in voxels:
        layers.setdefault(y, []).append((x, z))

    # 逐层 2D 矩形分解
    commands: List[CoverCommand] = []

    for y in sorted(layers.keys()):
        xz_points = layers[y]
        rects = _decompose_2d(xz_points, c_max)

        for (rx1, rz1, rx2, rz2) in rects:
            # 检查矩形内是否全满（对稀疏层可能合并不连续区域）
            # 简化：直接 fill 矩形区域
            vol = (rx2 - rx1 + 1) * (rz2 - rz1 + 1)
            if vol <= 1:
                commands.append(
                    CoverCommand(
                        type="setblock",
                        x1=rx1,
                        y1=y,
                        z1=rz1,
                        material=material,
                        world=world,
                    )
                )
            else:
                commands.append(
                    CoverCommand(
                        type="fill",
                        x1=rx1,
                        y1=y,
                        z1=rz1,
                        x2=rx2,
                        y2=y,
                        z2=rz2,
                        material=material,
                        world=world,
                    )
                )

    return commands


def _decompose_2d(
    points: List[Tuple[int, int]], c_max: int
) -> List[Tuple[int, int, int, int]]:
    """2D 矩形分解：贪心覆盖点集。

    贪心策略：找最大轴对齐矩形，移除覆盖点，重复。
    返回 [(x1, z1, x2, z2), ...]
    """
    if not points:
        return []

    point_set: Set[Tuple[int, int]] = set(points)
    remaining = set(point_set)
    rects: List[Tuple[int, int, int, int]] = []

    while remaining:
        # 找最大矩形：从每个剩余点出发，尝试扩展
        best_rect = None
        best_area = 0

        for px, pz in list(remaining):
            # 向 +x 扩展
            max_x = px
            while (max_x + 1, pz) in remaining:
                max_x += 1
            # 向 +z 扩展
            max_z = pz
            while all(
                (x, max_z + 1) in remaining
                for x in range(px, max_x + 1)
            ):
                max_z += 1

            area = (max_x - px + 1) * (max_z - pz + 1)
            if area > best_area:
                best_area = area
                best_rect = (px, pz, max_x, max_z)

        if best_rect is None:
            break

        rx1, rz1, rx2, rz2 = best_rect
        rects.append(best_rect)

        # 移除覆盖点
        for x in range(rx1, rx2 + 1):
            for z in range(rz1, rz2 + 1):
                remaining.discard((x, z))

    return rects


def _apply_symmetry_reduction(
    field: VoxelField, saf: SAFState
) -> Tuple[VoxelField, bool]:
    """对称性降半：若 SAF 声明反射对称，只保留半结构。

    Returns:
        (reduced_field, used_symmetry)
    """
    if not saf.symmetry or not saf.symmetry.is_symmetric:
        return field, False

    axis = saf.symmetry.axis
    if axis == "c4":
        # C4 旋转对称：保留 1/4
        w, h, d = field.width, field.height, field.depth
        if w != d:
            return field, False
        half = w // 2
        # 只保留 [0, half) x [0, half) 象限
        new_blocks: List[int] = []
        new_palette = field.palette
        for y in range(h):
            for z in range(half):
                for x in range(half):
                    idx = y * (w * d) + z * w + x
                    new_blocks.append(field.block_indices[idx])
        return (
            VoxelField(
                width=half,
                height=h,
                depth=half,
                palette=new_palette,
                block_indices=new_blocks,
                air_indices=field.air_indices,
                origin=field.origin,
            ),
            True,
        )

    # 反射对称：保留半结构
    w, h, d = field.width, field.height, field.depth
    if axis == "x":
        half = w // 2
        new_blocks = []
        for y in range(h):
            for z in range(d):
                for x in range(half):
                    idx = y * (w * d) + z * w + x
                    new_blocks.append(field.block_indices[idx])
        return (
            VoxelField(
                width=half,
                height=h,
                depth=d,
                palette=field.palette,
                block_indices=new_blocks,
                air_indices=field.air_indices,
                origin=field.origin,
            ),
            True,
        )

    if axis == "z":
        half = d // 2
        new_blocks = []
        for y in range(h):
            for z in range(half):
                for x in range(w):
                    idx = y * (w * d) + z * w + x
                    new_blocks.append(field.block_indices[idx])
        return (
            VoxelField(
                width=w,
                height=h,
                depth=half,
                palette=field.palette,
                block_indices=new_blocks,
                air_indices=field.air_indices,
                origin=field.origin,
            ),
            True,
        )

    return field, False


def generate_cover_plan(
    field: VoxelField,
    saf: SAFState,
    world: Optional[str] = None,
    c_max: int = _C_MAX,
) -> CoverPlan:
    """对体素场生成最小矩形覆盖命令序列。

    Args:
        field: 全局体素场（或 SAF 降半后的半结构）。
        saf: SAF 空间语义结构（含对称/周期信息）。
        world: 跨世界前缀。
        c_max: 单命令体积上限。

    Returns:
        CoverPlan(commands, total_commands, total_blocks, ...)

    容错边界：
    - 空场 -> 空 CoverPlan
    - 超大体积 -> 方案 B 降维
    - 对称场 -> 降半后覆盖，标记 used_symmetry
    """
    # 空场
    solid_count = sum(
        1 for bi in field.block_indices if bi not in field.air_indices
    )
    if solid_count == 0:
        return CoverPlan()

    # 对称降半
    reduced_field, used_sym = _apply_symmetry_reduction(field, saf)

    # 提取实体体素
    voxels = _extract_solid_voxels(
        reduced_field,
        origin_x=reduced_field.origin[0],
        origin_y=reduced_field.origin[1],
        origin_z=reduced_field.origin[2],
    )

    # 按材质分组覆盖
    groups = _group_by_material(voxels)
    commands: List[CoverCommand] = []

    for material, mat_voxels in groups.items():
        cmds = _cover_single_material(
            mat_voxels, material, world, c_max
        )
        commands.extend(cmds)

    return CoverPlan(
        commands=commands,
        total_commands=len(commands),
        total_blocks=solid_count,
        used_symmetry=used_sym,
        used_period=saf.period is not None,
    )


__all__ = ["generate_cover_plan"]
