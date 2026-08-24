"""SP2 对称性与群不变特征 — 反射对称 + C4 旋转检测。

形式化：
    sym_x = 1 - |{ V[x][z] != V[W-1-x][z] }| / (W*D)
    sym_C4 = 1 - |{ V[x][z] != V[z][D-1-x] }| / (W*D)   (要求 W=D)

对称轴有/无由阈值 theta_sym 判定。
检测出对称后，SP7 覆盖生成可以"半结构 + 镜像"输出。

纯函数设计：无副作用。
"""

from typing import List, Optional

from .types import SymmetryAxis, VoxelField

# 对称判定阈值
_THETA_SYM = 0.85


def _xz_projection(field: VoxelField, y: int) -> List[List[int]]:
    """取第 y 层的 XZ 投影（palette 索引矩阵）。

    返回 [x][z] -> palette_idx
    """
    w, d = field.width, field.depth
    blocks = field.block_indices
    base = y * (w * d)
    return [
        [blocks[base + z * w + x] for z in range(d)]
        for x in range(w)
    ]


def _reflection_score(
    proj: List[List[int]], axis: str
) -> float:
    """计算沿指定轴的反射对称得分。

    axis="x": V[x][z] vs V[W-1-x][z]
    axis="z": V[x][z] vs V[x][D-1-z]
    """
    w = len(proj)
    d = len(proj[0]) if w > 0 else 0
    total = w * d
    if total == 0:
        return 1.0

    mismatches = 0
    if axis == "x":
        half = w // 2
        for x in range(half):
            mx = w - 1 - x
            for z in range(d):
                if proj[x][z] != proj[mx][z]:
                    mismatches += 1
    elif axis == "z":
        half = d // 2
        for x in range(w):
            for z in range(half):
                mz = d - 1 - z
                if proj[x][z] != proj[x][mz]:
                    mismatches += 1

    return 1.0 - (mismatches / total)


def _c4_rotation_score(proj: List[List[int]]) -> float:
    """计算 90° 旋转对称得分（要求 W=D）。

    V[x][z] vs V[z][D-1-x]
    """
    w = len(proj)
    d = len(proj[0]) if w > 0 else 0
    if w != d or w == 0:
        return 0.0

    total = w * d
    mismatches = 0
    for x in range(w):
        for z in range(d):
            # 旋转 90°: (x, z) -> (z, D-1-x)
            rx, rz = z, d - 1 - x
            if proj[x][z] != proj[rx][rz]:
                mismatches += 1

    return 1.0 - (mismatches / total)


def detect_symmetry(
    field: VoxelField,
    theta: float = _THETA_SYM,
) -> Optional[SymmetryAxis]:
    """检测体素场的最强对称性。

    在实体层（非空气）上取多数投票：对每层做反射/C4 检测，
    取平均得分最高的对称类型。

    Returns:
        SymmetryAxis 或 None（无显著对称）。

    容错边界：
    - 全空气 -> None
    - 非方形 -> 跳过 C4
    - 单层 -> 单层投影判定
    """
    w, h, d = field.width, field.height, field.depth
    air = field.air_indices

    # 确定实体层
    solid_layers: List[int] = []
    layer_area = w * d
    for y in range(h):
        base = y * layer_area
        solid = sum(
            1
            for i in range(layer_area)
            if field.block_indices[base + i] not in air
        )
        if solid > 0:
            solid_layers.append(y)

    if not solid_layers:
        return None

    # 逐层计算得分，取平均
    scores_x: List[float] = []
    scores_z: List[float] = []
    scores_c4: List[float] = []

    for y in solid_layers:
        proj = _xz_projection(field, y)
        scores_x.append(_reflection_score(proj, "x"))
        scores_z.append(_reflection_score(proj, "z"))
        if w == d:
            scores_c4.append(_c4_rotation_score(proj))

    avg_x = sum(scores_x) / len(scores_x) if scores_x else 0.0
    avg_z = sum(scores_z) / len(scores_z) if scores_z else 0.0
    avg_c4 = sum(scores_c4) / len(scores_c4) if scores_c4 else 0.0

    # 选最高分
    candidates = [
        ("x", avg_x),
        ("z", avg_z),
        ("c4", avg_c4),
    ]
    candidates.sort(key=lambda c: -c[1])
    best_axis, best_score = candidates[0]

    is_sym = best_score >= theta
    return SymmetryAxis(
        axis=best_axis, score=round(best_score, 4), is_symmetric=is_sym
    )


__all__ = ["detect_symmetry"]
