package com.agent.minecraft.capability;

import com.agent.minecraft.communication.MainThreadHelper;
import com.agent.minecraft.model.ActionResult;
import com.agent.minecraft.model.PlayerState;
import com.agent.minecraft.model.TouchedObject;
import org.bukkit.Bukkit;
import org.bukkit.GameMode;
import org.bukkit.Location;
import org.bukkit.Material;
import org.bukkit.OfflinePlayer;
import org.bukkit.World;
import org.bukkit.entity.Player;
import org.bukkit.inventory.ItemStack;
import org.bukkit.inventory.PlayerInventory;
import org.bukkit.potion.PotionEffect;
import org.bukkit.potion.PotionEffectType;

import java.util.*;
import java.util.stream.Collectors;

public class PlayerCapability {

    public List<PlayerState> getAllPlayers() {
        return MainThreadHelper.callSync(() ->
            Bukkit.getOnlinePlayers().stream()
                    .map(this::getPlayerState)
                    .collect(Collectors.toList())
        );
    }

    public PlayerState getPlayer(String name) {
        return MainThreadHelper.callSync(() -> {
            Player player = Bukkit.getPlayer(name);
            if (player != null && player.isOnline()) {
                return getPlayerState(player);
            }

            OfflinePlayer offline = Bukkit.getOfflinePlayer(name);
            if (offline != null && offline.hasPlayedBefore()) {
                return getOfflinePlayerState(offline);
            }

            return null;
        });
    }

    private PlayerState getPlayerState(Player player) {
        PlayerState state = new PlayerState();
        state.name = player.getName();
        state.uuid = player.getUniqueId().toString();
        state.displayName = player.getDisplayName();
        state.health = player.getHealth();
        state.maxHealth = player.getMaxHealth();
        state.foodLevel = player.getFoodLevel();
        state.saturation = player.getSaturation();
        state.level = player.getLevel();
        state.experience = player.getExp();
        state.gameMode = player.getGameMode().name();
        state.world = player.getWorld().getName();
        state.x = player.getLocation().getX();
        state.y = player.getLocation().getY();
        state.z = player.getLocation().getZ();
        state.yaw = player.getLocation().getYaw();
        state.pitch = player.getLocation().getPitch();
        state.isSneaking = player.isSneaking();
        state.isSprinting = player.isSprinting();
        state.isFlying = player.isFlying();
        state.isOnline = true;
        state.address = player.getAddress() != null ? player.getAddress().getAddress().getHostAddress() : "unknown";
        state.lastPlayed = player.getLastPlayed();

        // Equipment
        state.equipment = new HashMap<>();
        PlayerInventory inv = player.getInventory();
        if (inv.getHelmet() != null) state.equipment.put("helmet", itemToMap(inv.getHelmet()));
        if (inv.getChestplate() != null) state.equipment.put("chestplate", itemToMap(inv.getChestplate()));
        if (inv.getLeggings() != null) state.equipment.put("leggings", itemToMap(inv.getLeggings()));
        if (inv.getBoots() != null) state.equipment.put("boots", itemToMap(inv.getBoots()));
        if (inv.getItemInMainHand() != null) state.equipment.put("main_hand", itemToMap(inv.getItemInMainHand()));
        if (inv.getItemInOffHand() != null) state.equipment.put("off_hand", itemToMap(inv.getItemInOffHand()));

        state.inventorySize = Arrays.stream(inv.getContents()).filter(Objects::nonNull).toArray().length;

        return state;
    }

    private PlayerState getOfflinePlayerState(OfflinePlayer offline) {
        PlayerState state = new PlayerState();
        state.name = offline.getName();
        state.uuid = offline.getUniqueId().toString();
        state.isOnline = false;
        state.lastPlayed = offline.getLastPlayed();
        return state;
    }

    // ── 结构化写端点（Phase 3） ─────────────────────────────────

    public ActionResult teleportPlayer(String name, String worldName,
                                       double x, double y, double z, float yaw, float pitch) {
        return MainThreadHelper.callSync(() -> {
            Player player = Bukkit.getPlayer(name);
            if (player == null || !player.isOnline()) {
                return new ActionResult(false, "Player not found or offline: " + name);
            }

            World targetWorld;
            if (worldName != null && !worldName.isEmpty()) {
                targetWorld = Bukkit.getWorld(worldName);
            } else {
                targetWorld = player.getWorld();
            }

            if (targetWorld == null) {
                return new ActionResult(false, "World not found: " + worldName);
            }

            Map<String, Object> before = locationMap(player.getLocation());
            Location loc = new Location(targetWorld, x, y, z, yaw, pitch);
            player.teleport(loc);
            Map<String, Object> after = locationMap(player.getLocation());

            boolean achieved = player.getWorld().equals(targetWorld)
                    && player.getLocation().getX() == x
                    && player.getLocation().getY() == y
                    && player.getLocation().getZ() == z;
            Map<String, Object> snapshot = new LinkedHashMap<>();
            snapshot.put("name", name);
            snapshot.put("x", Math.round(x * 10.0) / 10.0);
            snapshot.put("y", Math.round(y * 10.0) / 10.0);
            snapshot.put("z", Math.round(z * 10.0) / 10.0);
            TouchedObject touched = new TouchedObject("player", name,
                    TouchedObject.STATUS_MODIFIED, snapshot);
            return ActionResult.write(achieved, "Teleported " + name + " to "
                            + String.format("%.1f,%.1f,%.1f", x, y, z), achieved, before, after, null,
                    Collections.singletonList(touched));
        });
    }

