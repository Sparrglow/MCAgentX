"""实例域插件路由（M5-4，由 M4-12.2 只读目录扫描升级）。

数据源与设计（任务书 §13.4）：
- 列表：M4 的目录扫描替换为 Bridge PluginRegistry 数据（含运行状态），
  目录只补充文件元信息；Bridge 不可达时降级回目录扫描（零适配底线，
  页面仍可清单查看 / config.yml 编辑，启停操作返回不可用提示）。
- 启停：转发 Bridge /api/v1/plugins/{name}/enable|disable（主线程调度在
  Java 侧），返回 ActionResult 契约 {achieved, state_before, state_after, diff}。
- 详情：通用区（描述 / 版本 / 启停 / 重启提示）+ Adapter 区（capabilities
  定义来自 Bridge 自描述；定制面板数据经 adapter 透传端点取）+ 无 adapter
  静态说明。
- 配置编辑器：plugins/<name>/config.yml 只读浏览 + 受控编辑（YAML 键级
  修改，行级替换保留注释；写入前备份一份 .bak）。
- adapter 透传：/plugins/{name}/adapter/{subpath} 原样转发 Bridge adapter
  子路由读请求（零解析——插件知识的唯一边界是 Bridge Adapter，§13.6 禁令 3）。

铁律：本文件不 import agent_runtime；只经 minecraft-sdk（中立层）与
resolve_server_root 触达文件系统。
"""
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml
from fastapi import APIRouter
from pydantic import BaseModel

from minecraft_sdk import BridgeError

from ..process.manager import resolve_server_root
from .server import fail, get_bridge, ok

router = APIRouter()


def _plugins_dir() -> Path:
    return resolve_server_root() / "plugins"


def _plugin_config_path(name: str) -> Optional[Path]:
    """插件配置目录 plugins/<name>/config.yml；不存在返回 None。"""
    p = _plugins_dir() / name / "config.yml"
    return p if p.is_file() else None


def _scan_jars() -> List[Dict[str, Any]]:
    """目录 jar 扫描（M4 保底数据 / 文件元信息）。"""
    entries: List[Dict[str, Any]] = []
    plugins_dir = _plugins_dir()
    if plugins_dir.is_dir():
        for p in sorted(plugins_dir.glob("*.jar")):
            try:
                stat = p.stat()
            except OSError:
                continue
            entries.append({
                "name": p.stem,
                "file_name": p.name,
                "size_bytes": stat.st_size,
                "modified_at": int(stat.st_mtime),
            })
    return entries


def _bridge_plugins() -> Tuple[Optional[List[Dict]], Optional[Dict[str, list]], Optional[str]]:
    """拉 Bridge PluginRegistry 清单与激活 adapter 自描述。

    Returns: (plugins_list, adapters_map, error)。
    Bridge 不可达时 plugins_list=None（调用方降级目录扫描）。
    """
    try:
        resp = get_bridge()._request("GET", "/api/v1/plugins")
    except Exception as e:  # 含 BridgeError / CONNECTION_FAILED
        return None, None, str(e)
    data = resp.get("data") or {}
    return (
        data.get("plugins") or [],
        data.get("adapters") or {},
        None,
    )


def _read_config_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return ""


# ── YAML 键级受控编辑（行级替换，保留注释）──────────────────────


def _locate_key_line(lines: List[str], key_path: str) -> Optional[Tuple[int, str]]:
    """按点分 key_path 在 YAML 行中定位「叶键行」。

    逐级匹配缩进（子块缩进动态学习，兼容 2/4 空格），返回
    (行索引, 该行 key 前缀缩进) 或 None。
    """
    segs = key_path.split(".")
    cur_indent = 0
    start = 0
    for si, seg in enumerate(segs):
        found: Optional[Tuple[int, str]] = None
        for i in range(start, len(lines)):
            line = lines[i]
            m = re.match(r"^(\s*)([^\s#][^:]*?)\s*:(.*)$", line)
            if not m:
                continue
            ind = len(m.group(1))
            key = m.group(2).strip().strip('"\'')
            if ind == cur_indent and key == seg:
                found = (i, m.group(1))
                break
            if ind < cur_indent and line.strip():
                break
        if found is None:
            return None
        if si == len(segs) - 1:
            return found
        start = found[0] + 1
        # 学习子块缩进：从下一行起第一个「缩进更大」的非空行
        child_indent: Optional[int] = None
        for j in range(start, len(lines)):
            m2 = re.match(r"^(\s*)\S", lines[j])
            if not m2:
                continue
            ind2 = len(m2.group(1))
            if ind2 > cur_indent:
                child_indent = ind2
                break
            if ind2 <= cur_indent:
                break
        if child_indent is None:
            return None
        cur_indent = child_indent
    return None


