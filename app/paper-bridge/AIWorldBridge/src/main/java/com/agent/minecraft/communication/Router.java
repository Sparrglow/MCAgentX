package com.agent.minecraft.communication;

import com.agent.minecraft.BridgePlugin;
import com.agent.minecraft.capability.*;
import com.agent.minecraft.event.ReactiveCapability;
import com.agent.minecraft.event.ReactiveRule;
import com.agent.minecraft.integrations.adapters.AdapterException;
import com.agent.minecraft.integrations.adapters.AdapterRegistry;
import com.agent.minecraft.integrations.adapters.PluginAdapter;
import com.agent.minecraft.model.*;
import com.agent.minecraft.plugins.PluginRegistry;
import com.google.gson.Gson;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpHandler;
import org.bukkit.Bukkit;

import java.io.IOException;
import java.io.OutputStream;
import java.lang.management.ManagementFactory;
import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.logging.Level;
import java.util.stream.Collectors;

public class Router implements HttpHandler {

    private final BridgePlugin plugin;
    private final AuthFilter authFilter;
    private final Gson gson;

    private final WorldCapability worldCap;
    private final PlayerCapability playerCap;
    private final EntityCapability entityCap;
    private final BlockCapability blockCap;
    private final CommandCapability commandCap;
    private final InventoryCapability inventoryCap;
    private final ScoreboardCapability scoreboardCap;
    private final StructureCapability structureCap;
    private final ReactiveCapability reactiveCap;
    private final NbtCapability nbtCap;
    private final PluginRegistry pluginRegistry;
    private final AdapterRegistry adapterRegistry;

    public Router(BridgePlugin plugin) {
        this.plugin = plugin;
        this.authFilter = new AuthFilter(plugin);
        this.gson = plugin.getGson();
        this.worldCap = new WorldCapability();
        this.playerCap = new PlayerCapability();
        this.entityCap = new EntityCapability();
        this.blockCap = new BlockCapability();
        this.commandCap = new CommandCapability();
        this.inventoryCap = new InventoryCapability();
        this.scoreboardCap = new ScoreboardCapability();
        this.structureCap = new StructureCapability();
        this.reactiveCap = plugin.getReactiveCapability();
        this.nbtCap = new NbtCapability(commandCap);
        this.pluginRegistry = new PluginRegistry(plugin);
        this.adapterRegistry = new AdapterRegistry(plugin);
    }

    /** 供 BridgePlugin.onEnable 注册内置 adapter（M5-3 样板在此注入）。 */
    public AdapterRegistry getAdapterRegistry() {
        return adapterRegistry;
    }

