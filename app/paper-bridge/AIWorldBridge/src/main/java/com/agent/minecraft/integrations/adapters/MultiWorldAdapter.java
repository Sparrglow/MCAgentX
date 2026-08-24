package com.agent.minecraft.integrations.adapters;

import com.agent.minecraft.communication.MainThreadHelper;
import org.bukkit.Bukkit;
import org.bukkit.plugin.Plugin;
import org.mvplugins.multiverse.core.MultiverseCore;
import org.mvplugins.multiverse.core.MultiverseCoreApi;
import org.mvplugins.multiverse.core.world.LoadedMultiverseWorld;
import org.mvplugins.multiverse.core.world.MultiverseWorld;
import org.mvplugins.multiverse.core.world.WorldManager;
import org.mvplugins.multiverse.external.vavr.control.Option;

import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * MultiWorldAdapter 样板（任务书 §13.3）：Multiverse-Core 5.7.3 的只读世界元数据。
 *
 * 能力：
 * - worlds       GET /worlds        世界列表（含插件自定义元数据：别名 / 生成器 / 环境）
 * - world_summary GET /worlds/{name} 每世界摘要（玩家数 / 难度 / 游戏模式）
 *
 * 全部数据走 Multiverse-Core 公开 API（org.mvplugins.multiverse.core.*，
 * 已核实 5.7.3 jar 公开方法签名【§13.3 需核实·开工前】）；禁止 NMS / 反射取数（§13.6），
 * 只读零写能力（首版）。主线程取数经 MainThreadHelper.callSync（Bukkit API 非线程安全）。
 */
public class MultiWorldAdapter implements PluginAdapter {

    /** 与该插件 plugin.yml 的 name 一致。 */
    public static final String TARGET = "Multiverse-Core";

    @Override
    public String targetPlugin() {
        return TARGET;
    }

    @Override
    public List<CapabilityDescription> capabilities() {
        List<CapabilityDescription> caps = new ArrayList<>();

        CapabilityDescription worlds = new CapabilityDescription();
        worlds.name = "worlds";
        worlds.path = "/worlds";
        worlds.description = "列出 Multiverse 管理的所有世界及其插件元数据（别名 / 生成器 / 环境 / 加载状态）";
        worlds.parameters = Collections.emptyMap();
        worlds.required = Collections.emptyList();
        worlds.response_schema = "List<{name, alias, generator, environment, loaded}>";
        caps.add(worlds);

        CapabilityDescription summary = new CapabilityDescription();
        summary.name = "world_summary";
        summary.path = "/worlds/{name}";
        summary.description = "查询单个多世界摘要：别名 / 生成器 / 环境 / 难度 / 游戏模式 / 玩家数（世界名或别名）";
        Map<String, Object> params = new LinkedHashMap<>();
        Map<String, Object> nameProp = new LinkedHashMap<>();
        nameProp.put("type", "string");
        nameProp.put("description", "世界名或别名");
        params.put("name", nameProp);
        summary.parameters = params;
        summary.required = Collections.singletonList("name");
        summary.response_schema = "{name, alias, generator, environment, difficulty, game_mode, players_count}";
        caps.add(summary);

        return caps;
    }

    @Override
    public Object handleRead(String subPath, Map<String, String> params) {
        if ("/worlds".equals(subPath)) {
            return listWorlds();
        }
        if (subPath.startsWith("/worlds/")) {
            String name = params.get("name");
            if (name == null || name.isEmpty()) {
                throw new AdapterException(400, "MISSING_PARAM", "缺少世界名参数 name");
            }
            return worldSummary(name);
        }
        throw new AdapterException(404, "NOT_FOUND", "未知能力: " + subPath);
    }

    // ── 取数（全部主线程）────────────────────────────────────

    private Object listWorlds() {
        return MainThreadHelper.callSync(() -> {
            WorldManager wm = api().getWorldManager();
            List<Map<String, Object>> worlds = new ArrayList<>();
            for (MultiverseWorld w : wm.getWorlds()) {
                Map<String, Object> e = new LinkedHashMap<>();
                e.put("name", w.getName());
                e.put("alias", w.getAlias());
                e.put("generator", w.getGenerator());
                e.put("environment", w.getEnvironment() == null ? null : w.getEnvironment().name());
                e.put("loaded", w.isLoaded());
                worlds.add(e);
            }
            return worlds;
        });
    }

    private Object worldSummary(String name) {
        return MainThreadHelper.callSync(() -> {
            WorldManager wm = api().getWorldManager();
            Option<MultiverseWorld> opt = wm.getWorldByNameOrAlias(name);
            if (opt.isEmpty()) {
                throw new AdapterException(404, "WORLD_NOT_FOUND", "世界不存在: " + name);
            }
            MultiverseWorld w = opt.get();
            Map<String, Object> e = new LinkedHashMap<>();
            e.put("name", w.getName());
            e.put("alias", w.getAliasOrName());
            e.put("generator", w.getGenerator());
            e.put("environment", w.getEnvironment() == null ? null : w.getEnvironment().name());
            e.put("loaded", w.isLoaded());
            e.put("difficulty", w.getDifficulty() == null ? null : w.getDifficulty().name());
            e.put("game_mode", w.getGameMode() == null ? null : w.getGameMode().name());
            e.put("players_count", w.isLoaded() ? loadedPlayerCount(w) : null);
            return e;
        });
    }

    /** 已加载世界的在线玩家数；未加载世界或无法取得时返回 0。 */
    private int loadedPlayerCount(MultiverseWorld w) {
        if (!(w instanceof LoadedMultiverseWorld)) return 0;
        Option<List<org.bukkit.entity.Player>> players = ((LoadedMultiverseWorld) w).getPlayers();
        if (players.isEmpty()) return 0;
        return players.get().size();
    }

    private MultiverseCoreApi api() {
        Plugin p = Bukkit.getPluginManager().getPlugin(TARGET);
        if (p instanceof MultiverseCore) {
            return ((MultiverseCore) p).getApi();
        }
        // 激活校验（AdapterRegistry.isActive）已保证目标插件存在且启用，理论不可达
        throw new AdapterException(500, "ADAPTER_UNAVAILABLE", "Multiverse-Core 插件不可用");
    }
}