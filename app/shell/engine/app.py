"""MCAgentX 壳引擎 — FastAPI 应用（M3-4 → M4-12.1）。

单源入口：静态托管 frontend/dist + /api/app/info + 动作通道 + 两路流式反代。
M4-12.1：info 暴露 Paper 登记项（instance 通道读取）；后台 watchdog 承担
Paper 崩溃兜底重启（见章节 §12.1.3）。零业务逻辑（铁律 3）。
"""
import asyncio
import json
import os
import sys
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from . import proxy
from .processes import Kernel
from .setup import router as setup_router
from . import updater

app = FastAPI(
    title="MCAgentX Shell",
    description="壳引擎：静态托管 + 反代 + 元信息探针（零业务逻辑）+ 首启向导供数",
    version="3.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# 两路流式反代：/api/agent/* → 9001、/api/instance/* → 9002
app.include_router(proxy.router)

# 首启向导供数（M6-14.2：安装态读取 / EULA / API Key / 完成标志 / 开服）
app.include_router(setup_router)

# 增量更新器（M6-14.5：app 层检查 / 下载 / SHA256 / 备份 / 替换 / 回滚）
app.include_router(updater.router)


def _ui_dir():
    """frontend/dist 路径（经 mcax/paths 解析）。"""
    try:
        from mcax.paths import ui_dist
        return ui_dist()
    except Exception:
        return None


_UI_DIR = _ui_dir()


@app.get("/api/app/info")
async def app_info():
    """版本、后端进程启动态、端口表、Paper 登记项（M3-4 / M4-12.1 健康探针）。

    M4-12.4：data_dir（DATA_DIR 路径或 null）——实例类「DATA_DIR 路径展示」。
    """
    km = Kernel()
    ports = {
        "shell": km.shell_port(),
        "agent_api": km.agent_api_port(),
        "instance_api": km.instance_api_port(),
    }
    procs = {name: km._port_open(port) for name, port in ports.items()}
    server_state = km.server_registry_state()
    procs["server"] = server_state["running"]
    try:
        from mcax.paths import resolve_paths

        resolved = resolve_paths()
        data_dir = str(resolved.data_dir) if resolved.data_dir is not None else None
    except Exception:
        data_dir = None
    return {
        "success": True,
        "data": {
            "version": app.version,
            "ports": ports,
            "processes": procs,
            "server": server_state,
            "data_dir": data_dir,
        },
    }


# ── UI 偏好（M4-12.4 外观类主题）：文件级持久化，零业务逻辑 ──────

_PREFERENCES_FILE = "ui_preferences.json"


def _preferences_path():
    """DATA_DIR 优先（data 模式），否则仓库根（legacy 单实例）。"""
    try:
        from mcax.paths import resolve_paths

        resolved = resolve_paths()
        if resolved.data_dir is not None:
            return resolved.data_dir / _PREFERENCES_FILE
    except Exception:
        pass
    repo_root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
    return os.path.join(repo_root, _PREFERENCES_FILE)


def _read_preferences() -> dict:
    try:
        path = _preferences_path()
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
    except Exception:
        pass
    return {}


def _write_preferences(data: dict) -> None:
    path = _preferences_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except OSError:
        raise HTTPException(
            status_code=500,
            detail={"success": False, "data": None,
                    "error": f"偏好文件写入失败: {path}"},
        )


class _PreferencesBody(BaseModel):
    theme: str


@app.get("/api/app/preferences")
async def app_preferences():
    """UI 偏好读取（限白名单字段；未知字段一律忽略，前向兼容）。"""
    data = _read_preferences()
    theme = data.get("theme")
    if theme not in ("light", "dark"):
        theme = "light"
    return {"success": True, "data": {"theme": theme}}


@app.put("/api/app/preferences")
async def app_preferences_update(body: _PreferencesBody):
    """UI 偏好写入（主题切换持久化；键级文件操作，壳引擎零业务）。"""
    if body.theme not in ("light", "dark"):
        raise HTTPException(
            status_code=400,
            detail={"success": False, "data": None,
                    "error": f"theme 须为 light / dark（错误: {body.theme!r}）"},
        )
    data = _read_preferences()
    data["theme"] = body.theme
    _write_preferences(data)
    return {"success": True, "data": {"theme": body.theme}}


# ── 开机自启（14.4.3：注册表 Run 键，设置页开关，默认关）──────────

_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_RUN_VALUE = "MCAgentX"


def _launcher_command() -> str:
    """壳启动命令：runtime pythonw.exe（安装形态）或当前解释器 pythonw（开发）。"""
    k = Kernel()
    runtime_pw = k.root / "runtime" / "python" / "pythonw.exe"
    if runtime_pw.is_file():
        pyw = str(runtime_pw)
    else:
        pyw = str(Path(sys.executable).with_name("pythonw.exe"))
    return f'"{pyw}" -m shell.window'


def _autostart_enabled() -> bool:
    if os.name != "nt":
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as key:
            winreg.QueryValueEx(key, _RUN_VALUE)
            return True
    except OSError:
        return False


def _autostart_set(enabled: bool) -> None:
    if os.name != "nt":
        raise HTTPException(status_code=400, detail={"success": False, "data": None,
                                                     "error": "开机自启仅支持 Windows"})
    import winreg
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as key:
            if enabled:
                winreg.SetValueEx(key, _RUN_VALUE, 0, winreg.REG_SZ, _launcher_command())
            else:
                try:
                    winreg.DeleteValue(key, _RUN_VALUE)
                except FileNotFoundError:
                    pass
    except OSError as e:
        raise HTTPException(status_code=500, detail={"success": False, "data": None,
                                                     "error": f"注册表写入失败: {e}"})


class _AutostartBody(BaseModel):
    enabled: bool


@app.get("/api/app/autostart")
async def app_autostart():
    """开机自启状态读取（默认关；HKCU Run 键）。"""
    return {"success": True, "data": {
        "enabled": _autostart_enabled(),
        "command": _launcher_command(),
    }}


@app.put("/api/app/autostart")
async def app_autostart_update(body: _AutostartBody):
    """开机自启开关：写入/删除 HKCU Run 键（14.4.3，默认关）。"""
    _autostart_set(bool(body.enabled))
    return {"success": True, "data": {"enabled": bool(body.enabled)}}


# ── Paper 崩溃兜底（12.1.3：壳引擎登记项守护）──────────────────

_WATCHDOG_INTERVAL = 10.0
_WATCHDOG_RESTART_GAP = 15.0
_watchdog_task = None
_last_paper_restart = 0.0


async def _paper_watchdog() -> None:
    """周期探测 instance 的 Paper 登记态：崩溃且距上次重启超间隔 → 请求重启。"""
    global _last_paper_restart
    km = Kernel()
    base = f"http://127.0.0.1:{km.instance_api_port()}/api/instance/process"
    while True:
        await asyncio.sleep(_WATCHDOG_INTERVAL)
        try:
            import httpx
            with httpx.Client(timeout=3.0) as client:
                resp = client.get(base + "/state")
                if resp.status_code != 200:
                    continue
                state = resp.json().get("data") or {}
                if state.get("running") or not state.get("crashed"):
                    continue
                if time.time() - _last_paper_restart < _WATCHDOG_RESTART_GAP:
                    continue
                client.post(base + "/start", timeout=10.0)
                _last_paper_restart = time.time()
                print("[shell] Paper 崩溃兜底：已请求重启")
        except Exception:
            continue  # instance 离线等瞬态故障，下一轮再探


@app.on_event("startup")
async def _on_startup() -> None:
    global _watchdog_task
    _watchdog_task = asyncio.create_task(_paper_watchdog())
    # 14.5.1 启动时后台静默检查新版本（结果落 state.json，前端启动即读）
    updater.start_background_auto_check()


@app.on_event("shutdown")
async def _on_shutdown() -> None:
    global _watchdog_task
    if _watchdog_task is not None:
        _watchdog_task.cancel()
        _watchdog_task = None


class _ControlRequest(BaseModel):
    target: str = "all"


@app.post("/api/app/{action}")
async def app_control(action: str, req: _ControlRequest | None = None):
    """动作通道骨架：start / stop / restart，转调进程表（只接 CLI 已有能力）。"""
    if action not in ("start", "stop", "restart"):
        return JSONResponse(
            status_code=400,
            content={"success": False, "data": None,
                     "error": f"不支持的动作: {action}（仅 start / stop / restart）"},
        )
    km = Kernel()
    target = req.target if req else "all"
    try:
        getattr(km, action)(target)
    except Exception as e:
        return JSONResponse(
            status_code=500,
            content={"success": False, "data": None, "error": str(e)},
        )
    return {"success": True, "data": {"action": action, "target": target}}


# ── 静态托管与 SPA fallback（必须最后注册）──────────────

if _UI_DIR is not None:
    _index = _UI_DIR / "index.html"

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa(full_path: str):
        # /api/* 命名空间不参与 SPA fallback（未匹配即 404，透明回环）
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404)
        # 静态文件，找不到则回退 index.html
        candidate = _UI_DIR / full_path
        if full_path and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(_index)


def main() -> None:
    """CLI 入口：直启壳引擎单进程。"""
    import argparse
    import uvicorn

    parser = argparse.ArgumentParser(prog="shell", description="MCAgentX 壳引擎")
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    args = parser.parse_args()

    host = args.host or Kernel.shell_bind()
    port = args.port or Kernel.shell_port()
    print(f"[shell] 壳引擎 http://{host}:{port}  （前端产物: {_UI_DIR}）")
    uvicorn.run("shell.engine.app:app", host=host, port=port,
                reload=False, timeout_graceful_shutdown=5)