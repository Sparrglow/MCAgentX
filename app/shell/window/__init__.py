"""MCAgentX 窗口宿主（M6-14.1）。

职责（唯一）：
- 启动链：`启动.bat` → runtime python（pythonw，无控制台黑窗）→ 本宿主
  → 拉起壳引擎三进程（shell / agent_api / instance_api，Paper 交由
  instance autostart）→ pywebview 窗口打开 `127.0.0.1:9000`。
- 降级链：pywebview 不可用或 WebView2 缺失 → 系统默认浏览器打开同一
  地址（服务端逻辑零差异）。
- 生命周期：窗口关闭 → 按序停 Agent → 实例（shutdown 兜底 end-save
  Paper 优雅停服）→ 壳引擎。
- 位置记忆：窗口位置/尺寸持久化到 DATA_DIR/window.json（legacy 回退仓库根）。

托盘评估（14.1.4 结论）：pywebview 无内置托盘 API，首版不做并登记
DEVIATION_LOG（不为此引入第二 GUI 依赖，14.6.4 禁令）。
"""
import json
import os
import sys
import time
import webbrowser
from pathlib import Path
from typing import Optional

from shell.engine.processes import Kernel

APP_TITLE = "MCAgentX"
_DEFAULT_SIZE = (1180, 740)
_MIN_SIZE = (1024, 680)
_WINDOW_FILE = "window.json"
_BOOT_WAIT_SECONDS = 30.0

# app 层根（发布形态 = <root>/app/，开发形态 = Minecraft-Agent-Platform/）
_APP_ROOT = Path(__file__).resolve().parents[2]


def _log(msg: str) -> None:
    """宿主日志：pythonw 无控制台，写入 data/logs/window.log（尽力而为）。"""
    print(msg)
    try:
        k = Kernel()
        log_path = Path(k._data_dir()) / "logs" / "window.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
    except Exception:
        pass


def _icon_path() -> Optional[str]:
    """app 层 .ico：<app>/branding/app.ico（开发/发布同路径，构建脚本产出）。"""
    c = _APP_ROOT / "branding" / "app.ico"
    return str(c) if c.is_file() else None


def _window_state_path() -> Path:
    """window.json 落 Kernel 数据目录：env MCAI_DATA_DIR（启动.bat）
    → 分层自举用户侧（快捷方式直连）→ 开发形态 <root>/data。创建即写。"""
    from shell.engine.processes import Kernel
    k = Kernel()
    data_dir = k._data_dir()
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return data_dir / _WINDOW_FILE


def _load_window_state() -> dict:
    path = _window_state_path()
    try:
        if path.is_file():
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
    except Exception:
        pass
    return {}


def _save_window_state(state: dict) -> None:
    path = _window_state_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
    except OSError as e:
        _log(f"window.json 写入失败: {e}")


def _wait_for_backend(port: int, timeout: float = _BOOT_WAIT_SECONDS) -> bool:
    """轮询壳引擎端口就绪（窗口打开前置条件）。"""
    import socket
    deadline = time.time() + timeout
    while time.time() < deadline:
        with socket.socket() as s:
            s.settimeout(0.5)
            try:
                s.connect(("127.0.0.1", port))
                return True
            except OSError:
                time.sleep(0.4)
    return False


def _shutdown_ordered() -> None:
    """窗口关闭的优雅停序列（14.1 验收）：

    按序停 Agent → 实例 → Paper（优雅停服）→ 壳引擎。
    instance shutdown 兜底对 Paper 执行 end-save 优雅停（instance/process 模块）。
    """
    k = Kernel()
    try:
        k.stop("agent")
        _log("[window] Agent 已停止")
        k.stop("instance")
        _log("[window] 实例已停止（Paper 优雅停服）")
    except Exception as e:
        _log(f"[window] 优雅停异常: {e}")
    finally:
        try:
            k.stop("shell")
            _log("[window] 壳引擎已停止")
        except Exception as e:
            _log(f"[window] 壳引擎停止异常: {e}")


def _window_geometry() -> dict:
    """合并记忆几何与默认值。"""
    st = _load_window_state()
    width = int(st.get("width") or _DEFAULT_SIZE[0])
    height = int(st.get("height") or _DEFAULT_SIZE[1])
    x = st.get("x")
    y = st.get("y")
    return {"width": width, "height": height, "x": x, "y": y}


def _persist_geometry(win) -> None:
    """窗口关闭时保存几何（属性不可用的 pywebview 版本回退默认）。"""
    try:
        state = {
            "width": int(win.width or _DEFAULT_SIZE[0]),
            "height": int(win.height or _DEFAULT_SIZE[1]),
        }
        x, y = getattr(win, "x", None), getattr(win, "y", None)
        if x is not None and y is not None:
            state["x"], state["y"] = int(x), int(y)
        _save_window_state(state)
        _log(f"[window] 位置已记忆: {state}")
    except Exception as e:
        _log(f"[window] 几何保存失败: {e}")


def run() -> int:
    """窗口宿主主流程。返回退出码。"""
    k = Kernel()
    _log("[window] 拉起壳引擎三进程（shell/agent/instance）…")
    try:
        k.start_background("all")
    except SystemExit as e:
        _log(f"[window] 后端启动失败: {e}")
        return 1

    url = f"http://127.0.0.1:{Kernel.shell_port()}"
    if not _wait_for_backend(Kernel.shell_port()):
        _log(f"[window] 后端 {url} 超时未就绪，放弃")
        return 2

    try:
        import webview  # pywebview 唯一新增依赖（已按 0.5 流程审批）
    except ImportError as e:
        _log(f"[window] pywebview 不可用（{e}），降级默认浏览器 {url}")
        webbrowser.open(url)
        _hold_after_browser_fallback()
        _shutdown_ordered()
        return 0

    geom = _window_geometry()
    create_kwargs = dict(
        title=APP_TITLE,
        url=url,
        width=geom["width"],
        height=geom["height"],
        x=geom["x"],
        y=geom["y"],
        min_size=_MIN_SIZE,
        icon=_icon_path(),
        resizable=True,
        easy_drag=True,
        background_color="#f4f6f8",
    )
    # 多余键在旧版本 create_window 上不可用 → 过滤
    create_kwargs = {k2: v for k2, v in create_kwargs.items() if v is not None}

    try:
        win = webview.create_window(**create_kwargs)
        _log(f"[window] 已打开窗口 {url}（pywebview）")
        webview.start(debug=False)
        _persist_geometry(win)
        _log("[window] 窗口已关闭，执行优雅停…")
    except Exception as e:
        # WebView2 缺失 / 运行时初始化失败 → 系统浏览器降级（服务端零差异）
        _log(f"[window] pywebview 启动失败（{e}），降级默认浏览器 {url}")
        try:
            webbrowser.open(url)
            _hold_after_browser_fallback()
        except Exception:
            pass

    _shutdown_ordered()
    return 0


def _hold_after_browser_fallback() -> None:
    """降级浏览器模式下保持后端存活（浏览器页面依赖 127.0.0.1:9000）。

    无托盘首版不做：进程随系统会话存活，停服入口沿用 CLI `kernel.py stop all`。
    """
    _log("[window] 浏览器模式驻留中；停服入口：python kernel.py stop all")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass