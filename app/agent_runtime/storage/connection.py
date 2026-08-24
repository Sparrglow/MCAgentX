"""tasks.db 单例连接管理。

进程级单例 TaskRepository，所有模块共享同一连接和全局锁。
首次调用 get_repository() 时创建并初始化 schema，后续调用返回同一实例。
"""
import threading
from typing import Optional

from .repository import TaskRepository

_repo: Optional[TaskRepository] = None
_repo_lock = threading.Lock()


def get_repository(db_path: Optional[str] = None) -> TaskRepository:
    """获取或创建全局 TaskRepository 单例。

    Args:
        db_path: 数据库路径。仅在首次调用时生效，后续调用忽略。
                 未提供时使用默认路径：MCAI_DATA_DIR 生效时为 <data_dir>/tasks.db，
                 否则 agent_runtime/storage/tasks.db。
    """
    global _repo
    if _repo is None:
        with _repo_lock:
            if _repo is None:
                if db_path is None:
                    from pathlib import Path
                    from mcax.paths import resolve_paths
                    resolved = resolve_paths().tasks_db
                    if resolved is not None:
                        # data 模式：ensure 目录（SQLite 不会自动创建父目录）
                        resolved.parent.mkdir(parents=True, exist_ok=True)
                        db_path = str(resolved)
                    else:
                        db_path = str(Path(__file__).parent / "tasks.db")
                _repo = TaskRepository(db_path)
    return _repo


def close_repository() -> None:
    """关闭全局 TaskRepository 单例（进程退出时调用）。"""
    global _repo
    if _repo is not None:
        with _repo_lock:
            if _repo is not None:
                _repo.close()
                _repo = None
