"""SAF 编排器 — 聚合 SP1-SP4 空间分析算子 → SAFState。

单一数据源原则：SAFState 是 SP9.encode 与 SP7.cover 的唯一数据源。
纯函数编排：不碰数据库/文件系统，只编排分析算子并填充统计特征。

DAG（无环）：
    VoxelField ──▶ SP1.segment ─┐
                ├─▶ SP2.symmetry ├─▶ SAFState（F）
                ├─▶ SP3.period   │       │
                └─▶ SP4.topology ┘       │
                          │              │
                    统计特征提取 ─────────┘
"""

import math
from typing import Dict

from .segmenter import compute_layer_material_vectors, segment
from .skeleton import detect_topology
from .symmetry import detect_symmetry
from .period import detect_period
from .types import (
    BuildingFeatures,
    PeriodUnit,
    SAFState,
    Segment,
    SymmetryAxis,
    TopologySkeleton,
    VoxelField,
)


def _get_block_name(palette_entry) -> str:
    """从 palette 条目提取方块名。"""
    if isinstance(palette_entry, dict):
        return palette_entry.get("Name", "unknown")
    return str(palette_entry)


def _extract_statistics(field: VoxelField) -> Dict:
    """从体素场提取统计特征（SAFState 统计字段填充）。

    复用 segmenter.compute_layer_material_vectors 获取层分布向量和密度，
    避免重复遍历体素场。
    """
    w, h, d = field.width, field.height, field.depth
    volume = w * h * d
    footprint = w * d

    # 复用 segmenter 的层分布计算（单 pass 遍历体素场）
    m_vectors, layer_density = compute_layer_material_vectors(field)

    # 材质 palette 统计
    material_palette: Dict[str, int] = {}
    solid_count = 0
    for bi in field.block_indices:
        if bi not in field.air_indices:
            name = _get_block_name(field.palette[bi])
            material_palette[name] = material_palette.get(name, 0) + 1
            solid_count += 1

    palette_size = len(material_palette)

    # Shannon 多样性指数
    if solid_count > 0 and palette_size > 0:
        material_diversity = -sum(
            (c / solid_count) * math.log2(c / solid_count)
            for c in material_palette.values()
            if c > 0
        )
    else:
        material_diversity = 0.0

    solid_ratio = solid_count / volume if volume > 0 else 0.0

    return {
        "volume": volume,
        "footprint": footprint,
        "material_palette": material_palette,
        "palette_size": palette_size,
        "material_diversity": material_diversity,
        "solid_ratio": solid_ratio,
        "layer_density": layer_density,
        "solid_count": solid_count,
    }


def analyze(field: VoxelField) -> SAFState:
    """SAF 编排器：聚合 SP1-SP4 空间分析 → SAFState。

    单一数据源：SAFState 是 encode 与 cover 的唯一输入。

    Args:
        field: 全局合并后的体素场。

    Returns:
        SAFState — 结构化空间语义结构 F。
    """
    stats = _extract_statistics(field)

    # SP1-SP4 分析算子（纯函数，只读无副作用）
    segments = segment(field)
    symmetry = detect_symmetry(field)
    period = detect_period(field)
    topology = detect_topology(field)

    return SAFState(
        width=field.width,
        height=field.height,
        depth=field.depth,
        volume=stats["volume"],
        footprint=stats["footprint"],
        segments=segments,
        symmetry=symmetry,
        period=period,
        topology=topology,
        material_palette=stats["material_palette"],
        palette_size=stats["palette_size"],
        material_diversity=stats["material_diversity"],
        solid_ratio=stats["solid_ratio"],
        layer_density=stats["layer_density"],
        solid_count=stats["solid_count"],
    )


def saf_state_from_dict(d: Dict) -> SAFState:
    """从字典（DB JSON 反序列化）重建 SAFState。

    用于 loader 从 build_templates.features 列读取后重建 SAFState，
    供 encode_blueprint 消费。
    """
    segments = [
        Segment(
            y_start=s["y_start"],
            y_end=s["y_end"],
            label=s["label"],
        )
        for s in d.get("segments", [])
    ]

    sym_raw = d.get("symmetry")
    symmetry = (
        SymmetryAxis(
            axis=sym_raw["axis"],
            score=sym_raw["score"],
            is_symmetric=sym_raw["is_symmetric"],
        )
        if sym_raw
        else None
    )

    period_raw = d.get("period")
    period = (
        PeriodUnit(
            period=period_raw["period"],
            repeat=period_raw["repeat"],
        )
        if period_raw
        else None
    )

    topo_raw = d.get("topology")
    topology = (
        TopologySkeleton(
            components=topo_raw["components"],
            cavities=topo_raw["cavities"],
            skeleton_type=topo_raw["skeleton_type"],
        )
        if topo_raw
        else None
    )

    return SAFState(
        width=d.get("width", 0),
        height=d.get("height", 0),
        depth=d.get("depth", 0),
        volume=d.get("volume", 0),
        footprint=d.get("footprint", 0),
        segments=segments,
        symmetry=symmetry,
        period=period,
        topology=topology,
        material_palette=d.get("material_palette", {}),
        palette_size=d.get("palette_size", 0),
        material_diversity=d.get("material_diversity", 0.0),
        solid_ratio=d.get("solid_ratio", 0.0),
        layer_density=d.get("layer_density", []),
        solid_count=d.get("solid_count", 0),
    )


def to_building_features(saf: SAFState) -> BuildingFeatures:
    """SAFState → BuildingFeatures 兼容适配。

    SAF 落地后 BuildingFeatures 降级为索引辅助，
    此函数提供向后兼容的数据转换（如有外部消费者仍需 BuildingFeatures）。

    height_profile 为降级近似：从 layer_density 推导每层实体数，
    非原始的 per-column 最高 y 值。
    """
    from .encoder import encode_description

    # height_profile 降级近似：每层实体方块数
    height_profile = [
        int(density * saf.footprint) for density in saf.layer_density
    ] if saf.layer_density else [-1] * saf.height

    return BuildingFeatures(
        width=saf.width,
        height=saf.height,
        depth=saf.depth,
        volume=saf.volume,
        footprint=saf.footprint,
        material_palette=saf.material_palette,
        palette_size=saf.palette_size,
        material_diversity=saf.material_diversity,
        solid_ratio=saf.solid_ratio,
        layer_density=saf.layer_density,
        height_profile=height_profile,
        auto_description=encode_description(saf),
    )


__all__ = ["analyze", "saf_state_from_dict", "to_building_features"]
