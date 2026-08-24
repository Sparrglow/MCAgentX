package com.agent.minecraft.integrations.adapters;

import org.bukkit.Bukkit;
import org.bukkit.plugin.Plugin;
import org.bukkit.plugin.java.JavaPlugin;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Adapter 注册表（任务书 §13.2.1）：按「目标插件已安装且启用」匹配激活。
 *
 * 激活语义 = isActive()：目标插件未安装或已禁用 → findActive 返回 null →
 * Bridge 子路由不注册（404）→ Agent 工具不生成 —— 三处一致性（§13 总验收 1）
 * 的 Java 侧落点。
 */
public class AdapterRegistry {

    private final JavaPlugin bridgePlugin;
    private final Map<String, PluginAdapter> adapters = new LinkedHashMap<>();

    public AdapterRegistry(JavaPlugin bridgePlugin) {
        this.bridgePlugin = bridgePlugin;
    }

    public void register(PluginAdapter adapter) {
        adapters.put(adapter.targetPlugin(), adapter);
    }

    /** 目标插件已安装且启用的 adapter；否则 null（子路由不注册）。 */
    public PluginAdapter findActive(String pluginName) {
        if (pluginName == null || pluginName.isEmpty()) return null;
        Plugin target = Bukkit.getPluginManager().getPlugin(pluginName);
        PluginAdapter adapter = adapters.get(pluginName);
        if (adapter == null || !adapter.isActive(target)) return null;
        return adapter;
    }

    /** 所有当前激活的 adapter（本插件 init 时注册的 adapter 中目标已启用的）。 */
    public List<PluginAdapter> activeAdapters() {
        List<PluginAdapter> result = new ArrayList<>();
        for (PluginAdapter adapter : adapters.values()) {
            Plugin target = Bukkit.getPluginManager().getPlugin(adapter.targetPlugin());
            if (adapter.isActive(target)) result.add(adapter);
        }
        return result;
    }

    /** capability 路径匹配（支持 {name} 参数段）；无匹配返回 null。 */
    public Match matchCapability(PluginAdapter adapter, String subPath) {
        if (!subPath.startsWith("/")) subPath = "/" + subPath;
        for (CapabilityDescription cap : adapter.capabilities()) {
            Map<String, String> params = matchPattern(cap.path, subPath);
            if (params != null) {
                return new Match(cap, params);
            }
        }
        return null;
    }

    /** 通配路径匹配：capPath="/worlds/{name}" 与 subPath="/worlds/main" → {name:"main"}。 */
    private Map<String, String> matchPattern(String capPath, String subPath) {
        String[] capSegs = capPath.split("/");
        String[] subSegs = subPath.split("/");
        if (capSegs.length != subSegs.length) return null;
        Map<String, String> params = new LinkedHashMap<>();
        for (int i = 0; i < capSegs.length; i++) {
            String c = capSegs[i];
            String s = subSegs[i];
            if (c.isEmpty() && s.isEmpty()) continue;
            if (c.startsWith("{") && c.endsWith("}")) {
                params.put(c.substring(1, c.length() - 1), s);
            } else if (!c.equals(s)) {
                return null;
            }
        }
        return params;
    }

    public static class Match {
        public final CapabilityDescription capability;
        public final Map<String, String> pathParams;

        Match(CapabilityDescription capability, Map<String, String> pathParams) {
            this.capability = capability;
            this.pathParams = pathParams;
        }
    }
}