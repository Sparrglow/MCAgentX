"""统一响应格式封装。

所有 API 端点统一使用 ok(data) / fail(error) 返回，
符合 project_memory 约定的 {success, data, error} 格式。

Usage:
    from ..web.responses import ok, fail

    @app.get("/api/example")
    async def example():
        try:
            data = do_something()
            return ok(data)
        except Exception as e:
            return fail(str(e))

    # 带错误码（前端可据此区分错误类型）
    return fail("任务不存在", code="NOT_FOUND")
    return fail("任务不在运行中", code="NOT_RUNNING", status_code=404)
"""

from typing import Any, Dict, Optional


def ok(data: Any = None) -> Dict[str, Any]:
    """成功响应。

    Args:
        data: 响应数据（任意 JSON 可序列化类型）

    Returns:
        {"success": True, "data": data}
    """
    return {"success": True, "data": data}


def fail(
    error: str,
    code: Optional[str] = None,
) -> Dict[str, Any]:
    """失败响应。

    Args:
        error: 错误描述（用户可读）
        code: 错误码（可选，前端可据此区分错误类型）
              常用码：NOT_FOUND / NOT_RUNNING / INVALID_PARAM /
                      EXECUTION_ERROR / UPDATE_FAILED / NO_UPDATES

    Returns:
        {"success": False, "error": error, "code": code}
    """
    resp: Dict[str, Any] = {"success": False, "error": error}
    if code:
        resp["code"] = code
    return resp
