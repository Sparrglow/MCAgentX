"""Tool definitions for OpenAI function calling.

Maps SDK capabilities (BridgeClient 子命名空间) to OpenAI function calling
tool definitions. Each tool has:
- A JSON schema describing the function and its parameters
- A corresponding execution function (registered via ToolRegistry)
- A group classification (observation/action) for LLM filtering

Design:
- Observation tools (8): read-only, don't change the world
- Action tools: modify the world state（含改名/合并后的结构化工具、保留 DSL
  与 fallback 命令工具）
- Strategy tools: registered separately via ToolRegistry.register_strategy
"""

import json
import re
from typing import Dict, Any, Callable, List

from minecraft_sdk.client.http_client import BridgeClient

from .groups import ToolGroup
from .registry import ToolRegistry


# ═══════════════════════════════════════════════════════════════════
# Formatting helpers — convert dataclass objects to LLM-readable text
# ═══════════════════════════════════════════════════════════════════

class ToolResult(str):
    """工具执行结果文本：既是 str（LLM 可见），又携带结构化 ``touched_objects``。

    通过 str 子类在「ToolRegistry.execute 返回字符串」这一既有契约不变的前提下，
    把结构化捕获信息透传给 executor 的注册表捕获钩子（单点、零工具名判断）。
    """

    def __new__(cls, text: str, touched_objects=None):
        obj = super().__new__(cls, text)
        obj.touched_objects = list(touched_objects) if touched_objects else []
        return obj


def _with_touched(text: str, result) -> "ToolResult":
    """把 ActionResult.touched_objects 紧凑打进文本并结构化携带。

    - 文本尾部以紧凑 JSON 保留 touched_objects（体积小，供 LLM 子目标内引用）；
    - 同时结构化挂到 ToolResult.touched_objects（供注册表机械捕获）。
    """
    touched = getattr(result, "touched_objects", None)
    if touched:
        suffix = f"\n对象: {json.dumps(touched, ensure_ascii=False)}"
        return ToolResult(text + suffix, touched)
    return ToolResult(text, None)

def _fmt_status(status) -> str:
    return json.dumps({
        "version": status.version,
        "online_players": status.online_players,
        "max_players": status.max_players,
        "tps": status.tps,
        "worlds": status.worlds,
        "difficulty": status.difficulty,
    }, ensure_ascii=False)


def _fmt_world(world) -> str:
    return json.dumps({
        "name": world.name,
        "time": world.time,
        "weather": world.weather,
        "is_thundering": world.is_thundering,
        "difficulty": world.difficulty,
        "game_mode": world.game_mode,
        "player_count": world.player_count,
        "entity_count": world.entity_count,
        "loaded_chunks": world.loaded_chunks,
    }, ensure_ascii=False)


def _fmt_player(player) -> str:
    return json.dumps({
        "name": player.name,
        "health": player.health,
        "max_health": player.max_health,
        "food": player.food_level,
        "pos": [player.x, player.y, player.z],
        "world": player.world,
        "game_mode": player.game_mode,
        "online": player.is_online,
    }, ensure_ascii=False)


def _fmt_players(players) -> str:
    if not players:
        return "[]"
    return "[" + ",".join(_fmt_player(p) for p in players) + "]"


def _fmt_entity(entity) -> str:
    return json.dumps({
        "type": entity.type,
        "name": entity.name,
        "uuid": entity.uuid,
        "health": entity.health,
        "max_health": entity.max_health,
        "pos": [entity.x, entity.y, entity.z],
        "world": entity.world,
        "alive": entity.is_alive,
    }, ensure_ascii=False)


def _fmt_entities(entities) -> str:
    if not entities:
        return "[]"
    return "[" + ",".join(_fmt_entity(e) for e in entities) + "]"


def _fmt_block(block) -> str:
    return json.dumps({
        "x": block.x,
        "y": block.y,
        "z": block.z,
        "type": block.type,
        "solid": block.is_solid,
        "liquid": block.is_liquid,
        "hardness": block.hardness,
        "light": block.light_level,
    }, ensure_ascii=False)


# full 模式坐标数上限：与 executor._MAX_TOOL_RESULT_CHARS=2000 联动。
# 名义上限 1000 组三元坐标序列化后约 15-20K 字符，会触发 2000 字符截断；
# 实际交付上限取两者较小值，约 100 组（含 JSON 外壳与逗号）。
_FULL_COORDS_LIMIT = 100


def _fmt_blocks(blocks, return_full_coords=False, filter_type=None) -> str:
    """scan_area 结果紧凑 JSON 化，避免装饰性文本浪费 token。"""
    if filter_type:
        blocks = [b for b in blocks if (b.type or "").upper() == filter_type.upper()]

    if not blocks:
        return json.dumps({"total": 0, "type_counts": {}, "samples": {}}, ensure_ascii=False)

    type_counts = {}
    samples = {}
    for b in blocks:
        btype = b.type or "UNKNOWN"
        type_counts[btype] = type_counts.get(btype, 0) + 1
        if btype not in samples:
            samples[btype] = []
        if len(samples[btype]) < 3:
            samples[btype].append([b.x, b.y, b.z])

    total = len(blocks)

    if return_full_coords:
        coords = [[b.x, b.y, b.z] for b in blocks]
        truncated = len(coords) > _FULL_COORDS_LIMIT
        if truncated:
            coords = coords[:_FULL_COORDS_LIMIT]
        result = {"total": total, "coords": coords}
        if truncated:
            result["coords_truncated"] = True
        return json.dumps(result, ensure_ascii=False)

    return json.dumps({
        "total": total,
        "type_counts": dict(sorted(type_counts.items(), key=lambda x: -x[1])),
        "samples": samples,
    }, ensure_ascii=False)


def _fmt_inventory(inv) -> str:
    items = inv.get("items", [])
    return json.dumps({
        "size": inv.get("size", 0),
        "items": [
            {"slot": i.get("slot"), "type": i.get("type"), "amount": i.get("amount", 1)}
            for i in items
        ],
    }, ensure_ascii=False)


def _fmt_result(result) -> str:
    status = "成功" if result.success else "失败"
    extra = ""
    if result.data:
        # 命令输出截断标记：告知 Agent 结果可能不完整
        if result.data.get("isTruncated"):
            extra = " [⚠ 输出已截断，可能不完整]"
        else:
            data_str = str(result.data)
            if len(data_str) > 200:
                data_str = data_str[:200] + "..."
            extra = f" | 数据: {data_str}"
    return _with_touched(f"[{status}] {result.message}{extra}", result)


