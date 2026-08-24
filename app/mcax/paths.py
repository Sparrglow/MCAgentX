"""ResolvedPaths — DATA_DIR 解析。

规则：
- env MCAI_DATA_DIR 未设置 → legacy 模式：所有路径返回 None，调用方走原有默认
- env 设置（绝对或相对路径，相对路径基准 = 仓库根 = agent_runtime 的上两级目录）
  → data 模式：返回 data_dir / tasks.db / knowledge / agent_memory.json / logs
- ensure() 创建目录（含子目录），幂等
"""
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

# 仓库根：Minecraft-Agent-Platform（agent_runtime 的上两级目录，即 mcax 的上级）
_REPO_ROOT = Path(__file__).resolve().parent.parent

_ENV_KEY = "MCAI_DATA_DIR"


@dataclass(frozen=True)
class ResolvedPaths:
    """DATA_DIR 模式下解析出的各数据落位；legacy 模式下全部为 None。"""
    data_dir: Optional[Path]
    tasks_db: Optional[Path]
    knowledge_dir: Optional[Path]
    long_term: Optional[Path]
    logs_dir: Optional[Path]

    def ensure(self) -> None:
        """创建目录（含子目录），幂等。tasks_db 为文件路径，只确保父目录。"""
        if self.data_dir is None:
            return
        self.data_dir.mkdir(parents=True, exist_ok=True)
        if self.logs_dir is not None:
            self.logs_dir.mkdir(parents=True, exist_ok=True)
        if self.knowledge_dir is not None:
            self.knowledge_dir.mkdir(parents=True, exist_ok=True)


def resolve_paths() -> ResolvedPaths:
    """实时解析 DATA_DIR（每次调用现读 env，不做缓存，便于测试切换）。"""
    raw = os.getenv(_ENV_KEY)
    if not raw:
        return ResolvedPaths(None, None, None, None, None)
    p = Path(raw)
    if not p.is_absolute():
        p = _REPO_ROOT / p
    p = p.resolve()
    return ResolvedPaths(
        data_dir=p,
        tasks_db=p / "tasks.db",
        knowledge_dir=p / "knowledge",
        long_term=p / "agent_memory.json",
        logs_dir=p / "logs",
    )


def is_data_mode() -> bool:
    """env MCAI_DATA_DIR 已设置即 data 模式。"""
    return bool(os.getenv(_ENV_KEY))


def ui_dist() -> Optional[Path]:
    """前端构建产物目录 frontend/dist（M3-4：壳引擎挂载点）。

    不存在（未构建）时返回 None，由壳引擎降级提示，不抛异常。
    """
    d = _REPO_ROOT / "frontend" / "dist"
    return d if d.is_dir() else None