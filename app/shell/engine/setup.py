"""MCAgentX 壳引擎 — 首启向导供数（M6-14.2）。

壳引擎承担向导所需的安装态读取与写入（任务书 14.2：向导为 frontend 页面，
壳引擎供数）。全部为文件级操作 + 环境探测，无业务逻辑。

端点（全部 /api/app/setup/*）：
- GET  /api/app/setup/state      向导总状态：
       initialized（完成标志）、eula、java、api_key、jar、data_dir、server_root
- POST /api/app/setup/eula       写入 eula.txt（服务器根，Paper 要求 eula=true）
- PUT  /api/app/setup/env        写入 API Key（LLM_API_KEY/BASE_URL/MODEL → .env）
- POST /api/app/setup/complete   写入完成标志（DATA_DIR → 跳过向导直达总览）
- POST /api/app/setup/start      开服按钮：拉起全链（壳引擎三进程，Paper 由
       instance autostart 自行拉起）
- POST /api/app/setup/shortcut   向导内「创建桌面快捷方式」（14.4.2）：PowerShell
       生成 .lnk（目标 = runtime pythonw.exe -m shell.window，图标 = app 层 .ico），
       快捷方式直连 → 入口 _bootstrap_env 自举注入环境

完成标志：DATA_DIR（data 模式）下存在 setup_complete.json；legacy 模式
（无 DATA_DIR，未初始化）认为未初始化——净机验收走 kernel/启动.bat，
DATA_DIR 恒有值，此分支仅兜底。
"""
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from shell.engine.processes import Kernel

router = APIRouter(prefix="/api/app/setup", tags=["setup"])

_COMPLETE_FILE = "setup_complete.json"
_EULA_FILE = "eula.txt"
_APP_VERSION = "3.0.0"


def _data_dir() -> Path:
    """DATA_DIR（data 模式）或 None。"""
    try:
        from mcax.paths import resolve_paths
        resolved = resolve_paths()
        return resolved.data_dir
    except Exception:
        return None


def _server_root() -> Path:
    """Paper 服务器根：分层发布包形态 = <root>/server/；开发形态 = 仓库根。"""
    k = Kernel()
    return Path(k._server_root())


def _repo_root() -> Path:
    """仓库根（.env 落位）：Minecraft-Agent-Platform 的上级。"""
    return Path(__file__).resolve().parents[3]


def _env_path() -> Path:
    """.env 落位：分层发布形态（安装目录只读）→ 用户侧 DATA_DIR/.env；
    开发形态 → 仓库根（与 agent_runtime/config.py 的 load_dotenv 点一致）。"""
    k = Kernel()
    if k._layered_dist():
        return k._data_dir() / ".env"
    return _repo_root() / ".env"


def _read_json(path: Path) -> dict:
    try:
        if path.is_file():
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
    except Exception:
        pass
    return {}