def _apply_key_patch(text: str, key_path: str, value: Any) -> Tuple[str, Optional[Tuple[str, str]]]:
    """键级替换：返回 (新文本, (旧行, 新行))；无法定位返回原文本。"""
    lines = text.splitlines()
    hit = _locate_key_line(lines, key_path)
    if hit is None:
        return text, None
    idx, indent = hit
    old_line = lines[idx]
    # 值序列化：yaml 标准 scalar（字符串自动加引号、数字/布尔原样）
    new_value = yaml.safe_dump(value, allow_unicode=True, default_flow_style=False).strip()
    # 保留行尾注释
    rest = old_line[len(indent):]
    key_token = rest.split(":", 1)[0].strip()
    suffix = rest.split(":", 1)[1] if ":" in rest else ""
    comment = ""
    v = suffix.strip()
    if " #" in v:
        vv, comment = v.split(" #", 1)
        comment = " #" + comment
    new_line = f"{indent}{key_token}: {new_value}{comment}"
    lines[idx] = new_line
    return "\n".join(lines), (old_line, new_line)


# ── 端点 ─────────────────────────────────────────────────────


@router.get("/plugins")
async def api_plugins() -> Dict[str, Any]:
    """插件清单：Bridge PluginRegistry 运行态 + 目录文件信息；Bridge 不可达降级。"""
    bridge_plugins, adapters, err = _bridge_plugins()
    jars = _scan_jars()
    jar_by_name = {j["file_name"]: j for j in jars}

    if bridge_plugins is None:
        # 零适配底线降级：目录扫描 + 标注 Bridge 不可达
        entries = []
        for j in jars:
            entries.append({
                "name": j["name"],
                "file_name": j["file_name"],
                "size_bytes": j["size_bytes"],
                "modified_at": j["modified_at"],
                "version": None,
                "enabled": None,
                "description": "",
                "main": None,
                "adapter": False,
                "running_state_unknown": True,
            })
        return ok({
            "plugins": entries,
            "scan_dir": str(_plugins_dir()),
            "bridge_unavailable": True,
            "bridge_error": err,
        })

    entries = []
    for item in bridge_plugins:
        name = item.get("name", "")
        # 尽量补目录 jar 文件元信息：jar stem（去版本后缀）与插件名不区分大小写匹配
        file_name = _match_jar_for_plugin(name, jar_by_name)
        entries.append({
            "name": name,
            "version": item.get("version"),
            "enabled": item.get("enabled"),
            "description": item.get("description", ""),
            "main": item.get("main"),
            "adapter": name in (adapters or {}),
            "file_name": file_name,
            "size_bytes": jar_by_name.get(file_name, {}).get("size_bytes") if file_name else None,
            "modified_at": jar_by_name.get(file_name, {}).get("modified_at") if file_name else None,
        })
    return ok({
        "plugins": entries,
        "scan_dir": str(_plugins_dir()),
        "bridge_unavailable": False,
        "adapters": adapters or {},
    })


def _match_jar_for_plugin(name: str, jar_by_name: Dict[str, Dict[str, Any]]) -> Optional[str]:
    """jar 匹配：插件名与 jar stem 前缀（版本段前）不区分大小写相等。"""
    lower = name.lower()
    for jar_name in jar_by_name:
        stem = jar_name.rsplit(".jar", 1)[0].lower()
        # 去掉常见版本后缀再比（multiverse-core-5.7.3 vs multiverse-core）
        base = re.split(r"[-_](?:\d[\d.]*)$", stem, maxsplit=1)[0]
        if stem == lower or base == lower:
            return jar_name
    return None


def _set_enabled(name: str, target: bool) -> Dict[str, Any]:
    """转发 Bridge 启停，返回 ActionResult 契约。"""
    action = "enable" if target else "disable"
    try:
        resp = get_bridge()._request("POST", f"/api/v1/plugins/{name}/{action}", {})
    except BridgeError as e:
        return fail(e.message, e.code)
    except Exception as e:
        return fail(f"Bridge 请求失败: {e}", "BRIDGE_UNREACHABLE")
    return ok(resp.get("data") or {})


@router.post("/plugins/{name}/enable")
async def api_plugin_enable(name: str) -> Dict[str, Any]:
    return _set_enabled(name, True)


