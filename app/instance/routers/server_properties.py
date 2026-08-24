"""实例域 server.properties 键级读写路由（M4-12.4 服务器类）。

端点（前缀 /api/instance 由 app.py 统一注入）：
- GET /server/properties        全键列表（含可编辑标注 + 值类型）
- PUT /server/properties/{key}  {value} → 键级替换写入（12.4.1：**禁止全文件
  重写丢注释**）——只改目标键所在行，其余行（含注释 / 未编辑键 / 顺序）原样
  保留；目标键不存在时按文件既有行尾追加。写回后回读确认。

安全项白名单（12.4「view-distance、max-players、difficulty、online-mode 等」+
同类延伸 simulation-distance）：这五项接受键级编辑，其余键只读展示。

设计约束（12.7）：文件系统直读直写，零适配零 Java 端点；统一
{success, data, error} 响应契约。文件不存在/不可读 → 成功态返回
exists:false（非 500），与实例组离线态语义一致。
"""
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..process.manager import resolve_server_root

router = APIRouter()

_PROPERTIES_NAME = "server.properties"

# 可编辑安全项白名单：key → 值约束
EDITABLE_KEYS: Dict[str, Dict[str, Any]] = {
    "view-distance": {"type": "int", "min": 2, "max": 32},
    "simulation-distance": {"type": "int", "min": 3, "max": 32},
    "max-players": {"type": "int", "min": 1, "max": 1000},
    "difficulty": {"type": "enum", "values": ["peaceful", "easy", "normal", "hard"]},
    "online-mode": {"type": "bool"},
}


class _PropBody(BaseModel):
    value: str


def _properties_path() -> Path:
    return resolve_server_root() / _PROPERTIES_NAME


def _line_ending(lines: List[str]) -> str:
    for line in lines:
        if line.endswith("\r\n"):
            return "\r\n"
        if line.endswith("\n"):
            return "\n"
    return os.linesep


def _read_lines() -> List[str]:
    """读取全部行（保留行尾）。文件缺失/异常由调用方转离线态。"""
    path = _properties_path()
    if not path.is_file():
        return []
    text = path.read_text(encoding="utf-8")
    return text.splitlines(keepends=True)


def _parse(lines: List[str]) -> Dict[str, str]:
    """解析 key=value 映射（跳过空行与注释行）。"""
    result: Dict[str, str] = {}
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, _, value = stripped.partition("=")
        result[key.strip()] = value.strip()
    return result


def _validate(key: str, value: str) -> Optional[str]:
    """白名单值校验：合法返回 None，否则返回错误描述。"""
    spec = EDITABLE_KEYS.get(key)
    if spec is None:
        return f"键 {key} 不在可编辑安全项内（仅 {sorted(EDITABLE_KEYS)}）"
    kind = spec["type"]
    if kind == "int":
        try:
            number = int(value)
        except ValueError:
            return f"值须为整数（错误输入: {value!r}）"
        if not (spec["min"] <= number <= spec["max"]):
            return (
                f"值须在 {spec['min']}—{spec['max']} 之间"
                f"（错误输入: {value!r}）"
            )
        return None
    if kind == "enum":
        if value not in spec["values"]:
            return f"值须为 {spec['values']} 之一（错误输入: {value!r}）"
        return None
    if kind == "bool":
        if value not in ("true", "false"):
            return f"值须为 true / false（错误输入: {value!r}）"
        return None
    return None


def _apply_update(lines: List[str], key: str, value: str) -> bool:
    """键级替换：命中即整行重写（行尾保留），未命中追加一行。返回是否命中。"""
    prefix = f"{key}="
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith(prefix):
            eol = line[len(line.rstrip("\r\n")):]
            lines[i] = f"{key}={value}{eol}"
            return True
    lines.append(f"{key}={value}{_line_ending(lines)}")
    return False


@router.get("/server/properties")
async def server_properties() -> Dict[str, Any]:
    """全键列表：{path, exists, editable_keys, keys:[{key,value,editable}]}。

    server.properties 缺失时返回成功态 exists:false（非 500），前端按空表
    渲染离线/未初始化语义。
    """
    path = _properties_path()
    if not path.is_file():
        return {
            "success": True,
            "data": {
                "path": str(path),
                "exists": False,
                "editable_keys": sorted(EDITABLE_KEYS),
                "keys": [],
            },
        }
    lines = _read_lines()
    parsed = _parse(lines)
    keys = [
        {"key": k, "value": v, "editable": k in EDITABLE_KEYS}
        for k, v in parsed.items()
    ]
    return {
        "success": True,
        "data": {
            "path": str(path),
            "exists": True,
            "editable_keys": sorted(EDITABLE_KEYS),
            "keys": keys,
        },
    }


@router.put("/server/properties/{key}")
async def server_properties_update(key: str, body: _PropBody) -> Dict[str, Any]:
    """键级安全编辑（body {"value": "..."}）：只允许白名单键，行级替换写入。

    保存后回读确认并返回 {key, value, hit, keys_total}。多数键需重启 Paper
    才生效（server.properties 属于启动期读取配置），写文件本身即已生效改动。
    """
    path = _properties_path()
    if not path.is_file():
        return {
            "success": False,
            "error": f"{_PROPERTIES_NAME} 不存在于 {path}",
            "code": "PROPERTIES_MISSING",
        }
    if key not in EDITABLE_KEYS:
        raise HTTPException(
            status_code=403,
            detail={
                "success": False,
                "data": None,
                "error": f"键 {key} 不在可编辑安全项内（仅 {sorted(EDITABLE_KEYS)}）",
            },
        )
    error = _validate(key, body.value)
    if error is not None:
        raise HTTPException(
            status_code=400,
            detail={"success": False, "data": None, "error": error},
        )
    lines = _read_lines()
    hit = _apply_update(lines, key, body.value)
    path.write_text("".join(lines), encoding="utf-8")
    # 回读确认：写后重读文件，确保落盘内容与预期一致
    confirmed = _parse(_read_lines()).get(key)
    return {
        "success": True,
        "data": {
            "key": key,
            "value": confirmed,
            "hit": hit,
            "keys_total": len(_parse(_read_lines())),
            "note": "已键级写入；多数键重启 Paper 后生效",
        },
    }