def _fmt_nbt(data: Dict[str, Any]) -> str:
    """格式化 nbt_get 的结构化读回结果（{target_type, target, nbt}）。

    大 NBT（如玩家全量）在此预裁剪并附下一步指引，避免 executor 层
    2000 字符硬截断把尾部字段切掉且 LLM 无感知后盲目重复查询。
    """
    target = data.get("target", "")
    ttype = data.get("target_type", "")
    nbt = data.get("nbt", "")
    # 预留裁剪点后的提示空间，保证提示落在 executor 的 _MAX_TOOL_RESULT_CHARS 内
    _NBT_TRIM = 1500
    if len(nbt) > _NBT_TRIM:
        nbt = (
            nbt[:_NBT_TRIM]
            + "\n…[NBT 过大已截断，尾部字段（如背包/装备）可能丢失]"
            + f"\n如需确认单个字段，用 execute_command 精确读：data get {ttype} {target} <路径>"
            + "（玩家装备例：data get entity <玩家名> Inventory[{Slot:100b}]）"
        )
    return f"NBT ({ttype} {target}): {nbt}"


def _fmt_spawn_result(result) -> str:
    """格式化 spawn_entity 结果，突出返回的实体 UUID。

    生成成功后结果中包含「实体 UUID: <uuid>」稳定行，供：
    1. LLM 在后续装备/改属性操作中精确绑定该新实体，而非复用附近查询到的旧实体；
    """
    if not result.success:
        return _with_touched(f"[失败] {result.message}", result)

    data = result.data or {}
    # ActionResult.write() 将实体详情嵌套在 state_after 中（Java 侧硬约束 5），
    # 此处必须先解包 state_after，否则 uuid / entity_type / 坐标全部丢失，
    # 导致 LLM 无法确认生成结果，陷入重试循环。
    entity_data = data.get("state_after")
    if isinstance(entity_data, dict):
        data = entity_data

    uuid = data.get("uuid")
    etype = data.get("entity_type") or data.get("type") or ""

    head = f"[成功] 已生成 {etype}".strip()
    if uuid:
        head += f"，实体 UUID: {uuid}"

    lines = [head]
    parts = []
    if data.get("world"):
        parts.append(f"世界={data['world']}")
    if all(k in data for k in ("x", "y", "z")):
        parts.append(f"坐标={data['x']}, {data['y']}, {data['z']}")
    if parts:
        lines.append("(" + ", ".join(parts) + ")")
    return _with_touched("\n".join(lines), result)


def _fmt_batch_result(batch) -> str:
    """格式化批量命令结果：汇总 + 失败项详情。

    成功命令仅计数，失败命令展示 index / error_code / message，
    便于 Agent 精确修正下一轮动作，而非把批量当作"无脑宏"。
    """
    if batch.failed_count == 0:
        return f"[成功] 批量执行 {batch.success_count} 条命令全部成功"

    lines = [
        f"[部分成功] {batch.success_count}/{batch.total} 条成功，"
        f"{batch.failed_count} 条失败"
    ]
    for item in batch.results:
        if not item.success:
            code = f" [{item.error_code}]" if item.error_code else ""
            lines.append(f"  第 {item.index} 条失败{code}: {item.message}")
    return "\n".join(lines)


def _fmt_reactive_list(result: Dict[str, Any]) -> str:
    """格式化 reactive 规则列表（reactive 端点返回原始 dict）。"""
    rules = result.get("data", [])
    return "\n".join(
        [f"已注册 {len(rules)} 条规则"]
        + [f"  - [{r.get('id')}] {r.get('event_type')} → {r.get('action_type')}"
           for r in rules]
    )


def _fmt_reactive_remove(result: Dict[str, Any]) -> str:
    """格式化 reactive 规则删除结果（原始 dict）。"""
    status = "成功" if result.get("success") else "失败"
    return f"[{status}] {result.get('message', '')}"


def _coords(x, y, z, absolute: bool = False) -> str:
    """生成 Minecraft 坐标字符串（绝对或相对）。"""
    return f"{x} {y} {z}" if absolute else f"~{x} ~{y} ~{z}"


# ═══════════════════════════════════════════════════════════════════
# Tool definitions — OpenAI function calling format
# ═══════════════════════════════════════════════════════════════════

