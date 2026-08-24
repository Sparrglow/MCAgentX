"""MCAgentX 壳引擎 — 增量更新器（M6-14.5）。

分层更新策略（任务书 14.5）：
- app 层（每版 5-15MB）：检查更新（GitHub Releases，用户确认仓库
  Sparrglow/MCAgentX 且启用自动联网检查）→ 下载新层 → SHA256 校验 →
  旧层 rename 保留一版（app.bak，可回滚）→ 原子替换 → 重启生效。
- runtime / server 层（年更级）：只提示新版本 + 手动更新引导
  （下载最新完整安装包），**永不自动覆盖**（server 层含世界存档，14.6.2 红线）。

更新源约定（与构建脚本对齐）：
- Release 资产：`mcagentx-app-<version>.zip`（zip 根 = app 层内容）+
  `mcagentx-app-<version>.sha256`（zip 的 SHA256，明文）。
- 无 sha256 资产或校验失败 → 拒绝应用，降级为手动下载引导。

状态落盘：DATA_DIR/updates/state.json（检查结果缓存，前端启动即读）。
应用记录：DATA_DIR/updates/last_apply.json。

联网仅在此模块与 download-runtime 子命令触发（14.6.5 主构建零联网不冲突：
更新器是部署期能力，构建期无任何联网）。
"""
import json
import os
import shutil
import subprocess
import threading
import time
import zipfile
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from shell.engine.processes import Kernel

router = APIRouter(prefix="/api/app/updates", tags=["updates"])

# 用户确认的发布仓库与更新策略（14.5.1）
_REPO = "Sparrglow/MCAgentX"
_VERSION = "3.0.0"
_UPDATE_DIR_NAME = "updates"

# 测试/离线镜像注入（净机验收可指向本地静态源，避免依赖公网）
def _api_base() -> str:
    return os.getenv("MCAI_UPDATES_API") or f"https://api.github.com/repos/{_REPO}"

def _html_base() -> str:
    return os.getenv("MCAI_UPDATES_HTML") or f"https://github.com/{_REPO}/releases"


def _data_dir() -> Path:
    k = Kernel()
    return k._data_dir()


def _updates_dir() -> Path:
    return _data_dir() / _UPDATE_DIR_NAME


def _state_path() -> Path:
    return _updates_dir() / "state.json"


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


def _version_key(v: str) -> tuple:
    """'3.0.1' → (3, 0, 1)；v 前缀剥除；非法版本 → (0,)。"""
    v = (v or "").strip().lstrip("vV")
    parts = []
    for seg in v.split(".")[:3]:
        try:
            parts.append(int(seg))
        except ValueError:
            return tuple(parts) or (0,)
    return tuple(parts)


def _compare(a: str, b: str) -> int:
    ka, kb = _version_key(a), _version_key(b)
    if ka > kb:
        return 1
    if ka < kb:
        return -1
    return 0


def _manifest_layers() -> dict:
    """安装根 manifest.json 三层版本（runtime/server 层引导用）。"""
    k = Kernel()
    path = k.root / "manifest.json"
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        layers = data.get("layers") or {}
        return {name: (layers.get(name) or {}).get("version", "—") for name in ("runtime", "app", "server")}
    except Exception:
        return {}


def _fetch_release() -> dict:
    """GitHub Releases latest（httpx，短超时，直连不走系统代理）。失败抛异常（由调用方降级引导）。"""
    import httpx
    with httpx.Client(timeout=10.0, follow_redirects=True, trust_env=False) as client:
        r = client.get(_api_base() + "/releases/latest")
        r.raise_for_status()
        release = r.json()

    latest_tag = str(release.get("tag_name") or "").lstrip("v")
    assets = release.get("assets") or []
    zip_asset = None
    hash_asset = None
    for a in assets:
        name = str(a.get("name") or "")
        if name.startswith("mcagentx-app-") and name.endswith(".zip"):
            zip_asset = a
        elif name.startswith("mcagentx-app-") and name.endswith(".sha256"):
            hash_asset = a
    return {
        "latest_version": latest_tag,
        "tag_name": str(release.get("tag_name") or ""),
        "html_url": release.get("html_url") or f"{_html_base()}/tag/{release.get('tag_name')}",
        "published_at": str(release.get("published_at") or "")[:10],
        "body": str(release.get("body") or "")[:600],
        "zip_name": zip_asset.get("name") if zip_asset else None,
        "zip_url": zip_asset.get("browser_download_url") if zip_asset else None,
        "sha_name": hash_asset.get("name") if hash_asset else None,
        "sha_url": hash_asset.get("browser_download_url") if hash_asset else None,
    }