    @Override
    public void handle(HttpExchange exchange) throws IOException {
        try {
            // CORS headers
            exchange.getResponseHeaders().add("Access-Control-Allow-Origin", "*");
            exchange.getResponseHeaders().add("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS");
            exchange.getResponseHeaders().add("Access-Control-Allow-Headers", "Content-Type, Authorization");
            exchange.getResponseHeaders().add("Content-Type", "application/json; charset=UTF-8");

            // Handle CORS preflight
            if ("OPTIONS".equals(exchange.getRequestMethod())) {
                sendJson(exchange, 204, "");
                return;
            }

            String path = exchange.getRequestURI().getPath();
            String method = exchange.getRequestMethod();
            Map<String, String> query = parseQuery(exchange.getRequestURI().getRawQuery());

            // Authentication check
            if (!authFilter.check(exchange)) {
                JsonResponse response = JsonResponse.error("UNAUTHORIZED", "Invalid or missing authentication token");
                sendJson(exchange, 401, gson.toJson(response));
                return;
            }

            // ── GET Routes ────────────────────────────────────────

            if ("GET".equals(method)) {
                switch (path) {
                    case "/api/v1/status":
                        handleStatus(exchange);
                        return;
                    case "/api/v1/world":
                        handleWorld(exchange, query);
                        return;
                    case "/api/v1/players":
                        handlePlayers(exchange, query);
                        return;
                    case "/api/v1/entities":
                        handleEntities(exchange, query);
                        return;
                    case "/api/v1/blocks":
                        handleBlock(exchange, query);
                        return;
                    case "/api/v1/blocks/area":
                        handleBlockArea(exchange, query);
                        return;
                    case "/api/v1/plugins":
                        handlePlugins(exchange);
                        return;
                }
                // GET /api/v1/players/{name}
                if (path.startsWith("/api/v1/players/")) {
                    String name = path.substring("/api/v1/players/".length());
                    handlePlayerDetail(exchange, name);
                    return;
                }
                // GET /api/v1/inventory/{player}
                if (path.startsWith("/api/v1/inventory/")) {
                    String rest = path.substring("/api/v1/inventory/".length());
                    if (!rest.isEmpty() && !rest.contains("/")) {
                        handleInventoryGet(exchange, rest);
                        return;
                    }
                }
                // GET /api/v1/entities/{uuid}
                if (path.startsWith("/api/v1/entities/")) {
                    String uuid = path.substring("/api/v1/entities/".length());
                    if (!uuid.isEmpty() && !uuid.contains("/")) {
                        handleEntityDetail(exchange, uuid);
                        return;
                    }
                }
                // GET /api/v1/plugins/{name}/{subpath...}:Adapter 子路由(M5-2,只读)
                if (path.startsWith("/api/v1/plugins/")) {
                    String rest = path.substring("/api/v1/plugins/".length());
                    if (!rest.isEmpty() && rest.contains("/") && !rest.endsWith("/")) {
                        int slash = rest.indexOf('/');
                        handleAdapterRead(exchange,
                                rest.substring(0, slash),
                                rest.substring(slash),
                                query);
                        return;
                    }
                }
            }

            // ── POST Routes ───────────────────────────────────────

            if ("POST".equals(method)) {
                Map<String, Object> body = readBody(exchange);

                switch (path) {
                    // World actions
                    case "/api/v1/world/time":
                        handleWorldTime(exchange, body);
                        return;
                    case "/api/v1/world/weather":
                        handleWorldWeather(exchange, body);
                        return;
                    case "/api/v1/world/gamerule":
                        handleWorldGameRule(exchange, body);
                        return;
                    case "/api/v1/world/particle":
                        handleWorldParticle(exchange, body);
                        return;
                    case "/api/v1/world/difficulty":
                        handleWorldDifficulty(exchange, body);
                        return;
                    // Block actions
                    case "/api/v1/blocks/set":
                        handleBlockSet(exchange, body);
                        return;
                    case "/api/v1/blocks/fill":
                        handleBlockFill(exchange, body);
                        return;
                    case "/api/v1/blocks/clone":
                        handleBlockClone(exchange, body);
                        return;
                    // Entity actions
                    case "/api/v1/entities/spawn":
                        handleEntitySpawn(exchange, body);
                        return;
                    case "/api/v1/entities/remove":
                        handleEntityRemove(exchange, body);
                        return;
                    case "/api/v1/entities/teleport":
                        handleEntityTeleport(exchange, body);
                        return;
                    case "/api/v1/entities/modify":
                        handleEntityModify(exchange, body);
                        return;
                    case "/api/v1/entities/tag":
                        handleEntityTag(exchange, body);
                        return;
                    case "/api/v1/entities/damage":
                        handleEntityDamage(exchange, body);
                        return;
                    // Scoreboard / structures
                    case "/api/v1/scoreboard/op":
                        handleScoreboardOp(exchange, body);
                        return;
                    case "/api/v1/structures/save":
                        handleStructureSave(exchange, body);
                        return;
                    case "/api/v1/structures/load":
                        handleStructureLoad(exchange, body);
                        return;
                    // Command
                    case "/api/v1/command":
                        handleCommand(exchange, body);
                        return;
                    case "/api/v1/commands":
                        handleCommands(exchange, body);
                        return;
                    // NBT（结构化通用读写，替代原版 /data get|merge）
                    case "/api/v1/nbt/get":
                        handleNbtGet(exchange, body);
                        return;
                    case "/api/v1/nbt/merge":
                        handleNbtMerge(exchange, body);
                        return;
                }

                // POST /api/v1/players/{name}/teleport
                if (path.startsWith("/api/v1/players/")) {
                    String rest = path.substring("/api/v1/players/".length());
                    if (rest.endsWith("/teleport")) {
                        handlePlayerTeleport(exchange, body, rest.substring(0, rest.length() - "/teleport".length()));
                        return;
                    }
                    if (rest.endsWith("/message")) {
                        handlePlayerMessage(exchange, body, rest.substring(0, rest.length() - "/message".length()));
                        return;
                    }
                    if (rest.endsWith("/give")) {
                        handlePlayerGive(exchange, body, rest.substring(0, rest.length() - "/give".length()));
                        return;
                    }
                    if (rest.endsWith("/effect")) {
                        handlePlayerEffect(exchange, body, rest.substring(0, rest.length() - "/effect".length()));
                        return;
                    }
                    if (rest.endsWith("/gamemode")) {
                        handlePlayerGamemode(exchange, body, rest.substring(0, rest.length() - "/gamemode".length()));
                        return;
                    }
                    if (rest.endsWith("/xp")) {
                        handlePlayerXp(exchange, body, rest.substring(0, rest.length() - "/xp".length()));
                        return;
                    }
                }

                // POST /api/v1/inventory/{player}/add
                // POST /api/v1/inventory/{player}/remove
                if (path.startsWith("/api/v1/inventory/")) {
                    String rest = path.substring("/api/v1/inventory/".length());
                    if (rest.endsWith("/add")) {
                        handleInventoryAdd(exchange, body, rest.substring(0, rest.length() - "/add".length()));
                        return;
                    }
                    if (rest.endsWith("/remove")) {
                        handleInventoryRemove(exchange, body, rest.substring(0, rest.length() - "/remove".length()));
                        return;
                    }
                    if (rest.endsWith("/replace-item")) {
                        handleInventoryReplaceItem(exchange, body, rest.substring(0, rest.length() - "/replace-item".length()));
                        return;
                    }
                }

                // POST /api/v1/reactive/rules
                if ("/api/v1/reactive/rules".equals(path)) {
                    handleReactiveRegister(exchange, body);
                    return;
                }

                // POST /api/v1/plugins/{name}/enable|disable（M5-1 PluginRegistry）
                if (path.startsWith("/api/v1/plugins/")) {
                    String rest = path.substring("/api/v1/plugins/".length());
                    if (rest.endsWith("/enable")) {
                        handlePluginSetEnabled(exchange,
                                rest.substring(0, rest.length() - "/enable".length()), true);
                        return;
                    }
                    if (rest.endsWith("/disable")) {
                        handlePluginSetEnabled(exchange,
                                rest.substring(0, rest.length() - "/disable".length()), false);
                        return;
                    }
                }
            }

            // ── DELETE Routes ──────────────────────────────────────

            if ("DELETE".equals(method)) {
                // DELETE /api/v1/reactive/rules/{id}
                if (path.startsWith("/api/v1/reactive/rules/")) {
                    String ruleId = path.substring("/api/v1/reactive/rules/".length());
                    handleReactiveRemove(exchange, ruleId);
                    return;
                }
            }

            JsonResponse response = JsonResponse.error("NOT_FOUND", "Endpoint not found: " + method + " " + path);
            sendJson(exchange, 404, gson.toJson(response));
        } catch (ValidationException e) {
            // 枚举/选择器解析失败：不执行任何世界变更（校验先于写操作），返回 400 结构化错误
            JsonResponse response = JsonResponse.error(e.getErrorCode(), e.getMessage(), e.toData());
            try {
                sendJson(exchange, 400, gson.toJson(response));
            } catch (IOException ignored) {}
        } catch (Exception e) {
            plugin.getLogger().log(Level.SEVERE, "Request handling error", e);
            JsonResponse response = JsonResponse.error("INTERNAL_ERROR", e.getMessage());
            try {
                sendJson(exchange, 500, gson.toJson(response));
            } catch (IOException ignored) {}
        }
    }

