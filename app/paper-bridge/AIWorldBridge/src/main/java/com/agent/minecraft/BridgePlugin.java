package com.agent.minecraft;

import com.agent.minecraft.communication.*;
import com.agent.minecraft.event.ReactiveCapability;
import com.agent.minecraft.event.ReactiveEventListener;
import com.agent.minecraft.integrations.adapters.MultiWorldAdapter;
import com.agent.minecraft.listener.*;
import com.google.gson.Gson;
import com.google.gson.GsonBuilder;
import org.bukkit.plugin.java.JavaPlugin;

import java.security.SecureRandom;
import java.util.Arrays;
import java.util.List;
import java.util.logging.Level;

public class BridgePlugin extends JavaPlugin {

    private BridgeHttpServer httpServer;
    private WebSocketServer wsServer;
    private WorldEventListener worldEventListener;
    private ReactiveCapability reactiveCap;
    private Gson gson;
    private String authToken;
    private List<String> trustedIps;

    @Override
    public void onEnable() {
        saveDefaultConfig();
        loadConfig();
        MainThreadHelper.init(this);
        this.reactiveCap = new ReactiveCapability(this);
        this.gson = new GsonBuilder().setPrettyPrinting().create();
        this.httpServer = new BridgeHttpServer(this);

        try {
            httpServer.start();
            // M5-3:注入 MultiWorldAdapter 样板。router 在 start() 中创建,
            // 激活条件 = 目标插件已装且启用(AdapterRegistry.findActive)。
            httpServer.getRouter().getAdapterRegistry().register(new MultiWorldAdapter());
            getLogger().info("AIWorldBridge enabled - HTTP server on port "
                    + getConfig().getInt("bridge.http.port"));
        } catch (Exception e) {
            getLogger().log(Level.SEVERE, "Failed to start HTTP server", e);
            getServer().getPluginManager().disablePlugin(this);
            return;
        }

        // ── Phase 4: Event System ──────────────────────────────

        if (getConfig().getBoolean("bridge.websocket.enabled", false)) {
            try {
                startEventSystem();
                getLogger().info("Event system enabled - WebSocket on port "
                        + getConfig().getInt("bridge.websocket.port"));
            } catch (Exception e) {
                getLogger().log(Level.WARNING, "Failed to start event system", e);
            }
        } else {
            getLogger().info("Event system disabled (bridge.websocket.enabled=false)");
        }
    }

    @Override
    public void onDisable() {
        if (httpServer != null) {
            httpServer.stop();
        }

        // Stop event system
        if (wsServer != null) {
            try {
                wsServer.stop(500);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
        }
        if (worldEventListener != null) {
            worldEventListener.stopTimeWatcher();
        }

        getLogger().info("AIWorldBridge disabled");
    }

    private void startEventSystem() throws Exception {
        // Create WebSocket server
        wsServer = new WebSocketServer(this);
        wsServer.start();

        // Wire EventBroadcaster
        EventBroadcaster broadcaster = EventBroadcaster.getInstance();
        broadcaster.setWebSocketServer(wsServer);

        // Register event listeners
        getServer().getPluginManager().registerEvents(new PlayerEventListener(), this);
        getServer().getPluginManager().registerEvents(new EntityEventListener(), this);
        getServer().getPluginManager().registerEvents(new BlockEventListener(), this);

        worldEventListener = new WorldEventListener();
        getServer().getPluginManager().registerEvents(worldEventListener, this);
        worldEventListener.startTimeWatcher(this);

        // Register reactive event listener (event → action rules)
        getServer().getPluginManager().registerEvents(
                new ReactiveEventListener(reactiveCap), this);
    }

    private void loadConfig() {
        String token = getConfig().getString("bridge.auth.token");
        if (token == null || token.isEmpty()) {
            token = generateToken();
            getConfig().set("bridge.auth.token", token);
            saveConfig();
            getLogger().info("Generated new auth token: " + token);
        }
        this.authToken = token;

        String trustedIpsStr = getConfig().getString("bridge.auth.trusted_ips", "127.0.0.1,::1,0:0:0:0:0:0:0:1");
        this.trustedIps = Arrays.asList(trustedIpsStr.split(","));
    }

    private String generateToken() {
        SecureRandom random = new SecureRandom();
        byte[] bytes = new byte[16];
        random.nextBytes(bytes);
        StringBuilder sb = new StringBuilder();
        for (byte b : bytes) {
            sb.append(String.format("%02x", b));
        }
        return sb.toString();
    }

    public Gson getGson() {
        return gson;
    }

    public String getAuthToken() {
        return authToken;
    }

    public ReactiveCapability getReactiveCapability() {
        return reactiveCap;
    }

    public List<String> getTrustedIps() {
        return trustedIps;
    }

    public boolean isAuthEnabled() {
        return getConfig().getBoolean("bridge.auth.enabled", true);
    }
}