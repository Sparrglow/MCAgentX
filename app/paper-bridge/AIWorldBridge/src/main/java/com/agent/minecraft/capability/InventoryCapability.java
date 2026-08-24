package com.agent.minecraft.capability;

import com.agent.minecraft.communication.MainThreadHelper;
import com.agent.minecraft.model.ActionResult;
import com.agent.minecraft.model.TouchedObject;
import org.bukkit.Bukkit;
import org.bukkit.Material;
import org.bukkit.entity.Player;
import org.bukkit.inventory.ItemStack;
import org.bukkit.inventory.PlayerInventory;

import java.util.*;

public class InventoryCapability {

    public Map<String, Object> getInventory(String playerName) {
        return MainThreadHelper.callSync(() -> buildInventory(playerName));
    }

    private Map<String, Object> buildInventory(String playerName) {
        Player player = Bukkit.getPlayer(playerName);
        if (player == null || !player.isOnline()) {
            Map<String, Object> result = new HashMap<>();
            result.put("error", "Player not found or offline: " + playerName);
            return result;
        }

        PlayerInventory inv = player.getInventory();
        Map<String, Object> result = new HashMap<>();
        result.put("player", playerName);
        result.put("size", inv.getSize());

        List<Map<String, Object>> items = new ArrayList<>();
        for (int i = 0; i < inv.getSize(); i++) {
            ItemStack item = inv.getItem(i);
            if (item != null) {
                Map<String, Object> itemMap = new HashMap<>();
                itemMap.put("slot", i);
                itemMap.put("type", item.getType().name());
                itemMap.put("amount", item.getAmount());
                if (item.getItemMeta() != null && item.getItemMeta().hasDisplayName()) {
                    itemMap.put("displayName", item.getItemMeta().getDisplayName());
                }
                items.add(itemMap);
            }
        }
        result.put("items", items);

        Map<String, Object> equipment = new HashMap<>();
        if (inv.getHelmet() != null) equipment.put("helmet", itemToMap(inv.getHelmet()));
        if (inv.getChestplate() != null) equipment.put("chestplate", itemToMap(inv.getChestplate()));
        if (inv.getLeggings() != null) equipment.put("leggings", itemToMap(inv.getLeggings()));
        if (inv.getBoots() != null) equipment.put("boots", itemToMap(inv.getBoots()));
        if (inv.getItemInMainHand() != null) equipment.put("mainHand", itemToMap(inv.getItemInMainHand()));
        if (inv.getItemInOffHand() != null) equipment.put("offHand", itemToMap(inv.getItemInOffHand()));
        result.put("equipment", equipment);

        return result;
    }

    // ── 结构化写端点（Phase 3） ─────────────────────────────────

    public ActionResult addItem(String playerName, String itemType, int amount, int slot) {
        return MainThreadHelper.callSync(() -> {
            Player player = Bukkit.getPlayer(playerName);
            if (player == null || !player.isOnline()) {
                return new ActionResult(false, "Player not found or offline: " + playerName);
            }

            Material material = EnumValidator.material(itemType);
            ItemStack item = new ItemStack(material, Math.max(1, Math.min(amount, 64)));
            PlayerInventory inv = player.getInventory();

            if (slot >= 0 && slot < inv.getSize()) {
                ItemStack existing = inv.getItem(slot);
                if (existing != null && !existing.getType().isAir()) {
                    if (existing.getType() == material && existing.getAmount() < 64) {
                        int canAdd = Math.min(64 - existing.getAmount(), item.getAmount());
                        existing.setAmount(existing.getAmount() + canAdd);
                        boolean achieved = true;
                        if (item.getAmount() > canAdd) {
                            item.setAmount(item.getAmount() - canAdd);
                            Map<Integer, ItemStack> overflow = inv.addItem(item);
                            achieved = overflow.isEmpty();
                        }
                        Map<String, Object> after = new LinkedHashMap<>();
                        after.put("item", material.name());
                        after.put("amount", canAdd);
                        Map<String, Object> snapshot = new LinkedHashMap<>();
                        snapshot.put("player", playerName);
                        snapshot.put("item", material.name());
                        snapshot.put("amount", canAdd);
                        TouchedObject touched = new TouchedObject("inventory", playerName,
                                TouchedObject.STATUS_MODIFIED, snapshot);
                        return ActionResult.write(achieved, achieved
                                        ? "Added " + canAdd + " " + material.name() + " to slot " + slot
                                        : "Inventory full", achieved, null, after, canAdd,
                                Collections.singletonList(touched));
                    }
                    return new ActionResult(false, "Slot " + slot + " is occupied by " + existing.getType().name());
                }
                inv.setItem(slot, item);
                Map<String, Object> after = new LinkedHashMap<>();
                after.put("item", material.name());
                after.put("amount", item.getAmount());
                Map<String, Object> snapshot = new LinkedHashMap<>();
                snapshot.put("player", playerName);
                snapshot.put("slot", slot);
                snapshot.put("item", material.name());
                snapshot.put("amount", item.getAmount());
                TouchedObject touched = new TouchedObject("inventory", playerName,
                        TouchedObject.STATUS_MODIFIED, snapshot);
                return ActionResult.write(true, "Added " + item.getAmount() + " " + material.name()
                        + " to slot " + slot, true, null, after, item.getAmount(),
                        Collections.singletonList(touched));
            }

            Map<Integer, ItemStack> overflow = inv.addItem(item);
            boolean achieved = overflow.isEmpty();
            Map<String, Object> after = new LinkedHashMap<>();
            after.put("item", material.name());
            after.put("amount", item.getAmount());
            Map<String, Object> snapshot = new LinkedHashMap<>();
            snapshot.put("player", playerName);
            snapshot.put("item", material.name());
            snapshot.put("amount", item.getAmount());
            TouchedObject touched = new TouchedObject("inventory", playerName,
                    TouchedObject.STATUS_MODIFIED, snapshot);
            return ActionResult.write(achieved, achieved
                            ? "Added " + item.getAmount() + " " + material.name()
                            : "Inventory full", achieved, null, after, item.getAmount(),
                    Collections.singletonList(touched));
        });
    }

