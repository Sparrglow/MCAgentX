"""MCAgentX 壳引擎 — 进程编排（M3-4 自 kernel.py 迁移；M4-12.1 Paper 归属移交）。

承载 kernel.py（M2-3）的进程管理能力，规格表四条：
- shell:        壳引擎 FastAPI（静态托管 + 反代 + /api/app/*，默认 127.0.0.1:9000，SHELL_BIND 可覆盖）
- agent_api:    智能面后端（agent_runtime，默认 127.0.0.1:9001，仅绑 127.0.0.1）
- instance_api: 实例后端（instance，默认 127.0.0.1:9002，仅绑 127.0.0.1）
- server:       Paper 登记项（M4-12.1 起归 instance 持有，壳引擎只经进程通道
  托管 start/stop、读登记态、崩溃兜底重启；不再持有管道）

CLI 参数面保持与 kernel.py 一致（--agent-port/--no-browser/restart/stop/status），
start 默认目标语义：一键拉起 shell + agent_api + instance_api 三进程，
Paper 由 instance 后端启动时自行拉起（见章节 §12.1.1「外部可感知行为零变化」）。
"""
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from dataclasses import dataclass
from pathlib import Path

# console 摘要行实时可见（管道下默认块缓冲会吞掉 print）
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(line_buffering=True)


@dataclass(frozen=True)
class ProcessSpec:
    """进程规格表条目（3.4 节形状：name/command/env_extra/log_file/stop_mode）。

    额外追加 cwd 与 probe_port 两个定位字段（"字段名可调，结构必须如此"）。
    """

    name: str            # 'shell' | 'agent_api' | 'instance_api' | 'server'
    command: list        # 完整命令行
    env_extra: dict      # 追加的环境变量
    log_file: str        # data/logs/<name>.log
    stop_mode: str       # 'http_graceful'（三 Python 后端）| 'kill_by_pid'（Server）
    cwd: str             # 子进程工作目录
    probe_port: int = None  # status/stop 的端口探测；None 表示按进程特征探测


# CLI 目标名 → 规格表条目（keep 与 kernel.py 同一选择器面：all / agent / instance / server）
# M6-14.1：新增 "instance" 选择器——窗口宿主按「Agent → 实例 → Paper」次序优雅停服用。
_TARGET_MAP = {
    "all": ("shell", "agent_api", "instance_api"),
    "shell": ("shell",),
    "agent": ("agent_api",),
    "instance": ("instance_api",),
    "server": ("server",),
}


