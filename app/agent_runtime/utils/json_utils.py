"""安全的 JSON 解析工具。

提供函数用于从可能含噪音的字符串中提取首个合法 JSON 对象，
并返回解析对象以及尾部未解析的额外文本（如果存在）。

目标：统一解析策略，避免各处复制容错代码（减少胶水代码）。
"""
import json
from typing import Tuple


def safe_load_first_json(s: str) -> Tuple[object, str]:
    """解析并返回字符串中的第一个 JSON 对象及尾部额外文本。

    Args:
        s: 原始字符串，可能包含自然语言注释、多个 JSON 串联或代码块。

    Returns:
        (obj, extra) — obj 是解析得到的 Python 对象，extra 是剩余的尾部文本（可能为空）

    Raises:
        json.JSONDecodeError: 当无法找到或解析任何 JSON 对象时抛出。
    """
    if s is None:
        raise json.JSONDecodeError("Empty input", s or "", 0)

    text = s.strip()
    # 优先尝试直接解析（快速路径）
    try:
        return json.loads(text), ""
    except json.JSONDecodeError:
        pass

    # 尝试提取 markdown ```json ``` 代码块内的内容
    import re

    code_block = re.search(r"```(?:json)?\s*\n(.*?)\n\s*```", text, re.DOTALL)
    if code_block:
        candidate = code_block.group(1).strip()
    else:
        # 找到第一个 '{' 并用平衡大括号扫描第一个完整对象
        first = text.find("{")
        if first == -1:
            raise json.JSONDecodeError("No JSON object found", text, 0)
        depth = 0
        end_idx = -1
        for i in range(first, len(text)):
            ch = text[i]
            if ch == '{':
                depth += 1
            elif ch == '}':
                depth -= 1
                if depth == 0:
                    end_idx = i
                    break
        if end_idx == -1:
            raise json.JSONDecodeError("Unbalanced braces when extracting JSON", text, first)
        candidate = text[first:end_idx + 1]

    # 用 raw_decode 解析候选的首个 JSON，并返回尾部 extra
    decoder = json.JSONDecoder()
    obj, idx = decoder.raw_decode(candidate)
    extra = candidate[idx:].strip()
    return obj, extra