TOOL_DEFINITIONS: List[Dict[str, Any]] = [
    # ── Observation Tools (8) ────────────────────────────────────
    {
        "type": "function",
        "function": {
            "name": "get_server_status",
            "description": (
                "获取 Minecraft 服务器状态，包括版本、在线玩家数、TPS、运行时间等。"
                "在开始任何任务前调用此工具了解服务器概况。"
            ),
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_world_state",
            "description": (
                "获取当前世界的状态信息，包括时间、天气、难度、玩家数、"
                "实体数、游戏规则等。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "world": {
                        "type": "string",
                        "description": "世界名称 (可选，默认使用当前玩家所在世界)",
                    },
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_online_players",
            "description": (
                "获取所有在线玩家的列表，包含每个玩家的位置、生命值、"
                "游戏模式等信息。"
            ),
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_player_state",
            "description": (
                "获取指定玩家的详细状态，包括生命值、饥饿值、位置、"
                "背包大小、装备等。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {
                        "type": "string",
                        "description": "玩家名称",
                    },
                },
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_nearby_entities",
            "description": (
                "获取指定位置附近的实体列表，包括生物、怪物、动物、"
                "物品展示框等。返回实体的类型、UUID、位置、生命值。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "x": {
                        "type": "number",
                        "description": "中心 X 坐标",
                    },
                    "y": {
                        "type": "number",
                        "description": "中心 Y 坐标",
                    },
                    "z": {
                        "type": "number",
                        "description": "中心 Z 坐标",
                    },
                    "radius": {
                        "type": "number",
                        "description": "搜索半径 (方块数，默认 50)",
                    },
                    "world": {
                        "type": "string",
                        "description": "世界名称 (可选)",
                    },
                },
                "required": ["x", "y", "z"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_entity_state",
            "description": (
                "获取单个实体的详细只读状态，包括类型、存活、坐标、世界，"
                "以及六槽位装备（head/chest/legs/feet/mainhand/offhand）。"
                "用于在生成/修改实体后回读真实世界状态做验证。"
                "target 只接受实体 UUID，或任务对象清单中的 @obj:N 句柄。"
                "不接受玩家名（如 Steve）也不接受 @p 选择器——"
                "读取玩家请改用 get_player_state(name)。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {
                        "type": "string",
                        "description": "实体 UUID，或 @obj:N 句柄（引用对象清单中的实体）。禁止传玩家名/@p",
                    },
                },
                "required": ["target"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_block_at",
            "description": (
                "获取指定坐标位置的方块信息，包括方块类型、是否为固体、"
                "是否为液体、硬度、光照等级等。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "x": {
                        "type": "integer",
                        "description": "方块 X 坐标 (整数)",
                    },
                    "y": {
                        "type": "integer",
                        "description": "方块 Y 坐标 (整数)",
                    },
                    "z": {
                        "type": "integer",
                        "description": "方块 Z 坐标 (整数)",
                    },
                    "world": {
                        "type": "string",
                        "description": "世界名称 (可选)",
                    },
                },
                "required": ["x", "y", "z"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "scan_area",
            "description": (
                "扫描一个矩形区域内的所有非空气方块，返回类型分布统计。"
                "最大扫描 32768 个方块（如 32x32x32）。"
                "默认返回类型统计与示例坐标；设置 return_full_coords=true 返回全部坐标。"
                "可用 filter_type 按方块类型过滤（如 stone）。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "x1": {"type": "integer", "description": "起始角 X 坐标"},
                    "y1": {"type": "integer", "description": "起始角 Y 坐标"},
                    "z1": {"type": "integer", "description": "起始角 Z 坐标"},
                    "x2": {"type": "integer", "description": "结束角 X 坐标"},
                    "y2": {"type": "integer", "description": "结束角 Y 坐标"},
                    "z2": {"type": "integer", "description": "结束角 Z 坐标"},
                    "return_full_coords": {
                        "type": "boolean",
                        "description": "是否返回全部方块坐标（默认 false，仅返回类型统计与示例坐标）",
                    },
                    "filter_type": {
                        "type": "string",
                        "description": "按方块类型过滤结果（可选，如 stone / dirt）",
                    },
                    "world": {
                        "type": "string",
                        "description": "世界名称 (可选)",
                    },
                },
                "required": ["x1", "y1", "z1", "x2", "y2", "z2"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_player_inventory",
            "description": "获取指定玩家的背包内容，包括物品类型、数量和槽位。",
            "parameters": {
                "type": "object",
                "properties": {
                    "player": {
                        "type": "string",
                        "description": "玩家名称",
                    },
                },
                "required": ["player"],
            },
        },
    },

    # ── Action Tools（结构化写操作）──────────────────────────────
    {
        "type": "function",
        "function": {
            "name": "set_time",
            "description": (
                "设置世界时间。0=黎明, 1000=早晨, 6000=正午, "
                "12000=黄昏, 18000=午夜。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "time": {
                        "type": "integer",
                        "description": "时间 (ticks, 0-24000)",
                    },
                    "world": {
                        "type": "string",
                        "description": "世界名称 (可选)",
                    },
                },
                "required": ["time"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_weather",
            "description": (
                "设置世界天气。可选: CLEAR (晴天), RAIN (下雨), "
                "THUNDER (雷暴)。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "weather": {
                        "type": "string",
                        "description": "天气类型: CLEAR, RAIN, THUNDER",
                        "enum": ["CLEAR", "RAIN", "THUNDER"],
                    },
                    "world": {
                        "type": "string",
                        "description": "世界名称 (可选)",
                    },
                },
                "required": ["weather"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_gamerule",
            "description": (
                "设置游戏规则。例如: doDaylightCycle (日夜循环), "
                "keepInventory (死亡不掉落), doMobSpawning (生物生成) 等。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "rule": {
                        "type": "string",
                        "description": "游戏规则名称",
                    },
                    "value": {
                        "type": "string",
                        "description": "规则值 (true/false 或数字)",
                    },
                    "world": {
                        "type": "string",
                        "description": "世界名称 (可选)",
                    },
                },
                "required": ["rule", "value"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_block",
            "description": (
                "在指定位置放置一个方块。方块类型使用 Minecraft 官方 ID，"
                "例如 STONE, OAK_PLANKS, DIAMOND_BLOCK, GLASS 等。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "x": {"type": "integer", "description": "方块 X 坐标"},
                    "y": {"type": "integer", "description": "方块 Y 坐标"},
                    "z": {"type": "integer", "description": "方块 Z 坐标"},
                    "type": {
                        "type": "string",
                        "description": "方块类型 (Minecraft ID，如 STONE, OAK_PLANKS)",
                    },
                    "world": {"type": "string", "description": "世界名称 (可选)"},
                },
                "required": ["x", "y", "z", "type"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "remove_block",
            "description": "移除指定位置的方块 (设置为空气)。",
            "parameters": {
                "type": "object",
                "properties": {
                    "x": {"type": "integer", "description": "方块 X 坐标"},
                    "y": {"type": "integer", "description": "方块 Y 坐标"},
                    "z": {"type": "integer", "description": "方块 Z 坐标"},
                    "world": {"type": "string", "description": "世界名称 (可选)"},
                },
                "required": ["x", "y", "z"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fill",
            "description": (
                "替换一个矩形区域内的方块。可以指定只替换特定类型的方块，"
                "或替换所有方块。"
                "注意（Paper 1.20.1）：不支持 fill ... replace !<方块> 的"
                "「! 排除」语法（会报 unknown block type）；要用排除语义，"
                "请用 from_type 指定要被替换的源方块（精确方块 ID，如 grass_block）。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "x1": {"type": "integer", "description": "起始角 X 坐标"},
                    "y1": {"type": "integer", "description": "起始角 Y 坐标"},
                    "z1": {"type": "integer", "description": "起始角 Z 坐标"},
                    "x2": {"type": "integer", "description": "结束角 X 坐标"},
                    "y2": {"type": "integer", "description": "结束角 Y 坐标"},
                    "z2": {"type": "integer", "description": "结束角 Z 坐标"},
                    "to_type": {
                        "type": "string",
                        "description": "目标方块类型 (替换成什么)",
                    },
                    "from_type": {
                        "type": "string",
                        "description": "源方块类型 (只替换此类型，可选，不填则替换所有)",
                    },
                    "world": {"type": "string", "description": "世界名称 (可选)"},
                },
                "required": ["x1", "y1", "z1", "x2", "y2", "z2", "to_type"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "build_from_template",
            "description": (
                "【模板建造】从知识库的建筑模板生成覆盖指令并批量执行。"
                "自动将模板体素数据转化为 set_block/fill 操作（SAF SP7 覆盖算法），"
                "agent 只需指定模板 ID 和目标起始坐标。"
                "模板 ID 从知识库检索结果的 'ID:' 字段获取。"
                "重要: (x, y, z) 应为建筑底部贴合地表的坐标，不可直接套用玩家坐标。"
                "建造前必须先用 scan_area 探查目标区域的地表高度，"
                "将 y 设为地表实际高度（非空中或地下），x/z 为建筑水平起始角。"
                "示例: build_from_template(template_id=5, x=100, y=64, z=200)"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "template_id": {
                        "type": "integer",
                        "description": "建筑模板 ID（从知识库检索结果获取）",
                    },
                    "x": {"type": "integer", "description": "目标起始 X 坐标（世界绝对坐标）"},
                    "y": {"type": "integer", "description": "目标起始 Y 坐标（世界绝对坐标）"},
                    "z": {"type": "integer", "description": "目标起始 Z 坐标（世界绝对坐标）"},
                    "world": {"type": "string", "description": "目标世界（可选，默认当前世界）"},
                },
                "required": ["template_id", "x", "y", "z"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "spawn_entity",
            "description": (
                "在指定位置生成一个实体。实体类型使用 Minecraft ID，"
                "例如 ZOMBIE, CREEPER, VILLAGER, COW, PIG 等。"
                "成功后返回新实体的 UUID（实体 UUID），后续给该实体穿装备/改属性"
                "时必须使用这个 UUID，不要复用其他实体。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "type": {
                        "type": "string",
                        "description": "实体类型 (Minecraft ID)",
                    },
                    "x": {"type": "number", "description": "生成 X 坐标"},
                    "y": {"type": "number", "description": "生成 Y 坐标"},
                    "z": {"type": "number", "description": "生成 Z 坐标"},
                    "world": {"type": "string", "description": "世界名称 (可选)"},
                },
                "required": ["type", "x", "y", "z"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "remove_entity",
            "description": "根据 UUID 移除一个实体。",
            "parameters": {
                "type": "object",
                "properties": {
                    "uuid": {"type": "string", "description": "实体 UUID"},
                },
                "required": ["uuid"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "teleport_entity",
            "description": "将实体传送到指定坐标。",
            "parameters": {
                "type": "object",
                "properties": {
                    "uuid": {"type": "string", "description": "实体 UUID"},
                    "x": {"type": "number", "description": "目标 X 坐标"},
                    "y": {"type": "number", "description": "目标 Y 坐标"},
                    "z": {"type": "number", "description": "目标 Z 坐标"},
                    "world": {"type": "string", "description": "目标世界名称 (可选)"},
                },
                "required": ["uuid", "x", "y", "z"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "modify_entity",
            "description": (
                "修改实体的属性值。例如 GENERIC_MAX_HEALTH (最大生命值), "
                "GENERIC_MOVEMENT_SPEED (移动速度), GENERIC_ATTACK_DAMAGE (攻击力) 等。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "uuid": {"type": "string", "description": "实体 UUID"},
                    "attribute": {
                        "type": "string",
                        "description": "属性名称 (如 GENERIC_MAX_HEALTH)",
                    },
                    "value": {"type": "number", "description": "新的属性值"},
                },
                "required": ["uuid", "attribute", "value"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "teleport_player",
            "description": "将玩家传送到指定坐标。",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "玩家名称"},
                    "x": {"type": "number", "description": "目标 X 坐标"},
                    "y": {"type": "number", "description": "目标 Y 坐标"},
                    "z": {"type": "number", "description": "目标 Z 坐标"},
                    "yaw": {"type": "number", "description": "水平旋转角度 (默认 0)"},
                    "pitch": {"type": "number", "description": "垂直旋转角度 (默认 0)"},
                    "world": {"type": "string", "description": "目标世界名称 (可选)"},
                },
                "required": ["name", "x", "y", "z"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "send_message_to_player",
            "description": "向玩家发送一条聊天消息。用于告知进度、结果或交互。",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "玩家名称"},
                    "message": {"type": "string", "description": "消息内容"},
                },
                "required": ["name", "message"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "give_item_to_player",
            "description": "给予玩家物品。物品类型使用 Minecraft ID，如 DIAMOND, STONE_SWORD, OAK_LOG 等。",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "玩家名称"},
                    "item": {"type": "string", "description": "物品类型 (Minecraft ID)"},
                    "amount": {"type": "integer", "description": "数量 (1-64，默认 1)"},
                },
                "required": ["name", "item"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "apply_effect_to_player",
            "description": (
                "给玩家施加药水效果。效果类型如 SPEED, JUMP, REGENERATION, "
                "INVISIBILITY, STRENGTH 等。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "玩家名称"},
                    "effect": {
                        "type": "string",
                        "description": "效果类型 (如 SPEED, JUMP, REGENERATION)",
                    },
                    "duration": {"type": "integer", "description": "持续时间 (秒，默认 30)"},
                    "amplifier": {
                        "type": "integer",
                        "description": "效果等级 (0=等级I, 1=等级II, 默认 0)",
                    },
                },
                "required": ["name", "effect"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "execute_command",
            "description": (
                "执行任意 Minecraft 命令并返回命令的输出结果。"
                "信息查询类命令 (如 /locate, /seed, /data get) 的输出会被完整捕获返回。"
                "常用命令: 'time set day', 'give Player diamond 64', "
                "'locate structure minecraft:stronghold' (获取要塞坐标), "
                "'tp Player x y z' (传送玩家), 'kill @e[type=zombie]' 等。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {
                        "type": "string",
                        "description": "完整的 Minecraft 命令字符串",
                    },
                },
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_item_to_inventory",
            "description": "向玩家背包的指定槽位添加物品。slot=-1 表示自动选择第一个可用槽位。",
            "parameters": {
                "type": "object",
                "properties": {
                    "player": {"type": "string", "description": "玩家名称"},
                    "item": {"type": "string", "description": "物品类型 (Minecraft ID)"},
                    "amount": {"type": "integer", "description": "数量 (默认 1)"},
                    "slot": {
                        "type": "integer",
                        "description": "槽位号 (-1=自动选择，默认 -1)",
                    },
                },
                "required": ["player", "item"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "remove_item_from_inventory",
            "description": "从玩家背包移除指定数量的物品。slot=-1 表示从任意槽位移除。",
            "parameters": {
                "type": "object",
                "properties": {
                    "player": {"type": "string", "description": "玩家名称"},
                    "item": {"type": "string", "description": "物品类型 (Minecraft ID)"},
                    "amount": {"type": "integer", "description": "移除数量 (默认 1)"},
                    "slot": {
                        "type": "integer",
                        "description": "槽位号 (-1=任意槽位，默认 -1)",
                    },
                },
                "required": ["player", "item"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "register_reactive_rule",
            "description": (
                "注册一个服务端事件规则：当指定事件触发时自动执行动作。"
                "无需命令方块，服务端直接监听事件并响应。"
                "支持事件类型: projectile_hit / projectile_launch / "
                "entity_damage_by_entity / entity_damage / player_join / "
                "player_quit / block_break / block_place；"
                "支持动作类型: lightning / explosion / particle / sound / command。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "event_type": {
                        "type": "string",
                        "description": "事件类型，如 projectile_hit",
                    },
                    "action_type": {
                        "type": "string",
                        "description": "动作类型: lightning, explosion, particle, sound, command",
                    },
                    "condition": {
                        "type": "object",
                        "description": "筛选条件，如 {\"projectile_type\": \"ARROW\"}",
                    },
                    "action_data": {
                        "type": "object",
                        "description": "动作参数，如 {\"type\": \"FLAME\", \"count\": 50}",
                    },
                },
                "required": ["event_type", "action_type"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_reactive_rules",
            "description": "列出所有已注册的服务端事件规则。",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "remove_reactive_rule",
            "description": "根据 ID 移除一个已注册的事件规则。",
            "parameters": {
                "type": "object",
                "properties": {
                    "rule_id": {"type": "string", "description": "规则 ID"},
                },
                "required": ["rule_id"],
            },
        },
    },

    # ── Command 改名保留（结构化端点）────────────────────────────
    {
        "type": "function",
        "function": {
            "name": "clone",
            "description": "复制一个矩形区域到偏移位置（/clone 的结构化端点）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "x1": {"type": "integer"}, "y1": {"type": "integer"}, "z1": {"type": "integer"},
                    "x2": {"type": "integer"}, "y2": {"type": "integer"}, "z2": {"type": "integer"},
                    "dx": {"type": "integer", "description": "目标 X 偏移"},
                    "dy": {"type": "integer", "description": "目标 Y 偏移"},
                    "dz": {"type": "integer", "description": "目标 Z 偏移"},
                    "mask": {"type": "boolean", "description": "是否只复制非空气方块（默认 false）"},
                    "world": {"type": "string", "description": "目标世界（可选）"},
                },
                "required": ["x1", "y1", "z1", "x2", "y2", "z2", "dx", "dy", "dz"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "damage",
            "description": "对实体造成伤害（/damage 的结构化端点）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {"type": "string", "description": "目标实体选择器或 UUID"},
                    "amount": {"type": "number", "description": "伤害值"},
                    "world": {"type": "string", "description": "目标世界（可选）"},
                },
                "required": ["target", "amount"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "tag",
            "description": "给实体添加或移除记分板标签（/tag add / tag remove 的结构化端点）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {"type": "string", "description": "目标实体"},
                    "tag": {"type": "string", "description": "标签名称"},
                    "op": {"type": "string", "enum": ["add", "remove"], "description": "add=添加标签，remove=移除标签"},
                },
                "required": ["target", "tag", "op"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "particle",
            "description": "在指定位置生成粒子效果（/particle 的结构化端点）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "type": {"type": "string", "description": "粒子类型，如 FLASH, EXPLOSION, END_ROD"},
                    "x": {"type": "number", "description": "X 坐标"},
                    "y": {"type": "number", "description": "Y 坐标"},
                    "z": {"type": "number", "description": "Z 坐标"},
                    "count": {"type": "integer", "description": "粒子数量（默认 0）"},
                    "offset": {"type": "number", "description": "扩散偏移（默认 0）"},
                    "speed": {"type": "number", "description": "粒子速度（默认 0）"},
                    "world": {"type": "string", "description": "目标世界（可选）"},
                },
                "required": ["type", "x", "y", "z"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_difficulty",
            "description": "设置游戏难度（/difficulty 的结构化端点）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "difficulty": {"type": "string", "enum": ["peaceful", "easy", "normal", "hard"], "description": "难度等级"},
                    "world": {"type": "string", "description": "目标世界（可选）"},
                },
                "required": ["difficulty"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "nbt_get",
            "description": (
                "结构化读取实体或方块实体的完整 NBT（替代原版 /data get 的模糊文本反馈，"
                "返回 {target_type, target, nbt} 三字段，错误处理可靠）。"
                "target_type='entity' 时 target 为实体选择器/@p/UUID；"
                "target_type='block' 时 target 为方块坐标如 '10 64 10'。"
                "适合目标 NBT 不大、需要完整上下文（健康/属性/自定义标签）的场景。"
                "警告：目标 NBT 很大时（如玩家全量 NBT）返回会被截断，"
                "尾部字段（如玩家背包/装备 Inventory）可能丢失。"
                "只需确认单个字段时，改用 execute_command 精确读（如 "
                "data get entity <玩家名> Inventory[{Slot:100b}]）。"
                "二者场景互补：全量读用 nbt_get，单字段确认用命令精确路径。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "target_type": {"type": "string", "enum": ["entity", "block"], "description": "目标类型"},
                    "target": {"type": "string", "description": "entity 选择器/UUID，或 block 坐标 'x y z'"},
                    "world": {"type": "string", "description": "世界名（可选，block 目标时建议指定）"},
                },
                "required": ["target_type", "target"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "nbt_merge",
            "description": (
                "向实体或方块实体合并写入任意 NBT（结构化 /data merge，返回 achieved 与前后状态）。"
                "target_type='entity' 或 'block'，target 同 nbt_get。"
                "nbt 为 SNBT 字符串，如 '{\"Health\":20.0f}' 或 "
                "'{\"Enchantments\":[{\"id\":\"minecraft:sharpness\",\"lvl\":5s}]}'（注意数值后缀：s=short、b=byte、f=float）。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "target_type": {"type": "string", "enum": ["entity", "block"], "description": "目标类型"},
                    "target": {"type": "string", "description": "entity 选择器/UUID，或 block 坐标 'x y z'"},
                    "nbt": {"type": "string", "description": "SNBT 格式 NBT 字符串"},
                    "world": {"type": "string", "description": "世界名（可选，block 目标时建议指定）"},
                },
                "required": ["target_type", "target", "nbt"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_objective",
            "description": "创建记分板目标（scoreboard objectives add 的结构化端点）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "objective": {"type": "string", "description": "目标名称"},
                    "criteria": {"type": "string", "description": "判据类型（默认 dummy）"},
                },
                "required": ["objective"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_score",
            "description": "设置玩家/实体的记分板分数（scoreboard players set 的结构化端点）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {"type": "string", "description": "目标玩家或实体"},
                    "objective": {"type": "string", "description": "记分板目标名称"},
                    "value": {"type": "integer", "description": "分数值"},
                },
                "required": ["target", "objective", "value"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_score",
            "description": "增加玩家/实体的记分板分数（scoreboard players add 的结构化端点）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {"type": "string", "description": "目标玩家或实体"},
                    "objective": {"type": "string", "description": "记分板目标名称"},
                    "value": {"type": "integer", "description": "增加的分数（可为负数）"},
                },
                "required": ["target", "objective", "value"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "reset_score",
            "description": "重置玩家/实体的记分板分数（scoreboard players reset 的结构化端点）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {"type": "string", "description": "目标玩家或实体"},
                    "objective": {"type": "string", "description": "记分板目标名称（不填则重置该实体的所有分数）"},
                },
                "required": ["target"],
            },
        },
    },

    # ── Command 改名保留（fallback / 纯计算）────────────────────
    {
        "type": "function",
        "function": {
            "name": "save_structure",
            "description": "将建筑区域保存为结构模板（structure save 的结构化端点）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "结构名称"},
                    "x1": {"type": "integer"}, "y1": {"type": "integer"}, "z1": {"type": "integer"},
                    "x2": {"type": "integer"}, "y2": {"type": "integer"}, "z2": {"type": "integer"},
                    "world": {"type": "string", "description": "目标世界（可选）"},
                },
                "required": ["name", "x1", "y1", "z1", "x2", "y2", "z2"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "load_structure",
            "description": "将结构模板加载到指定位置（structure load 的结构化端点）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "结构名称"},
                    "x": {"type": "integer"}, "y": {"type": "integer"}, "z": {"type": "integer"},
                    "world": {"type": "string", "description": "目标世界（可选）"},
                },
                "required": ["name", "x", "y", "z"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_function",
            "description": "执行数据包中的函数（/function，fallback 命令路径）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "function_path": {"type": "string", "description": "函数路径，如 mypack:init"},
                },
                "required": ["function_path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_commands",
            "description": "批量执行多个 Minecraft 命令（fallback 批量端点）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "commands": {"type": "array", "items": {"type": "string"}, "description": "命令列表"},
                },
                "required": ["commands"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "bounding_box",
            "description": "计算建筑的包围盒坐标范围（纯 Python 计算，不发请求）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "x": {"type": "integer", "description": "起点 X"},
                    "y": {"type": "integer", "description": "起点 Y"},
                    "z": {"type": "integer", "description": "起点 Z"},
                    "width": {"type": "integer", "description": "X 方向宽度"},
                    "height": {"type": "integer", "description": "Y 方向高度"},
                    "depth": {"type": "integer", "description": "Z 方向深度"},
                },
                "required": ["x", "y", "z", "width", "height", "depth"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "distance",
            "description": "计算两点之间的欧几里得距离（纯 Python 计算，不发请求）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "x1": {"type": "number"}, "y1": {"type": "number"}, "z1": {"type": "number"},
                    "x2": {"type": "number"}, "y2": {"type": "number"}, "z2": {"type": "number"},
                },
                "required": ["x1", "y1", "z1", "x2", "y2", "z2"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_gamemode",
            "description": "设置玩家游戏模式（/gamemode 的结构化端点）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "玩家名称"},
                    "mode": {"type": "string", "enum": ["survival", "creative", "adventure", "spectator"], "description": "游戏模式"},
                },
                "required": ["name", "mode"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_xp",
            "description": "给玩家增加经验（/xp 的结构化端点）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "玩家名称"},
                    "amount": {"type": "integer", "description": "经验值"},
                    "levels": {"type": "boolean", "description": "True=增加等级，False=增加点数（默认）"},
                },
                "required": ["name", "amount"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "replace_item",
            "description": "替换玩家背包指定槽位的物品（/item replace 的结构化端点）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "player": {"type": "string", "description": "玩家名称"},
                    "slot": {"type": "integer", "description": "背包槽位号"},
                    "item": {"type": "string", "description": "物品 ID"},
                    "amount": {"type": "integer", "description": "数量（默认 1）"},
                },
                "required": ["player", "slot", "item"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "loot",
            "description": "从战利品表生成物品（/loot，fallback 命令路径）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {"type": "string", "description": "目标位置或实体"},
                    "source": {"type": "string", "description": "战利品表来源"},
                },
                "required": ["target", "source"],
            },
        },
    },

    # ── 保留 DSL 工具（唯一保留 cmd_ 前缀）─────────────────────
    {
        "type": "function",
        "function": {
            "name": "cmd_execute_as",
            "description": "以指定实体身份执行命令（execute as ... run ...，保留 DSL）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {"type": "string", "description": "目标实体选择器"},
                    "subcommand": {"type": "string", "description": "要执行的子命令"},
                },
                "required": ["target", "subcommand"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "cmd_execute_at",
            "description": "在指定实体位置执行命令（execute at ... run ...，保留 DSL）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {"type": "string", "description": "目标实体"},
                    "subcommand": {"type": "string", "description": "子命令（可使用 ~ 相对坐标）"},
                },
                "required": ["target", "subcommand"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "cmd_execute_positioned",
            "description": "在指定坐标位置执行命令（execute positioned ... run ...，保留 DSL）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "x": {"type": "integer"}, "y": {"type": "integer"}, "z": {"type": "integer"},
                    "subcommand": {"type": "string", "description": "子命令"},
                    "absolute": {"type": "boolean", "description": "是否使用绝对坐标（默认相对坐标）"},
                },
                "required": ["x", "y", "z", "subcommand"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "cmd_execute_if_block",
            "description": "条件执行：若指定位置是某种方块则执行命令（保留 DSL）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "x": {"type": "integer"}, "y": {"type": "integer"}, "z": {"type": "integer"},
                    "block_type": {"type": "string", "description": "检查的方块类型"},
                    "subcommand": {"type": "string", "description": "条件满足时执行的子命令"},
                    "absolute": {"type": "boolean", "description": "是否使用绝对坐标（默认相对坐标）"},
                },
                "required": ["x", "y", "z", "block_type", "subcommand"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "cmd_execute_unless_block",
            "description": "条件执行：若指定位置不是某种方块则执行命令（保留 DSL）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "x": {"type": "integer"}, "y": {"type": "integer"}, "z": {"type": "integer"},
                    "block_type": {"type": "string", "description": "检查的方块类型"},
                    "subcommand": {"type": "string", "description": "条件满足时执行的子命令"},
                    "absolute": {"type": "boolean", "description": "是否使用绝对坐标（默认相对坐标）"},
                },
                "required": ["x", "y", "z", "block_type", "subcommand"],
            },
        },
    },
]

def _build_executor_map(client: BridgeClient, knowledge=None) -> Dict[str, Callable]:
    """Build a mapping from tool name to execution function.

    Each function takes **kwargs (the parsed JSON arguments from LLM)
    and returns a string result suitable for the LLM.
    """

    # ── build_from_template：结构化覆盖 ──────────────────────────
    def _build_from_template(*, template_id, x, y, z, world=None, **kw):
        """按模板建造：SP7 覆盖算法 → blocks.set/block.fill 结构化直写。

        与旧实现不同，不再把覆盖计划降级为命令字符串走 run_commands，而是
        直接调用结构化方块端点（契约 A：build_from_template 改结构化）。
        """
        if knowledge is None:
            return "[失败] 知识库未初始化，无法按模板建造"

        from ..knowledge.domains.buildings.analysis import (
            rebuild_voxel_field,
            saf_state_from_dict,
            analyze,
            generate_cover_plan,
        )

        data = knowledge.get_template_for_build(template_id)
        if data is None:
            return f"[失败] 模板 ID {template_id} 不存在或无体素数据"

        field = rebuild_voxel_field(data["layers"])
        if data["features"]:
            saf = saf_state_from_dict(json.loads(data["features"]))
        else:
            saf = analyze(field)

        plan = generate_cover_plan(field, saf, world=world)
        if not plan.commands:
            return f"[失败] 模板 '{data['name']}' 覆盖计划为空"

        # CoverCommand 坐标为 field.origin 偏移后的值，换算到目标起点
        ox, oy, oz = field.origin
        results = []
        for cmd in plan.commands:
            cx1 = cmd.x1 - ox + x
            cy1 = cmd.y1 - oy + y
            cz1 = cmd.z1 - oz + z
            target_world = cmd.world or world
            if cmd.type == "setblock":
                results.append(client.blocks.set(cx1, cy1, cz1, cmd.material, world=target_world))
            elif cmd.type == "fill":
                cx2 = cmd.x2 - ox + x
                cy2 = cmd.y2 - oy + y
                cz2 = cmd.z2 - oz + z
                results.append(client.blocks.fill(cx1, cy1, cz1, cx2, cy2, cz2, cmd.material, world=target_world))

        ok = sum(1 for r in results if r.success)
        failed = [r for r in results if not r.success]
        lines = [f"模板 '{data['name']}' 建造: {ok}/{len(results)} 条覆盖命令成功，{plan.total_blocks} 方块"]
        for r in failed[:5]:
            lines.append(f"  失败: {r.message}")
        return "\n".join(lines)

    tool_map = {
        # Observation
        "get_server_status": lambda **kw: _fmt_status(client.status()),
        "get_world_state": lambda world=None, **kw: _fmt_world(
            client.world.get(world)
        ),
        "get_online_players": lambda **kw: _fmt_players(client.players.list()),
        "get_player_state": lambda name, **kw: _fmt_player(client.players.get(name)),
        "get_nearby_entities": lambda x, y, z, radius=50, world=None, **kw: _fmt_entities(
            client.entities.nearby(x=x, y=y, z=z, radius=radius, world=world)
        ),
        "get_entity_state": lambda target, **kw: json.dumps(
            client.entities.get(target), ensure_ascii=False
        ),
        "get_block_at": lambda x, y, z, world=None, **kw: _fmt_block(
            client.blocks.get(x, y, z, world=world)
        ),
        "scan_area": lambda x1, y1, z1, x2, y2, z2, world=None,
                          return_full_coords=False, filter_type=None, **kw: _fmt_blocks(
            client.blocks.scan(x1, y1, z1, x2, y2, z2, world=world),
            return_full_coords=return_full_coords,
            filter_type=filter_type,
        ),
        "get_player_inventory": lambda player, **kw: _fmt_inventory(
            client.inventory.get(player)
        ),

        # Action（结构化写操作）
        "set_time": lambda time, world=None, **kw: _fmt_result(
            client.world.set_time(time, world=world)
        ),
        "set_weather": lambda weather, world=None, **kw: _fmt_result(
            client.world.set_weather(weather, world=world)
        ),
        "set_gamerule": lambda rule, value, world=None, **kw: _fmt_result(
            client.world.set_gamerule(rule, value, world=world)
        ),
        "set_block": lambda x, y, z, type, world=None, **kw: _fmt_result(
            client.blocks.set(x, y, z, type, world=world, tool="set_block")
        ),
        "remove_block": lambda x, y, z, world=None, **kw: _fmt_result(
            client.blocks.set(x, y, z, "air", world=world)
        ),
        "fill": lambda x1, y1, z1, x2, y2, z2, to_type, from_type=None, world=None, **kw: _fmt_result(
            client.blocks.fill(x1, y1, z1, x2, y2, z2, to_type, from_type=from_type, world=world, tool="fill")
        ),
        "build_from_template": _build_from_template,
        "spawn_entity": lambda type, x, y, z, world=None, **kw: _fmt_spawn_result(
            client.entities.spawn(type, x, y, z, world=world)
        ),
        "remove_entity": lambda uuid, **kw: _fmt_result(client.entities.remove(uuid)),
        "teleport_entity": lambda uuid, x, y, z, world=None, **kw: _fmt_result(
            client.entities.teleport(uuid, x, y, z, world=world)
        ),
        "modify_entity": lambda uuid, attribute, value, **kw: _fmt_result(
            client.entities.modify(uuid, attribute, value)
        ),
        "teleport_player": lambda name, x, y, z, yaw=0, pitch=0, world=None, **kw: _fmt_result(
            client.players.teleport(name, x, y, z, yaw=yaw, pitch=pitch, world=world)
        ),
        "send_message_to_player": lambda name, message, **kw: _fmt_result(
            client.players.message(name, message)
        ),
        "give_item_to_player": lambda name, item, amount=1, **kw: _fmt_result(
            client.players.give(name, item, amount=amount)
        ),
        "apply_effect_to_player": lambda name, effect, duration=30, amplifier=0, **kw: _fmt_result(
            client.players.effect(name, effect, duration=duration, amplifier=amplifier)
        ),
        "execute_command": lambda command, **kw: _fmt_result(
            client.execute_command(command)
        ),
        "add_item_to_inventory": lambda player, item, amount=1, slot=-1, **kw: _fmt_result(
            client.inventory.add(player, item, amount=amount, slot=slot)
        ),
        "remove_item_from_inventory": lambda player, item, amount=1, slot=-1, **kw: _fmt_result(
            client.inventory.remove(player, item, amount=amount, slot=slot)
        ),

        # Reactive
        "register_reactive_rule": lambda event_type, action_type, condition=None, action_data=None, **kw: (
            lambda r: f"规则已注册 (ID: {r.get('data', {}).get('id', '?')}): 当 {event_type} 时执行 {action_type}"
        )(client.reactive.register(event_type, action_type, condition=condition, action_data=action_data)),
        "list_reactive_rules": lambda **kw: _fmt_reactive_list(client.reactive.list()),
        "remove_reactive_rule": lambda rule_id, **kw: _fmt_reactive_remove(
            client.reactive.remove(rule_id)
        ),

        # Command 改名保留（结构化端点）
        "clone": lambda x1, y1, z1, x2, y2, z2, dx, dy, dz, mask=False, world=None, **kw: _fmt_result(
            client.blocks.clone(x1, y1, z1, x2, y2, z2, dx, dy, dz, mask=mask, world=world, tool="clone")
        ),
        "damage": lambda target, amount, world=None, **kw: _fmt_result(
            client.entities.damage(target, amount, world=world)
        ),
        "tag": lambda target, tag, op, **kw: _fmt_result(
            client.entities.tag(target, tag, op)
        ),
        "particle": lambda type, x, y, z, count=0, offset=0, speed=0, world=None, **kw: _fmt_result(
            client.world.particle(type, x, y, z, count=count, offset=offset, speed=speed, world=world)
        ),
        "set_difficulty": lambda difficulty, world=None, **kw: _fmt_result(
            client.world.set_difficulty(difficulty, world=world)
        ),

        # Command 改名保留（fallback / 纯计算）
        "nbt_get": lambda target_type, target, world=None, **kw: _fmt_nbt(
            client.nbt.get(target_type, target, world=world)
        ),
        "nbt_merge": lambda target_type, target, nbt, world=None, **kw: _fmt_result(
            client.nbt.merge(target_type, target, nbt, world=world)
        ),
        "create_objective": lambda objective, criteria="dummy", **kw: _fmt_result(
            client.scoreboard.op("create_objective", objective=objective, criteria=criteria)
        ),
        "set_score": lambda target, objective, value, **kw: _fmt_result(
            client.scoreboard.op("set_score", objective=objective, target=target, value=value)
        ),
        "add_score": lambda target, objective, value, **kw: _fmt_result(
            client.scoreboard.op("add_score", objective=objective, target=target, value=value)
        ),
        "reset_score": lambda target, objective=None, **kw: _fmt_result(
            client.scoreboard.op("reset_score", objective=objective, target=target)
        ),
        "save_structure": lambda name, x1, y1, z1, x2, y2, z2, world=None, **kw: _fmt_result(
            client.structures.save(name, x1, y1, z1, x2, y2, z2, world=world)
        ),
        "load_structure": lambda name, x, y, z, world=None, **kw: _fmt_result(
            client.structures.load(name, x, y, z, world=world)
        ),
        "run_function": lambda function_path, **kw: _fmt_result(
            client.execute_command(f"function {function_path}")
        ),
        "run_commands": lambda commands, **kw: (
            _fmt_batch_result(client.execute_batch(commands))
            if commands else "[失败] 空命令列表，未执行任何操作"
        ),
        "bounding_box": lambda x, y, z, width, height, depth, **kw: json.dumps(
            client.utils.bounding_box(x, y, z, width, height, depth), ensure_ascii=False
        ),
        "distance": lambda x1, y1, z1, x2, y2, z2, **kw: json.dumps(
            client.utils.distance(x1, y1, z1, x2, y2, z2), ensure_ascii=False
        ),
        "set_gamemode": lambda name, mode, **kw: _fmt_result(
            client.players.set_gamemode(name, mode)
        ),
        "add_xp": lambda name, amount, levels=False, **kw: _fmt_result(
            client.players.add_xp(name, amount, levels=levels)
        ),
        "replace_item": lambda player, slot, item, amount=1, **kw: _fmt_result(
            client.inventory.replace_item(player, slot, item, amount=amount)
        ),
        "loot": lambda target, source, **kw: _fmt_result(
            client.execute_command(f"loot {target} {source}")
        ),

        # 保留 DSL 工具（唯一保留 cmd_ 前缀，走 fallback）
        "cmd_execute_as": lambda target, subcommand, **kw: _fmt_result(
            client.execute_command(f"execute as {target} run {subcommand}")
        ),
        "cmd_execute_at": lambda target, subcommand, **kw: _fmt_result(
            client.execute_command(f"execute at {target} run {subcommand}")
        ),
        "cmd_execute_positioned": lambda x, y, z, subcommand, absolute=False, **kw: _fmt_result(
            client.execute_command(f"execute positioned {_coords(x, y, z, absolute)} run {subcommand}")
        ),
        "cmd_execute_if_block": lambda x, y, z, block_type, subcommand, absolute=False, **kw: _fmt_result(
            client.execute_command(
                f"execute if block {_coords(x, y, z, absolute)} {block_type} run {subcommand}"
            )
        ),
        "cmd_execute_unless_block": lambda x, y, z, block_type, subcommand, absolute=False, **kw: _fmt_result(
            client.execute_command(
                f"execute unless block {_coords(x, y, z, absolute)} {block_type} run {subcommand}"
            )
        ),
    }

    return tool_map


def build_tool_registry(client: BridgeClient, knowledge=None) -> ToolRegistry:
    """Build a ToolRegistry with all tools registered by group.

    分组元数据的单一来源（约束 11）：观察工具注册为 OBSERVATION，
    其余一律注册为 ACTION（含改名/合并后的 command 工具与保留 DSL）。
    Strategy 工具由 ToolRegistry.register_strategy 另行注册。
    """
    registry = ToolRegistry()
    executor_map = _build_executor_map(client, knowledge=knowledge)

    observation = {
        "get_server_status",
        "get_world_state",
        "get_online_players",
        "get_player_state",
        "get_nearby_entities",
        "get_entity_state",
        "get_block_at",
        "scan_area",
        "get_player_inventory",
    }
    group_map = {
        td["function"]["name"]: (
            ToolGroup.OBSERVATION if td["function"]["name"] in observation
            else ToolGroup.ACTION
        )
        for td in TOOL_DEFINITIONS
    }

    # 动态效果类型元数据（8.3）：结构化方块变更工具声明 effect_type，
    # executor 据此按 effect_type 查 command_rules，替代硬编码命令前缀匹配。
    effect_type_map = {
        "set_block": "BLOCK_CHANGE",
        "fill": "BLOCK_CHANGE",
        "clone": "BLOCK_CHANGE",
    }

    registry.register_all(TOOL_DEFINITIONS, executor_map, group_map, effect_type_map)
    # M5-5: 插件域工具组（依据 Bridge adapter capability 自描述动态注册，
    # 只读 OBSERVATION；不影响既有 56+1 工具定义，§13.6 禁令 2）
    _register_plugin_tools(registry, client)
    return registry


# ── M5-5: 插件域工具组 ─────────────────────────────────────────
# 工具 schema 完全由 Bridge adapter capability 自描述生成
# （Python 侧零插件解析逻辑，§13.6 禁令 3）；工具名
# plugin_<plugin_slug>_<capability>，与 SDK 命名空间对应：
# plugin_multiverse_core_worlds → mc.plugins.plugin("Multiverse-Core").worlds()。


def _fmt_plugin_action(result) -> str:
    """把插件能力的 ActionResult 转 LLM 可读文本（契约:success/message/data）。"""
    if not getattr(result, "success", True):
        return f"[失败] {getattr(result, 'message', '查询失败')}"
    data = getattr(result, "data", None)
    if data is None or data == {}:
        return "（空结果）"
    return json.dumps(data, ensure_ascii=False)


def _register_plugin_tools(registry: ToolRegistry, client: BridgeClient) -> None:
    """按 /api/v1/plugins 激活 adapter 自描述动态注册 plugin 组工具。

    - Bridge 不可达 / 无激活 adapter → 不注册（三处一致性:卸载→工具不出现）。
    - 参数 schema 来自 capability.parameters/required;描述附 response_schema。
    - 全部只读（OBSERVATION 组），executor 走 SDK PluginsNamespace。
    """
    try:
        resp = client._request("GET", "/api/v1/plugins")
    except Exception:
        return  # Bridge 不可达:插件工具不注册,57 原生工具不受影响
    adapters = (resp.get("data") or {}).get("adapters") or {}

    for plugin_name, caps in adapters.items():
        if not caps:
            continue
        slug = re.sub(r"[^a-z0-9_]", "_", plugin_name.lower())
        for cap in caps:
            if not isinstance(cap, dict):
                continue
            cap_name = cap.get("name")
            if not cap_name:
                continue
            tool_name = f"plugin_{slug}_{cap_name}"
            if registry.has_tool(tool_name):
                continue

            params = cap.get("parameters") or {}
            properties: Dict[str, Any] = {}
            for pkey, pinfo in (params or {}).items():
                if not isinstance(pinfo, dict):
                    continue
                prop: Dict[str, Any] = {"type": pinfo.get("type", "string")}
                if pinfo.get("description"):
                    prop["description"] = pinfo["description"]
                properties[pkey] = prop
            required = [r for r in (cap.get("required") or []) if r in properties]

            desc = cap.get("description") or f"查询插件 {plugin_name} 的能力 {cap_name}"
            if cap.get("response_schema"):
                desc += f" 响应: {cap['response_schema']}"

            tool_def = {
                "type": "function",
                "function": {
                    "name": tool_name,
                    "description": desc,
                    "parameters": {
                        "type": "object",
                        "properties": properties,
                        "required": required,
                    },
                },
            }

            def make_executor(pl: str = plugin_name, cn: str = cap_name):
                def executor(**kw: Any) -> str:
                    try:
                        facade = client.plugins.plugin(pl)
                        result = getattr(facade, cn)(**kw)
                    except AttributeError as e:
                        return f"[失败] {e}"
                    return _fmt_plugin_action(result)
                return executor

            registry.register(tool_def, make_executor(), ToolGroup.OBSERVATION)