    // ── Phase 1: Server Status ──────────────────────────────────

    private void handleStatus(HttpExchange exchange) throws IOException {
        ServerStatus status = new ServerStatus();
        status.version = Bukkit.getVersion();
        status.bukkitVersion = Bukkit.getBukkitVersion();
        status.motd = Bukkit.getMotd();
        status.onlinePlayers = Bukkit.getOnlinePlayers().size();
        status.maxPlayers = Bukkit.getMaxPlayers();
        status.tps = getTPS();
        status.uptimeSeconds = ManagementFactory.getRuntimeMXBean().getUptime() / 1000;
        status.worlds = Bukkit.getWorlds().stream()
                .map(w -> w.getName())
                .collect(Collectors.toList());
        status.difficulty = Bukkit.getWorlds().get(0).getDifficulty().name();
        status.gamemode = Bukkit.getDefaultGameMode().name();

        sendJson(exchange, 200, gson.toJson(JsonResponse.success(status)));
    }

    // ── Phase 2: World ──────────────────────────────────────────

    private void handleWorld(HttpExchange exchange, Map<String, String> query) throws IOException {
        String worldName = query.get("world");
        WorldState state = worldCap.getWorldState(worldName);

        if (state == null) {
            sendJson(exchange, 404, gson.toJson(JsonResponse.error("NOT_FOUND", "World not found: " + worldName)));
            return;
        }

        sendJson(exchange, 200, gson.toJson(JsonResponse.success(state)));
    }

    // ── Phase 2: Players ────────────────────────────────────────

    private void handlePlayers(HttpExchange exchange, Map<String, String> query) throws IOException {
        List<PlayerState> players = playerCap.getAllPlayers();
        sendJson(exchange, 200, gson.toJson(JsonResponse.success(players)));
    }

    private void handlePlayerDetail(HttpExchange exchange, String name) throws IOException {
        name = URLDecoder.decode(name, StandardCharsets.UTF_8);
        PlayerState player = playerCap.getPlayer(name);

        if (player == null) {
            sendJson(exchange, 404, gson.toJson(JsonResponse.error("NOT_FOUND", "Player not found: " + name)));
            return;
        }

        sendJson(exchange, 200, gson.toJson(JsonResponse.success(player)));
    }

    // ── Phase 2: Entities ───────────────────────────────────────

    private void handleEntities(HttpExchange exchange, Map<String, String> query) throws IOException {
        String worldName = query.get("world");
        double x = parseDouble(query.get("x"), 0);
        double y = parseDouble(query.get("y"), 0);
        double z = parseDouble(query.get("z"), 0);
        double radius = parseDouble(query.get("radius"), 50);

        List<EntityState> entities = entityCap.getEntities(worldName, x, y, z, radius);
        sendJson(exchange, 200, gson.toJson(JsonResponse.success(entities)));
    }

    /** GET /api/v1/entities/{uuid}：实体详情只读（含六槽位装备，非 LivingEntity 返回 null）。 */
    private void handleEntityDetail(HttpExchange exchange, String uuid) throws IOException {
        Map<String, Object> detail = entityCap.getEntityDetail(uuid);
        if (detail == null) {
            sendJson(exchange, 404, gson.toJson(JsonResponse.error("NOT_FOUND", "Entity not found: " + uuid)));
            return;
        }
        sendJson(exchange, 200, gson.toJson(JsonResponse.success(detail)));
    }

    // ── Phase 2: Blocks ─────────────────────────────────────────

    private void handleBlock(HttpExchange exchange, Map<String, String> query) throws IOException {
        int x = parseInt(query.get("x"), 0);
        int y = parseInt(query.get("y"), 0);
        int z = parseInt(query.get("z"), 0);
        String worldName = query.get("world");

        BlockState block = blockCap.getBlock(worldName, x, y, z);

        if (block == null) {
            sendJson(exchange, 404, gson.toJson(JsonResponse.error("NOT_FOUND", "World not found")));
            return;
        }

        sendJson(exchange, 200, gson.toJson(JsonResponse.success(block)));
    }

    private void handleBlockArea(HttpExchange exchange, Map<String, String> query) throws IOException {
        int x1 = parseInt(query.get("x1"), 0);
        int y1 = parseInt(query.get("y1"), 0);
        int z1 = parseInt(query.get("z1"), 0);
        int x2 = parseInt(query.get("x2"), 0);
        int y2 = parseInt(query.get("y2"), 0);
        int z2 = parseInt(query.get("z2"), 0);
        String worldName = query.get("world");

        ActionResult result = blockCap.scanArea(worldName, x1, y1, z1, x2, y2, z2);
        if (!result.success) {
            Object errorCode = result.data != null ? result.data.get("error_code") : null;
            sendJson(exchange, 400, gson.toJson(JsonResponse.error(
                    errorCode != null ? errorCode.toString() : "SCAN_FAILED",
                    result.message,
                    result.data)));
            return;
        }
        sendJson(exchange, 200, gson.toJson(JsonResponse.success(result.data)));
    }

    // ── Phase 3: World Actions ──────────────────────────────────

    private void handleWorldTime(HttpExchange exchange, Map<String, Object> body) throws IOException {
        String worldName = getString(body, "world");
        long time = getLong(body, "time", 0);
        sendActionResult(exchange, worldCap.setTime(worldName, time));
    }

