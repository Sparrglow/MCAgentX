package com.agent.minecraft.communication;

import com.agent.minecraft.BridgePlugin;
import com.sun.net.httpserver.HttpExchange;

public class AuthFilter {

    private final BridgePlugin plugin;

    public AuthFilter(BridgePlugin plugin) {
        this.plugin = plugin;
    }

    public boolean check(HttpExchange exchange) {
        // If auth is disabled, allow all
        if (!plugin.isAuthEnabled()) {
            return true;
        }

        String clientIp = exchange.getRemoteAddress().getAddress().getHostAddress();

        // Check trusted IPs
        if (plugin.getTrustedIps().contains(clientIp)) {
            return true;
        }

        // Check Bearer token
        String authHeader = exchange.getRequestHeaders().getFirst("Authorization");
        if (authHeader == null || !authHeader.startsWith("Bearer ")) {
            return false;
        }

        String token = authHeader.substring(7).trim();
        return plugin.getAuthToken().equals(token);
    }
}