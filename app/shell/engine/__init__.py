"""MCAgentX 壳引擎（M3-4：kernel.py 演化落位）。

包结构：
- app.py        FastAPI 壳：静态托管 frontend/dist + /api/app/info + 动作通道骨架
- proxy.py      两路流式反代：/api/agent/* → 9001、/api/instance/* → 9002（SSE 透传不缓冲）
- processes.py  进程规格表（shell / agent_api / instance_api / server）+ 编排能力

CLI 入口 main()：参数面与旧 kernel.py 完全一致（启动.bat 等外部引用零改动）。
"""
import argparse

from .processes import Kernel


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="kernel", description="MCAgentX 进程编排（壳引擎 + Agent -> agent_api + Instance + Paper）"
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_start = sub.add_parser("start", help="启动壳引擎 + 两后端（默认全部）")
    target = p_start.add_mutually_exclusive_group()
    target.add_argument("--agent-only", action="store_true", help="仅启动 agent_api")
    target.add_argument("--server-only", action="store_true", help="仅启动 Server(Paper)")
    p_start.add_argument("--agent-port", type=int, default=None,
                         help="agent_api 端口（默认读 AGENT_API_PORT，未设置则 9001）")
    p_start.add_argument("--no-browser", action="store_true", help="不自动开浏览器")

    p_restart = sub.add_parser("restart", help="重启 server|agent|all")
    p_restart.add_argument("target", nargs="?", choices=("server", "agent", "all"),
                           default="all")
    p_restart.add_argument("--agent-port", type=int, default=None)
    p_restart.add_argument("--no-browser", action="store_true")

    p_stop = sub.add_parser("stop", help="停止 server|agent|all")
    p_stop.add_argument("target", nargs="?", choices=("server", "agent", "all"),
                        default="all")
    p_stop.add_argument("--agent-port", type=int, default=None)

    p_status = sub.add_parser("status", help="四进程端口探测 + /api/app/info 摘要")
    p_status.add_argument("--agent-port", type=int, default=None)

    args = parser.parse_args()
    kernel = Kernel()

    if args.cmd == "start":
        target = ("agent" if args.agent_only
                  else "server" if args.server_only else "all")
        kernel.start(target, agent_port=args.agent_port, no_browser=args.no_browser)
    elif args.cmd == "restart":
        kernel.restart(args.target, agent_port=args.agent_port,
                       no_browser=args.no_browser)
    elif args.cmd == "stop":
        kernel.stop(args.target, agent_port=args.agent_port)
    elif args.cmd == "status":
        kernel.status(agent_port=args.agent_port)


if __name__ == "__main__":
    main()