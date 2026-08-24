"""实例域 Paper 进程管理（M4-12.1）。

归属：Paper 进程归实例后端所有（10.1.3「Paper 进程归实例后端拥有」）——
启动命令 / 工作目录 / JVM 参数与 M3 壳引擎进程表 server 规格等价：
    java -Xms1G -Xmx2G -jar paper-*.jar nogui（cwd=仓库根 PaperServer/）

能力：
- 拉起（autostart 由 instance 后端启动时调用，任务书 12.1.1「自行拉起」）
- end-save 优雅停服（save-all + stop 命令，超时强杀兜底）
- stdin 控制台命令下发（POST /api/instance/console/command 消费侧）
- stdout 行流 → 环形缓冲（默认 500 行，env CONSOLE_BUFFER_LINES 可调）
  + SSE 订阅队列广播（GET /api/instance/console/stream 消费侧）
- 状态登记（running / pid / crashed / uptime），供壳引擎登记项与
  /api/instance/process/state 读取

设计约束：
- 零智能面耦合（铁律 2）：不 import agent_runtime，不 import 任何领域包。
- 线程模型：stdout 读取线程常驻，行事件经 call_soon_threadsafe 投递到
  主事件循环的 SSE 订阅队列（与 instance/routers/server.py 事件广播同构）。
"""
import os
import shutil
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Set

# Windows 控制台/管道默认 GBK：统一重配置标准流为 UTF-8（同款防编码崩溃）
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


# 环形缓冲行数（任务书 12.1.2：默认 500 行，env 可调）
BUFFER_LINES = _env_int("CONSOLE_BUFFER_LINES", 500)


def resolve_server_root() -> Path:
    """Paper 服务器工作目录：jar / server.properties / world 所在。

    解析顺序：
    1. env MCAI_SERVER_DIR（M6-14.3 分层发布包形态：<root>/server/ 显式指定）；
    2. 分层发布形态（根含 manifest.json，快捷方式直连无 env 注入，14.4.2）→
       用户侧工作区 %LOCALAPPDATA%\\MCAgentX\\server（Program Files 只读；
       与 shell Kernel._ensure_user_server 首启复制落位一致）；
    3. MCAI_SERVER_DIR 未设但 <root>/server 存在（分层发布包默认探测）；
    4. 上述均无 → 开发形态：MCAI_DATA_DIR 的父目录（壳引擎注入 <root>/data）；
    5. 直启未注入时，回退到本文件固定层级（Minecraft-Agent-Platform 的上级）。
    实例域内各 router 共用（世界目录 / whitelist.json / plugins 扫描基准）。
    """
    code_root = Path(__file__).resolve().parents[2]  # 代码根 app/ 层

    server_env = os.getenv("MCAI_SERVER_DIR")
    if server_env:
        p = Path(server_env)
        if p.is_absolute():
            return p
        return (code_root / p).resolve()

    # 分层发布形态：安装根 = 代码根父级，含 manifest.json
    install_root = code_root.parent
    if (install_root / "manifest.json").is_file():
        base = os.getenv("LOCALAPPDATA") or str(install_root)
        return Path(base) / "MCAgentX" / "server"

    server_default = install_root / "server"
    if server_default.is_dir():
        return server_default

    data_raw = os.getenv("MCAI_DATA_DIR")
    if data_raw:
        p = Path(data_raw)
        if p.is_absolute():
            return p.parent
        return (code_root / p).parent  # 相对路径基准与 mcax/paths 同规则
    return install_root


def _resolve_jar(root: Path) -> Optional[Path]:
    # 分层发布包：jar 在 <root>/server/；开发形态在仓库根
    server_dir = root / "server"
    bases = [server_dir, root] if server_dir.is_dir() else [root]
    for base in bases:
        jars = sorted(base.glob("paper-*.jar"))
        if jars:
            return jars[0]
    return None


