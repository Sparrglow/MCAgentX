"""SAF 数据契约 — L1 基础定义层。

定义空间分析结构（SAF）的全部数据类型：
- VoxelRegion / VoxelField：体素场输入空间 O
- Segment / SymmetryAxis / PeriodUnit / TopologySkeleton：分析算子输出
- SAFState：结构化空间语义结构 F（SAF 核心产物）
- CoverCommand / CoverPlan：SP7 覆盖生成输出
- BuildingFeatures：统计特征（降级为索引辅助）

设计原则：纯数据定义层，不依赖 SQLite / ChromaDB / nbtlib。
所有结构可 JSON 序列化（通过 dataclasses.asdict）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

# ── 体素场（输入空间 O 的体素分量）──────────────────────────────


@dataclass
class VoxelRegion:
    """单个 region 的原始体素数据（litematic 可含多 region）。

    block_indices 长度 = width * height * depth，
    索引计算 index = y * (width * depth) + z * width + x，
    值为 palette 索引。
    """

    region_name: str
    position: Tuple[int, int, int]
    width: int
    height: int
    depth: int
    palette: List[Any]
    block_indices: List[int]
    tile_entities: List[Dict] = field(default_factory=list)


@dataclass
class VoxelField:
    """全局合并后的体素场 V: Z^3 -> P ∪ {⊥}。

    多 region 合并到全局坐标系后的统一体素场。
    block_indices 长度 = width * height * depth，
    index = y * (width * depth) + z * width + x，
    值为 palette 索引，空气为 air_indices 中的索引。
    """

    width: int
    height: int
    depth: int
    palette: List[Any]
    block_indices: List[int]
    air_indices: Set[int]
    origin: Tuple[int, int, int] = (0, 0, 0)


# ── SP1 层次分割 ────────────────────────────────────────────────

_SEGMENT_LABELS = (
    "foundation",
    "pillars",
    "walls",
    "roof",
    "decoration",
)


@dataclass
class Segment:
    """一个构造段。

    y_end 为 exclusive（段覆盖 [y_start, y_end)）。
    """

    y_start: int
    y_end: int
    label: str  # foundation / pillars / walls / roof / decoration


# ── SP2 对称性 ──────────────────────────────────────────────────


@dataclass
class SymmetryAxis:
    """对称性检测结果。

    axis: "x"（x 中轴反射）/ "z"（z 中轴反射）/ "c4"（90° 旋转）
    score: [0, 1]，1 = 完美对称
    """

    axis: str
    score: float
    is_symmetric: bool


# ── SP3 周期 ────────────────────────────────────────────────────


@dataclass
class PeriodUnit:
    """周期检测结果。

    period: 周期长度（层数）
    repeat: 重复次数
    """

    period: int
    repeat: int


# ── SP4 拓扑 ────────────────────────────────────────────────────


@dataclass
class TopologySkeleton:
    """拓扑分析结果。

    components: 连通分量数
    cavities: 腔洞数（被实体材质完全包围的空气腔）
    skeleton_type: 骨架类型 block / pillar / slab / frame / mixed
    """

    components: int
    cavities: int
    skeleton_type: str


# ── SAF 核心：结构化空间语义结构 F ──────────────────────────────


@dataclass
class SAFState:
    """SAF 的结构化空间语义结构 F。

    分析算子（SP1-SP4）的输出聚合，是 SAF 的核心产物。
    供 SP9.encode（RAG 注入）与 SP7.cover（建造执行）共用，
    是两者的唯一数据源（单一数据源原则）。
    """

    # 几何元信息
    width: int
    height: int
    depth: int
    volume: int
    footprint: int
    # SP1 层次分割
    segments: List[Segment] = field(default_factory=list)
    # SP2 对称性
    symmetry: Optional[SymmetryAxis] = None
    # SP3 周期
    period: Optional[PeriodUnit] = None
    # SP4 拓扑
    topology: Optional[TopologySkeleton] = None
    # 统计特征（索引辅助，非主输出）
    material_palette: Dict[str, int] = field(default_factory=dict)
    palette_size: int = 0
    material_diversity: float = 0.0
    solid_ratio: float = 0.0
    layer_density: List[float] = field(default_factory=list)
    solid_count: int = 0


# ConstructionBlueprint 是 SAFState 在建造领域的投影
ConstructionBlueprint = SAFState


# ── SP7 覆盖生成 ────────────────────────────────────────────────


@dataclass
class CoverCommand:
    """单条覆盖命令。

    type: "fill"（长方体填充）/ "setblock"（单点）
    坐标为绝对坐标；world 非空时需 execute in 前缀。
    """

    type: str
    x1: int
    y1: int
    z1: int
    x2: int = 0
    y2: int = 0
    z2: int = 0
    material: str = ""
    world: Optional[str] = None


@dataclass
class CoverPlan:
    """SP7 覆盖生成结果。"""

    commands: List[CoverCommand] = field(default_factory=list)
    total_commands: int = 0
    total_blocks: int = 0
    used_symmetry: bool = False
    used_period: bool = False


# ── 统计特征（降级为索引辅助）──────────────────────────────────


@dataclass
class BuildingFeatures:
    """建筑统计特征 — 降级为索引辅助。

    SAF 落地后不再作为 RAG 注入主源，
    仍用于 build_templates.features 列的兼容存储与检索辅助。
    """

    width: int
    height: int
    depth: int
    volume: int
    footprint: int
    material_palette: Dict[str, int]
    palette_size: int
    material_diversity: float
    solid_ratio: float
    layer_density: List[float]
    height_profile: List[int]
    auto_description: str


__all__ = [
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
