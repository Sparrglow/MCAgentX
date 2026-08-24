package com.agent.minecraft.listener;

import com.agent.minecraft.communication.EventBroadcaster;
import com.agent.minecraft.model.EventMessage;
import org.bukkit.entity.LivingEntity;
import org.bukkit.entity.Player;
import org.bukkit.event.EventHandler;
import org.bukkit.event.Listener;
import org.bukkit.event.entity.CreatureSpawnEvent;
import org.bukkit.event.entity.EntityDamageEvent;
import org.bukkit.event.entity.EntityDeathEvent;
import org.bukkit.event.entity.EntityTargetEvent;

import java.util.HashMap;
import java.util.Map;

public class EntityEventListener implements Listener {

    private final EventBroadcaster broadcaster = EventBroadcaster.getInstance();

    @EventHandler(ignoreCancelled = true)
    public void onEntitySpawn(CreatureSpawnEvent event) {
        if (!broadcaster.isConnected()) return;
        if (!(event.getEntity() instanceof LivingEntity) || event.getEntity() instanceof Player) return;

        LivingEntity entity = event.getEntity();
        Map<String, Object> data = new HashMap<>();
        data.put("type", entity.getType().name());
        data.put("uuid", entity.getUniqueId().toString());
        data.put("name", entity.getName());
        data.put("world", entity.getWorld().getName());
        data.put("x", entity.getLocation().getX());
        data.put("y", entity.getLocation().getY());
        data.put("z", entity.getLocation().getZ());
        data.put("reason", event.getSpawnReason().name());

        broadcaster.broadcast(new EventMessage("entity_spawn", now(), data));
    }

    @EventHandler(ignoreCancelled = true)
    public void onEntityDeath(EntityDeathEvent event) {
        if (!broadcaster.isConnected()) return;
        if (event.getEntity() instanceof Player) return;

        LivingEntity entity = event.getEntity();
        Map<String, Object> data = new HashMap<>();
        data.put("type", entity.getType().name());
        data.put("uuid", entity.getUniqueId().toString());
        data.put("name", entity.getCustomName() != null ? entity.getCustomName() : entity.getName());
        data.put("world", entity.getWorld().getName());
        data.put("x", entity.getLocation().getX());
        data.put("y", entity.getLocation().getY());
        data.put("z", entity.getLocation().getZ());
        data.put("drops", event.getDrops().size());
        data.put("droppedExp", event.getDroppedExp());

        broadcaster.broadcast(new EventMessage("entity_death", now(), data));
    }

    @EventHandler(ignoreCancelled = true)
    public void onEntityDamage(EntityDamageEvent event) {
        if (!broadcaster.isConnected()) return;
        if (event.getEntity() instanceof Player) return;

        Map<String, Object> data = new HashMap<>();
        data.put("type", event.getEntity().getType().name());
        data.put("uuid", event.getEntity().getUniqueId().toString());
        data.put("world", event.getEntity().getWorld().getName());
        data.put("x", event.getEntity().getLocation().getX());
        data.put("y", event.getEntity().getLocation().getY());
        data.put("z", event.getEntity().getLocation().getZ());
        data.put("damage", event.getDamage());
        data.put("finalDamage", event.getFinalDamage());
        data.put("cause", event.getCause().name());

        broadcaster.broadcast(new EventMessage("entity_damage", now(), data));
    }

    @EventHandler(ignoreCancelled = true)
    public void onEntityTarget(EntityTargetEvent event) {
        if (!broadcaster.isConnected()) return;
        if (event.getEntity() instanceof Player) return;

        Map<String, Object> data = new HashMap<>();
        data.put("type", event.getEntity().getType().name());
        data.put("uuid", event.getEntity().getUniqueId().toString());
        data.put("world", event.getEntity().getWorld().getName());
        data.put("x", event.getEntity().getLocation().getX());
        data.put("y", event.getEntity().getLocation().getY());
        data.put("z", event.getEntity().getLocation().getZ());
        data.put("reason", event.getReason().name());

        if (event.getTarget() != null) {
            data.put("targetType", event.getTarget().getType().name());
            data.put("targetUuid", event.getTarget().getUniqueId().toString());
        } else {
            data.put("targetType", "none");
            data.put("targetUuid", null);
        }

        broadcaster.broadcast(new EventMessage("entity_target", now(), data));
    }

    private long now() {
        return System.currentTimeMillis() / 1000;
    }
}