package com.agent.minecraft.communication;

import com.agent.minecraft.BridgePlugin;
import com.sun.net.httpserver.HttpServer;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.util.concurrent.Executors;
import java.util.logging.Level;

public class BridgeHttpServer {

    private final BridgePlugin plugin;
    private HttpServer server;
    private Router router;

    public BridgeHttpServer(BridgePlugin plugin) {
        this.plugin = plugin;
    }

    public void start() throws IOException {
        int port = plugin.getConfig().getInt("bridge.http.port", 8080);
        String host = plugin.getConfig().getString("bridge.http.host", "0.0.0.0");
        int backlog = plugin.getConfig().getInt("bridge.http.backlog", 10);

        InetSocketAddress address = new InetSocketAddress(host, port);
        server = HttpServer.create(address, backlog);

        newRouter();
        server.setExecutor(Executors.newFixedThreadPool(4));
        server.start();

        plugin.getLogger().info("HTTP server started on " + host + ":" + port);
    }

    private void newRouter() {
        router = new Router(plugin);
        server.createContext("/", router);
    }

    /** 供 BridgePlugin.onEnable 注入内置 adapter（M5-3 MultiWorldAdapter）。 */
    public Router getRouter() {
        return router;
    }

    public void stop() {
        if (server != null) {
            server.stop(0);
            plugin.getLogger().info("HTTP server stopped");
        }
    }
}