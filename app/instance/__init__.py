"""MCAgentX 实例后端（instance/）。

服务器职责的唯一归属：控制台 / 性能 / 世界 / 玩家（API 前缀 /api/instance/*）。
与 agent_runtime/（智能面）互不 import、互不 HTTP 直调（10.1.4 铁律 2）。

包结构：
- app.py             FastAPI 实例（统一挂 /api/instance 前缀）
- routers/server.py  服务器状态 / 玩家 / 世界 / 面板 / 全局 SSE（M3-2 由
                     agent_runtime/web/routers/status.py 迁入）
"""