def _run_check() -> dict:
    """执行一次联网检查（14.5.1）。结果写入 state.json 并返回。"""
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    result = {"last_check_at": now, "current_version": _VERSION, "reachable": False}
    try:
        rel = _fetch_release()
    except Exception as e:
        result["reachable"] = False
        result["error"] = str(e)[:300]
        result["has_update"] = False
        _write_json(_state_path(), result)
        return result

    latest = rel["latest_version"]
    result.update({
        "reachable": True,
        "latest_version": latest,
        "has_update": _compare(latest, _VERSION) > 0,
        "tag_name": rel["tag_name"],
        "html_url": rel["html_url"],
        "published_at": rel["published_at"],
        "release_notes": rel["body"],
        "zip_name": rel["zip_name"],
        "zip_url": rel["zip_url"],
        "sha_name": rel["sha_name"],
        "sha_url": rel["sha_url"],
        "applyable": bool(rel["zip_url"] and rel["sha_url"]),
    })
    _write_json(_state_path(), result)
    return result


def _auto_check_background() -> None:
    """启动时后台静默检查（14.5.1「启动时后台静默检查新版本并提示」）。"""
    try:
        time.sleep(2.0)  # 让壳引擎先就绪
        _run_check()
    except Exception:
        pass


def _app_dir() -> Path:
    k = Kernel()
    return k.root / "app"


def _attempt_backup_rollback() -> None:
    """回滚到上一版（app.bak → app；当前 app 弃置为 app.corrupt）。"""
    k = Kernel()
    app_dir = k.root / "app"
    bak = k.root / "app.bak"
    if not bak.is_dir():
        raise HTTPException(status_code=400, detail={"success": False, "data": None,
                                                     "error": "无备份层可回滚（app.bak 不存在）"})
    corrupt = k.root / "app.corrupt"
    try:
        if corrupt.is_dir():
            shutil.rmtree(corrupt)
        os.rename(str(app_dir), str(corrupt))
        os.rename(str(bak), str(app_dir))
    except OSError as e:
        raise HTTPException(status_code=500, detail={"success": False, "data": None,
                                                     "error": f"回滚失败: {e}"})
    return {"rollback_to": "app.bak"}


def _apply_app_update(stage_dir: Path, apply_to: Path) -> dict:
    """原子替换 app 层：现层 → app.bak（保留一版），staged → app。"""
    k = Kernel()
    app_dir = k.root / "app"
    bak = k.root / "app.bak"
    try:
        if bak.is_dir():
            shutil.rmtree(bak)  # 仅保留一版可回滚
        os.rename(str(app_dir), str(bak))
        os.rename(str(stage_dir), str(apply_to))
    except OSError as e:
        # 替换失败：尝试还原
        try:
            if not app_dir.is_dir() and bak.is_dir():
                os.rename(str(bak), str(app_dir))
        except OSError:
            pass
        raise HTTPException(status_code=500, detail={"success": False, "data": None,
                                                     "error": f"app 层替换失败: {e}"})
    return {"ok": True, "backup": str(bak), "note": "重启后生效；可回滚"}


# ── 状态 ──────────────────────────────────────────────────


@router.get("/state")
async def updates_state():
    """更新总状态：当前版本 / 最近检查结果（含启动静默检查）/ 层版本 / 是否有备份层。

    启动静默检查由 app.py startup 后台线程执行，结果落 state.json，前端启动即读
    （不阻塞、无需用户先点检查）。
    """
    state = _read_json(_state_path())
    state.setdefault("current_version", _VERSION)
    state.setdefault("reachable", False)
    state.setdefault("has_update", False)
    layers = _manifest_layers()
    state["layers"] = layers
    k = Kernel()
    state["layers_present"] = {
        "app": (k.root / "app").is_dir(),
        "runtime": (k.root / "runtime").is_dir(),
        "server": (k.root / "server").is_dir(),
    }
    state["backup_available"] = (k.root / "app.bak").is_dir()
    state["releases_url"] = _html_base()
    return {"success": True, "data": state}


