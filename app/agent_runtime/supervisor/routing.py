"""场景路由表 — SubGoalType → 工具组/失败指令/兜底模板的单一数据源。

收敛原本散落在三处的场景分支，新增场景类型只需在此注册一个
``SubGoalTypeProfile``：
- tools/groups.py::get_tool_groups_for_subgoal（工具组选择）
- supervisor._build_failure_feedback（失败强制指令）
- supervisor._build_fallback_subgoals + _fallback_*（模板化兜底）

依赖方向：routing → tools.groups（ToolGroup 枚举）+ supervisor.subgoal（SubGoal 等），
单向无环。
"""

from dataclasses import dataclass
from typing import Callable, Dict, List

from ..tools.groups import ToolGroup
from .subgoal import SubGoal, SubGoalType


# 基础三组：观察 + 行动 + 策略，几乎所有任务都暴露
_BASE_GROUPS = (ToolGroup.OBSERVATION, ToolGroup.ACTION, ToolGroup.STRATEGY)


# ── 失败强制指令（场景特定部分）───────────────────────────────────

_BUILD_INSTRUCTION = (
    "## ⚠️ 强制指令（必须执行）\n"
    "1. **禁止**再调用 scan_area / get_block_at 等观察工具\n"
    "2. **必须**调用 fill 或 set_block 开始建造\n"
    "3. 第一选择: fill（批量填充，一次完成大面积建造）\n"
    "4. 第二选择: fill（替换方块，用 from_type 指定被替换方块）\n"
    "5. 第三选择: set_block（单个方块，仅用于精细调整）\n"
    "6. 如果不知道坐标，假设玩家当前位置附近 5 格内建造\n"
)

_SEARCH_INSTRUCTION = (
    "## ⚠️ 强制指令（必须执行）\n"
    "1. **禁止**用 scan_area 逐层扫描\n"
    "2. **必须**调用 spiral_search 策略工具一次性完成搜索\n"
)

_LOCATE_INSTRUCTION = (
    "## ⚠️ 强制指令（必须执行）\n"
    "1. **必须**调用 execute_command 执行 locate structure 命令\n"
    "2. 如果主 ID 失败，尝试 fallback_commands 中的备用 ID\n"
)

_GENERIC_INSTRUCTION = (
    "## ⚠️ 强制指令（必须执行）\n"
    "1. **禁止**重复上次的工具调用序列\n"
    "2. **必须**换一种方式完成任务\n"
)


# ── 模板化兜底构造器 ──────────────────────────────────────────────

def _fallback_build(goal: str) -> List[SubGoal]:
    """建造类兜底模板：4 步标准建造流程。

    每步描述动词开头、单一动作、可量化范围，避免观察循环。
    """
    return [
        SubGoal(
            id="sg-1",
            description=(
                f"使用 scan_area 扫描目标建造区域（中心 10x10 范围），"
                f"确定地面高度和障碍物，为建造做准备。"
                f"扫描完成后立即转入下一步，不要反复扫描。"
            ),
            max_steps=4,
            subgoal_type=SubGoalType.BUILD,
        ),
        SubGoal(
            id="sg-2",
            description=(
                f"清理建造区域的障碍物（树木、草丛、不平整方块），"
                f"用 fill 将非地面方块替换为 AIR，"
                f"平整出建造地基。直接调用操作工具，不要先观察。"
            ),
            max_steps=8,
            subgoal_type=SubGoalType.BUILD,
        ),
        SubGoal(
            id="sg-3",
            description=(
                f"建造主体结构：用 fill 或 set_block 建造地基和立柱。"
                f"古风亭子建议: 4 根原木立柱（高度 4-5 格）、"
                f"石头或木板地基（5x5 或 7x7）。"
                f"直接调用 fill 批量放置，不要逐个 set_block。"
            ),
            max_steps=10,
            subgoal_type=SubGoalType.BUILD,
        ),
        SubGoal(
            id="sg-4",
            description=(
                f"建造屋顶和装饰：用 fill 建造屋顶（木板或台阶），"
                f"添加灯笼、栅栏等装饰细节。直接调用操作工具。"
            ),
            max_steps=10,
            subgoal_type=SubGoalType.BUILD,
        ),
    ]


def _fallback_search(goal: str) -> List[SubGoal]:
    """搜索类兜底：单步 spiral_search 策略调用。"""
    return [
        SubGoal(
            id="sg-1",
            description=(
                f"使用 spiral_search 策略工具完成搜索任务。"
                f"一次性调用，不要用 scan_area 逐层扫描。"
            ),
            max_steps=5,
            strategy_hint="spiral_search",
            subgoal_type=SubGoalType.SEARCH,
        ),
    ]


