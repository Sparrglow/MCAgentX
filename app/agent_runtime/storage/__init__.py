"""任务持久化与记忆存储层。

统一管理 tasks.db（任务历史 + 子目标 + 事件流 + 工具/LLM 追踪 + 长期记忆），
沿用 knowledge 模块已验证的 check_same_thread=False + 全局锁串行模式。

模块结构：
- connection.py: 单例连接管理
- schema.py: DDL + 版本迁移 + FTS 同步原语
- repository.py: CRUD + 查询接口（TaskRepository）
- seeds.py: 内置快捷指令模板种子数据
"""
from .repository import TaskRepository
from .connection import get_repository, close_repository

__all__ = ["TaskRepository", "get_repository", "close_repository"]