def _write_json(path: Path, data: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except OSError as e:
        raise HTTPException(
            status_code=500,
            detail={"success": False, "data": None, "error": f"写入失败: {path} ({e})"},
        )


def _java_detect() -> dict:
    """Java 检测：runtime JRE 优先（14.2），其次系统 PATH；返回路径与主版本。"""
    k = Kernel()
    runtime_jre = k.root / "runtime" / "jre" / "bin" / "java.exe"
    runtime_java = str(runtime_jre) if runtime_jre.is_file() else ""
    path_java = shutil.which("java") or ""
    java = runtime_java or path_java

    version = None
    if java:
        try:
            out = subprocess.run(
                [java, "-version"], capture_output=True, text=True, timeout=10
            )
            m = re.search(r"version \"([0-9]+)", out.stderr or out.stdout)
            if m:
                version = int(m.group(1))
                if version == 1:  # 1.8.x 形态 → 主版本 8
                    m2 = re.search(r"version \"1\.([0-9]+)", out.stderr or out.stdout)
                    if m2:
                        version = int(m2.group(1))
        except Exception:
            pass
    return {
        "found": bool(java),
        "runtime_java": bool(runtime_java),
        "path_java": bool(path_java),
        "path": java,
        "major": version,
    }


def _api_key_set() -> bool:
    """API Key 已配置：.env 含非占位 LLM_API_KEY（或环境变量）。"""
    val = os.getenv("LLM_API_KEY", "").strip() or ""
    env = _env_path()
    if not val and env.is_file():
        try:
            for line in env.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line.startswith("LLM_API_KEY="):
                    val = line.split("=", 1)[1].strip().strip('"').strip("'")
                    break
        except Exception:
            pass
    return bool(val) and val not in ("your-api-key-here", "")


def _update_env_file(pairs: dict) -> None:
    """就地更新 .env：有键则替换，无键则追加；不删除无关行。"""
    env = _env_path()
    lines = []
    if env.is_file():
        lines = env.read_text(encoding="utf-8").splitlines()
    keys = {k for k, _ in pairs.items()}
    for i, line in enumerate(lines):
        if any(line.strip().startswith(f"{k}=") for k in keys):
            for k, v in pairs.items():
                if line.strip().startswith(f"{k}="):
                    lines[i] = f"{k}={v}"
                    break
    written = {k: False for k in keys}
    for i, line in enumerate(lines):
        for k, v in pairs.items():
            if line.strip().startswith(f"{k}="):
                written[k] = True
    missing = [k for k, done in written.items() if not done]
    for k in missing:
        lines.append(f"{k}={pairs[k]}")
    try:
        env.parent.mkdir(parents=True, exist_ok=True)
        env.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    except OSError as e:
        raise HTTPException(
            status_code=500,
            detail={"success": False, "data": None, "error": f".env 写入失败: {e}"},
        )


# ── 状态 ──────────────────────────────────────────────────────────


@router.get("/state")
async def setup_state():
    data_dir = _data_dir()
    complete = False
    if data_dir is not None:
        complete = (data_dir / _COMPLETE_FILE).is_file()
    # legacy 直启（无 DATA_DIR）保持旧行为：不进向导（M6-14.2.3 已初始化检测）
    initialized = complete if data_dir is not None else True

    server_root = _server_root()
    eula = (server_root / _EULA_FILE).is_file() if server_root else False
    java = _java_detect()
    jar = bool(list(server_root.glob("paper-*.jar"))) if server_root else False

    return {
        "success": True,
        "data": {
            "initialized": initialized,
            "version": _APP_VERSION,
            "eula": eula,
            "eula_path": str(server_root / _EULA_FILE) if server_root else None,
            "java": java,
            "api_key_set": _api_key_set(),
            "jar_found": jar,
            "data_dir": str(data_dir) if data_dir else None,
            "server_root": str(server_root) if server_root else None,
        },
    }


# ── EULA ──────────────────────────────────────────────────────────


class _EulaBody(BaseModel):
    accepted: bool = True


@router.post("/eula")
async def setup_eula(body: _EulaBody):
    if not body.accepted:
        return {"success": False, "data": None, "error": "未同意 EULA，无法继续"}
    server_root = _server_root()
    if server_root is None:
        raise HTTPException(status_code=400, detail={"success": False, "data": None,
                                                     "error": "无法定位服务器根目录"})
    path = server_root / _EULA_FILE
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("eula=true\n", encoding="utf-8")
    except OSError as e:
        raise HTTPException(status_code=500, detail={"success": False, "data": None,
                                                     "error": f"eula.txt 写入失败: {e}"})
    return {"success": True, "data": {"eula_path": str(path)}}


# ── API Key ───────────────────────────────────────────────────────


class _EnvBody(BaseModel):
    api_key: str = ""
    base_url: str = ""
    model: str = ""


@router.put("/env")
async def setup_env(body: _EnvBody):
    key = (body.api_key or "").strip()
    if not key or key == "your-api-key-here":
        raise HTTPException(status_code=400, detail={"success": False, "data": None,
                                                     "error": "API Key 不能为空"})
    pairs = {"LLM_API_KEY": key}
    if (body.base_url or "").strip():
        pairs["LLM_BASE_URL"] = (body.base_url or "https://api.deepseek.com").strip()
    if (body.model or "").strip():
        pairs["LLM_MODEL"] = body.model.strip()
    _update_env_file(pairs)
    return {"success": True, "data": {"keys": list(pairs.keys())}}


# ── 完成标志 ──────────────────────────────────────────────────────


@router.post("/complete")
async def setup_complete():
    data_dir = _data_dir()
    if data_dir is None:
        # legacy 直启形态：仓库根兜底写入（kernel 启动路径 data 模式恒有值）
        data_dir = _repo_root()
    payload = {
        "version": _APP_VERSION,
        "completed_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    _write_json(data_dir / _COMPLETE_FILE, payload)
    return {"success": True, "data": {"initialized": True}}


# ── 开服按钮（首启拉起全链）──────────────────────────────────────


class _StartBody(BaseModel):
    target: str = "all"


@router.post("/start")
async def setup_start(body: _StartBody):
    """首启开服：拉起壳引擎三进程（shell/agent/instance）。Paper 由
    instance 启动时 autostart 自行拉起（M4-12.1，任务书 12.1.1）。"""
    if body.target not in ("all", "agent", "server"):
        return {"success": False, "data": None,
                "error": f"不支持的目标: {body.target}（all / agent / server）"}
    try:
        Kernel().start_background(body.target)
    except SystemExit as e:
        return {"success": False, "data": None, "error": str(e)}
    return {"success": True, "data": {"target": body.target, "status": "starting"}}


# ── 创建桌面快捷方式（14.4.2 向导内按钮）──────────────────────────


def _ps_encode(script: str) -> str:
    """PowerShell -EncodedCommand：UTF-16LE Base64（规避 5.1 对中文的 GBK 解析）。"""
    return base64.b64encode(script.encode("utf-16-le")).decode("ascii")


@router.post("/shortcut")
async def setup_shortcut():
    """向导内「创建桌面快捷方式」按钮（任务书 14.4.2）。

    便携 zip / 安装形态下均可用：PowerShell WScript.Shell 生成 .lnk
    （目标 = runtime pythonw.exe + "-m shell.window"，WorkingDir = 安装根，
    图标 = app 层 app.ico）。快捷方式直连无 env 注入 → 窗口入口
    _bootstrap_env（shell/window/main.py）自举注入环境变量。
    """
    k = Kernel()

    # pythonw.exe 定位：优先 runtime 层（分层发布/安装形态），其次运行中解释器
    runtime_pw = k.root / "runtime" / "python" / "pythonw.exe"
    if runtime_pw.is_file():
        pythonw = str(runtime_pw)
    else:
        pythonw = str(Path(sys.executable).with_name("pythonw.exe"))
    if not Path(pythonw).is_file():
        raise HTTPException(status_code=500, detail={"success": False, "data": None,
                                                     "error": "未找到 pythonw.exe，无法创建快捷方式"})

    icon = k.agent_root / "branding" / "app.ico"
    icon_loc = f"{icon},0" if icon.is_file() else ""

    # 转义 PS 单引号（单引号字符串中 ' → ''）
    def ps_str(v: str) -> str:
        return "'" + v.replace("'", "''") + "'"

    ps = (
        "$wsh = New-Object -ComObject WScript.Shell\n"
        "$desktop = $wsh.SpecialFolders('Desktop')\n"
        f"$lnk = $wsh.CreateShortcut((Join-Path $desktop 'MCAgentX.lnk'))\n"
        f"$lnk.TargetPath = {ps_str(pythonw)}\n"
        "$lnk.Arguments = '-m shell.window'\n"
        f"$lnk.WorkingDirectory = {ps_str(str(k.root))}\n"
        + (f"$lnk.IconLocation = {ps_str(icon_loc)}\n" if icon_loc else "")
        + "$lnk.Description = 'MCAgentX - Minecraft AI Agent 平台'\n"
        "$lnk.Save()\n"
        "Write-Output $desktop\n"
    )
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-EncodedCommand", _ps_encode(ps)],
            capture_output=True, text=True, timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        raise HTTPException(status_code=500, detail={"success": False, "data": None,
                                                     "error": f"快捷方式创建失败: {e}"})
    if r.returncode != 0:
        raise HTTPException(status_code=500, detail={"success": False, "data": None,
                                                     "error": (r.stderr or r.stdout or "PowerShell 执行失败").strip()[-500:]})
    desktop = (r.stdout or "").strip().splitlines()[-1] if r.stdout.strip() else None
    return {"success": True, "data": {"desktop": desktop, "lnk": "MCAgentX.lnk"}}