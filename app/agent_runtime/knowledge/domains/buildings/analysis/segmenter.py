"""SP1 三维体素场的层次分割 — 变点检测 + BIC 动态规划。

形式化目标：
    J*(K) = min_{b_0<...<b_K} sum_{k=1}^{K} sum_{y=b_{k-1}}^{b_k-1} D(m_y || m_hat_k)
    K*   = argmin_K [ J*(K) + lambda * K * ln(H) ]  (BIC)

其中 D 为 JS 散度（对零值不敏感、有界），m_y 为层材质分布向量，
m_hat_k 为段内归一化均值。累积和预处理实现 O(H^2 * K_max * P) DP。

纯函数设计：无副作用，不碰数据库/文件系统。
"""

import math
from typing import List, Tuple

from .types import Segment, VoxelField

# ── 层分布向量计算 ─────────────────────────────────────────────


def _get_block_name(palette_entry) -> str:
    if isinstance(palette_entry, dict):
        return palette_entry.get("Name", "unknown")
    return str(palette_entry)


def compute_layer_material_vectors(
    field: VoxelField,
) -> Tuple[List[List[int]], List[float]]:
    """计算每层的材质分布向量与层密度。

    Returns:
        m_vectors: m_y[p] = 第 y 层中 palette[p] 的方块数
        densities: d_y = 实体方块数 / (W*D)
    """
    w, h, d = field.width, field.height, field.depth
    layer_area = w * d
    palette_size = len(field.palette)

    # 累积每层每材质的计数
    m_vectors: List[List[int]] = [[0] * palette_size for _ in range(h)]
    layer_solid: List[int] = [0] * h

    blocks = field.block_indices
    air = field.air_indices
    idx = 0
    for y in range(h):
        for z in range(d):
            for x in range(w):
                bi = blocks[idx]
                idx += 1
                if bi not in air:
                    m_vectors[y][bi] += 1
                    layer_solid[y] += 1

    densities = [
        (ls / layer_area) if layer_area > 0 else 0.0 for ls in layer_solid
    ]
    return m_vectors, densities


# ── JS 散度 ─────────────────────────────────────────────────────


def _normalize(vec: List[int]) -> List[float]:
    """整数计数向量 -> 概率分布。"""
    total = sum(vec)
    if total == 0:
        return [0.0] * len(vec)
    return [v / total for v in vec]


def _kl_divergence(p: List[float], q: List[float]) -> float:
    """KL(P || Q)，零值安全。"""
    s = 0.0
    for pi, qi in zip(p, q):
        if pi > 0 and qi > 0:
            s += pi * math.log(pi / qi)
    return s


def _js_divergence(p: List[float], q: List[float]) -> float:
    """Jensen-Shannon 散度，有界 [0, ln(2)]，零值安全。"""
    m = [(pi + qi) / 2 for pi, qi in zip(p, q)]
    return 0.5 * _kl_divergence(p, m) + 0.5 * _kl_divergence(q, m)


# ── DP 变点检测 ────────────────────────────────────────────────

# 性能护栏：H 超过此值时先做 y 降维（取密度序列而非全向量）
_H_FULL_DP_THRESHOLD = 200


def _dp_optimal_segmentation(
    m_vectors: List[List[int]],
    k_max: int,
) -> List[Tuple[int, int, float]]:
    """DP 求固定 K 下的最优分割。

    Returns:
        [(K, best_cost, boundaries)] 列表，对每个 K=1..k_max。
        boundaries 为 [b_0, b_1, ..., b_K]。
    """
    h = len(m_vectors)
    palette_size = len(m_vectors[0]) if h > 0 else 0

    # 预处理累积和：cumsum[y][p] = 前 y 层 palette[p] 的累积计数
    cumsum = [[0] * palette_size for _ in range(h + 1)]
    for y in range(h):
        for p in range(palette_size):
            cumsum[y + 1][p] = cumsum[y][p] + m_vectors[y][p]

    # 段均值概率分布
    def seg_mean(b0: int, b1: int) -> List[float]:
        total = 0
        vec = [0.0] * palette_size
        for p in range(palette_size):
            v = cumsum[b1][p] - cumsum[b0][p]
            vec[p] = v
            total += v
        if total == 0:
            return vec
        return [v / total for v in vec]

    # 预计算 cost[b0][b1] = sum_{y=b0}^{b1-1} JS(m_y, mean(b0,b1))
    # 复杂度 O(H^2 * H * P) = O(H^3 * P)，对 H<=200 可接受
    cost: List[List[float]] = [
        [0.0] * (h + 1) for _ in range(h + 1)
    ]
    for b0 in range(h):
        for b1 in range(b0 + 1, h + 1):
            mean = seg_mean(b0, b1)
            c = 0.0
            for y in range(b0, b1):
                py = _normalize(m_vectors[y])
                c += _js_divergence(py, mean)
            cost[b0][b1] = c

    # DP: dp[k][y] = 前 y 层分成 k 段的最小总发散
    # 回溯 boundaries
    results = []
    for k in range(1, k_max + 1):
        if k > h:
            break
        # dp[k][y], parent[k][y] = 最优分割点
        INF = float("inf")
        dp = [[INF] * (h + 1) for _ in range(k + 1)]
        par = [[-1] * (h + 1) for _ in range(k + 1)]
        dp[0][0] = 0.0

        for ki in range(1, k + 1):
            for y in range(ki, h + 1):
                for split in range(ki - 1, y):
                    if dp[ki - 1][split] < INF:
                        val = dp[ki - 1][split] + cost[split][y]
                        if val < dp[ki][y]:
                            dp[ki][y] = val
                            par[ki][y] = split

        best_cost = dp[k][h] if dp[k][h] < INF else 0.0

        # 回溯：从顶向下收集分割点，b_K = H 为上界
        boundaries: List[int] = [h]
        y = h
        for ki in range(k, 0, -1):
            split = par[ki][y]
            boundaries.append(split)
            y = split
        boundaries.reverse()

        results.append((k, best_cost, boundaries))

    return results


