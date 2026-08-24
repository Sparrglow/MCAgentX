"""SP9.encode — 空间语义卡片序列化（LLM 接口层）。

将 SAFState（结构化空间语义结构 F）序列化为紧凑的结构化文本卡片，
供 RAG 注入层消费。encode 是确定性的：忠于 F 的数值，不引入 LLM 编造。

设计原则：
- encode 输出必须忠于 SAFState 的数值（不引入 LLM 编造）
- 纯函数：无副作用，不碰数据库/文件系统
- 模板化：固定格式，可替换为其他序列化方案（如 JSON、protobuf）

接口契约（SP9 L5 输出执行层）：
- encode_blueprint: SAFState → 结构化空间语义卡片（多行文本，注入 prompt）
- encode_description: SAFState → 单行摘要（DB description 列 + search_text）
"""

from dataclasses import asdict
from typing import Dict, List, Union

from .types import SAFState

# ── 标签映射 ───────────────────────────────────────────────────

_SEGMENT_LABEL_CN: Dict[str, str] = {
    "foundation": "地基",
    "pillars": "柱体",
    "walls": "墙体",
    "roof": "屋顶",
    "decoration": "装饰",
}

_SKELETON_TYPE_CN: Dict[str, str] = {
    "block": "实心块",
    "pillar": "柱状",
    "slab": "板状",
    "frame": "框架",
    "mixed": "混合",
}

_SYMMETRY_AXIS_CN: Dict[str, str] = {
    "x": "X轴反射",
    "z": "Z轴反射",
    "c4": "C4旋转",
}


# ── 内部辅助 ───────────────────────────────────────────────────


def _to_dict(saf: Union[SAFState, Dict]) -> Dict:
    """统一 SAFState 对象与 dict 字典的访问方式。"""
    if isinstance(saf, SAFState):
        return asdict(saf)
    return saf


def _get(d: Dict, key: str, default=None):
    """从 dict 安全取值。"""
    return d.get(key, default) if d else default


# ── 公共接口 ───────────────────────────────────────────────────


def encode_blueprint(saf: Union[SAFState, Dict]) -> str:
    """将 SAFState 序列化为结构化空间语义卡片。

    Args:
        saf: SAFState 对象或其 asdict 字典表示（来自 DB JSON 反序列化）。

    Returns:
        多行结构化文本，供 LLM prompt 注入。

    约束：忠于 F 的数值，不编造。
    """
    d = _to_dict(saf)

    parts: List[str] = []

    # ── 几何概要 ──
    w = _get(d, "width", 0)
    h = _get(d, "height", 0)
    dep = _get(d, "depth", 0)
    vol = _get(d, "volume", 0)
    fp = _get(d, "footprint", 0)
    solid = _get(d, "solid_count", 0)
    ratio = _get(d, "solid_ratio", 0.0)

    parts.append("## 空间语义卡片")
    parts.append(
        f"- 尺寸: {w}x{h}x{dep} (WxHxD), 占地{fp}格, 体积{vol}"
    )
    parts.append(f"- 实体: {solid}方块, 填充率{ratio:.1%}")

    # ── 材质概要 ──
    palette = _get(d, "material_palette", {}) or {}
    diversity = _get(d, "material_diversity", 0.0)
    if palette:
        top_mats = sorted(palette.items(), key=lambda x: -x[1])[:5]
        mat_str = ", ".join(
            f"{name.replace('minecraft:', '')}({cnt})"
            for name, cnt in top_mats
        )
        parts.append(
            f"- 材质: {len(palette)}种, 多样性{diversity:.2f} [{mat_str}]"
        )

    # ── SP1 层次分割 ──
    segments = _get(d, "segments", []) or []
    if segments:
        parts.append("### 层次分割")
        for seg in segments:
            ys = seg["y_start"] if isinstance(seg, dict) else seg.y_start
            ye = seg["y_end"] if isinstance(seg, dict) else seg.y_end
            label = seg["label"] if isinstance(seg, dict) else seg.label
            label_cn = _SEGMENT_LABEL_CN.get(label, label)
            parts.append(f"- [{ys},{ye}) {label_cn}")

    # ── SP2 对称性 ──
    sym = _get(d, "symmetry")
    if sym:
        axis = sym["axis"] if isinstance(sym, dict) else sym.axis
        score = sym["score"] if isinstance(sym, dict) else sym.score
        is_sym = sym["is_symmetric"] if isinstance(sym, dict) else sym.is_symmetric
        if is_sym:
            axis_cn = _SYMMETRY_AXIS_CN.get(axis, axis)
            parts.append(f"### 对称性: {axis_cn} (得分{score:.2f})")

    # ── SP3 周期 ──
    period = _get(d, "period")
    if period:
        p = period["period"] if isinstance(period, dict) else period.period
        r = period["repeat"] if isinstance(period, dict) else period.repeat
        parts.append(f"### 周期: 间隔{p}层, 重复{r}次")

    # ── SP4 拓扑 ──
    topo = _get(d, "topology")
    if topo:
        comp = topo["components"] if isinstance(topo, dict) else topo.components
        cav = topo["cavities"] if isinstance(topo, dict) else topo.cavities
        skel = (
            topo["skeleton_type"]
            if isinstance(topo, dict)
            else topo.skeleton_type
        )
        skel_cn = _SKELETON_TYPE_CN.get(skel, skel)
        parts.append(f"### 拓扑: {comp}连通分量, {cav}腔洞, {skel_cn}")

    return "\n".join(parts)


def encode_description(saf: Union[SAFState, Dict]) -> str:
    """生成单行结构化摘要（取代旧启发式 auto_description）。

    用于 DB build_templates.description 列与 search_text 生成。
    """
    d = _to_dict(saf)

    h = _get(d, "height", 0)
    w = _get(d, "width", 0)
    dep = _get(d, "depth", 0)
    fp = _get(d, "footprint", 0)
    ratio = _get(d, "solid_ratio", 0.0)
    palette = _get(d, "material_palette", {}) or {}

    # 主材（取前 2-3 种）
    top_mats = sorted(palette.items(), key=lambda x: -x[1])[:3]
    mat_names = [m[0].replace("minecraft:", "") for m in top_mats]
    if not mat_names:
        mat_str = "空建筑"
    elif len(mat_names) == 1:
        mat_str = mat_names[0]
    else:
        mat_str = "、".join(mat_names[:2]) + "等"

    # 骨架类型
    topo = _get(d, "topology")
    skel_cn = ""
    if topo:
        skel = (
            topo["skeleton_type"]
            if isinstance(topo, dict)
            else topo.skeleton_type
        )
        skel_cn = _SKELETON_TYPE_CN.get(skel, "")

    # 对称
    sym = _get(d, "symmetry")
    sym_str = ""
    if sym:
        is_sym = (
            sym["is_symmetric"]
            if isinstance(sym, dict)
            else sym.is_symmetric
        )
        if is_sym:
            axis = sym["axis"] if isinstance(sym, dict) else sym.axis
            sym_str = ", " + _SYMMETRY_AXIS_CN.get(axis, axis)

    # 分段数
    segments = _get(d, "segments", []) or []
    seg_str = f", {len(segments)}段" if segments else ""

    return (
        f"{h}层{mat_str}{skel_cn}，"
        f"{w}x{dep}占地({fp}格)，"
        f"填充率{ratio:.0%}{sym_str}{seg_str}"
    )


__all__ = ["encode_blueprint", "encode_description"]