class Kernel:
    def __init__(self, root: Path = None):
        # root: 安装根（data / mcai venv / runtime / server 所在）。
        #   开发形态 = PaperServer/（Minecraft-Agent-Platform 的上级，与旧 kernel.py 一致）；
        #   分层发布包形态（M6-14.3）由启动.bat 注入 MCAI_APP_DIR=<root>/app → root=<root>；
        #   快捷方式直连形态（14.4.2：pythonw -m shell.window，无 env）→ 原生 parents[3]
        #   恰好落到安装根（app/shell/engine/processes.py 上溯三级 = root）。
        env_app_dir = os.getenv("MCAI_APP_DIR")
        if root is None and env_app_dir:
            root = Path(env_app_dir).resolve().parent  # <root>/app → <root>
        if root is None:
            root = Path(__file__).resolve().parents[3]
        self.root = root
        self.agent_root = Path(__file__).resolve().parents[2]
        self.sdk_path = self.agent_root / "minecraft-sdk"
        self._specs: dict = {}
        self._procs: dict = {}        # name -> Popen（本进程启动的子进程）
        self._logs: dict = {}         # name -> 日志文件句柄（保持引用防 GC 提前关闭）
        self._jar_missing = False

    # ── 分层发布形态判定 ──────────────────────────────

    def _layered_dist(self) -> bool:
        """分层发布包形态（安装器/便携包）：根含 manifest.json（构建脚本落盘）。
        开发形态（仓库根）无该文件 → 一切走仓库根既有路径，零行为变化。"""
        return (self.root / "manifest.json").is_file()

    def _user_root(self) -> Path:
        """安装形态用户侧根：Program Files 只读 → 数据/服务器工作区落
        %LOCALAPPDATA%\\MCAgentX（与 启动.bat 自举一致）。"""
        base = os.getenv("LOCALAPPDATA") or str(self.root)
        return Path(base) / "MCAgentX"

    # ── 端口配置（§11.0：SHELL_PORT / SHELL_BIND / AGENT_API_PORT / INSTANCE_API_PORT）────

    @staticmethod
    def shell_port() -> int:
        return int(os.getenv("SHELL_PORT", "9000"))

    @staticmethod
    def shell_bind() -> str:
        return os.getenv("SHELL_BIND", "127.0.0.1")

    @staticmethod
    def agent_api_port() -> int:
        return int(os.getenv("AGENT_API_PORT", "9001"))

    @staticmethod
    def instance_api_port() -> int:
        return int(os.getenv("INSTANCE_API_PORT", "9002"))

    # ── 资源解析 ───────────────────────────────────────────

    def _venv_path(self) -> Path:
        return self.root / "mcai"

    def _venv_scripts(self) -> Path:
        return self._venv_path() / "Scripts"

    def _data_dir(self) -> Path:
        """DATA_DIR：优先尊重外部注入（启动.bat 已设 %LOCALAPPDATA%\\MCAgentX\\data，
        安装形态 Program Files 只读）；否则回退 <root>/data（开发形态默认）。
        快捷方式直连（无 env）时，分层发布形态自举到用户侧（14.4.2）。"""
        env_data = os.getenv("MCAI_DATA_DIR")
        if env_data:
            return Path(env_data)
        if self._layered_dist():
            return self._user_root() / "data"
        return self.root / "data"

    def _resolve_python(self) -> str:
        """venv mcai/ → sys.executable → runtime/python/python.exe 探测分支。

        M6-14.3：runtime 层（分层发布包）在此接通——安装/便携形态下
        runtime/python/python.exe 优先命中，无需用户装 Python。
        """
        candidates = [
            self._venv_scripts() / "python.exe",
            Path(sys.executable),
            self.root / "runtime" / "python" / "python.exe",
        ]
        for cand in candidates:
            if cand.is_file():
                return str(cand)
        raise SystemExit("ERROR: 未找到可用 Python 解释器（venv mcai/ 缺失）")

    def _server_root(self) -> Path:
        """Paper 服务器目录：分层发布包形态 = <root>/server/；开发形态 = 仓库根。

        优先读 MCAI_SERVER_DIR（分层发布包显式指定 server 层，world/eula.txt/
        plugins 全留该层，更新 app/runtime 绝不触碰——14.6.2 存档红线）；
        否则分层形态（快捷方式直连无 env）自举用户侧 server 工作区；
        最后 <root>/server 存在即用；兜底仓库根（开发形态）。
        """
        env = os.getenv("MCAI_SERVER_DIR")
        if env:
            p = Path(env)
            return p.resolve() if p.is_absolute() else (self.root / p).resolve()
        if self._layered_dist():
            return self._user_root() / "server"
        server_dir = self.root / "server"
        if server_dir.is_dir():
            return server_dir
        return self.root

    def _resolve_jar(self):
        """paper-*.jar 定位：分层发布包在 <root>/server/，开发形态在仓库根。

        两个位置都扫（server/ 优先），返回首个命中；无则不报错（status 可探测）。
        """
        roots = [self._server_root(), self.root] if self._server_root() != self.root else [self.root]
        for base in roots:
            jars = sorted(base.glob("paper-*.jar"))
            if jars:
                return str(jars[0])
        return None

    def _resolve_java(self) -> str:
        """runtime JRE 优先（分层发布包自带），其次系统 PATH。

        M6-14.2：向导 Java 检测 = runtime JRE 优先，其次系统 PATH。
        返回可执行路径；JRE 缺失时不报错（由 instance/process 登记 JAVA_MISSING）。
        """
        jre = self.root / "runtime" / "jre" / "bin" / "java.exe"
        if jre.is_file():
            return str(jre)
        java = shutil.which("java")
        if java:
            return java
        return ""

    # ── 规格表构建（shell / agent_api / instance_api / server 四条）──────────────

    def _ensure_user_server(self) -> None:
        """分层发布形态首启自举：把安装目录 server/ 种子层复制到用户侧工作区
        （Program Files 只读；与 启动.bat xcopy 一致）。幂等——用户侧缺
        paper-*.jar 才复制；属初始化而非更新，不触 14.6.2 存档红线。"""
        if not self._layered_dist():
            return
        src = self.root / "server"
        if not src.is_dir():
            return
        dst = self._user_root() / "server"
        if any(dst.glob("paper-*.jar")):
            return
        dst.mkdir(parents=True, exist_ok=True)
        for item in src.iterdir():
            try:
                if item.is_dir():
                    shutil.copytree(
                        item, dst / item.name, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("__pycache__"),
                    )
                else:
                    shutil.copy2(item, dst / item.name)
            except OSError:
                pass

    def _build_specs(self, agent_port: int = None) -> None:
        """构建规格表。jar 缺失仅标记，start server 时才报错（status 可正常探测）。"""
        self._ensure_user_server()
        python = self._resolve_python()
        jar = self._resolve_jar()
        self._jar_missing = jar is None

        if agent_port is None:
            agent_port = self.agent_api_port()

        sep = os.pathsep
        base_env = {
            "PYTHONPATH": f"{self.sdk_path}{sep}{self.agent_root}",
            "VIRTUAL_ENV": str(self._venv_path()),
            "PATH": f"{self._venv_scripts()}{sep}{os.environ.get('PATH', '')}",
            "MCAI_DATA_DIR": str(self._data_dir()),
        }
        spray = lambda name, mod, port, host: ProcessSpec(
            name=name,
            command=[
                python, "-m", "uvicorn", mod,
                "--host", host,
                "--port", str(port),
                "--timeout-graceful-shutdown", "5",
            ],
            env_extra=base_env,
            log_file=str(self._data_dir() / "logs" / f"{name}.log"),
            stop_mode="http_graceful",
            cwd=str(self.agent_root),
            probe_port=port,
        )
        self._specs = {
            "shell": spray(
                "shell", "shell.engine.app:app",
                self.shell_port(), self.shell_bind(),
            ),
            "agent_api": spray(
                "agent_api", "agent_runtime.web.server:app",
                agent_port, "127.0.0.1",
            ),
            "instance_api": spray(
                "instance_api", "instance.app:app",
                self.instance_api_port(), "127.0.0.1",
            ),
            "server": ProcessSpec(
                name="server",
                command=[
                    self._resolve_java() or "java",
                    "-Xms1G", "-Xmx2G", "-jar", jar or "", "nogui",
                ],
                env_extra={},
                log_file=str(self._data_dir() / "logs" / "server.log"),
                stop_mode="kill_by_pid",
                cwd=str(self._server_root()),
                probe_port=None,
            ),
        }

    # ── 启动 ──────────────────────────────────────────────

    def start(self, target: str, agent_port: int = None, no_browser: bool = False) -> None:
        self._build_specs(agent_port)
        for name in _TARGET_MAP[target]:
            spec = self._specs[name]
            if spec.name in ("shell", "agent_api"):
                self._ensure_deps(spec.command[0])
            self._start_spec(spec)
        if not no_browser and target == "all":
            threading.Timer(1.0, lambda: self._open_browser(self.shell_port())).start()
        self._wait_foreground()

    def start_background(self, target: str = "all", agent_port: int = None) -> None:
        """非驻留启动（M6-14.1 窗口宿主用）：
        - 与 start() 同规格表路径，但不阻塞、不自动开浏览器（窗口即 UI）。
        - Paper 由 instance 后端启动时 autostart 自行拉起，此处不直接托管。
        """
        self._build_specs(agent_port)
        for name in _TARGET_MAP[target]:
            spec = self._specs[name]
            if spec.name in ("shell", "agent_api"):
                self._ensure_deps(spec.command[0])
            self._start_spec(spec)

    def _start_spec(self, spec: ProcessSpec) -> None:
        if spec.name == "server":
            # M4-12.1：Paper 归 instance 持有——壳引擎经进程通道托管，不再持管道
            self._start_server_remote(spec)
            return
        log = Path(spec.log_file)
        log.parent.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env.update(spec.env_extra)
        self._logs[spec.name] = open(log, "ab")
        proc = subprocess.Popen(
            spec.command, cwd=spec.cwd, env=env,
            stdout=self._logs[spec.name], stderr=subprocess.STDOUT,
        )
        self._procs[spec.name] = proc
        print(f"[kernel] {spec.name} 已启动 PID={proc.pid} 日志={spec.log_file}")

    # ── Paper 托管通道（12.1：壳引擎只登记 PID/状态，不碰管道）──────

    def _instance_url(self, *parts: str) -> str:
        return f"http://127.0.0.1:{self.instance_api_port()}/api/instance/" + "/".join(parts)

    @staticmethod
    def _http_json(method: str, url: str, timeout: float = 5.0, payload: dict = None) -> dict:
        """极简 HTTP JSON 辅助（httpx 同步；instance 离线等异常返回 unreachable）。"""
        try:
            import httpx
            with httpx.Client(timeout=timeout) as client:
                if method == "GET":
                    resp = client.get(url)
                else:
                    resp = client.post(url, json=payload or {})
            return resp.json()
        except Exception:
            return {"success": False, "error": "unreachable"}

    def _start_server_remote(self, spec: ProcessSpec) -> None:
        """托管拉起：instance 后端未运行时先拉起，再经 /process/start 启动 Paper。"""
        if self._jar_missing:
            raise SystemExit(f"ERROR: paper-*.jar not found in {self.root}")
        if not self._resolve_java():
            raise SystemExit(
                "ERROR: 未找到 java（runtime JRE 缺失且不在 PATH）。请安装 JRE/JDK 17+："
                "https://adoptium.net/zh-CN/temurin/releases/ （不自动下载）"
            )
        inst_port = self.instance_api_port()
        if not self._port_open(inst_port):
            # --server-only 等场景：instance 后端未运行 → 壳引擎先拉起（Paper 归属其下）
            self._ensure_deps(self._resolve_python())
            self._start_spec(self._specs["instance_api"])
            deadline = time.time() + 15.0
            while not self._port_open(inst_port) and time.time() < deadline:
                time.sleep(0.5)
        if not self._port_open(inst_port):
            raise SystemExit("ERROR: instance 后端未就绪，无法托管 Paper")
        resp = self._http_json("POST", self._instance_url("process", "start"), timeout=30.0)
        if not resp.get("success"):
            raise SystemExit(f"ERROR: Paper 托管启动失败: {resp.get('error', 'unknown')}")
        pid = (resp.get("data") or {}).get("pid")
        print("[kernel] server 已托管启动" + (f" PID={pid}" if pid else ""))

    def _stop_server_remote(self, spec: ProcessSpec) -> None:
        """优雅停止（12.1.4）：经 instance /process/stop 执行 end-save；不可达兜底杀。"""
        inst_port = self.instance_api_port()
        if self._port_open(inst_port):
            resp = self._http_json("POST", self._instance_url("process", "stop"), timeout=60.0)
            if resp.get("success"):
                print("[kernel] server 已优雅停止（end-save）")
                return
        self._kill_java()
        print("[kernel] server 已停止（兜底终止 java）")

    def server_registry_state(self) -> dict:
        """壳侧 Paper 登记项（12.1.3）：instance 在线读其登记态，否则 java 兜底探测。"""
        inst_port = self.instance_api_port()
        if self._port_open(inst_port):
            resp = self._http_json("GET", self._instance_url("process", "state"), timeout=3.0)
            if resp.get("success"):
                d = resp.get("data") or {}
                return {
                    "running": bool(d.get("running")),
                    "pid": d.get("pid"),
                    "crashed": bool(d.get("crashed")),
                    "uptime_seconds": d.get("uptime_seconds"),
                    "reachable": True,
                }
        return {
            "running": bool(self._java_processes()),
            "pid": None,
            "crashed": False,
            "uptime_seconds": None,
            "reachable": False,
        }

    def _wait_foreground(self) -> None:
        """前台驻留：任一子进程存活则等待；Ctrl+C 优雅停止全部。"""
        try:
            while any(p is not None and p.poll() is None for p in self._procs.values()):
                time.sleep(1)
        except KeyboardInterrupt:
            print("\n[kernel] 收到中断，停止全部…")
            self.stop("all")

    def _ensure_deps(self, python: str) -> None:
        deps = ("httpx", "openai", "websocket", "fastapi", "uvicorn", "dotenv")
        missing = []
        for dep in deps:
            r = subprocess.run(
                [python, "-c", f"import {dep}"],
                cwd=str(self.agent_root), capture_output=True,
            )
            if r.returncode != 0:
                missing.append(dep)
        if missing:
            print(f"[kernel] 缺失依赖: {', '.join(missing)}，开始安装…")
            subprocess.run([python, "-m", "pip", "install", *missing],
                           cwd=str(self.agent_root))
            print("[kernel] 依赖安装完成")
        else:
            print("[kernel] 依赖检查通过")

    @staticmethod
    def _open_browser(port: int) -> None:
        webbrowser.open(f"http://localhost:{port}")

    # ── 停止（同一代码路径遍历规格表）─────────────────────

    def stop(self, target: str, agent_port: int = None) -> None:
        self._build_specs(agent_port)
        if target == "all":
            # M4-12.1：Paper 归 instance 持有——stop all 先经进程通道 end-save
            # 优雅停服（instance 退出时 shutdown 兜底亦会处理，此处显式保证完整）
            self._stop_server_remote(self._specs["server"])
        for name in _TARGET_MAP[target]:
            self._stop_spec(self._specs[name])

    def _stop_spec(self, spec: ProcessSpec) -> None:
        if spec.name == "server":
            self._stop_server_remote(spec)
        else:
            self._stop_http(spec)
        proc = self._procs.pop(spec.name, None)
        if proc is not None and proc.poll() is None:
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
        log = self._logs.pop(spec.name, None)
        if log is not None:
            log.close()

    def _stop_http(self, spec: ProcessSpec) -> None:
        """Python 后端先优雅终止（uvicorn 信号处理不可靠时降级按端口杀 PID）。"""
        proc = self._procs.get(spec.name)
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except (subprocess.TimeoutExpired, OSError):
                pass
        for pid in self._pids_listening_on(spec.probe_port):
            self._force_kill_pid(pid)
        print(f"[kernel] {spec.name} 已停止")

    # ── restart ───────────────────────────────────────────

    def restart(self, target: str, agent_port: int = None, no_browser: bool = False) -> None:
        self.stop(target, agent_port=agent_port)
        time.sleep(1)
        self.start(target, agent_port=agent_port, no_browser=no_browser)

    # ── status ────────────────────────────────────────────

    def status(self, agent_port: int = None) -> None:
        self._build_specs(agent_port)
        print("=== MCAgentX 进程状态 ===")
        for name, spec in self._specs.items():
            if name == "server":
                # M4-12.1：Paper 登记项经 instance 通道读取（12.1.3）
                state = self.server_registry_state()
                online = bool(state.get("running"))
                if online:
                    detail = f"PID={state.get('pid')}（instance 托管）"
                elif state.get("crashed"):
                    detail = "已崩溃（壳引擎兜底重启中）"
                elif state.get("reachable"):
                    detail = "已停止"
                else:
                    detail = "java 进程探测"
                print(f"  {name:<13} {'在线' if online else '离线'}  ({detail})")
                continue
            if spec.probe_port is not None:
                online = self._port_open(spec.probe_port)
                detail = f"端口 {spec.probe_port}"
            else:
                online = bool(self._java_processes())
                detail = "java 进程"
            print(f"  {name:<13} {'在线' if online else '离线'}  ({detail})")
            if online and name == "shell":
                self._print_app_info(spec.probe_port)

    @staticmethod
    def _port_open(port: int) -> bool:
        with socket.socket() as s:
            s.settimeout(0.5)
            try:
                s.connect(("127.0.0.1", port))
                return True
            except OSError:
                return False

    def _java_processes(self) -> list:
        if os.name == "nt":
            out = subprocess.run(["tasklist"], capture_output=True, text=True).stdout
            return [ln for ln in out.splitlines() if "java" in ln.lower()]
        out = subprocess.run(["pgrep", "-f", "java"], capture_output=True, text=True).stdout
        return out.split()

    @staticmethod
    def _print_app_info(port: int) -> None:
        """壳引擎 /api/app/info 摘要（M3-4 起取代原 /api/system/info 读取）。"""
        import json
        import urllib.request

        try:
            with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/api/app/info", timeout=3
            ) as resp:
                data = json.load(resp).get("data", {})
            procs = data.get("processes", {})
            print(f"    version={data.get('version')} "
                  f"agent={'在线' if procs.get('agent_api') else '离线'} "
                  f"instance={'在线' if procs.get('instance_api') else '离线'}")
        except Exception as e:  # 探测摘要失败不影响 status 主流程
            print(f"    (app/info 读取失败: {e})")

    # ── 低层进程工具 ──────────────────────────────────────

    @staticmethod
    def _pids_listening_on(port: int) -> list:
        if os.name == "nt":
            out = subprocess.run(["netstat", "-ano"], capture_output=True, text=True).stdout
            pids = set()
            for line in out.splitlines():
                parts = line.split()
                if (
                    len(parts) >= 5
                    and parts[0].endswith("TCP")
                    and parts[3] == "LISTENING"
                    and parts[1].endswith(f":{port}")
                ):
                    try:
                        pids.add(int(parts[4]))
                    except ValueError:
                        pass
            return list(pids)
        out = subprocess.run(["lsof", "-ti", f":{port}"], capture_output=True, text=True).stdout
        return [int(p) for p in out.split() if p.isdigit()]

    @staticmethod
    def _force_kill_pid(pid: int) -> None:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)
        else:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass

    @staticmethod
    def _kill_java() -> None:
        """与 start.ps1 等价：杀 java 进程。"""
        if os.name == "nt":
            for img in ("java.exe", "javaw.exe"):
                subprocess.run(["taskkill", "/IM", img, "/F"], capture_output=True)
        else:
            subprocess.run(["pkill", "-f", "paper-.*jar"], capture_output=True)