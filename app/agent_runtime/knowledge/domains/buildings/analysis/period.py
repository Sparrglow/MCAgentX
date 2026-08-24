"""SP3 周期与重复单元的检测压缩 — 自相关检测。

形式化：
    R(tau) = 1/(H-tau) * sum_{y=0}^{H-tau-1} D(m_y, m_{y+tau})
    p* = argmin_{tau>=1} R(tau)  （显著局部极小）

周期间距 p* 找到后，大体积周期建筑被压缩为"单元 + 重复次数"。

纯函数设计：无副作用。
"""

import math
from typing import List, Optional

from .segmenter import compute_layer_material_vectors
from .types import PeriodUnit, VoxelField

# 周期显著性阈值：R(p*) 须比 R 的中位数低此比例
_PERIOD_SIGNIFICANCE = 0.3


def _normalize(vec: List[int]) -> List[float]:
    total = sum(vec)
    if total == 0:
        return [0.0] * len(vec)
    return [v / total for v in vec]


def _cosine_distance(p: List[float], q: List[float]) -> float:
    """余弦距离 = 1 - 余弦相似度，[0, 2]。"""
    dot = sum(pi * qi for pi, qi in zip(p, q))
    norm_p = math.sqrt(sum(pi * pi for pi in p))
    norm_q = math.sqrt(sum(qi * qi for qi in q))
    if norm_p == 0 or norm_q == 0:
        return 1.0  # 空向量视为最大距离
    return 1.0 - dot / (norm_p * norm_q)


def _autocorrelation(
    m_vectors: List[List[int]], max_tau: int
) -> List[float]:
    """计算自相关距离序列 R(tau) for tau in [1, max_tau]。"""
    h = len(m_vectors)
    normalized = [_normalize(v) for v in m_vectors]

    results: List[float] = []
    for tau in range(1, max_tau + 1):
        if tau >= h:
            results.append(1.0)
            continue
        total_dist = 0.0
        count = 0
        for y in range(h - tau):
            total_dist += _cosine_distance(normalized[y], normalized[y + tau])
            count += 1
        results.append(total_dist / count if count > 0 else 1.0)

    return results


def detect_period(field: VoxelField) -> Optional[PeriodUnit]:
    """检测体素场沿 y 轴的周期结构。

    Returns:
        PeriodUnit 或 None（无显著周期）。

    容错边界：
    - H <= 2 -> 无周期
    - 无显著极小 -> None
    - 全空气 -> None
    """
    h = field.height
    if h <= 2:
        return None

    # 全空气检查
    solid = sum(
        1 for bi in field.block_indices if bi not in field.air_indices
    )
    if solid == 0:
        return None

    m_vectors, _ = compute_layer_material_vectors(field)
    max_tau = h // 2

    r_values = _autocorrelation(m_vectors, max_tau)
    if not r_values:
        return None

    # 找显著局部极小
    median_r = sorted(r_values)[len(r_values) // 2]
    threshold = median_r * (1.0 - _PERIOD_SIGNIFICANCE)

    best_tau = -1
    best_r = 1.0
    for tau_idx, r in enumerate(r_values):
        tau = tau_idx + 1
        # 局部极小检查
        prev_r = r_values[tau_idx - 1] if tau_idx > 0 else 1.0
        next_r = r_values[tau_idx + 1] if tau_idx + 1 < len(r_values) else 1.0

        if r < prev_r and r <= next_r and r < threshold:
            if r < best_r:
                best_r = r
                best_tau = tau

    if best_tau < 0:
        return None

    repeat = h // best_tau
    if repeat < 2:
        return None

    return PeriodUnit(period=best_tau, repeat=repeat)


__all__ = ["detect_period"]
