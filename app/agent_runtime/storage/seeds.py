"""内置快捷指令模板种子数据。

首次启动时播种到 command_templates 表（is_builtin=1）。
按 name UPSERT，幂等。

v2 改造：模板直接绑定工具调用（tool_name + tool_args），
点击即执行，绕过 LLM。需要自然语言推理的模板保留 goal_text。
"""
import json
import time
from typing import List, Tuple

# (name, category, goal_text, tool_name, tool_args)
# tool_name=None 时走 Agent 模式（goal_text），否则直接调 Bridge API
BUILTIN_TEMPLATES: List[Tuple[str, str, str, str, dict]] = [
    # ── 时间 ── 直接调 set_time
    ("设置白天", "time", None, "set_time", {"time": 1000}),
    ("设置夜晚", "time", None, "set_time", {"time": 13000}),
    # ── 天气 ── 直接调 set_weather
    ("设置晴天", "weather", None, "set_weather", {"weather": "CLEAR"}),
    ("设置雨天", "weather", None, "set_weather", {"weather": "RAIN"}),
    ("设置雷暴", "weather", None, "set_weather", {"weather": "THUNDER"}),
    # ── 维护 ── 直接调 execute_command
    ("清理掉落物", "cleanup", None, "execute_command", {"command": "kill @e[type=item]"}),
    ("保存服务器", "backup", None, "execute_command", {"command": "save-all"}),
    # ── 传送 ── 需要玩家参数，走 Agent
    ("传送到出生点", "teleport", "将所有在线玩家传送到世界出生点", None, {}),
    # ── 游戏模式 ── 需要玩家参数，走 Agent
    ("切换创造模式", "gamemode", "将指定玩家切换为创造模式", None, {}),
    ("切换生存模式", "gamemode", "将指定玩家切换为生存模式", None, {}),
    # ── 给予 ── 需要玩家参数，走 Agent
    ("给予钻石套装", "give", "给予指定玩家钻石套装（头盔、胸甲、护腿、靴子）", None, {}),
    # ── 公告 ── 需要填写内容，走 Agent
    ("全服公告", "message", "向所有在线玩家发送公告：请填写公告内容", None, {}),
]


def seed_builtin_templates(conn) -> None:
    """播种内置模板（幂等，按 name UPSERT）。

    内置模板可被用户修改，重新播种时不覆盖已有记录。
    """
    now = time.time()
    for name, category, goal_text, tool_name, tool_args in BUILTIN_TEMPLATES:
        row = conn.execute(
            "SELECT id FROM command_templates WHERE name = ?",
            (name,),
        ).fetchone()
        args_json = json.dumps(tool_args, ensure_ascii=False) if tool_args else "{}"
        if row is None:
            conn.execute(
                "INSERT INTO command_templates "
                "(name, category, goal_text, tool_name, tool_args, is_builtin, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, 1, ?, ?)",
                (name, category, goal_text, tool_name, args_json, now, now),
            )
        # 已存在的记录不覆盖（保留用户修改）
