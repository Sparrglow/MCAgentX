"""NBT 编解码层 — NBT 递归转换 + 体素数据 gzip 压缩。

职责边界：
- nbt_to_native: nbtlib NBT 对象 -> Python 原生类型（递归）
- compress_voxel_data / decompress_voxel_data: 体素 dict <-> gzip+base64 文本
- 不碰数据库，不碰 NBT 解析逻辑（nbtlib 负责 NBT 文件解析）
"""

import base64
import gzip
import json
from typing import Any, Dict


def nbt_to_native(tag: Any) -> Any:
    """递归将 nbtlib NBT 对象转换为 Python 原生类型。

    转换规则：
    - Compound / dict -> dict
    - Int/Long/Byte/Short -> int
    - Float/Double -> float
    - String -> str
    - List/LongArray/ByteArray/IntArray -> list
    - 已原生 -> 原样返回
    - 未知 -> str(tag) 兜底
    """
    if isinstance(tag, dict):
        return {k: nbt_to_native(v) for k, v in tag.items()}
    if isinstance(tag, bool):  # bool 是 int 子类，须在 int 前拦截
        return bool(tag)
    if isinstance(tag, int):
        return int(tag)
    if isinstance(tag, float):
        return float(tag)
    if isinstance(tag, str):
        return str(tag)
    if hasattr(tag, "__iter__"):
        return [nbt_to_native(x) for x in tag]
    return str(tag)


def compress_voxel_data(voxel_dict: Dict) -> str:
    """体素 dict -> JSON -> gzip -> base64 文本。

    gzip 压缩比通常 5~10 倍（坐标数据高度重复）。
    """
    json_bytes = json.dumps(voxel_dict, ensure_ascii=False).encode("utf-8")
    compressed = gzip.compress(json_bytes)
    return base64.b64encode(compressed).decode("ascii")


def decompress_voxel_data(layers_field: str) -> Dict:
    """base64 -> gzip 解压 -> JSON -> dict。"""
    compressed = base64.b64decode(layers_field)
    json_bytes = gzip.decompress(compressed)
    return json.loads(json_bytes.decode("utf-8"))