    public ActionResult sendMessage(String name, String message) {
        return MainThreadHelper.callSync(() -> {
            Player player = Bukkit.getPlayer(name);
            if (player == null || !player.isOnline()) {
                return new ActionResult(false, "Player not found or offline: " + name);
            }

            player.sendMessage(message);
            return new ActionResult(true, "Message sent to " + name);
        });
    }

    public ActionResult giveItem(String name, String itemType, int amount) {
        return MainThreadHelper.callSync(() -> {
            Player player = Bukkit.getPlayer(name);
            if (player == null || !player.isOnline()) {
                return new ActionResult(false, "Player not found or offline: " + name);
            }

            Material material = EnumValidator.material(itemType);

            int safeAmount = Math.max(1, Math.min(amount, 64));
            ItemStack item = new ItemStack(material, safeAmount);
            Map<Integer, ItemStack> overflow = player.getInventory().addItem(item);

            Map<String, Object> after = new LinkedHashMap<>();
            after.put("item", material.name());
            after.put("amount", safeAmount);

            boolean achieved = overflow.isEmpty();
            // 背包写操作登记 inventory 对象（与 condition 的 object_state kind=inventory 契约对齐）
            Map<String, Object> snapshot = new LinkedHashMap<>();
            snapshot.put("player", name);
            snapshot.put("item", material.name());
            snapshot.put("amount", safeAmount);
            TouchedObject touched = new TouchedObject("inventory", name,
                    TouchedObject.STATUS_MODIFIED, snapshot);
            return ActionResult.write(achieved, achieved
                            ? "Gave " + safeAmount + " " + material.name() + " to " + name
                            : "Inventory full, could not give all items",
                    achieved, null, after, safeAmount, Collections.singletonList(touched));
        });
    }

    public ActionResult setEffect(String name, String effectType, int duration, int amplifier) {
        return MainThreadHelper.callSync(() -> {
            Player player = Bukkit.getPlayer(name);
            if (player == null || !player.isOnline()) {
                return new ActionResult(false, "Player not found or offline: " + name);
            }

            PotionEffectType type = PotionEffectType.getByName(effectType.toUpperCase());
            if (type == null) {
                return new ActionResult(false, "Unknown effect type: " + effectType);
            }

            int ticks = duration * 20;
            boolean hadEffect = player.hasPotionEffect(type);
            PotionEffect effect = new PotionEffect(type, ticks, amplifier, true, true);
            player.addPotionEffect(effect);

            Map<String, Object> after = new LinkedHashMap<>();
            after.put("effect", type.getName());
            after.put("duration", duration);
            after.put("amplifier", amplifier);

            Map<String, Object> snapshot = new LinkedHashMap<>();
            snapshot.put("name", name);
            snapshot.put("effect", type.getName());
            TouchedObject touched = new TouchedObject("player", name,
                    TouchedObject.STATUS_MODIFIED, snapshot);
            return ActionResult.write(true, "Applied " + effectType
                            + " (amplifier=" + amplifier + ", duration=" + duration + "s) to " + name,
                    true, hadEffect, after, null, Collections.singletonList(touched));
        });
    }

    public ActionResult setGamemode(String name, String mode) {
        return MainThreadHelper.callSync(() -> {
            Player player = Bukkit.getPlayer(name);
            if (player == null || !player.isOnline()) {
                return new ActionResult(false, "Player not found or offline: " + name);
            }

            GameMode gameMode = EnumValidator.gameMode(mode);
            String before = player.getGameMode().name();
            player.setGameMode(gameMode);
            String after = player.getGameMode().name();

            boolean achieved = after.equals(gameMode.name());
            Map<String, Object> snapshot = new LinkedHashMap<>();
            snapshot.put("name", name);
            snapshot.put("gamemode", after);
            TouchedObject touched = new TouchedObject("player", name,
                    TouchedObject.STATUS_MODIFIED, snapshot);
            return ActionResult.write(achieved, "Set gamemode of " + name + " to " + after,
                    achieved, before, after, null, Collections.singletonList(touched));
        });
    }

    public ActionResult addXp(String name, int amount, boolean levels) {
        return MainThreadHelper.callSync(() -> {
            Player player = Bukkit.getPlayer(name);
            if (player == null || !player.isOnline()) {
                return new ActionResult(false, "Player not found or offline: " + name);
            }

            int before = player.getTotalExperience();
            if (levels) {
                player.giveExpLevels(amount);
            } else {
                player.giveExp(amount);
            }
            int after = player.getTotalExperience();

            boolean achieved = after > before || amount == 0;
            Map<String, Object> snapshot = new LinkedHashMap<>();
            snapshot.put("name", name);
            snapshot.put("amount", amount);
            snapshot.put("levels", levels);
            TouchedObject touched = new TouchedObject("player", name,
                    TouchedObject.STATUS_MODIFIED, snapshot);
            return ActionResult.write(achieved, "Added " + amount
                            + (levels ? " levels" : " xp") + " to " + name,
                    achieved, before, after, after - before, Collections.singletonList(touched));
        });
    }

    // ── 内部工具 ─────────────────────────────────────────────────

    private Map<String, Object> locationMap(Location location) {
        Map<String, Object> map = new LinkedHashMap<>();
        map.put("world", location.getWorld().getName());
        map.put("x", location.getX());
        map.put("y", location.getY());
        map.put("z", location.getZ());
        return map;
    }

    private Map<String, Object> itemToMap(ItemStack item) {
        Map<String, Object> map = new HashMap<>();
        map.put("type", item.getType().name());
        map.put("amount", item.getAmount());
        if (item.getItemMeta() != null && item.getItemMeta().hasDisplayName()) {
            map.put("display_name", item.getItemMeta().getDisplayName());
        }
        return map;
    }
}