    private void handleWorldWeather(HttpExchange exchange, Map<String, Object> body) throws IOException {
        String worldName = getString(body, "world");
        String weather = getString(body, "weather");
        if (weather == null || weather.isEmpty()) {
            sendJson(exchange, 400, gson.toJson(JsonResponse.error("BAD_REQUEST", "Missing weather parameter")));
            return;
        }
        sendActionResult(exchange, worldCap.setWeather(worldName, weather));
    }

    private void handleWorldGameRule(HttpExchange exchange, Map<String, Object> body) throws IOException {
        String worldName = getString(body, "world");
        String rule = getString(body, "rule");
        String value = getString(body, "value");
        if (rule == null || value == null) {
            sendJson(exchange, 400, gson.toJson(JsonResponse.error("BAD_REQUEST", "Missing rule or value")));
            return;
        }
        sendActionResult(exchange, worldCap.setGameRule(worldName, rule, value));
    }

    private void handleWorldParticle(HttpExchange exchange, Map<String, Object> body) throws IOException {
        String worldName = getString(body, "world");
        String type = getString(body, "type");
        double x = getDouble(body, "x", 0);
        double y = getDouble(body, "y", 0);
        double z = getDouble(body, "z", 0);
        int count = getInt(body, "count", 0);
        double offset = getDouble(body, "offset", 0);
        double speed = getDouble(body, "speed", 0);
        if (type == null) {
            sendJson(exchange, 400, gson.toJson(JsonResponse.error("BAD_REQUEST", "Missing type parameter")));
            return;
        }
        sendActionResult(exchange, worldCap.particle(worldName, type, x, y, z, count, offset, speed));
    }

    private void handleWorldDifficulty(HttpExchange exchange, Map<String, Object> body) throws IOException {
        String worldName = getString(body, "world");
        String difficulty = getString(body, "difficulty");
        if (difficulty == null) {
            sendJson(exchange, 400, gson.toJson(JsonResponse.error("BAD_REQUEST", "Missing difficulty parameter")));
            return;
        }
        sendActionResult(exchange, worldCap.setDifficulty(worldName, difficulty));
    }

    // ── Phase 3: Block Actions ──────────────────────────────────

    private void handleBlockSet(HttpExchange exchange, Map<String, Object> body) throws IOException {
        String worldName = getString(body, "world");
        int x = getInt(body, "x", 0);
        int y = getInt(body, "y", 0);
        int z = getInt(body, "z", 0);
        String type = getString(body, "type");
        if (type == null) {
            sendJson(exchange, 400, gson.toJson(JsonResponse.error("BAD_REQUEST", "Missing type parameter")));
            return;
        }
        sendActionResult(exchange, blockCap.setBlock(worldName, x, y, z, type, getString(body, "tool")));
    }

    private void handleBlockFill(HttpExchange exchange, Map<String, Object> body) throws IOException {
        String worldName = getString(body, "world");
        int x1 = getInt(body, "x1", 0);
        int y1 = getInt(body, "y1", 0);
        int z1 = getInt(body, "z1", 0);
        int x2 = getInt(body, "x2", 0);
        int y2 = getInt(body, "y2", 0);
        int z2 = getInt(body, "z2", 0);
        String toType = getString(body, "to_type");
        String fromType = getString(body, "from_type");
        if (toType == null) {
            sendJson(exchange, 400, gson.toJson(JsonResponse.error("BAD_REQUEST", "Missing to_type parameter")));
            return;
        }
        sendActionResult(exchange, blockCap.fill(worldName, x1, y1, z1, x2, y2, z2, toType, fromType, getString(body, "tool")));
    }

    private void handleBlockClone(HttpExchange exchange, Map<String, Object> body) throws IOException {
        String worldName = getString(body, "world");
        int x1 = getInt(body, "x1", 0);
        int y1 = getInt(body, "y1", 0);
        int z1 = getInt(body, "z1", 0);
        int x2 = getInt(body, "x2", 0);
        int y2 = getInt(body, "y2", 0);
        int z2 = getInt(body, "z2", 0);
        int dx = getInt(body, "dx", 0);
        int dy = getInt(body, "dy", 0);
        int dz = getInt(body, "dz", 0);
        boolean mask = getBoolean(body, "mask", false);
        sendActionResult(exchange, blockCap.clone(worldName, x1, y1, z1, x2, y2, z2, dx, dy, dz, mask, getString(body, "tool")));
    }

    // ── Phase 3: Entity Actions ─────────────────────────────────

    private void handleEntitySpawn(HttpExchange exchange, Map<String, Object> body) throws IOException {
        String worldName = getString(body, "world");
        String type = getString(body, "type");
        double x = getDouble(body, "x", 0);
        double y = getDouble(body, "y", 0);
        double z = getDouble(body, "z", 0);
        if (type == null) {
            sendJson(exchange, 400, gson.toJson(JsonResponse.error("BAD_REQUEST", "Missing type parameter")));
            return;
        }
        ActionResult result = entityCap.spawnEntity(worldName, type, x, y, z);
        if (result.success) {
            sendJson(exchange, 200, gson.toJson(JsonResponse.success(result)));
        } else {
            sendJson(exchange, 400, gson.toJson(JsonResponse.error("ACTION_FAILED", result.message)));
        }
    }

    private void handleEntityRemove(HttpExchange exchange, Map<String, Object> body) throws IOException {
        String uuid = getString(body, "uuid");
        if (uuid == null) {
            sendJson(exchange, 400, gson.toJson(JsonResponse.error("BAD_REQUEST", "Missing uuid parameter")));
            return;
        }
        ActionResult result = entityCap.removeEntity(uuid);
        if (result.success) {
            sendJson(exchange, 200, gson.toJson(JsonResponse.success(result)));
        } else {
            sendJson(exchange, 404, gson.toJson(JsonResponse.error("NOT_FOUND", result.message)));
        }
    }

