package com.agent.minecraft.capability;

import com.agent.minecraft.communication.MainThreadHelper;
import com.agent.minecraft.model.ActionResult;
import com.agent.minecraft.model.WorldState;
import org.bukkit.Bukkit;
import org.bukkit.Difficulty;
import org.bukkit.Location;
import org.bukkit.Particle;
import org.bukkit.World;
import org.bukkit.GameRule;

import java.util.HashMap;
import java.util.Map;

public class WorldCapability {

    public WorldState getWorldState(String worldName) {
        return MainThreadHelper.callSync(() -> buildWorldState(worldName));
    }

    private WorldState buildWorldState(String worldName) {
        World world = resolveWorld(worldName);
        if (world == null) {
            return null;
        }

        WorldState state = new WorldState();
        state.name = world.getName();
        state.dimension = world.getEnvironment().name();
        state.time = world.getTime();
        state.fullTime = world.getFullTime();
        state.isThundering = world.isThundering();
        state.hasStorm = world.hasStorm();
        state.weather = world.isThundering() ? "THUNDER" : (world.hasStorm() ? "RAIN" : "CLEAR");
        state.difficulty = world.getDifficulty().name();
        state.seed = world.getSeed();
        state.maxHeight = world.getMaxHeight();
        state.seaLevel = world.getSeaLevel();
        state.gameMode = Bukkit.getDefaultGameMode().name();
        state.playerCount = world.getPlayerCount();
        state.entityCount = world.getEntities().size();
        state.loadedChunks = world.getLoadedChunks().length;

        state.gameRules = new HashMap<>();
        for (GameRule<?> rule : GameRule.values()) {
            try {
                Object value = world.getGameRuleValue(rule);
                if (value != null) {
                    state.gameRules.put(rule.getName(), value.toString());
                }
            } catch (Exception ignored) {}
        }

        return state;
    }

    // ── 结构化写端点（Phase 3） ─────────────────────────────────

    public ActionResult setTime(String worldName, long time) {
        return MainThreadHelper.callSync(() -> {
            World world = resolveWorld(worldName);
            if (world == null) return new ActionResult(false, "World not found: " + worldName);

            long before = world.getTime();
            world.setTime(time);
            long after = world.getTime();

            boolean achieved = after == time;
            return ActionResult.write(achieved, "Set time to " + time, achieved, before, after, after - before);
        });
    }

    public ActionResult setWeather(String worldName, String weather) {
        return MainThreadHelper.callSync(() -> {
            World world = resolveWorld(worldName);
            if (world == null) return new ActionResult(false, "World not found: " + worldName);

            String before = currentWeather(world);
            boolean applied;
            switch (weather.toUpperCase()) {
                case "CLEAR":
                    world.setStorm(false);
                    world.setThundering(false);
                    applied = true;
                    break;
                case "RAIN":
                    world.setStorm(true);
                    world.setThundering(false);
                    applied = true;
                    break;
                case "THUNDER":
                    world.setStorm(true);
                    world.setThundering(true);
                    applied = true;
                    break;
                default:
                    return new ActionResult(false, "Unknown weather: " + weather);
            }
            String after = currentWeather(world);

            return ActionResult.write(applied, "Set weather to " + weather, applied, before, after, null);
        });
    }

    @SuppressWarnings("unchecked")
    public ActionResult setGameRule(String worldName, String rule, String value) {
        return MainThreadHelper.callSync(() -> {
            World world = resolveWorld(worldName);
            if (world == null) return new ActionResult(false, "World not found: " + worldName);

            GameRule<?> gameRule = GameRule.getByName(rule);
            if (gameRule == null) return new ActionResult(false, "Unknown gamerule: " + rule);

            Object before = world.getGameRuleValue(gameRule);
            try {
                if (value.equalsIgnoreCase("true") || value.equalsIgnoreCase("false")) {
                    world.setGameRule((GameRule<Boolean>) gameRule, Boolean.parseBoolean(value));
                } else {
                    try {
                        world.setGameRule((GameRule<Integer>) gameRule, Integer.parseInt(value));
                    } catch (NumberFormatException e) {
                        world.setGameRule((GameRule<String>) gameRule, value);
                    }
                }
            } catch (Exception e) {
                return new ActionResult(false, "Failed to set gamerule " + rule + ": " + e.getMessage());
            }
            Object after = world.getGameRuleValue(gameRule);

            return ActionResult.write(true, "Set gamerule " + rule + " to " + value,
                    true, before, after, null);
        });
    }

    public ActionResult particle(String worldName, String type,
                                 double x, double y, double z,
                                 int count, double offset, double speed) {
        return MainThreadHelper.callSync(() -> {
            World world = resolveWorld(worldName);
            if (world == null) return new ActionResult(false, "World not found: " + worldName);

            Particle particle = EnumValidator.particle(type);
            double os = Math.max(0, offset);
            double sp = Math.max(0, speed);
            int c = Math.max(0, count);
            world.spawnParticle(particle, new Location(world, x, y, z), c, os, os, os, sp);

            return ActionResult.write(true, "Spawned particle " + particle.name(),
                    true, null, null, null);
        });
    }

    public ActionResult setDifficulty(String worldName, String difficulty) {
        return MainThreadHelper.callSync(() -> {
            World world = resolveWorld(worldName);
            if (world == null) return new ActionResult(false, "World not found: " + worldName);

            Difficulty value = EnumValidator.difficulty(difficulty);
            String before = world.getDifficulty().name();
            world.setDifficulty(value);
            String after = world.getDifficulty().name();

            boolean achieved = after.equals(value.name());
            return ActionResult.write(achieved, "Set difficulty to " + after, achieved, before, after, null);
        });
    }

    // ── 内部工具 ─────────────────────────────────────────────────

    private World resolveWorld(String worldName) {
        if (worldName != null && !worldName.isEmpty()) {
            return Bukkit.getWorld(worldName);
        }
        return Bukkit.getWorlds().get(0);
    }

    private String currentWeather(World world) {
        return world.isThundering() ? "THUNDER" : (world.hasStorm() ? "RAIN" : "CLEAR");
    }
}