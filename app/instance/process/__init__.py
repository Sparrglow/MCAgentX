"""实例域 Paper 进程管理包（M4-12.1 归属移交）。

职责：
- manager.ProcessManager：Paper 进程 Popen（stdin/stdout 管道）、控制台命令
  stdin 下发、stdout 行流环形缓冲（CONSOLE_BUFFER_LINES，默认 500 行）与
  SSE 订阅广播、end-save 优雅停服（save-all + stop，超时强杀兜底）、状态登记。
- 模块级单例 `manager` 由 instance/app.py 生命周期挂接
  （startup 自行拉起、shutdown 优雅停服）。

与智能面零耦合（铁律 2）：不 import agent_runtime / 任何领域包。
"""
from .manager import ProcessManager, manager

__all__ = ["ProcessManager", "manager"]