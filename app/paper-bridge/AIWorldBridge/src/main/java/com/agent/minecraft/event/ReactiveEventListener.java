package com.agent.minecraft.event;

import org.bukkit.Location;
import org.bukkit.entity.*;
import org.bukkit.event.EventHandler;
import org.bukkit.event.Listener;
import org.bukkit.event.block.BlockBreakEvent;
import org.bukkit.event.block.BlockPlaceEvent;
import org.bukkit.event.entity.EntityDamageByEntityEvent;
import org.bukkit.event.entity.EntityDamageEvent;
import org.bukkit.event.entity.ProjectileHitEvent;
import org.bukkit.event.entity.ProjectileLaunchEvent;
import org.bukkit.event.player.PlayerJoinEvent;
import org.bukkit.event.player.PlayerMoveEvent;
import org.bukkit.event.player.PlayerQuitEvent;
import org.bukkit.projectiles.ProjectileSource;

import java.util.*;

/**
 * Listens to Bukkit events and checks if any registered ReactiveRules match.
 * When a match is found, executes the action via ReactiveCapability.
 */
public class ReactiveEventListener implements Listener {

    private final ReactiveCapability capability;

    public ReactiveEventListener(ReactiveCapability capability) {
        this.capability = capability;
    }

    // ── Projectile Events ────────────────────────────────────────

    @EventHandler
    public void onProjectileHit(ProjectileHitEvent event) {
        for (ReactiveRule rule : capability.getByEvent("projectile_hit")) {
            Projectile proj = event.getEntity();
            if (!rule.matchesCondition("projectile_type", proj.getType().name())) continue;

            Map<String, Object> ctx = new HashMap<>();
            Location loc = proj.getLocation();
            ctx.put("x", loc.getX());
            ctx.put("y", loc.getY());
            ctx.put("z", loc.getZ());
            ctx.put("world", loc.getWorld().getName());
            ctx.put("projectile_type", proj.getType().name());

            if (event.getHitEntity() != null) {
                Entity hit = event.getHitEntity();
                ctx.put("target", hit.getName() != null ? hit.getName() : hit.getType().name());
                ctx.put("target_x", hit.getLocation().getX());
                ctx.put("target_y", hit.getLocation().getY());
                ctx.put("target_z", hit.getLocation().getZ());
            } else if (event.getHitBlock() != null) {
                ctx.put("target", event.getHitBlock().getType().name());
                ctx.put("target_x", event.getHitBlock().getX());
                ctx.put("target_y", event.getHitBlock().getY());
                ctx.put("target_z", event.getHitBlock().getZ());
            }

            capability.executeAction(rule, ctx);
        }
    }

    @EventHandler
    public void onProjectileLaunch(ProjectileLaunchEvent event) {
        for (ReactiveRule rule : capability.getByEvent("projectile_launch")) {
            Projectile proj = event.getEntity();
            if (!rule.matchesCondition("projectile_type", proj.getType().name())) continue;

            Map<String, Object> ctx = new HashMap<>();
            Location loc = proj.getLocation();
            ctx.put("x", loc.getX());
            ctx.put("y", loc.getY());
            ctx.put("z", loc.getZ());
            ctx.put("world", loc.getWorld().getName());
            ctx.put("projectile_type", proj.getType().name());

            // Use shooter location for effects
            ProjectileSource shooter = proj.getShooter();
            if (shooter instanceof LivingEntity) {
                Location shooterLoc = ((LivingEntity) shooter).getEyeLocation();
                ctx.put("shooter_x", shooterLoc.getX());
                ctx.put("shooter_y", shooterLoc.getY());
                ctx.put("shooter_z", shooterLoc.getZ());
                ctx.put("shooter", shooter instanceof Player
                        ? ((Player) shooter).getName()
                        : ((LivingEntity) shooter).getType().name());
            }

            capability.executeAction(rule, ctx);
        }
    }

    // ── Entity Damage Events ─────────────────────────────────────

