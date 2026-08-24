package com.agent.minecraft.capability;

import com.agent.minecraft.communication.MainThreadHelper;
import com.agent.minecraft.model.ActionResult;
import com.agent.minecraft.model.TouchedObject;
import org.bukkit.Bukkit;
import org.bukkit.Location;
import org.bukkit.NamespacedKey;
import org.bukkit.World;
import org.bukkit.block.structure.Mirror;
import org.bukkit.block.structure.StructureRotation;
import org.bukkit.structure.Structure;
import org.bukkit.structure.StructureManager;
import org.bukkit.util.BlockVector;

import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Random;

/**
 * 结构保存 / 加载能力，基于 Paper 1.20.1 的 {@link StructureManager}。
 * 结构命名统一挂在 {@value #NAMESPACE} 命名空间下。
 */
public class StructureCapability {

    private static final String NAMESPACE = "aiworldbridge";

    public ActionResult save(String name, String worldName,
                             int x1, int y1, int z1, int x2, int y2, int z2) {
        return MainThreadHelper.callSync(() -> {
            World world = resolveWorld(worldName);
            if (world == null) {
                return new ActionResult(false, "World not found: " + worldName);
            }
            if (name == null || name.trim().isEmpty()) {
                return new ActionResult(false, "Missing structure name");
            }

            Location min = new Location(world,
                    Math.min(x1, x2), Math.min(y1, y2), Math.min(z1, z2));
            Location max = new Location(world,
                    Math.max(x1, x2), Math.max(y1, y2), Math.max(z1, z2));

            Structure structure = Bukkit.getStructureManager().createStructure();
            structure.fill(min, max, true);

            try {
                Bukkit.getStructureManager().saveStructure(new NamespacedKey(NAMESPACE, name), structure);
            } catch (Exception e) {
                return new ActionResult(false, "Failed to save structure: " + e.getMessage());
            }

            Map<String, Object> before = new LinkedHashMap<>();
            before.put("name", name);
            Map<String, Object> after = new LinkedHashMap<>();
            after.put("name", name);
            after.put("size", sizeMap(structure.getSize()));

            Map<String, Object> data = new LinkedHashMap<>();
            data.put("achieved", true);
            data.put("state_before", before);
            data.put("state_after", after);
            data.put("diff", null);
            ActionResult result = new ActionResult(true, "Saved structure " + name, data);
            Map<String, Object> snapshot = new LinkedHashMap<>();
            snapshot.put("name", name);
            snapshot.put("bounds", min.getBlockX() + "," + min.getBlockY() + "," + min.getBlockZ()
                    + ".." + max.getBlockX() + "," + max.getBlockY() + "," + max.getBlockZ());
            result.touchedObjects = structureTouched(name, TouchedObject.STATUS_CREATED, snapshot);
            return result;
        });
    }

    public ActionResult load(String name, String worldName, int x, int y, int z) {
        return MainThreadHelper.callSync(() -> {
            World world = resolveWorld(worldName);
            if (world == null) {
                return new ActionResult(false, "World not found: " + worldName);
            }
            if (name == null || name.trim().isEmpty()) {
                return new ActionResult(false, "Missing structure name");
            }

            Structure structure = Bukkit.getStructureManager()
                    .loadStructure(new NamespacedKey(NAMESPACE, name));
            if (structure == null) {
                return new ActionResult(false, "Structure not found: " + name);
            }

            Location loc = new Location(world, x, y, z);
            structure.place(loc, false, StructureRotation.NONE, Mirror.NONE, 0, 1.0f, new Random());

            BlockVector size = structure.getSize();
            Map<String, Object> after = new LinkedHashMap<>();
            after.put("name", name);
            after.put("x", x);
            after.put("y", y);
            after.put("z", z);

            Map<String, Object> data = new LinkedHashMap<>();
            data.put("achieved", true);
            data.put("state_before", null);
            data.put("state_after", after);
            data.put("diff", (long) size.getBlockX() * size.getBlockY() * size.getBlockZ());
            ActionResult result = new ActionResult(true, "Loaded structure " + name + " at " + x + "," + y + "," + z, data);
            Map<String, Object> snapshot = new LinkedHashMap<>();
            snapshot.put("name", name);
            snapshot.put("x", x);
            snapshot.put("y", y);
            snapshot.put("z", z);
            result.touchedObjects = structureTouched(name, TouchedObject.STATUS_MODIFIED, snapshot);
            return result;
        });
    }

    private Map<String, Object> sizeMap(BlockVector size) {
        Map<String, Object> map = new LinkedHashMap<>();
        map.put("x", size.getBlockX());
        map.put("y", size.getBlockY());
        map.put("z", size.getBlockZ());
        return map;
    }

    private List<TouchedObject> structureTouched(String name, String status, Map<String, Object> snapshot) {
        return Collections.singletonList(new TouchedObject("structure", name, status, snapshot));
    }

    private World resolveWorld(String worldName) {
        if (worldName != null && !worldName.isEmpty()) {
            return Bukkit.getWorld(worldName);
        }
        return Bukkit.getWorlds().get(0);
    }
}