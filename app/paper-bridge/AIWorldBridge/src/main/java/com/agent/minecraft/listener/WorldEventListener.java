package com.agent.minecraft.listener;

import com.agent.minecraft.communication.EventBroadcaster;
import com.agent.minecraft.model.EventMessage;
import org.bukkit.Bukkit;
import org.bukkit.World;
import org.bukkit.event.EventHandler;
import org.bukkit.event.Listener;
import org.bukkit.event.weather.WeatherChangeEvent;
import org.bukkit.plugin.java.JavaPlugin;

import java.util.HashMap;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;

public class WorldEventListener implements Listener {

    private final EventBroadcaster broadcaster = EventBroadcaster.getInstance();

    // Track last known time per world for time change detection
    private final Map<String, Long> worldTimes = new ConcurrentHashMap<>();
    private int schedulerTaskId = -1;

    @EventHandler(ignoreCancelled = true)
    public void onWeatherChange(WeatherChangeEvent event) {
        if (!broadcaster.isConnected()) return;

        Map<String, Object> data = new HashMap<>();
        data.put("world", event.getWorld().getName());
        data.put("toWeather", event.toWeatherState() ? "RAIN" : "CLEAR");
        data.put("fromWeather", event.getWorld().hasStorm() ? "RAIN" : "CLEAR");

        broadcaster.broadcast(new EventMessage("world_weather_change", now(), data));
    }

    /**
     * Start the scheduled task that detects time changes (e.g., night skip).
     * Must be called from BridgePlugin.onEnable().
     */
    public void startTimeWatcher(JavaPlugin plugin) {
        // Initialize world times
        for (World world : Bukkit.getWorlds()) {
            worldTimes.put(world.getName(), world.getTime());
        }

        schedulerTaskId = Bukkit.getScheduler().runTaskTimer(plugin, () -> {
            if (!broadcaster.isConnected()) return;

            for (World world : Bukkit.getWorlds()) {
                long currentTime = world.getTime();
                Long lastTime = worldTimes.get(world.getName());

                if (lastTime != null) {
                    long diff = Math.abs(currentTime - lastTime);
                    // Normal tick adds ~1 per tick. If difference > 20, time was skipped
                    if (diff > 20) {
                        Map<String, Object> data = new HashMap<>();
                        data.put("world", world.getName());
                        data.put("oldTime", lastTime);
                        data.put("newTime", currentTime);
                        data.put("skippedTicks", diff);

                        broadcaster.broadcast(new EventMessage("world_time_change", now(), data));
                    }
                }

                worldTimes.put(world.getName(), currentTime);
            }
        }, 20L, 20L).getTaskId(); // Run every 20 ticks (1 second)
    }

    /**
     * Stop the time watcher task. Must be called from BridgePlugin.onDisable().
     */
    public void stopTimeWatcher() {
        if (schedulerTaskId >= 0) {
            Bukkit.getScheduler().cancelTask(schedulerTaskId);
            schedulerTaskId = -1;
        }
    }

    private long now() {
        return System.currentTimeMillis() / 1000;
    }
}