def _bic_select(
    dp_results: List[Tuple[int, float, List[int]]],
    h: int,
    lambda_: float,
) -> List[int]:
    """BIC 模型选择：K* = argmin [ J*(K) + lambda * K * ln(H) ]。"""
    if not dp_results:
        return [0, 1]
    best_score = float("inf")
    best_boundaries = dp_results[0][2]

    ln_h = math.log(h) if h > 1 else 0.0

    for k, cost, boundaries in dp_results:
        bic_score = cost + lambda_ * k * ln_h
        if bic_score < best_score:
            best_score = bic_score
            best_boundaries = boundaries

    return best_boundaries


# ── 段标签推断 ─────────────────────────────────────────────────

# 物理顺序约束（合法转移）
_LABEL_ORDER = {
    "foundation": 0,
    "pillars": 1,
    "walls": 2,
    "roof": 3,
    "decoration": 4,
}


def _classify_segment(
    y_start: int,
    y_end: int,
    density: float,
    field: VoxelField,
) -> str:
    """基于段特征推断构造标签。

    判据（形式化谓词，非 if-else 脚本）：
    - 密度 > 0.5 且 y_start == 0 → foundation（地基密实）
    - 密度 < 0.15 → decoration（装饰稀疏）
    - 段高 <= 2 且密度 > 0.3 → pillars（柱状窄高）
    - 段在顶部且密度中等 → roof
    - 其余 → walls
    """
    h = field.height

    if y_start == 0 and density > 0.5:
        return "foundation"
    if density < 0.15:
        return "decoration"
    seg_height = y_end - y_start
    if seg_height <= 2 and density > 0.3:
        return "pillars"
    if y_start >= h * 0.6 and 0.15 <= density <= 0.5:
        return "roof"
    return "walls"


def segment(
    field: VoxelField,
    k_max: int = 8,
    lambda_: float = 1.0,
) -> List[Segment]:
    """对体素场做层次分割。

    Args:
        field: 全局合并后的体素场。
        k_max: 最大段数上界。
        lambda_: BIC 惩罚系数。

    Returns:
        构造段列表（按 y 升序）。

    容错边界：
    - H=1 -> 单段 foundation
    - 全空气 -> 空列表
    - H > _H_FULL_DP_THRESHOLD -> 用密度序列降维
    """
    w, h, d = field.width, field.height, field.depth
    layer_area = w * d

    if h == 0:
        return []

    # 全空气检查
    solid_count = sum(
        1 for bi in field.block_indices if bi not in field.air_indices
    )
    if solid_count == 0:
        return []

    if h == 1:
        density = solid_count / max(1, layer_area)
        return [Segment(0, 1, _classify_segment(0, 1, density, field))]

    # 计算层分布向量
    m_vectors, densities = compute_layer_material_vectors(field)

    # 降维：超大 H 时用密度序列替代全向量
    if h > _H_FULL_DP_THRESHOLD:
        # 用密度标量做 1D 变点检测（退化为方差最小化）
        m_vectors = [[int(d * 1000)] for d in densities]

    # DP 最优分割
    effective_k = min(k_max, h)
    dp_results = _dp_optimal_segmentation(m_vectors, effective_k)

    # BIC 选择 K*
    boundaries = _bic_select(dp_results, h, lambda_)

    # 生成段 + 标签推断
    segments: List[Segment] = []
    for i in range(len(boundaries) - 1):
        b0 = boundaries[i]
        b1 = boundaries[i + 1]
        if b1 <= b0:
            continue
        # 段平均密度
        seg_solid = sum(
            1
            for y in range(b0, b1)
            for z in range(d)
            for x in range(w)
            if field.block_indices[
                y * (w * d) + z * w + x
            ]
            not in field.air_indices
        )
        seg_density = seg_solid / max(1, (b1 - b0) * layer_area)
        label = _classify_segment(b0, b1, seg_density, field)
        segments.append(Segment(b0, b1, label))

    return segments


__all__ = ["segment", "compute_layer_material_vectors"]
