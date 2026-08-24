package com.agent.minecraft.integrations.adapters;

import java.util.List;
import java.util.Map;

/**
 * Adapter capability 自描述（任务书 §13.2.2 / §13.5.1）。
 *
 * 每个 adapter 声明其提供的「只读」读端点：路径 / 参数 / 响应 schema。
 * Bridge 据此：① 动态挂载 /api/v1/plugins/{name}/* 子路由；
 * ② 在 GET /api/v1/plugins 响应中携带本自描述，Agent 侧凭此动态生成
 * mc.plugins.* 工具（schema 由自描述生成，符合既有工具 schema 结构）。
 *
 * 首版只读（§13.6 禁令 1）：本模型不承载任何写端点声明，method 恒为 GET。
 */
public class CapabilityDescription {

    /** 能力名（工具名尾段，如 mc.plugins.Multiverse-Core.worlds）。 */
    public String name;

    /** 只读：首版恒为 "GET"（引用端点的能力全部只读）。 */
    public String method = "GET";

    /** 子路由路径：如 "/worlds"（精确）或 "/worlds/{name}"（参数段）。 */
    public String path;

    /** 人读描述（生成工具 description 与页面说明）。 */
    public String description;

    /** 参数 schema（OpenAI function calling 的 properties 部分）。 */
    public Map<String, Object> parameters;

    /** 必填参数名集合。 */
    public List<String> required;

    /** 响应 JSON 简式描述（信息性，供页面与日志阅读）。 */
    public String response_schema;
}