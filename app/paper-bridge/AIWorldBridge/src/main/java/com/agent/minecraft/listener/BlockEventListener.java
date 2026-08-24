package com.agent.minecraft.listener;

import com.agent.minecraft.communication.EventBroadcaster;
import com.agent.minecraft.model.EventMessage;
import org.bukkit.event.EventHandler;
import org.bukkit.event.Listener;
import org.bukkit.event.block.BlockBreakEvent;
import org.bukkit.event.block.BlockBurnEvent;
import org.bukkit.event.block.BlockExplodeEvent;
import org.bukkit.event.block.BlockPlaceEvent;

import java.util.HashMap;
import java.util.Map;

public class BlockEventListener implements Listener {

    private final EventBroadcaster broadcaster = EventBroadcaster.getInstance();

    @EventHandler(ignoreCancelled = true)
    public void onBlockBreak(BlockBreakEvent event) {
        if (!broadcaster.isConnected()) return;

        Map<String, Object> data = new HashMap<>();
        data.put("player", event.getPlayer().getName());
        data.put("world", event.getBlock().getWorld().getName());
        data.put("x", event.getBlock().getX());
        data.put("y", event.getBlock().getY());
        data.put("z", event.getBlock().getZ());
        data.put("blockType", event.getBlock().getType().name());
        data.put("expToDrop", event.getExpToDrop());

        broadcaster.broadcast(new EventMessage("block_break", now(), data));
    }

    @EventHandler(ignoreCancelled = true)
    public void onBlockPlace(BlockPlaceEvent event) {
        if (!broadcaster.isConnected()) return;

        Map<String, Object> data = new HashMap<>();
        data.put("player", event.getPlayer().getName());
        data.put("world", event.getBlock().getWorld().getName());
        data.put("x", event.getBlock().getX());
        data.put("y", event.getBlock().getY());
        data.put("z", event.getBlock().getZ());
        data.put("blockType", event.getBlock().getType().name());
        data.put("blockAgainstType", event.getBlockAgainst() != null
                ? event.getBlockAgainst().getType().name() : "none");

        broadcaster.broadcast(new EventMessage("block_place", now(), data));
    }

    @EventHandler(ignoreCancelled = true)
    public void onBlockExplode(BlockExplodeEvent event) {
        if (!broadcaster.isConnected()) return;

        Map<String, Object> data = new HashMap<>();
        data.put("world", event.getBlock().getWorld().getName());
        data.put("x", event.getBlock().getX());
        data.put("y", event.getBlock().getY());
        data.put("z", event.getBlock().getZ());
        data.put("yield", event.getYield());
        data.put("blockCount", event.blockList().size());

        broadcaster.broadcast(new EventMessage("block_explode", now(), data));
    }

    @EventHandler(ignoreCancelled = true)
    public void onBlockBurn(BlockBurnEvent event) {
        if (!broadcaster.isConnected()) return;

        Map<String, Object> data = new HashMap<>();
        data.put("world", event.getBlock().getWorld().getName());
        data.put("x", event.getBlock().getX());
        data.put("y", event.getBlock().getY());
        data.put("z", event.getBlock().getZ());
        data.put("blockType", event.getBlock().getType().name());
        data.put("spreadingBlockType", event.getIgnitingBlock() != null
                ? event.getIgnitingBlock().getType().name() : "none");

        broadcaster.broadcast(new EventMessage("block_burn", now(), data));
    }

    private long now() {
        return System.currentTimeMillis() / 1000;
    }
}