    @EventHandler
    public void onEntityDamageByEntity(EntityDamageByEntityEvent event) {
        for (ReactiveRule rule : capability.getByEvent("entity_damage_by_entity")) {
            Entity damager = event.getDamager();
            Entity victim = event.getEntity();

            if (!rule.matchesCondition("damager_type", damager.getType().name())) continue;
            if (!rule.matchesCondition("victim_type", victim.getType().name())) continue;

            Map<String, Object> ctx = new HashMap<>();
            Location loc = victim.getLocation();
            ctx.put("x", loc.getX());
            ctx.put("y", loc.getY());
            ctx.put("z", loc.getZ());
            ctx.put("world", loc.getWorld().getName());
            ctx.put("damager", damager.getName() != null ? damager.getName() : damager.getType().name());
            ctx.put("damager_type", damager.getType().name());
            ctx.put("victim", victim.getName() != null ? victim.getName() : victim.getType().name());
            ctx.put("victim_type", victim.getType().name());
            ctx.put("damage", event.getDamage());

            capability.executeAction(rule, ctx);
        }
    }

    @EventHandler
    public void onEntityDamage(EntityDamageEvent event) {
        for (ReactiveRule rule : capability.getByEvent("entity_damage")) {
            Entity entity = event.getEntity();
            if (!rule.matchesCondition("entity_type", entity.getType().name())) continue;

            Map<String, Object> ctx = new HashMap<>();
            Location loc = entity.getLocation();
            ctx.put("x", loc.getX());
            ctx.put("y", loc.getY());
            ctx.put("z", loc.getZ());
            ctx.put("world", loc.getWorld().getName());
            ctx.put("entity", entity.getName() != null ? entity.getName() : entity.getType().name());
            ctx.put("entity_type", entity.getType().name());
            ctx.put("damage", event.getDamage());
            ctx.put("cause", event.getCause().name());

            capability.executeAction(rule, ctx);
        }
    }

    // ── Player Events ────────────────────────────────────────────

    @EventHandler
    public void onPlayerJoin(PlayerJoinEvent event) {
        for (ReactiveRule rule : capability.getByEvent("player_join")) {
            Player player = event.getPlayer();
            if (!rule.matchesCondition("player", player.getName())) continue;

            Map<String, Object> ctx = new HashMap<>();
            Location loc = player.getLocation();
            ctx.put("x", loc.getX());
            ctx.put("y", loc.getY());
            ctx.put("z", loc.getZ());
            ctx.put("world", loc.getWorld().getName());
            ctx.put("player", player.getName());

            capability.executeAction(rule, ctx);
        }
    }

    @EventHandler
    public void onPlayerQuit(PlayerQuitEvent event) {
        for (ReactiveRule rule : capability.getByEvent("player_quit")) {
            Player player = event.getPlayer();
            if (!rule.matchesCondition("player", player.getName())) continue;

            Map<String, Object> ctx = new HashMap<>();
            Location loc = player.getLocation();
            ctx.put("x", loc.getX());
            ctx.put("y", loc.getY());
            ctx.put("z", loc.getZ());
            ctx.put("world", loc.getWorld().getName());
            ctx.put("player", player.getName());

            capability.executeAction(rule, ctx);
        }
    }

    // ── Block Events ─────────────────────────────────────────────

    @EventHandler
    public void onBlockBreak(BlockBreakEvent event) {
        for (ReactiveRule rule : capability.getByEvent("block_break")) {
            if (!rule.matchesCondition("block_type", event.getBlock().getType().name())) continue;
            if (!rule.matchesCondition("player", event.getPlayer().getName())) continue;

            Map<String, Object> ctx = new HashMap<>();
            ctx.put("x", event.getBlock().getX());
            ctx.put("y", event.getBlock().getY());
            ctx.put("z", event.getBlock().getZ());
            ctx.put("world", event.getBlock().getWorld().getName());
            ctx.put("player", event.getPlayer().getName());
            ctx.put("block_type", event.getBlock().getType().name());

            capability.executeAction(rule, ctx);
        }
    }

    @EventHandler
    public void onBlockPlace(BlockPlaceEvent event) {
        for (ReactiveRule rule : capability.getByEvent("block_place")) {
            if (!rule.matchesCondition("block_type", event.getBlock().getType().name())) continue;
            if (!rule.matchesCondition("player", event.getPlayer().getName())) continue;

            Map<String, Object> ctx = new HashMap<>();
            ctx.put("x", event.getBlock().getX());
            ctx.put("y", event.getBlock().getY());
            ctx.put("z", event.getBlock().getZ());
            ctx.put("world", event.getBlock().getWorld().getName());
            ctx.put("player", event.getPlayer().getName());
            ctx.put("block_type", event.getBlock().getType().name());

            capability.executeAction(rule, ctx);
        }
    }
}