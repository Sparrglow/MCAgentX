"""ObjectRegistry — 任务级对象工作集（L2）。

跨子目标 / 重试 / 重规划存活的对象登记，机械捕获（不经 LLM）。

红线约束（对齐 OBJECT_REGISTRY_TASK 2.1）：
- Python 侧对 ``kind`` 是**不透明字符串**：捕获、登记、渲染、淘汰零 kind 分支。
- 本模块不出现任何工具名字面量，不按 description/场景语义分支。

数据流：
    Java Capability 写操作 → ActionResult.touched_objects
    → executor 捕获钩子 registry.apply(touched_objects)
    → 三个边界注入（子目标开始 / 重试反馈 / 重规划）经 summary() 统一渲染。
"""

import json
from collections import OrderedDict
from typing import Any, Dict, List, Optional, Tuple

# 注册表容量：超限淘汰最旧（seq 最小者）。
MAX_ENTRIES = 50
# 摘要渲染上限：第 21 条起折叠为「…另 N 个」，控制注入 token 预算（对齐 2.3）。
MAX_SUMMARY_ENTRIES = 20

# removed 状态：删除条目（而非登记）。
STATUS_REMOVED = "removed"

# 句柄用法说明（注入消息通用句，任务书 6.3）。
HANDLE_NOTE = "@obj:N 可在工具参数（含命令字符串）中引用对象 N"
# 重规划追加指令（任务书 6.3）。
REUSE_INSTRUCTION = "以下对象已存在，规划必须复用，不得重复创建"


class ObjectRegistry:
    """任务级对象登记表。

    键为 ``(kind, id)``，与 Java ``TouchedObject`` 一一对应；``kind`` 是不透明
    字符串，代码不得对其取值做分支。
    """

    def __init__(self) -> None:
        # (kind, id) -> {handle, kind, id, status, snapshot, seq}
        self._entries: "OrderedDict[Tuple[str, str], Dict[str, Any]]" = OrderedDict()
        self._next_handle = 1
        self._seq = 0

    # ── 捕获登记 ──────────────────────────────────────────────────

    def apply(self, touched_objects: Optional[List[Dict[str, Any]]]) -> None:
        """机械 upsert：status=removed 删除条目，其余按 (kind, id) 登记/更新。

        对输入零语义判断；缺 kind/id 的条目直接跳过。
        """
        for obj in touched_objects or []:
            if not isinstance(obj, dict):
                continue
            kind = obj.get("kind")
            oid = obj.get("id")
            if kind is None or oid is None:
                continue

            kind_str = str(kind)
            oid_str = str(oid)
            key = (kind_str, oid_str)

            if obj.get("status") == STATUS_REMOVED:
                self._entries.pop(key, None)
                continue

            self._seq += 1
            if key in self._entries:
                handle = self._entries[key]["handle"]
            else:
                handle = self._next_handle
                self._next_handle += 1

            self._entries[key] = {
                "handle": handle,
                "kind": kind_str,
                "id": oid_str,
                "status": obj.get("status"),
                "snapshot": obj.get("snapshot"),
                "seq": self._seq,
            }
            self._evict_oldest()

    # ── 查询 ──────────────────────────────────────────────────────

    def resolve(self, handle: int) -> Optional[Dict[str, Any]]:
        """按句柄返回条目（不存在返回 None）。"""
        for entry in self._entries.values():
            if entry["handle"] == handle:
                return entry
        return None

    def __len__(self) -> int:
        return len(self._entries)

    # ── 渲染（三个注入点共用同一渲染器）──────────────────────────

    def summary(self) -> str:
        """统一渲染文本：每条 ``N. kind id 摘要JSON``，上限 20 条，超出折叠。

        空注册表返回空字符串（注入点据此跳过）。
        """
        if not self._entries:
            return ""
        entries = sorted(self._entries.values(), key=lambda e: e["handle"])
        shown = entries[:MAX_SUMMARY_ENTRIES]
        lines: List[str] = []
        for e in shown:
            snapshot_json = (
                json.dumps(e["snapshot"], ensure_ascii=False)
                if e["snapshot"] is not None
                else "null"
            )
            lines.append(f"{e['handle']}. {e['kind']} {e['id']} {snapshot_json}")
        if len(entries) > MAX_SUMMARY_ENTRIES:
            lines.append(f"…另 {len(entries) - MAX_SUMMARY_ENTRIES} 个")
        return "\n".join(lines)

    def injection_message(self, reuse_objects: bool = False) -> str:
        """渲染注入消息（含句柄用法说明）；reuse_objects 追加重规划复用指令。

        空注册表返回空字符串，调用方据此跳过注入。
        """
        summary = self.summary()
        if not summary:
            return ""
        parts: List[str] = []
        if reuse_objects:
            parts.append(REUSE_INSTRUCTION)
        parts.append("## 当前任务对象清单")
        parts.append(summary)
        parts.append(HANDLE_NOTE)
        return "\n".join(parts)

    # ── 内部 ──────────────────────────────────────────────────────

    def _evict_oldest(self) -> None:
        """超限淘汰最旧条目（seq 最小者）。"""
        while len(self._entries) > MAX_ENTRIES:
            oldest_key = min(self._entries.keys(), key=lambda k: self._entries[k]["seq"])
            del self._entries[oldest_key]