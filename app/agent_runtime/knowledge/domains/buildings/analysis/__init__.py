"""SAF 空间分析结构包 — LLM 的空间眼睛。

对外导出：
- read_litematic / read_litematic_field / merge_regions: .litematic 读取
- analyze: VoxelField → SAFState（SAF 编排器，聚合 SP1-SP4）
- generate_cover_plan: VoxelField + SAFState → CoverPlan（SP7 覆盖生成）
- encode_blueprint / encode_description: SAFState → 空间语义卡片（SP9.encode）
- compress_voxel_data / decompress_voxel_data: 体素数据压缩（DB 存储）
- saf_state_from_dict: DB JSON → SAFState 重建
- get_supported_extensions: 支持的文件扩展名

模块边界（DAG，无环）：
    litematic_reader ──▶ VoxelField
                              │
    segmenter / symmetry /     ├─▶ analyzer ──▶ SAFState
    period / skeleton ────────┘                  │
                                                 ├──▶ encoder ──▶ 空间语义卡片
                                                 └──▶ cover ──▶ CoverPlan
"""

from .analyzer import analyze, saf_state_from_dict, to_building_features
from .cover import generate_cover_plan
from .encoder import encode_blueprint, encode_description
from .litematic_reader import (
    get_supported_extensions,
    merge_regions,
    read_litematic,
    read_litematic_field,
    rebuild_voxel_field,
)
from .nbt_codec import compress_voxel_data, decompress_voxel_data
from .types import (
    BuildingFeatures,
    CoverCommand,
    CoverPlan,
    ConstructionBlueprint,
    PeriodUnit,
    SAFState,
    Segment,
    SymmetryAxis,
    TopologySkeleton,
    VoxelField,
    VoxelRegion,
)

__all__ = [
    # 读取
    "read_litematic",
    "read_litematic_field",
    "merge_regions",
    "rebuild_voxel_field",
    "get_supported_extensions",
    # 分析
    "analyze",
    "saf_state_from_dict",
    "to_building_features",
    # 覆盖
    "generate_cover_plan",
    # 编码
    "encode_blueprint",
    "encode_description",
    # 压缩
    "compress_voxel_data",
    "decompress_voxel_data",
    # 数据类型
    "VoxelRegion",
    "VoxelField",
    "Segment",
    "SymmetryAxis",
    "PeriodUnit",
    "TopologySkeleton",
    "SAFState",
    "ConstructionBlueprint",
    "CoverCommand",
    "CoverPlan",
    "BuildingFeatures",
]
