"""知识库 API（M1-5 从 server.py 机械搬迁：总览 / 各域检索 / 建筑导入；M3-3 前缀改 /api/agent/*）。"""
import shutil
import tempfile
from pathlib import Path

from fastapi import APIRouter, File, UploadFile

from ...knowledge.domains.buildings.analysis import encode_blueprint
from ..responses import fail, ok
from ..state import get_agent

router = APIRouter()


def _get_knowledge():
    """获取全局 KnowledgeLoader（经 AgentRuntime 依赖注入）。"""
    return get_agent().knowledge


@router.get("/api/agent/knowledge")
async def api_knowledge_overview():
    """知识库总览：各知识域条目计数，供 Knowledge 页面头部展示。"""
    try:
        return ok(_get_knowledge().get_overview())
    except Exception as e:  # 防御：知识库异常不影响其余页面
        return fail(str(e), code="KNOWLEDGE_ERROR")


@router.get("/api/agent/knowledge/structures")
async def api_knowledge_structures():
    """全量结构定位知识（村庄 / 要塞 / 古城等）。"""
    try:
        data = _get_knowledge().get_all_structures()
        return ok(list(data.values()))
    except Exception as e:
        return fail(str(e), code="KNOWLEDGE_ERROR")


@router.get("/api/agent/knowledge/blocks")
async def api_knowledge_blocks():
    """全量方块分类（category + description + blocks 列表）。"""
    try:
        return ok(_get_knowledge().list_block_categories())
    except Exception as e:
        return fail(str(e), code="KNOWLEDGE_ERROR")


@router.get("/api/agent/knowledge/rules")
async def api_knowledge_rules(q: str = ""):
    """命令规则：q 为空返回全量，非空走 FTS5 检索。"""
    try:
        kb = _get_knowledge()
        if q.strip():
            return ok(kb.search_command_rules(q.strip(), top_k=10))
        return ok(kb.list_command_rules())
    except Exception as e:
        return fail(str(e), code="KNOWLEDGE_ERROR")


@router.get("/api/agent/knowledge/mistakes")
async def api_knowledge_mistakes(q: str = "", subgoal_type: str = ""):
    """错题集：q 为空返回全量，非空走语义检索（向量优先 → FTS5 降级）。"""
    try:
        kb = _get_knowledge()
        if q.strip():
            return ok(kb.search_mistakes(
                q.strip(), subgoal_type=subgoal_type or None, top_k=10
            ))
        return ok(kb.list_mistakes())
    except Exception as e:
        return fail(str(e), code="KNOWLEDGE_ERROR")


@router.get("/api/agent/knowledge/templates")
async def api_knowledge_templates(q: str = ""):
    """建筑模板：q 为空返回全量，非空走语义检索（向量优先 → FTS5 降级）。

    每条结果附加 blueprint 字段（encode_blueprint 实时序列化的 SAF 空间语义卡片），
    供前端直接渲染——encoder 逻辑更新后无需重新导入。
    """
    try:
        kb = _get_knowledge()
        if q.strip():
            items = kb.search_build_templates(q.strip(), top_k=20)
        else:
            items = kb.list_build_templates()
        for item in items:
            feat = item.get("features")
            item["blueprint"] = encode_blueprint(feat) if feat else ""
        return ok(items)
    except Exception as e:
        return fail(str(e), code="KNOWLEDGE_ERROR")


@router.get("/api/agent/knowledge/redstone")
async def api_knowledge_redstone(q: str = ""):
    """红石电路：q 为空返回全量，非空走语义检索（向量优先 → FTS5 降级）。"""
    try:
        kb = _get_knowledge()
        if q.strip():
            return ok(kb.search_redstone_circuits(q.strip(), top_k=20))
        return ok(kb.list_redstone_circuits())
    except Exception as e:
        return fail(str(e), code="KNOWLEDGE_ERROR")


@router.post("/api/agent/knowledge/templates/import")
async def api_knowledge_import_template(
    file: UploadFile = File(...),
    category: str = "file_import",
):
    """导入单个建筑文件（.litematic），解析并入库。

    流程：保存上传文件到临时路径 → import_building() 解析提取 → 入库。
    幂等：相同文件（SHA-256 哈希）重复导入时跳过，返回 template_id=None。
    """
    try:
        kb = _get_knowledge()
        suffix = Path(file.filename or "").suffix.lower()
        if suffix != ".litematic":
            return fail("仅支持 .litematic 格式", code="INVALID_FORMAT")

        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
            shutil.copyfileobj(file.file, tmp)
            tmp_path = Path(tmp.name)
        try:
            template_id = kb.import_building(tmp_path, category=category)
        finally:
            tmp_path.unlink(missing_ok=True)

        if template_id is None:
            return ok({"template_id": None, "message": "文件已导入或解析失败"})
        return ok({"template_id": template_id, "file_name": file.filename})
    except Exception as e:
        return fail(str(e), code="KNOWLEDGE_ERROR")


@router.post("/api/agent/knowledge/templates/import-dir")
async def api_knowledge_import_dir():
    """批量导入 buildings/imports/ 目录下所有支持的建筑文件。

    子目录名作为 category 标签。返回 {相对路径: template_id} 导入结果。
    """
    try:
        kb = _get_knowledge()
        results = kb.import_buildings_from_dir()
        return ok({"imported": len(results), "details": results})
    except Exception as e:
        return fail(str(e), code="KNOWLEDGE_ERROR")


@router.delete("/api/agent/knowledge/templates/{template_id}")
async def api_knowledge_delete_template(template_id: int):
    """删除建筑模板（含 FTS 索引 + ChromaDB 向量同步清理）。"""
    try:
        _get_knowledge().delete_build_template(template_id)
        return ok({"deleted": template_id})
    except Exception as e:
        return fail(str(e), code="KNOWLEDGE_ERROR")


@router.delete("/api/agent/knowledge/redstone/{circuit_id}")
async def api_knowledge_delete_redstone(circuit_id: int):
    """删除红石电路（含 FTS 索引 + ChromaDB 向量同步清理）。"""
    try:
        _get_knowledge().delete_redstone_circuit(circuit_id)
        return ok({"deleted": circuit_id})
    except Exception as e:
        return fail(str(e), code="KNOWLEDGE_ERROR")