    private void handleEntityTeleport(HttpExchange exchange, Map<String, Object> body) throws IOException {
        String uuid = getString(body, "uuid");
        String worldName = getString(body, "world");
        double x = getDouble(body, "x", 0);
        double y = getDouble(body, "y", 0);
        double z = getDouble(body, "z", 0);
        if (uuid == null) {
            sendJson(exchange, 400, gson.toJson(JsonResponse.error("BAD_REQUEST", "Missing uuid parameter")));
            return;
        }
        ActionResult result = entityCap.teleportEntity(uuid, worldName, x, y, z);
        if (result.success) {
            sendJson(exchange, 200, gson.toJson(JsonResponse.success(result)));
        } else {
            sendJson(exchange, 404, gson.toJson(JsonResponse.error("NOT_FOUND", result.message)));
        }
    }

    private void handleEntityModify(HttpExchange exchange, Map<String, Object> body) throws IOException {
        String uuid = getString(body, "uuid");
        String attribute = getString(body, "attribute");
        double value = getDouble(body, "value", 0);
        if (uuid == null || attribute == null) {
            sendJson(exchange, 400, gson.toJson(JsonResponse.error("BAD_REQUEST", "Missing uuid or attribute")));
            return;
        }
        ActionResult result = entityCap.modifyEntity(uuid, attribute, value);
        if (result.success) {
            sendJson(exchange, 200, gson.toJson(JsonResponse.success(result)));
        } else {
            sendJson(exchange, 400, gson.toJson(JsonResponse.error("ACTION_FAILED", result.message)));
        }
    }

    private void handleEntityTag(HttpExchange exchange, Map<String, Object> body) throws IOException {
        String target = getString(body, "target");
        String tag = getString(body, "tag");
        String op = getString(body, "op");
        if (target == null || tag == null || op == null) {
            sendJson(exchange, 400, gson.toJson(JsonResponse.error("BAD_REQUEST", "Missing target, tag or op")));
            return;
        }
        sendActionResult(exchange, entityCap.tag(target, tag, op));
    }

    private void handleEntityDamage(HttpExchange exchange, Map<String, Object> body) throws IOException {
        String target = getString(body, "target");
        double amount = getDouble(body, "amount", 0);
        String worldName = getString(body, "world");
        if (target == null) {
            sendJson(exchange, 400, gson.toJson(JsonResponse.error("BAD_REQUEST", "Missing target parameter")));
            return;
        }
        sendActionResult(exchange, entityCap.damage(target, amount, worldName));
    }

    // ── Phase 3: Player Actions ─────────────────────────────────

    private void handlePlayerTeleport(HttpExchange exchange, Map<String, Object> body, String name) throws IOException {
        name = URLDecoder.decode(name, StandardCharsets.UTF_8);
        String worldName = getString(body, "world");
        double x = getDouble(body, "x", 0);
        double y = getDouble(body, "y", 0);
        double z = getDouble(body, "z", 0);
        float yaw = (float) getDouble(body, "yaw", 0);
        float pitch = (float) getDouble(body, "pitch", 0);
        ActionResult result = playerCap.teleportPlayer(name, worldName, x, y, z, yaw, pitch);
        if (result.success) {
            sendJson(exchange, 200, gson.toJson(JsonResponse.success(result)));
        } else {
            sendJson(exchange, 404, gson.toJson(JsonResponse.error("NOT_FOUND", result.message)));
        }
    }

    private void handlePlayerMessage(HttpExchange exchange, Map<String, Object> body, String name) throws IOException {
        name = URLDecoder.decode(name, StandardCharsets.UTF_8);
        String message = getString(body, "message");
        if (message == null) {
            sendJson(exchange, 400, gson.toJson(JsonResponse.error("BAD_REQUEST", "Missing message parameter")));
            return;
        }
        ActionResult result = playerCap.sendMessage(name, message);
        if (result.success) {
            sendJson(exchange, 200, gson.toJson(JsonResponse.success(result)));
        } else {
            sendJson(exchange, 404, gson.toJson(JsonResponse.error("NOT_FOUND", result.message)));
        }
    }

    private void handlePlayerGive(HttpExchange exchange, Map<String, Object> body, String name) throws IOException {
        name = URLDecoder.decode(name, StandardCharsets.UTF_8);
        String item = getString(body, "item");
        int amount = getInt(body, "amount", 1);
        if (item == null) {
            sendJson(exchange, 400, gson.toJson(JsonResponse.error("BAD_REQUEST", "Missing item parameter")));
            return;
        }
        ActionResult result = playerCap.giveItem(name, item, amount);
        if (result.success) {
            sendJson(exchange, 200, gson.toJson(JsonResponse.success(result)));
        } else {
            sendJson(exchange, 400, gson.toJson(JsonResponse.error("ACTION_FAILED", result.message)));
        }
    }

    private void handlePlayerEffect(HttpExchange exchange, Map<String, Object> body, String name) throws IOException {
        name = URLDecoder.decode(name, StandardCharsets.UTF_8);
        String effect = getString(body, "effect");
        int duration = getInt(body, "duration", 30);
        int amplifier = getInt(body, "amplifier", 0);
        if (effect == null) {
            sendJson(exchange, 400, gson.toJson(JsonResponse.error("BAD_REQUEST", "Missing effect parameter")));
            return;
        }
        ActionResult result = playerCap.setEffect(name, effect, duration, amplifier);
        if (result.success) {
            sendJson(exchange, 200, gson.toJson(JsonResponse.success(result)));
        } else {
            sendJson(exchange, 400, gson.toJson(JsonResponse.error("ACTION_FAILED", result.message)));
        }
    }

    private void handlePlayerGamemode(HttpExchange exchange, Map<String, Object> body, String name) throws IOException {
        name = URLDecoder.decode(name, StandardCharsets.UTF_8);
        String mode = getString(body, "mode");
        if (mode == null) {
            sendJson(exchange, 400, gson.toJson(JsonResponse.error("BAD_REQUEST", "Missing mode parameter")));
            return;
        }
        sendActionResult(exchange, playerCap.setGamemode(name, mode));
    }

