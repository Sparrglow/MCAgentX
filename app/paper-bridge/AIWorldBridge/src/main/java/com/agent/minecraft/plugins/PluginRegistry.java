package com.agent.minecraft.plugins;

import com.agent.minecraft.communication.MainThreadHelper;
import com.agent.minecraft.model.ActionResult;
import org.bukkit.Bukkit;
import org.bukkit.plugin.Plugin;
import org.bukkit.plugin.PluginManager;
import org.bukkit.plugin.java.JavaPlugin;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Bridge 插件注册表（M5-1）：Bukkit 插件清单 + 启停端点。
 *
 * 唯一职责 = 通用插件运行态能力（任务书 §13.1）：
 * - 清单：遍历 Bukkit 已加载插件，输出 run state（无插件专属知识）。
 * - enable/disable：主线程调度（MainThreadHelper.callSync 内部即
 *   Bukkit.getScheduler().callSyncMethod()，满足项目硬约束）。
 * - 卸载语义（13.1.2）：Bukkit 无热卸载 jar——disable 仅置 disabled，
 *   响应携带 pending_restart 标志；jar 移除由插件页发起文件操作 + 重启生效，
 *   本类不做任何文件操作。
 *
 * 铁律：本类是「通用通道」，不解析任何目标插件数据；插件知识的唯一边界是
 * Adapter（M5-2，见 integrations/adapters/）。
 */
public class PluginRegistry {

    private final JavaPlugin bridgePlugin;

    public PluginRegistry(JavaPlugin bridgePlugin) {
        this.bridgePlugin = bridgePlugin;
    }

    /** 插件清单（Bukkit 已加载插件，含 disabled 实例）。空安全。 */
    public List<Map<String, Object>> listPlugins() {
        return MainThreadHelper.callSync(() -> {
            List<Map<String, Object>> result = new ArrayList<>();
            for (Plugin p : Bukkit.getPluginManager().getPlugins()) {
                Map<String, Object> entry = new LinkedHashMap<>();
                entry.put("name", p.getName());
                entry.put("version", p.getDescription().getVersion());
                entry.put("enabled", p.isEnabled());
                entry.put("description",
                        p.getDescription().getDescription() == null ? "" : p.getDescription().getDescription());
                entry.put("main", p.getDescription().getMain());
                result.add(entry);
            }
            return result;
        });
    }

    /** 启用插件：主线程调度，幂等；返回 ActionResult 四字段契约。 */
    public ActionResult enable(String name) {
        return setEnabled(name, true);
    }

    /** 禁用插件：主线程调度，幂等；data.diff 携带 pending_restart 标志。 */
    public ActionResult disable(String name) {
        return setEnabled(name, false);
    }

    private ActionResult setEnabled(String name, boolean target) {
        if (name == null || name.isEmpty()) {
            return ActionResult.write(false, "缺少插件名", false, null, null, null);
        }
        return MainThreadHelper.callSync(() -> {
            PluginManager pm = Bukkit.getPluginManager();
            Plugin plugin = pm.getPlugin(name);
            if (plugin == null) {
                return ActionResult.write(false,
                        "插件 " + name + " 未加载（请确认已放入 plugins/ 目录并重启 Paper）",
                        false, null, null, null);
            }
            boolean before = plugin.isEnabled();
            boolean achieved;
            if (before == target) {
                // 幂等：状态已符合目标，无需操作
                achieved = true;
            } else if (target) {
                // 平台约束（13.1.2 禁止热装卸魔改）：disablePlugin 后该插件
                // class loader 已关闭，enablePlugin 对已禁用实例不可靠
                // （Paper 警告 unregistered ConfiguredPluginClassLoader，
                // 插件 onEnable 抛 "zip file closed"）——规范语义 = 登记启用
                // 意图 + 重启生效，不做热启尝试。
                achieved = false;
            } else {
                pm.disablePlugin(plugin);
                achieved = !plugin.isEnabled();
            }

            Map<String, Object> after = new LinkedHashMap<>();
            after.put("enabled", plugin.isEnabled());

            Map<String, Object> diff = new LinkedHashMap<>();
            diff.put("enabled", before + " -> " + plugin.isEnabled());
            // 卸载语义（13.1.2）：disable 即时生效；若要「持久移除」需删除
            // jar 后重启，否则重启后插件会按 jar 重新加载。
            diff.put("pending_restart", true);
            String note = target
                    ? "已登记启用意图：Bukkit 无热加载能力（禁用后 class loader 已关闭），"
                    + "请重启 Paper 使启用生效；若无效果，请删除 jar 后重新安装再重启。"
                    : "已禁用（本会话生效）；如需持久卸载，请删除 jar 并重启 Paper，"
                    + "否则重启后插件将重新加载。Bridge 禁止热装卸 jar（项目硬约束）。";
            diff.put("note", note);

            String message = target
                    ? "已登记「启用」意图，重启 Paper 后生效（Bukkit 无热加载）"
                    : "已禁用插件 " + name + "（本会话生效）";
            if (before == target) {
                message = "插件 " + name + " 已处于 " + (target ? "启用" : "禁用") + " 状态（幂等）";
            }
            return ActionResult.write(true, message, achieved,
                    before, after, diff);
        });
    }
}