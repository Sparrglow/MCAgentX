package com.agent.minecraft.listener;

import com.agent.minecraft.communication.EventBroadcaster;
import com.agent.minecraft.model.EventMessage;
import org.bukkit.entity.Player;
import org.bukkit.event.EventHandler;
import org.bukkit.event.Listener;
import org.bukkit.event.entity.EntityDamageEvent;
import org.bukkit.event.entity.PlayerDeathEvent;
import org.bukkit.event.player.*;

import java.util.HashMap;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;

public class PlayerEventListener implements Listener {

    private final EventBroadcaster broadcaster = EventBroadcaster.getInstance();

    // Throttle player move events to 500ms per player
    private final Map<UUID, Long> lastMoveBroadcast = new ConcurrentHashMap<>();
    private static final long MOVE_THROTTLE_MS = 500;

    @EventHandler(ignoreCancelled = true)
    public void onPlayerJoin(PlayerJoinEvent event) {
        if (!broadcaster.isConnected()) return;

        Player p = event.getPlayer();
        Map<String, Object> data = new HashMap<>();
        data.put("name", p.getName());
        data.put("uuid", p.getUniqueId().toString());
        data.put("world", p.getWorld().getName());
        data.put("x", p.getLocation().getX());
        data.put("y", p.getLocation().getY());
        data.put("z", p.getLocation().getZ());
        data.put("message", event.getJoinMessage());

        broadcaster.broadcast(new EventMessage("player_join", now(), data));
    }

    @EventHandler(ignoreCancelled = true)
    public void onPlayerQuit(PlayerQuitEvent event) {
        if (!broadcaster.isConnected()) return;

        Player p = event.getPlayer();
        Map<String, Object> data = new HashMap<>();
        data.put("name", p.getName());
        data.put("uuid", p.getUniqueId().toString());
        data.put("world", p.getWorld().getName());
        data.put("x", p.getLocation().getX());
        data.put("y", p.getLocation().getY());
        data.put("z", p.getLocation().getZ());
        data.put("message", event.getQuitMessage());

        broadcaster.broadcast(new EventMessage("player_quit", now(), data));

        // Clean up throttle map
        lastMoveBroadcast.remove(p.getUniqueId());
    }

    @EventHandler(ignoreCancelled = true)
    public void onPlayerChat(AsyncPlayerChatEvent event) {
        if (!broadcaster.isConnected()) return;

        Player p = event.getPlayer();
        Map<String, Object> data = new HashMap<>();
        data.put("name", p.getName());
        data.put("uuid", p.getUniqueId().toString());
        data.put("world", p.getWorld().getName());
        data.put("message", event.getMessage());
        data.put("format", event.getFormat());

        broadcaster.broadcast(new EventMessage("player_chat", now(), data));
    }

    @EventHandler(ignoreCancelled = true)
    public void onPlayerMove(PlayerMoveEvent event) {
        if (!broadcaster.isConnected()) return;

        // Only broadcast if the player changed block position (not just head rotation)
        if (event.getFrom().getBlockX() == event.getTo().getBlockX()
                && event.getFrom().getBlockY() == event.getTo().getBlockY()
                && event.getFrom().getBlockZ() == event.getTo().getBlockZ()) {
            return;
        }

        Player p = event.getPlayer();
        long now = System.currentTimeMillis();
        Long last = lastMoveBroadcast.get(p.getUniqueId());
        if (last != null && (now - last) < MOVE_THROTTLE_MS) {
            return;
        }
        lastMoveBroadcast.put(p.getUniqueId(), now);

        Map<String, Object> data = new HashMap<>();
        data.put("name", p.getName());
        data.put("uuid", p.getUniqueId().toString());
        data.put("world", p.getWorld().getName());
        data.put("fromX", event.getFrom().getX());
        data.put("fromY", event.getFrom().getY());
        data.put("fromZ", event.getFrom().getZ());
        data.put("toX", event.getTo().getX());
        data.put("toY", event.getTo().getY());
        data.put("toZ", event.getTo().getZ());

        broadcaster.broadcast(new EventMessage("player_move", now / 1000, data));
    }

    @EventHandler(ignoreCancelled = true)
    public void onPlayerDeath(PlayerDeathEvent event) {
        if (!broadcaster.isConnected()) return;

        Player p = event.getEntity();
        Map<String, Object> data = new HashMap<>();
        data.put("name", p.getName());
        data.put("uuid", p.getUniqueId().toString());
        data.put("world", p.getWorld().getName());
        data.put("x", p.getLocation().getX());
        data.put("y", p.getLocation().getY());
        data.put("z", p.getLocation().getZ());
        data.put("deathMessage", event.getDeathMessage());
        data.put("killer", p.getKiller() != null ? p.getKiller().getName() : null);

        broadcaster.broadcast(new EventMessage("player_death", now(), data));
    }

    @EventHandler(ignoreCancelled = true)
    public void onPlayerRespawn(PlayerRespawnEvent event) {
        if (!broadcaster.isConnected()) return;

        Player p = event.getPlayer();
        Map<String, Object> data = new HashMap<>();
        data.put("name", p.getName());
        data.put("uuid", p.getUniqueId().toString());
        data.put("world", event.getRespawnLocation().getWorld() != null
                ? event.getRespawnLocation().getWorld().getName() : p.getWorld().getName());
        data.put("x", event.getRespawnLocation().getX());
        data.put("y", event.getRespawnLocation().getY());
        data.put("z", event.getRespawnLocation().getZ());

        broadcaster.broadcast(new EventMessage("player_respawn", now(), data));
    }

    @EventHandler(ignoreCancelled = true)
    public void onPlayerDamage(EntityDamageEvent event) {
        if (!(event.getEntity() instanceof Player)) return;
        if (!broadcaster.isConnected()) return;

        Player p = (Player) event.getEntity();
        Map<String, Object> data = new HashMap<>();
        data.put("name", p.getName());
        data.put("uuid", p.getUniqueId().toString());
        data.put("world", p.getWorld().getName());
        data.put("x", p.getLocation().getX());
        data.put("y", p.getLocation().getY());
        data.put("z", p.getLocation().getZ());
        data.put("damage", event.getDamage());
        data.put("finalDamage", event.getFinalDamage());
        data.put("cause", event.getCause().name());

        broadcaster.broadcast(new EventMessage("player_damage", now(), data));
    }

    @EventHandler(ignoreCancelled = true)
    public void onPlayerLevelChange(PlayerLevelChangeEvent event) {
        if (!broadcaster.isConnected()) return;

        Player p = event.getPlayer();
        Map<String, Object> data = new HashMap<>();
        data.put("name", p.getName());
        data.put("uuid", p.getUniqueId().toString());
        data.put("oldLevel", event.getOldLevel());
        data.put("newLevel", event.getNewLevel());

        broadcaster.broadcast(new EventMessage("player_level_change", now(), data));
    }

    private long now() {
        return System.currentTimeMillis() / 1000;
    }
}