    private void handlePlayerXp(HttpExchange exchange, Map<String, Object> body, String name) throws IOException {
        name = URLDecoder.decode(name, StandardCharsets.UTF_8);
        int amount = getInt(body, "amount", 0);
        boolean levels = getBoolean(body, "levels", false);
        sendActionResult(exchange, playerCap.addXp(name, amount, levels));
    }

    // ── Phase 3: Command ────────────────────────────────────────

    private void handleCommand(HttpExchange exchange, Map<String, Object> body) throws IOException {
        String command = getString(body, "command");
        if (command == null) {
            sendJson(exchange, 400, gson.toJson(JsonResponse.error("BAD_REQUEST", "Missing command parameter")));
            return;
        }
        ActionResult result = commandCap.execute(command);
        if (result.success) {
            sendJson(exchange, 200, gson.toJson(JsonResponse.success(result)));
        } else {
            sendJson(exchange, 400, gson.toJson(JsonResponse.error("COMMAND_FAILED", result.message)));
        }
    }

    private void handleCommands(HttpExchange exchange, Map<String, Object> body) throws IOException {
        List<String> commands = getStringList(body, "commands");
        if (commands == null || commands.isEmpty()) {
            sendJson(exchange, 400, gson.toJson(JsonResponse.error("BAD_REQUEST", "Missing or empty commands parameter")));
            return;
        }
        BatchResult result = commandCap.executeBatch(commands);
        sendJson(exchange, 200, gson.toJson(JsonResponse.success(result)));
    }

    // ── Phase 3: NBT（结构化通用读写） ─────────────────────────

    private void handleNbtGet(HttpExchange exchange, Map<String, Object> body) throws IOException {
        String targetType = getString(body, "target_type");
        String target = getString(body, "target");
        String worldName = getString(body, "world");
        if (targetType == null || target == null) {
            sendJson(exchange, 400, gson.toJson(JsonResponse.error("BAD_REQUEST", "Missing target_type or target")));
            return;
        }
        Map<String, Object> result = nbtCap.get(targetType, target, worldName);
        if (result.containsKey("error")) {
            Object hint = result.get("hint");
            Object message = result.get("message");
            String detail = hint != null ? hint.toString() : (message != null ? message.toString() : "nbt get failed");
            sendJson(exchange, 400, gson.toJson(JsonResponse.error("ACTION_FAILED", detail, result)));
            return;
        }
        sendJson(exchange, 200, gson.toJson(JsonResponse.success(result)));
    }

    private void handleNbtMerge(HttpExchange exchange, Map<String, Object> body) throws IOException {
        String targetType = getString(body, "target_type");
        String target = getString(body, "target");
        String nbt = getNbtString(body);
        String worldName = getString(body, "world");
        if (targetType == null || target == null) {
            sendJson(exchange, 400, gson.toJson(JsonResponse.error("BAD_REQUEST", "Missing target_type or target")));
            return;
        }
        if (nbt == null) {
            sendJson(exchange, 400, gson.toJson(JsonResponse.error("BAD_REQUEST", "Missing nbt payload")));
            return;
        }
        ActionResult result = nbtCap.merge(targetType, target, nbt, worldName);
        if (result.success) {
            sendJson(exchange, 200, gson.toJson(JsonResponse.success(result)));
        } else {
            sendJson(exchange, 400, gson.toJson(JsonResponse.error("ACTION_FAILED", result.message)));
        }
    }

    /** nbt 载荷既接受 SNBT 字符串，也接受 JSON 对象/数组（内部序列化为 JSON 字符串）。 */
    private String getNbtString(Map<String, Object> body) {
        Object value = body.get("nbt");
        if (value == null) return null;
        if (value instanceof Map || value instanceof List) {
            return gson.toJson(value);
        }
        return value.toString();
    }

    // ── Phase 3: Scoreboard ─────────────────────────────────────

    private void handleScoreboardOp(HttpExchange exchange, Map<String, Object> body) throws IOException {
        String op = getString(body, "op");
        String objective = getString(body, "objective");
        String target = getString(body, "target");
        Integer value = getInteger(body, "value");
        String criteria = getString(body, "criteria");
        if (op == null) {
            sendJson(exchange, 400, gson.toJson(JsonResponse.error("BAD_REQUEST", "Missing op parameter")));
            return;
        }
        sendActionResult(exchange, scoreboardCap.op(op, objective, target, value, criteria));
    }

    // ── Phase 3: Structures ─────────────────────────────────────

    private void handleStructureSave(HttpExchange exchange, Map<String, Object> body) throws IOException {
        String name = getString(body, "name");
        String worldName = getString(body, "world");
        int x1 = getInt(body, "x1", 0);
        int y1 = getInt(body, "y1", 0);
        int z1 = getInt(body, "z1", 0);
        int x2 = getInt(body, "x2", 0);
        int y2 = getInt(body, "y2", 0);
        int z2 = getInt(body, "z2", 0);
        if (name == null) {
            sendJson(exchange, 400, gson.toJson(JsonResponse.error("BAD_REQUEST", "Missing name parameter")));
            return;
        }
        sendActionResult(exchange, structureCap.save(name, worldName, x1, y1, z1, x2, y2, z2));
    }

    private void handleStructureLoad(HttpExchange exchange, Map<String, Object> body) throws IOException {
        String name = getString(body, "name");
        String worldName = getString(body, "world");
        int x = getInt(body, "x", 0);
        int y = getInt(body, "y", 0);
        int z = getInt(body, "z", 0);
        if (name == null) {
            sendJson(exchange, 400, gson.toJson(JsonResponse.error("BAD_REQUEST", "Missing name parameter")));
            return;
        }
        sendActionResult(exchange, structureCap.load(name, worldName, x, y, z));
    }