    public ActionResult removeItem(String playerName, String itemType, int amount, int slot) {
        return MainThreadHelper.callSync(() -> {
            Player player = Bukkit.getPlayer(playerName);
            if (player == null || !player.isOnline()) {
                return new ActionResult(false, "Player not found or offline: " + playerName);
            }

            Material material = EnumValidator.material(itemType);
            PlayerInventory inv = player.getInventory();
            int removed = 0;

            if (slot >= 0 && slot < inv.getSize()) {
                ItemStack item = inv.getItem(slot);
                if (item != null && item.getType() == material) {
                    int toRemove = Math.min(amount, item.getAmount());
                    item.setAmount(item.getAmount() - toRemove);
                    if (item.getAmount() <= 0) {
                        inv.setItem(slot, null);
                    }
                    removed = toRemove;
                }
            } else {
                for (int i = 0; i < inv.getSize() && removed < amount; i++) {
                    ItemStack item = inv.getItem(i);
                    if (item != null && item.getType() == material) {
                        int toRemove = Math.min(amount - removed, item.getAmount());
                        item.setAmount(item.getAmount() - toRemove);
                        if (item.getAmount() <= 0) {
                            inv.setItem(i, null);
                        }
                        removed += toRemove;
                    }
                }
            }

            boolean achieved = removed > 0;
            Map<String, Object> after = new LinkedHashMap<>();
            after.put("removed", removed);
            Map<String, Object> snapshot = new LinkedHashMap<>();
            snapshot.put("player", playerName);
            snapshot.put("item", material.name());
            snapshot.put("removed", removed);
            TouchedObject touched = new TouchedObject("inventory", playerName,
                    TouchedObject.STATUS_MODIFIED, snapshot);
            return ActionResult.write(achieved, achieved
                            ? "Removed " + removed + " " + material.name()
                            : "No " + material.name() + " found in inventory",
                    achieved, null, after, removed, Collections.singletonList(touched));
        });
    }

    public ActionResult replaceItem(String playerName, int slot, String itemType, int amount) {
        return MainThreadHelper.callSync(() -> {
            Player player = Bukkit.getPlayer(playerName);
            if (player == null || !player.isOnline()) {
                return new ActionResult(false, "Player not found or offline: " + playerName);
            }

            Material material = EnumValidator.material(itemType);
            PlayerInventory inv = player.getInventory();
            if (slot < 0 || slot >= inv.getSize()) {
                return new ActionResult(false, "Invalid slot: " + slot);
            }

            Object before = inv.getItem(slot) != null ? itemToMap(inv.getItem(slot)) : null;
            int safeAmount = Math.max(1, Math.min(amount, 64));
            inv.setItem(slot, new ItemStack(material, safeAmount));
            ItemStack placed = inv.getItem(slot);
            Object after = placed != null ? itemToMap(placed) : null;

            boolean achieved = placed != null && placed.getType() == material;
            Map<String, Object> snapshot = new LinkedHashMap<>();
            snapshot.put("player", playerName);
            snapshot.put("slot", slot);
            snapshot.put("item", material.name());
            TouchedObject touched = new TouchedObject("inventory", playerName,
                    TouchedObject.STATUS_MODIFIED, snapshot);
            return ActionResult.write(achieved, achieved
                            ? "Replaced slot " + slot + " with " + material.name()
                            : "Failed to replace slot " + slot,
                    achieved, before, after, null, Collections.singletonList(touched));
        });
    }

    // ── 内部工具 ─────────────────────────────────────────────────

    private Map<String, Object> itemToMap(ItemStack item) {
        Map<String, Object> map = new HashMap<>();
        map.put("type", item.getType().name());
        map.put("amount", item.getAmount());
        if (item.getItemMeta() != null && item.getItemMeta().hasDisplayName()) {
            map.put("displayName", item.getItemMeta().getDisplayName());
        }
        return map;
    }
}