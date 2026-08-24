package com.agent.minecraft.communication;

import com.agent.minecraft.model.EventMessage;
import com.google.gson.Gson;

/**
 * Singleton broadcaster that receives events from listeners
 * and pushes them to all connected WebSocket clients.
 */
public class EventBroadcaster {

    private static final EventBroadcaster INSTANCE = new EventBroadcaster();

    private WebSocketServer wsServer;
    private final Gson gson;

    private EventBroadcaster() {
        this.gson = new Gson();
    }

    public static EventBroadcaster getInstance() {
        return INSTANCE;
    }

    public void setWebSocketServer(WebSocketServer server) {
        this.wsServer = server;
    }

    /**
     * Check if there are any connected clients.
     * Listeners should call this before building event data to avoid wasted work.
     */
    public boolean isConnected() {
        return wsServer != null && wsServer.hasConnections();
    }

    /**
     * Broadcast an event to all connected WebSocket clients.
     * Thread-safe: synchronized to handle AsyncPlayerChatEvent from off-thread.
     */
    public synchronized void broadcast(EventMessage event) {
        if (wsServer == null || !wsServer.hasConnections()) {
            return;
        }

        try {
            String json = gson.toJson(event);
            wsServer.broadcast(json);
        } catch (Exception ignored) {
            // Silently drop events if broadcast fails (e.g., client disconnected mid-broadcast)
        }
    }
}