    // ── Phase 3: Inventory (GET) ────────────────────────────────

    private void handleInventoryGet(HttpExchange exchange, String playerName) throws IOException {
        playerName = URLDecoder.decode(playerName, StandardCharsets.UTF_8);
        Map<String, Object> inventory = inventoryCap.getInventory(playerName);
        if (inventory.containsKey("error")) {
            sendJson(exchange, 404, gson.toJson(JsonResponse.error("NOT_FOUND", (String) inventory.get("error"))));
            return;
        }
        sendJson(exchange, 200, gson.toJson(JsonResponse.success(inventory)));
    }

    // ── Phase 3: Inventory (POST) ───────────────────────────────

    private void handleInventoryAdd(HttpExchange exchange, Map<String, Object> body, String playerName) throws IOException {
        playerName = URLDecoder.decode(playerName, StandardCharsets.UTF_8);
        String item = getString(body, "item");
        int amount = getInt(body, "amount", 1);
        int slot = getInt(body, "slot", -1);
        if (item == null) {
            sendJson(exchange, 400, gson.toJson(JsonResponse.error("BAD_REQUEST", "Missing item parameter")));
            return;
        }
        ActionResult result = inventoryCap.addItem(playerName, item, amount, slot);
        if (result.success) {
            sendJson(exchange, 200, gson.toJson(JsonResponse.success(result)));
        } else {
            sendJson(exchange, 400, gson.toJson(JsonResponse.error("ACTION_FAILED", result.message)));
        }
    }

    private void handleInventoryRemove(HttpExchange exchange, Map<String, Object> body, String playerName) throws IOException {
        playerName = URLDecoder.decode(playerName, StandardCharsets.UTF_8);
        String item = getString(body, "item");
        int amount = getInt(body, "amount", 1);
        int slot = getInt(body, "slot", -1);
        if (item == null) {
            sendJson(exchange, 400, gson.toJson(JsonResponse.error("BAD_REQUEST", "Missing item parameter")));
            return;
        }
        ActionResult result = inventoryCap.removeItem(playerName, item, amount, slot);
        if (result.success) {
            sendJson(exchange, 200, gson.toJson(JsonResponse.success(result)));
        } else {
            sendJson(exchange, 400, gson.toJson(JsonResponse.error("ACTION_FAILED", result.message)));
        }
    }

    private void handleInventoryReplaceItem(HttpExchange exchange, Map<String, Object> body, String playerName) throws IOException {
        playerName = URLDecoder.decode(playerName, StandardCharsets.UTF_8);
        int slot = getInt(body, "slot", -1);
        String item = getString(body, "item");
        int amount = getInt(body, "amount", 1);
        if (item == null) {
            sendJson(exchange, 400, gson.toJson(JsonResponse.error("BAD_REQUEST", "Missing item parameter")));
            return;
        }
        sendActionResult(exchange, inventoryCap.replaceItem(playerName, slot, item, amount));
    }

    // ── Reactive Rules ──────────────────────────────────────────

    private void handleReactiveList(HttpExchange exchange) throws IOException {
        List<Map<String, Object>> rules = reactiveCap.listAsMaps();
        sendJson(exchange, 200, gson.toJson(JsonResponse.success(rules)));
    }

    @SuppressWarnings("unchecked")
    private void handleReactiveRegister(HttpExchange exchange, Map<String, Object> body) throws IOException {
        String eventType = getString(body, "event_type");
        String actionType = getString(body, "action_type");
        Map<String, Object> condition = (Map<String, Object>) body.getOrDefault("condition", new HashMap<>());
        Map<String, Object> actionData = (Map<String, Object>) body.getOrDefault("action_data", new HashMap<>());

        if (eventType == null || actionType == null) {
            sendJson(exchange, 400, gson.toJson(JsonResponse.error("BAD_REQUEST",
                    "Missing event_type or action_type")));
            return;
        }

        ReactiveRule rule = reactiveCap.register(eventType, condition, actionType, actionData);
        sendJson(exchange, 201, gson.toJson(JsonResponse.success(reactiveCap.ruleToMap(rule))));
    }

    private void handleReactiveRemove(HttpExchange exchange, String ruleId) throws IOException {
        if (reactiveCap.remove(ruleId)) {
            sendJson(exchange, 200, gson.toJson(JsonResponse.success("Rule " + ruleId + " removed")));
        } else {
            sendJson(exchange, 404, gson.toJson(JsonResponse.error("NOT_FOUND", "Rule not found: " + ruleId)));
        }
    }

    // ── Helpers ─────────────────────────────────────────────────

    private double getTPS() {
        try {
            double[] tps = Bukkit.getTPS();
            if (tps.length > 0) {
                return Math.round(tps[0] * 100.0) / 100.0;
            }
        } catch (Exception ignored) {}
        return 20.0;
    }

    private Map<String, String> parseQuery(String rawQuery) {
        Map<String, String> result = new HashMap<>();
        if (rawQuery == null || rawQuery.isEmpty()) return result;

        for (String param : rawQuery.split("&")) {
            String[] pair = param.split("=", 2);
            try {
                String key = URLDecoder.decode(pair[0], StandardCharsets.UTF_8);
                String value = pair.length > 1 ? URLDecoder.decode(pair[1], StandardCharsets.UTF_8) : "";
                result.put(key, value);
            } catch (Exception ignored) {}
        }
        return result;
    }

    @SuppressWarnings("unchecked")
    private Map<String, Object> readBody(HttpExchange exchange) throws IOException {
        try {
            String bodyStr = new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
            if (bodyStr == null || bodyStr.trim().isEmpty()) {
                return Collections.emptyMap();
            }
            return gson.fromJson(bodyStr, Map.class);
        } catch (Exception e) {
            return Collections.emptyMap();
        }
    }

