package com.agent.minecraft.communication;

import com.agent.minecraft.BridgePlugin;
import org.java_websocket.WebSocket;
import org.java_websocket.handshake.ClientHandshake;

import java.net.InetSocketAddress;
import java.net.URI;
import java.net.URISyntaxException;
import java.util.logging.Level;

/**
 * WebSocket server for real-time event broadcasting.
 * Authenticates clients via token in query parameter.
 */
public class WebSocketServer extends org.java_websocket.server.WebSocketServer {

    private final BridgePlugin plugin;

    public WebSocketServer(BridgePlugin plugin) {
        super(new InetSocketAddress(
                plugin.getConfig().getString("bridge.websocket.host", "0.0.0.0"),
                plugin.getConfig().getInt("bridge.websocket.port", 8081)
        ));
        this.plugin = plugin;
    }

    @Override
    public void onOpen(WebSocket conn, ClientHandshake handshake) {
        // Authenticate if enabled
        if (plugin.isAuthEnabled()) {
            String token = extractToken(handshake.getResourceDescriptor());
            if (token == null || !token.equals(plugin.getAuthToken())) {
                conn.close(4001, "Unauthorized");
                return;
            }
        }

        plugin.getLogger().info("WebSocket client connected: " + conn.getRemoteSocketAddress());
    }

    @Override
    public void onClose(WebSocket conn, int code, String reason, boolean remote) {
        plugin.getLogger().info("WebSocket client disconnected: " + conn.getRemoteSocketAddress()
                + " (code=" + code + ", reason=" + reason + ")");
    }

    @Override
    public void onMessage(WebSocket conn, String message) {
        // Server does not process incoming messages from clients.
        // This is a one-way broadcast channel (server → clients).
        plugin.getLogger().fine("Received message from client (ignored): " + message);
    }

    @Override
    public void onError(WebSocket conn, Exception ex) {
        plugin.getLogger().log(Level.WARNING, "WebSocket error", ex);
    }

    @Override
    public void onStart() {
        plugin.getLogger().info("WebSocket server started on port "
                + getPort());
    }

    /**
     * Check if there are any connected clients.
     */
    public boolean hasConnections() {
        return !getConnections().isEmpty();
    }

    /**
     * Extract token from the query parameter in the WebSocket URL.
     * Expected URL format: ws://host:port/?token=abc123
     */
    private String extractToken(String resourceDescriptor) {
        if (resourceDescriptor == null) return null;

        try {
            // The resource descriptor may be just the path+query
            URI uri = new URI("ws://localhost" + resourceDescriptor);
            String query = uri.getQuery();
            if (query == null) return null;

            for (String param : query.split("&")) {
                String[] pair = param.split("=", 2);
                if (pair.length == 2 && "token".equals(pair[0])) {
                    return pair[1];
                }
            }
        } catch (URISyntaxException ignored) {
            // Fallback: parse manually
            int queryIdx = resourceDescriptor.indexOf('?');
            if (queryIdx >= 0) {
                String query = resourceDescriptor.substring(queryIdx + 1);
                for (String param : query.split("&")) {
                    String[] pair = param.split("=", 2);
                    if (pair.length == 2 && "token".equals(pair[0])) {
                        return pair[1];
                    }
                }
            }
        }

        return null;
    }
}