@router.post("/check")
async def updates_check():
    """立即联网检查（用户点击「检查更新」）。失败 → has_update=False 手动引导。"""
    try:
        result = _run_check()
    except HTTPException:
        raise
    except Exception as e:
        result = {
            "last_check_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "current_version": _VERSION,
            "reachable": False,
            "has_update": False,
            "error": str(e)[:300],
        }
        _write_json(_state_path(), result)
    return {"success": True, "data": result}


@router.post("/apply")
async def updates_apply():
    """下载 app 层新版本 → SHA256 校验 → 备份旧层 → 原子替换 → 重启生效。

    仅当 state.json 显示有新版本且资产可下（zip + sha256）。runtime/server 层
    永不在此路径（14.5.2 / 14.6.2 存档红线）。
    """
    state = _read_json(_state_path())
    if not state.get("has_update"):
        raise HTTPException(status_code=400, detail={"success": False, "data": None,
                                                     "error": "当前无待应用的新版本（请先检查更新）"})
    if not (state.get("zip_url") and state.get("sha_url")):
        raise HTTPException(status_code=400, detail={"success": False, "data": None,
                                                     "error": "该版本缺少 sha256 资产，无法自动应用；请手动下载完整安装包"})
    version = state.get("latest_version", "unknown")
    upd_dir = _updates_dir()
    upd_dir.mkdir(parents=True, exist_ok=True)

    import httpx
    zip_path = upd_dir / f"mcagentx-app-{version}.zip"
    sha_path = upd_dir / f"mcagentx-app-{version}.sha256"
    stage = upd_dir / f"stage-{version}"

    # 下载（幂等：已有且哈希匹配则复用）
    try:
        with httpx.Client(timeout=120.0, follow_redirects=True, trust_env=False) as client:
            if not zip_path.is_file():
                with client.stream("GET", state["zip_url"]) as r:
                    r.raise_for_status()
                    with open(zip_path, "wb") as f:
                        for chunk in r.iter_bytes():
                            f.write(chunk)
            if not sha_path.is_file():
                with client.stream("GET", state["sha_url"]) as r:
                    r.raise_for_status()
                    with open(sha_path, "wb") as f:
                        f.write(r.read())
    except Exception as e:
        raise HTTPException(status_code=500, detail={"success": False, "data": None,
                                                     "error": f"下载失败: {e}"})

    # SHA256 校验（缺失/不匹配 → 拒绝，降级手动引导）
    expected = sha_path.read_text(encoding="utf-8").strip().split()[0].lower()
    actual = _sha256_file(zip_path)
    if not expected or expected != actual:
        raise HTTPException(status_code=500, detail={"success": False, "data": None,
                                                     "error": f"SHA256 校验失败（期望 {expected[:16]}…，实际 {actual[:16]}…），已拒绝应用"})

    # 解压到 stage 目录（zip 根 = app 层内容）
    try:
        if stage.is_dir():
            shutil.rmtree(stage)
        stage.mkdir(parents=True)
        with zipfile.ZipFile(zip_path) as zf:
            zf.extractall(stage)
    except Exception as e:
        raise HTTPException(status_code=500, detail={"success": False, "data": None,
                                                     "error": f"解压失败: {e}"})
    if not (stage / "shell").is_dir():
        raise HTTPException(status_code=500, detail={"success": False, "data": None,
                                                     "error": "压缩包结构异常（缺少 shell/），已拒绝"})

    _apply_app_update(stage, _app_dir())
    _write_json(upd_dir / "last_apply.json", {
        "version": version,
        "applied_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "zip": zip_path.name,
    })
    return {"success": True, "data": {
        "version": version,
        "status": "applied",
        "note": "新版本已就位，重启 MCAgentX 后生效；如需回滚可在设置页一键回滚",
    }}


@router.post("/rollback")
async def updates_rollback():
    """回滚一版：app.bak → app（14.5 验收「旧版保留一版可回滚」）。"""
    target = _attempt_backup_rollback()
    return {"success": True, "data": target}


def _sha256_file(path: Path) -> str:
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def start_background_auto_check() -> None:
    """由壳引擎 startup 调用：后台静默检查新版本（14.5.1 自动联网检查）。"""
    t = threading.Thread(target=_auto_check_background, daemon=True)
    t.start()