    private String getString(Map<String, Object> body, String key) {
        Object value = body.get(key);
        return value != null ? value.toString() : null;
    }

    @SuppressWarnings("unchecked")
    private List<String> getStringList(Map<String, Object> body, String key) {
        Object value = body.get(key);
        if (!(value instanceof List)) return null;
        List<String> result = new ArrayList<>();
        for (Object item : (List<Object>) value) {
            if (item != null) result.add(item.toString());
        }
        return result;
    }

    private int getInt(Map<String, Object> body, String key, int defaultValue) {
        Object value = body.get(key);
        if (value == null) return defaultValue;
        if (value instanceof Number) return ((Number) value).intValue();
        try {
            return Integer.parseInt(value.toString());
        } catch (NumberFormatException e) {
            return defaultValue;
        }
    }

    private double getDouble(Map<String, Object> body, String key, double defaultValue) {
        Object value = body.get(key);
        if (value == null) return defaultValue;
        if (value instanceof Number) return ((Number) value).doubleValue();
        try {
            return Double.parseDouble(value.toString());
        } catch (NumberFormatException e) {
            return defaultValue;
        }
    }

    private long getLong(Map<String, Object> body, String key, long defaultValue) {
        Object value = body.get(key);
        if (value == null) return defaultValue;
        if (value instanceof Number) return ((Number) value).longValue();
        try {
            return Long.parseLong(value.toString());
        } catch (NumberFormatException e) {
            return defaultValue;
        }
    }

    private boolean getBoolean(Map<String, Object> body, String key, boolean defaultValue) {
        Object value = body.get(key);
        if (value == null) return defaultValue;
        if (value instanceof Boolean) return (Boolean) value;
        return Boolean.parseBoolean(value.toString());
    }

    private Integer getInteger(Map<String, Object> body, String key) {
        Object value = body.get(key);
        if (value == null) return null;
        if (value instanceof Number) return ((Number) value).intValue();
        try {
            return Integer.parseInt(value.toString());
        } catch (NumberFormatException e) {
            return null;
        }
    }

    // ── M5-1: PluginRegistry ────────────────────────────────────

    private void handlePlugins(HttpExchange exchange) throws IOException {
        List<Map<String, Object>> plugins = pluginRegistry.listPlugins();
        Map<String, Object> data = new LinkedHashMap<>();
        data.put("plugins", plugins);
        // M5-2/M5-5:携带激活 adapter 的 capability 自描述(§13.2.2 / §13.5.1)。
        // Agent 侧据此动态注册 plugin 组工具;页面据此渲染 Adapter 区。
        Map<String, Object> adapters = new LinkedHashMap<>();
        for (PluginAdapter a : adapterRegistry.activeAdapters()) {
            adapters.put(a.targetPlugin(), a.capabilities());
        }
        data.put("adapters", adapters);
        sendJson(exchange, 200, gson.toJson(JsonResponse.success(data)));
    }

    /** Adapter 子路由读请求:未激活 404 → capability 未声明 404 → handleRead。 */
    private void handleAdapterRead(HttpExchange exchange, String name, String subPath,
                                   Map<String, String> query) throws IOException {
        PluginAdapter adapter = adapterRegistry.findActive(name);
        if (adapter == null) {
            JsonResponse resp = JsonResponse.error("NOT_FOUND",
                    "插件 " + name + " 无激活的适配器（未安装 / 未启用 / 无 adapter）");
            sendJson(exchange, 404, gson.toJson(resp));
            return;
        }
        AdapterRegistry.Match match = adapterRegistry.matchCapability(adapter, subPath);
        if (match == null) {
            JsonResponse resp = JsonResponse.error("NOT_FOUND",
                    "adapter " + name + " 未声明能力 " + subPath);
            sendJson(exchange, 404, gson.toJson(resp));
            return;
        }
        try {
            Map<String, String> mergedQuery = new LinkedHashMap<>(query);
            mergedQuery.putAll(match.pathParams);
            Object data = adapter.handleRead(subPath, mergedQuery);
            sendJson(exchange, 200, gson.toJson(JsonResponse.success(data)));
        } catch (AdapterException e) {
            sendJson(exchange, e.getStatus(),
                    gson.toJson(JsonResponse.error(e.getCode(), e.getMessage())));
        }
    }

    private void handlePluginSetEnabled(HttpExchange exchange, String name, boolean enable) throws IOException {
        ActionResult result = enable ? pluginRegistry.enable(name) : pluginRegistry.disable(name);
        sendActionResult(exchange, result);
    }

    /** 结构化写端点的统一响应：成功 200，失败 400（含 error_code 时透传）。 */
    private void sendActionResult(HttpExchange exchange, ActionResult result) throws IOException {
        if (result.success) {
            sendJson(exchange, 200, gson.toJson(JsonResponse.success(result)));
            return;
        }
        String code = "ACTION_FAILED";
        Object errorData = null;
        if (result.data != null && result.data.containsKey("error_code")) {
            code = result.data.get("error_code").toString();
            errorData = result.data;
        }
        sendJson(exchange, 400, gson.toJson(JsonResponse.error(code, result.message, errorData)));
    }

    private int parseInt(String value, int defaultValue) {
        try {
            return value != null ? Integer.parseInt(value) : defaultValue;
        } catch (NumberFormatException e) {
            return defaultValue;
        }
    }

    private double parseDouble(String value, double defaultValue) {
        try {
            return value != null ? Double.parseDouble(value) : defaultValue;
        } catch (NumberFormatException e) {
            return defaultValue;
        }
    }

    private void sendJson(HttpExchange exchange, int statusCode, String json) throws IOException {
        byte[] bytes = json.getBytes(StandardCharsets.UTF_8);
        exchange.sendResponseHeaders(statusCode, bytes.length);
        try (OutputStream os = exchange.getResponseBody()) {
            os.write(bytes);
        }
    }
}