@router.post("/plugins/{name}/disable")
async def api_plugin_disable(name: str) -> Dict[str, Any]:
    return _set_enabled(name, False)


@router.get("/plugins/{name}/detail")
async def api_plugin_detail(name: str) -> Dict[str, Any]:
    """详情：通用区（registry）+ Adapter 区（capabilities 自描述）+ 配置信息。"""
    bridge_plugins, adapters, err = _bridge_plugins()
    plugin = None
    if bridge_plugins is not None:
        for item in bridge_plugins:
            if item.get("name") == name:
                plugin = item
                break

    file_name = None
    size_bytes = None
    modified_at = None
    # 目录 jar 是文件侧独立事实：无论 Bridge 是否可达都尝试补充（与列表端点一致）
    jar_by_name = {j["file_name"]: j for j in _scan_jars()}
    file_name = _match_jar_for_plugin(name, jar_by_name)
    if file_name:
        size_bytes = jar_by_name[file_name]["size_bytes"]
        modified_at = jar_by_name[file_name]["modified_at"]

    config_path = _plugin_config_path(name)
    caps = ((adapters or {}).get(name) or []) if adapters else []
    return ok({
        "plugin": plugin,
        "capabilities": caps,
        "bridge_unavailable": bridge_plugins is None,
        "bridge_error": err,
        "file": {
            "file_name": file_name,
            "size_bytes": size_bytes,
            "modified_at": modified_at,
        } if (file_name or (bridge_plugins is not None and plugin)) else None,
        "config_path": str(config_path) if config_path else None,
        "config_example_exists": (_plugins_dir() / name / "config.example.yml").is_file(),
    })


@router.get("/plugins/{name}/config")
async def api_plugin_config(name: str) -> Dict[str, Any]:
    """config.yml 只读浏览。"""
    path = _plugin_config_path(name)
    if path is None:
        return fail(f"插件 {name} 无 config.yml（可能未运行过或仍为加载失败状态）", "CONFIG_NOT_FOUND")
    return ok({
        "path": str(path),
        "content": _read_config_text(path),
        "example_exists": (_plugins_dir() / name / "config.example.yml").is_file(),
    })


class ConfigPatch(BaseModel):
    key_path: str
    value: Any


@router.put("/plugins/{name}/config")
async def api_plugin_config_put(name: str, patch: ConfigPatch) -> Dict[str, Any]:
    """受控编辑：YAML 键级修改（保留注释），写入前备份一份 .bak。

    仅允许修改已存在键的值（key_path 无法定位返回 400），不新增键、
    不删键、不重排结构——「受控」语义。写入后由 Paper 重启加载生效。
    """
    path = _plugin_config_path(name)
    if path is None:
        return fail(f"插件 {name} 无 config.yml", "CONFIG_NOT_FOUND")
    text = _read_config_text(path)
    if not text.strip():
        return fail("config.yml 为空文件，无法键级编辑", "CONFIG_EMPTY")

    new_text, hit = _apply_key_patch(text, patch.key_path, patch.value)
    if hit is None:
        return fail(f"键路径 {patch.key_path} 未在 config.yml 定位到", "KEY_NOT_FOUND")

    try:
        # 写入前备份一份 .bak（任务书 13.4.3）
        path.with_suffix(".yml.bak").write_text(text, encoding="utf-8")
        path.write_text(new_text, encoding="utf-8")
    except OSError as e:
        return fail(f"config.yml 写入失败: {e}", "WRITE_FAILED")

    return ok({
        "path": str(path),
        "key_path": patch.key_path,
        "old_line": hit[0],
        "new_line": hit[1],
        "backup": str(path.with_suffix(".yml.bak")),
        "content": new_text,
    })


@router.get("/plugins/{name}/adapter/{subpath:path}")
async def api_plugin_adapter_read(name: str, subpath: str) -> Dict[str, Any]:
    """Adapter 子路由透传（只读，零解析）：
    /plugins/Multiverse-Core/adapter/worlds → Bridge /api/v1/plugins/Multiverse-Core/worlds
    """
    if subpath.startswith("/"):
        subpath = subpath.lstrip("/")
    try:
        resp = get_bridge()._request("GET", f"/api/v1/plugins/{name}/{subpath}")
    except BridgeError as e:
        return fail(e.message, e.code)
    except Exception as e:
        return fail(f"Bridge 请求失败: {e}", "BRIDGE_UNREACHABLE")
    return ok(resp.get("data") or {})