"""Batch execution result models.

与单个 ActionResult 不同，批量执行需要逐条反馈，供 Agent 精确定位
失败项并据此修正下一轮动作。BatchResult 是执行层（Execution）的
纯结果契约，不携带任何感知（Perception）语义——未来 Spatial
Perception Layer 产出的语义操作，最终都降级为命令列表进入此链路。
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class BatchItemResult:
    """批量执行中单条命令的结果。

    Attributes:
        index:      命令在批次中的原始下标
        success:    该条命令是否成功
        error_code: 失败分类码（如 CHUNK_NOT_LOADED / OUT_OF_WORLD /
                    UNKNOWN_COMMAND / NO_BLOCKS_FILLED 等），成功时为 None
        message:    命令输出或错误描述
    """
    index: int = 0
    success: bool = False
    error_code: Optional[str] = None
    message: str = ""


@dataclass
class BatchResult:
    """批量命令执行的汇总结果。

    Attributes:
        total:        批次内命令总数
        success_count: 成功条数
        failed_count:  失败条数
        results:       逐条结果（按原顺序）
    """
    total: int = 0
    success_count: int = 0
    failed_count: int = 0
    results: List[BatchItemResult] = field(default_factory=list)

    @property
    def is_fully_successful(self) -> bool:
        """是否全部命令成功执行。"""
        return self.failed_count == 0

    @property
    def failures(self) -> List[BatchItemResult]:
        """仅返回失败项，便于上层直接消费。"""
        return [r for r in self.results if not r.success]


def parse_batch_result(data: Dict[str, Any]) -> BatchResult:
    """从 Bridge 顶层响应 dict 解析 BatchResult（data["data"]）。"""
    batch = data.get("data") or {}
    items = [
        BatchItemResult(
            index=r.get("index", 0),
            success=r.get("success", False),
            error_code=r.get("errorCode"),
            message=r.get("message", ""),
        )
        for r in batch.get("results", [])
    ]
    return BatchResult(
        total=batch.get("total", len(items)),
        success_count=batch.get("successCount", 0),
        failed_count=batch.get("failedCount", 0),
        results=items,
    )
