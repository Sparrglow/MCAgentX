package com.agent.minecraft.capability;

import com.agent.minecraft.communication.MainThreadHelper;
import com.agent.minecraft.model.ActionResult;
import de.tr7zw.changeme.nbtapi.NBTContainer;
import de.tr7zw.changeme.nbtapi.NBTEntity;
import de.tr7zw.changeme.nbtapi.NBTTileEntity;
import org.bukkit.Bukkit;
import org.bukkit.World;
import org.bukkit.block.BlockState;
import org.bukkit.entity.Entity;

import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * 通用 NBT 读写（结构化端点）。
 *
 * <p>替代原版 {@code /data get|merge} 命令的模糊文本反馈，改为结构化返回：
 * 读返回整个目标的 NBT（SNBT 字符串），写返回
 * {@code {achieved, state_before, state_after, diff}} 四字段（硬约束 5）。</p>
 *
 * <p>目标域通用：{@code entity}（任意实体选择器/UUID）、{@code block}（x y z 坐标，
 * 作用于方块实体）。不绑定「玩家槽位/装备」等窄场景，任何实体/方块实体的任意 NBT
 * 均可读写。底层 item-nbt-api 反射 NMS 实现，不依赖原版命令。</p>
 */
public class NbtCapability {

    private final CommandCapability commandCap;

    public NbtCapability(CommandCapability commandCap) {
        this.commandCap = commandCap;
    }

    public Map<String, Object> get(String targetType, String target, String worldName) {
        return MainThreadHelper.callSync(() -> doGet(targetType, target, worldName));
    }

    public ActionResult merge(String targetType, String target, String nbt, String worldName) {
        return MainThreadHelper.callSync(() -> doMerge(targetType, target, nbt, worldName));
    }

    // ── 读 ──────────────────────────────────────────────────────

    private Map<String, Object> doGet(String targetType, String target, String worldName) {
        try {
            if ("entity".equalsIgnoreCase(targetType)) {
                Entity entity = firstEntity(target);
                if (entity == null) return notFound("entity", target, "no entity matched selector");
                return ok(targetType, target, new NBTEntity(entity).toString());
            }
            if ("block".equalsIgnoreCase(targetType)) {
                BlockState state = blockState(target, worldName);
                if (state == null) return notFound("block", target, "invalid coords or world not found");
                return ok(targetType, target, new NBTTileEntity(state).toString());
            }
            return notFound("target_type", targetType, "must be 'entity' or 'block'");
        } catch (Exception e) {
            return error(targetType, target, e);
        }
    }

    // ── 写 ──────────────────────────────────────────────────────

    private ActionResult doMerge(String targetType, String target, String nbt, String worldName) {
        if (nbt == null || nbt.trim().isEmpty()) {
            return new ActionResult(false, "Missing nbt payload");
        }
        try {
            if ("entity".equalsIgnoreCase(targetType)) {
                Entity entity = firstEntity(target);
                if (entity == null) return new ActionResult(false, "No entity matched: " + target);
                String before = new NBTEntity(entity).toString();
                NBTEntity wrapper = new NBTEntity(entity);
                wrapper.mergeCompound(new NBTContainer(nbt));
                String after = new NBTEntity(entity).toString();
                return ActionResult.write(true, "NBT merged into entity " + target,
                        true, before, after, null);
            }
            if ("block".equalsIgnoreCase(targetType)) {
                BlockState state = blockState(target, worldName);
                if (state == null) return new ActionResult(false, "No block at: " + target);
                String before = new NBTTileEntity(state).toString();
                int[] xyz = parseCoords(target);
                // item-nbt-api 2.11.3 对 block entity 的反射写不可靠，写走 data merge block 命令；
                // 目标可能位于非主世界，需 execute in <world> 指定维度。
                String worldArg = state.getWorld().getName();
                ActionResult cmd = commandCap.execute("execute in " + worldArg
                        + " run data merge block " + xyz[0] + " " + xyz[1] + " " + xyz[2] + " " + nbt);
                BlockState fresh = blockState(target, worldName);
                String after = fresh != null ? new NBTTileEntity(fresh).toString() : before;
                boolean achieved = cmd.success && !before.equals(after);
                return ActionResult.write(achieved, achieved
                                ? "NBT merged into block " + target
                                : "Block NBT merge did not change state: " + target,
                        achieved, before, after, null);
            }
            return new ActionResult(false, "target_type must be 'entity' or 'block'");
        } catch (Exception e) {
            return new ActionResult(false, "NBT merge failed: " + e.getMessage());
        }
    }

    // ── 目标定位 ────────────────────────────────────────────────

    private Entity firstEntity(String target) {
        Entity byUuid = findEntityByUuid(target);
        if (byUuid != null) return byUuid;
        try {
            List<Entity> entities = selectEntities(target);
            return entities.isEmpty() ? null : entities.get(0);
        } catch (ValidationException e) {
            // 目标是 UUID 但实体不存在、或非法选择器：视为未命中，不把异常上抛
            return null;
        }
    }

    private Entity findEntityByUuid(String uuid) {
        for (World world : Bukkit.getWorlds()) {
            for (Entity entity : world.getEntities()) {
                if (entity.getUniqueId().toString().equals(uuid)) {
                    return entity;
                }
            }
        }
        return null;
    }

    private List<Entity> selectEntities(String selector) {
        if (selector == null || selector.trim().isEmpty()) {
            return Collections.emptyList();
        }
        try {
            return Bukkit.selectEntities(Bukkit.getConsoleSender(), selector);
        } catch (IllegalArgumentException e) {
            throw new ValidationException("INVALID_SELECTOR", selector, e.getMessage());
        }
    }

    private BlockState blockState(String target, String worldName) {
        int[] xyz = parseCoords(target);
        if (xyz == null) return null;
        World world = resolveWorld(worldName);
        if (world == null) return null;
        return world.getBlockAt(xyz[0], xyz[1], xyz[2]).getState();
    }

    private int[] parseCoords(String target) {
        if (target == null) return null;
        String t = target.trim().replace(',', ' ');
        String[] parts = t.split("\\s+");
        if (parts.length != 3) return null;
        try {
            return new int[]{Integer.parseInt(parts[0]),
                    Integer.parseInt(parts[1]), Integer.parseInt(parts[2])};
        } catch (NumberFormatException e) {
            return null;
        }
    }

    private World resolveWorld(String worldName) {
        if (worldName != null && !worldName.isEmpty()) {
            World w = Bukkit.getWorld(worldName);
            return w != null ? w : Bukkit.getWorlds().get(0);
        }
        return Bukkit.getWorlds().get(0);
    }

    // ── 响应 ────────────────────────────────────────────────────

    private Map<String, Object> ok(String targetType, String target, String nbt) {
        Map<String, Object> map = new LinkedHashMap<>();
        map.put("target_type", targetType);
        map.put("target", target);
        map.put("nbt", nbt);
        return map;
    }

    private Map<String, Object> notFound(String field, String value, String hint) {
        Map<String, Object> map = new LinkedHashMap<>();
        map.put("error", true);
        map.put("field", field);
        map.put("value", value);
        map.put("hint", hint);
        return map;
    }

    private Map<String, Object> error(String targetType, String target, Exception e) {
        Map<String, Object> map = new LinkedHashMap<>();
        map.put("error", true);
        map.put("target_type", targetType);
        map.put("target", target);
        map.put("message", e.getMessage());
        return map;
    }
}