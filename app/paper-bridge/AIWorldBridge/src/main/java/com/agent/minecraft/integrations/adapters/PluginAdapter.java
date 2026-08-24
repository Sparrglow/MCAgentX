package com.agent.minecraft.integrations.adapters;

import org.bukkit.plugin.Plugin;

import java.util.List;
import java.util.Map;

/**
 * Adapter SPI（任务书 §13.2）：目标插件能力桥。
 *
 * 定位：Adapter 只住 Bridge——Bridge 是 Java 进程内唯一能直接读其他插件
 * 公开 API 的位置。插件知识的唯一边界即 Adapter（§13.6 禁令 3：
 * Python 侧永远不允许写插件专属解析逻辑）。
 *
 * 首版只读（§13.6 禁令 1）：本接口只提供读端点；写操作待真实需求评估后
 * 开放（已登记决策）。禁止 NMS / 反射取数，只支持目标插件公开 API。
 */
public interface PluginAdapter {

    /** 目标插件规范名（与该插件 plugin.yml 的 name 一致）；用于子路由匹配与激活判断。 */
    String targetPlugin();

    /** 只读能力清单（capability 自描述）。 */
    List<CapabilityDescription> capabilities();

    /**
     * 处理目标插件子路由读请求。
     *
     * @param subPath  capability 路径正文（不含 /api/v1/plugins/{name} 前缀，
     *                 path 参数段已替换为实际值），如 "/worlds" 或 "/worlds/main"
     * @param query    查询参数（含 path 参数段捕获值）
     * @return 可直接序列化为 JSON 的数据
     * @throws AdapterException 业务错误（带 HTTP 状态码与 error code）
     */
    Object handleRead(String subPath, Map<String, String> query);

    /** 激活条件：目标插件已安装且启用。 */
    default boolean isActive(Plugin target) {
        return target != null && target.isEnabled();
    }
}