class ProcessManager:
    """Paper 进程管理器（模块级单例，instance 进程内唯一）。"""

    def __init__(self) -> None:
        self._root = resolve_server_root()
        self._proc: Optional[subprocess.Popen] = None
        self._thread: Optional[threading.Thread] = None
        self._buffer: Deque[Dict[str, Any]] = deque(maxlen=BUFFER_LINES)
        self._subs: Set[Any] = set()
        self._lock = threading.Lock()
        self._loop: Any = None
        self._started_at: float = 0.0
        self._stop_requested = False
        self._crashed = False
        self._last_exit_code: Optional[int] = None
        self._seq = 0
        self._cmd_lock = threading.Lock()  # stdin 写入串行化

    # ── 配置探针 ───────────────────────────────────────────

    def _install_root(self) -> Path:
        """安装根（runtime / app / server 三层所在）：默认 _root 上游
        （开发形态 _root=仓库根 无 runtime）；分层形态安装根=代码根父级
        （含 manifest.json），JRE 等只读资源在其 runtime/ 下。"""
        code_root = Path(__file__).resolve().parents[2]
        install = code_root.parent
        if (install / "manifest.json").is_file():
            return install
        return self._root

    def server_dir(self) -> Path:
        """Paper 服务器工作目录：分层发布包形态 = <root>/server/；开发形态 = 仓库根。

        M6-14.3：world / eula.txt / plugins 全部隔离在 server/ 层（存档红线 14.6.2）。
        """
        server_dir = self._root / "server"
        return server_dir if server_dir.is_dir() else self._root

    def jar(self) -> Optional[Path]:
        return _resolve_jar(self._root)

    def java_executable(self) -> str:
        """runtime JRE 优先（分层发布包自带，位于安装根），其次系统 PATH（14.2 Java 检测）。"""
        jre = self._install_root() / "runtime" / "jre" / "bin" / "java.exe"
        if jre.is_file():
            return str(jre)
        return shutil.which("java") or "java"

    def java_ready(self) -> bool:
        if (self._install_root() / "runtime" / "jre" / "bin" / "java.exe").is_file():
            return True
        return shutil.which("java") is not None

    def launch_command(self) -> List[str]:
        jar = self.jar()
        if jar is None:
            return []
        java = self.java_executable()
        return [java, "-Xms1G", "-Xmx2G", "-jar", str(jar), "nogui"]

    # ── 生命周期 ───────────────────────────────────────────

    def autostart(self) -> Dict[str, Any]:
        """实例后端启动时自行拉起 Paper（任务书 12.1.1）。有 jar 才启动。"""
        if self.is_running():
            return {"ok": True, "already_running": True}
        return self.start()

    def start(self) -> Dict[str, Any]:
        with self._lock:
            if self.is_running():
                return {"ok": True, "already_running": True}
            cmd = self.launch_command()
            if not cmd:
                return {
                    "ok": False,
                    "error": f"paper-*.jar not found in {self._root}",
                    "code": "JAR_MISSING",
                }
            if not self.java_ready():
                return {
                    "ok": False,
                    "error": "java not found in PATH（需 JRE/JDK 17+）",
                    "code": "JAVA_MISSING",
                }
            proc = None
            try:
                proc = subprocess.Popen(
                    cmd,
                    cwd=str(self.server_dir()),
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except OSError as e:
                return {"ok": False, "error": str(e), "code": "SPAWN_FAILED"}
            self._proc = proc
            self._started_at = time.time()
            self._stop_requested = False
            self._crashed = False
            self._last_exit_code = None
            self._thread = threading.Thread(
                target=self._read_loop, args=(proc,), daemon=True
            )
            self._thread.start()
        self._publish_line(f"[process] Paper 已启动 PID={proc.pid}")
        return {"ok": True, "already_running": False, "pid": proc.pid}

    def _read_loop(self, proc: subprocess.Popen) -> None:
        """stdout 行流读取：入环形缓冲 + 广播；EOF 判定进程退出。"""
        try:
            for raw in iter(proc.stdout.readline, ""):
                self._publish_line(raw.rstrip("\r\n"))
        except (OSError, ValueError):
            pass
        finally:
            code = proc.wait()
            self._last_exit_code = code
            crashed = not self._stop_requested
            with self._lock:
                self._crashed = crashed
            if crashed:
                self._publish_line(
                    f"[process] Paper 进程意外退出（exit={code}）"
                )

    def stop(self, wait_timeout: float = 30.0) -> Dict[str, Any]:
        """end-save 优雅停服：save-all + stop，等待退出；超时强杀兜底。"""
        proc = self._proc
        if proc is None or proc.poll() is not None:
            return {"ok": True, "already_stopped": True}
        self._stop_requested = True
        self._send_raw("save-all")
        time.sleep(0.5)
        self._send_raw("stop")
        deadline = time.time() + wait_timeout
        while proc.poll() is None and time.time() < deadline:
            time.sleep(0.2)
        if proc.poll() is not None:
            return {"ok": True, "graceful": True}
        self._kill(proc)
        return {"ok": True, "graceful": False, "timed_out": True}

    def _kill(self, proc: subprocess.Popen) -> None:
        try:
            proc.terminate()
        except OSError:
            pass
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
            except OSError:
                pass

    def shutdown(self) -> Dict[str, Any]:
        """instance 后端退出兜底：短窗口优雅停服，防 Paper 变无管进程。

        正常路径（kernel stop 先经 /process/stop 优雅停服）下此处幂等。
        """
        result = self.stop(wait_timeout=4.0)
        proc = self._proc
        if proc is not None:
            try:
                proc.stdout.close()
            except (OSError, ValueError):
                pass
        self._proc = None
        return result

    def send_command(self, command: str) -> Dict[str, Any]:
        """stdin 控制台命令下发（控制台闭环输入侧）。"""
        cmd = (command or "").strip()
        if not cmd:
            return {"ok": False, "error": "empty command", "code": "EMPTY"}
        proc = self._proc
        if proc is None or proc.poll() is not None:
            return {"ok": False, "error": "server not running", "code": "NOT_RUNNING"}
        try:
            with self._cmd_lock:
                proc.stdin.write(cmd.rstrip() + "\n")
                proc.stdin.flush()
        except (BrokenPipeError, OSError, ValueError) as e:
            return {"ok": False, "error": str(e), "code": "WRITE_FAILED"}
        return {"ok": True, "command": cmd}

    def _send_raw(self, text: str) -> None:
        proc = self._proc
        if proc is None:
            return
        try:
            with self._cmd_lock:
                proc.stdin.write(text.rstrip() + "\n")
                proc.stdin.flush()
        except (BrokenPipeError, OSError, ValueError):
            pass

    # ── 行事件广播 / 环形缓冲 ──────────────────────────────

    def _publish_line(self, line: str) -> None:
        with self._lock:
            self._seq += 1
            evt: Dict[str, Any] = {
                "seq": self._seq,
                "type": "console_line",
                "timestamp": time.time(),
                "payload": {"line": line},
            }
            self._buffer.append(evt)
            subs = list(self._subs)
        if self._loop is not None:
            for q in subs:
                try:
                    self._loop.call_soon_threadsafe(q.put_nowait, dict(evt))
                except RuntimeError:
                    pass  # 事件循环已关闭

    def subscribe(self, q: Any) -> None:
        with self._lock:
            self._subs.add(q)

    def unsubscribe(self, q: Any) -> None:
        with self._lock:
            self._subs.discard(q)

    def buffer_events(self) -> List[Dict[str, Any]]:
        with self._lock:
            return list(self._buffer)

    def set_loop(self, loop: Any) -> None:
        self._loop = loop

    def is_running(self) -> bool:
        proc = self._proc
        return proc is not None and proc.poll() is None

    # ── 状态登记 ───────────────────────────────────────────

    def state(self) -> Dict[str, Any]:
        running = self.is_running()
        proc = self._proc
        return {
            "running": running,
            "pid": proc.pid if running else None,
            "uptime_seconds": round(time.time() - self._started_at, 1) if running else None,
            "crashed": bool(self._crashed),
            "last_exit_code": self._last_exit_code,
            "jar": str(self.jar()) if self.jar() else None,
            "java_ready": self.java_ready(),
            "buffer_lines": len(self._buffer),
        }


# 模块级单例（instance 进程内唯一）
manager = ProcessManager()