def _fallback_locate(goal: str) -> List[SubGoal]:
    """定位类兜底：单步 locate 命令调用。"""
    return [
        SubGoal(
            id="sg-1",
            description=(
                f"执行 locate structure 命令定位目标结构。"
                f"如果主 ID 失败，尝试 fallback_commands 中的备用 ID。"
            ),
            max_steps=5,
            subgoal_type=SubGoalType.LOCATE,
        ),
    ]


def _fallback_single(goal: str) -> List[SubGoal]:
    """命令/通用类兜底：单子目标（无法模板化）。"""
    return [
        SubGoal(
            id="sg-1",
            description=goal,
            max_steps=15,
            subgoal_type=SubGoalType.GENERAL,
        )
    ]


# ── 路由表 ────────────────────────────────────────────────────────


@dataclass(frozen=True)
class SubGoalTypeProfile:
    """一个场景类型的完整路由配置。

    Attributes:
        extra_tool_groups: 额外暴露的工具组（基础三组始终包含）
        failure_instruction: 失败重试时注入的强制指令（场景特定部分）
        fallback_builder: 分解失败时的模板化兜底构造器
    """
    extra_tool_groups: tuple = ()
    failure_instruction: str = _GENERIC_INSTRUCTION
    fallback_builder: Callable[[str], List[SubGoal]] = _fallback_single


_ROUTING_TABLE: Dict[SubGoalType, SubGoalTypeProfile] = {
    SubGoalType.BUILD: SubGoalTypeProfile(
        extra_tool_groups=(),
        failure_instruction=_BUILD_INSTRUCTION,
        fallback_builder=_fallback_build,
    ),
    SubGoalType.SEARCH: SubGoalTypeProfile(
        extra_tool_groups=(),
        failure_instruction=_SEARCH_INSTRUCTION,
        fallback_builder=_fallback_search,
    ),
    SubGoalType.LOCATE: SubGoalTypeProfile(
        extra_tool_groups=(),
        failure_instruction=_LOCATE_INSTRUCTION,
        fallback_builder=_fallback_locate,
    ),
    SubGoalType.COMMAND: SubGoalTypeProfile(
        extra_tool_groups=(),
    ),
    SubGoalType.GENERAL: SubGoalTypeProfile(),
}


def _get_profile(subgoal_type: SubGoalType) -> SubGoalTypeProfile:
    """按场景类型取路由配置，未知类型回退到 GENERAL。"""
    return _ROUTING_TABLE.get(subgoal_type, _ROUTING_TABLE[SubGoalType.GENERAL])


def get_tool_groups_for_subgoal(
    subgoal_type: SubGoalType = SubGoalType.GENERAL,
) -> List[ToolGroup]:
    """按子目标场景类型决定暴露的工具组。

    - 基础三组（OBSERVATION + ACTION + STRATEGY）始终暴露
    - 原 COMMAND 组已并入 ACTION（Phase 4），场景不再额外暴露独立命令组
    """
    profile = _get_profile(subgoal_type)
    return list(_BASE_GROUPS) + list(profile.extra_tool_groups)


def get_failure_instruction(subgoal_type: SubGoalType) -> str:
    """返回失败重试时注入的强制指令（场景特定部分）。"""
    return _get_profile(subgoal_type).failure_instruction


def build_fallback_subgoals(
    goal: str, subgoal_type: SubGoalType
) -> List[SubGoal]:
    """分解失败时的模板化兜底，按 subgoal_type 分级。

    - 建造类: 清理→地基→主体→屋顶→装饰（4-5 步）
    - 搜索类: 单步 spiral_search
    - 定位类: 单步 locate 命令
    - 命令/通用: 单子目标（无法模板化）
    """
    return _get_profile(subgoal_type).fallback_builder(goal)


def infer_subgoal_type(description: str) -> SubGoalType:
    """根据子目标描述推断场景类型（LLM 未提供 subgoal_type 时使用）。

    关键词匹配，匹配优先级: command > search > locate > build > general。
    command 优先级最高，避免"创建计分板"被"建"字误判为 build。
    """
    desc = description.lower()

    command_keywords = ["计分板", "scoreboard", "nbt", "data ",
                        "execute ", "函数", "function", "create objective",
                        "set_score", "merge_data", "modify_data"]
    if any(kw in desc for kw in command_keywords):
        return SubGoalType.COMMAND

    search_keywords = ["搜索", "寻找", "找", "查找", "定位结构内部",
                       "search", "find", "locate block"]
    if any(kw in desc for kw in search_keywords):
        return SubGoalType.SEARCH

    locate_keywords = ["locate structure", "定位结构", "locate "]
    if any(kw in desc for kw in locate_keywords):
        return SubGoalType.LOCATE

    build_keywords = ["建造", "建造一个", "盖", "造房", "修建", "装饰",
                      "清理", "填满", "填充",
                      "fill", "build", "construct", "place block", "clone"]
    if any(kw in desc for kw in build_keywords):
        return SubGoalType.BUILD

    return SubGoalType.GENERAL
