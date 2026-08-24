"""MCAgentX 窗口宿主命令行入口（M6-14.1）。

启动链：启动.bat → runtime/python/pythonw.exe -m shell.window
（pythonw 无控制台黑窗）→ 拉起壳引擎三进程 → pywebview 窗口 127.0.0.1:9000。

入口自举（14.4.2 快捷方式直连形态）：pythonw -m shell.window 无 env 注入时，
在拉起任何子进程前探测分层安装形态并注入 MCAI_APP_DIR / MCAI_DATA_DIR /
MCAI_SERVER_DIR——保证 mcax.paths（data 模式激活）与 agent_runtime/config.py
（DATA_DIR/.env 加载）等 env 驱动组件路径一致，数据全部落用户侧可写区。

Usage:
    python -m shell.window
"""
import os
import sys


def _bootstrap_env() -> None:
    """分层发布形态自举：仅当 MCAI_APP_DIR 未注入（快捷方式直连）时生效。
    开发形态（根无 manifest.json）不改动任何 env，行为零变化。"""
    if os.getenv("MCAI_APP_DIR"):
        return  # 启动.bat 已显式注入，无需自举
    from shell.engine.processes import Kernel

    k = Kernel()  # 无 env 时 root 天然 = 安装根（app/../ 上溯三级）
    if not k._layered_dist():
        return  # 开发形态：保持仓库根路径行为
    root = k.root
    os.environ.setdefault("MCAI_APP_DIR", str(root / "app"))
    os.environ.setdefault("MCAI_DATA_DIR", str(k._user_root() / "data"))
    os.environ.setdefault("MCAI_SERVER_DIR", str(k._user_root() / "server"))


def main() -> int:
    sys.stdout.reconfigure(line_buffering=True) if hasattr(
        sys.stdout, "reconfigure") else None
    _bootstrap_env()
    from shell.window import run
    return run()


if __name__ == "__main__":
    sys.exit(main())