package com.agent.minecraft.capability;

import com.agent.minecraft.communication.MainThreadHelper;
import com.agent.minecraft.model.ActionResult;
import com.agent.minecraft.model.EntityState;
import com.agent.minecraft.model.TouchedObject;
import org.bukkit.Bukkit;
import org.bukkit.Location;
import org.bukkit.World;
import org.bukkit.attribute.Attribute;
import org.bukkit.attribute.AttributeInstance;
import org.bukkit.entity.*;
import org.bukkit.inventory.EntityEquipment;
import org.bukkit.inventory.ItemStack;

import java.util.*;
import java.util.stream.Collectors;

public class EntityCapability {

    public List<EntityState> getEntities(String worldName, double x, double y, double z, double radius) {
        return MainThreadHelper.callSync(() -> buildEntities(worldName, x, y, z, radius));
    }

    private List<EntityState> buildEntities(String worldName, double x, double y, double z, double radius) {
        World world = resolveWorld(worldName);
        if (world == null) return Collections.emptyList();

        return world.getEntities().stream()
                .filter(e -> !(e instanceof Player))
                .filter(e -> radius <= 0 || e.getLocation().distance(
                        new Location(world, x, y, z)) <= radius)
                .map(this::getEntityState)
                .collect(Collectors.toList());
    }

    // ── 结构化写端点（Phase 3） ─────────────────────────────────

    public ActionResult spawnEntity(String worldName, String type, double x, double y, double z) {
        return MainThreadHelper.callSync(() -> {
            World world = resolveWorld(worldName);
            if (world == null) return new ActionResult(false, "World not found: " + worldName);

            EntityType entityType = EnumValidator.entityType(type);
            if (!entityType.isSpawnable()) {
                return new ActionResult(false, "Entity type not spawnable: " + type);
            }

            Location loc = new Location(world, x, y, z);
            Entity entity = world.spawnEntity(loc, entityType);

            // 防 despawn / 远距离卸载清理：Agent 生成实体后通常要立即给其穿装备、
            // 改 NBT、改属性，若敌意生物（僵尸/僵尸村民等）在玩家远离时随机
            // despawn，后续 nbt_merge / get_entity_state 会找不到刚生成的实体。
            // 因此对可持久化实体一律标记为持久、不因远离被移除（通用能力，非任务特判）。
            if (entity instanceof LivingEntity) {
                ((LivingEntity) entity).setRemoveWhenFarAway(false);
            }
            entity.setPersistent(true);

            Map<String, Object> after = new LinkedHashMap<>();
            after.put("uuid", entity.getUniqueId().toString());
            after.put("entity_type", entity.getType().name());
            after.put("world", world.getName());
            after.put("x", x);
            after.put("y", y);
            after.put("z", z);

            TouchedObject touched = new TouchedObject("entity",
                    entity.getUniqueId().toString(), TouchedObject.STATUS_CREATED,
                    entityDetailSnapshot(entity));
            return ActionResult.write(true, "Spawned " + entityType.name()
                            + " at " + String.format("%.1f,%.1f,%.1f", x, y, z),
                    true, null, after, null, Collections.singletonList(touched));
        });
    }

    public ActionResult removeEntity(String uuid) {
        return MainThreadHelper.callSync(() -> doRemoveEntity(uuid));
    }

    private ActionResult doRemoveEntity(String uuid) {
        Entity entity = findEntity(uuid);
        if (entity == null) {
            return new ActionResult(false, "Entity not found: " + uuid);
        }

        Map<String, Object> before = new LinkedHashMap<>();
        before.put("uuid", uuid);
        before.put("type", entity.getType().name());

        Map<String, Object> snapshot = entityPosSnapshot(entity);
        entity.remove();
        boolean achieved = findEntity(uuid) == null;

        TouchedObject touched = new TouchedObject("entity", uuid,
                TouchedObject.STATUS_REMOVED, snapshot);
        return ActionResult.write(achieved, "Removed " + entity.getType().name()
                        + " (" + uuid + ")", achieved, before, null, null,
                Collections.singletonList(touched));
    }

    public ActionResult teleportEntity(String uuid, String worldName, double x, double y, double z) {
        return MainThreadHelper.callSync(() -> {
            World targetWorld = resolveWorld(worldName);
            if (targetWorld == null) {
                return new ActionResult(false, "World not found: " + worldName);
            }

            Entity entity = findEntity(uuid);
            if (entity == null) {
                return new ActionResult(false, "Entity not found: " + uuid);
            }

            Map<String, Object> before = locationMap(entity.getLocation());
            Location target = new Location(targetWorld, x, y, z);
            entity.teleport(target);
            Map<String, Object> after = locationMap(entity.getLocation());

            boolean achieved = entity.getWorld().equals(targetWorld)
                    && entity.getLocation().getX() == x
                    && entity.getLocation().getY() == y
                    && entity.getLocation().getZ() == z;
            TouchedObject touched = new TouchedObject("entity", uuid,
                    TouchedObject.STATUS_MODIFIED, entityDetailSnapshot(entity));
            return ActionResult.write(achieved, "Teleported entity to "
                            + String.format("%.1f,%.1f,%.1f", x, y, z), achieved, before, after, null,
                    Collections.singletonList(touched));
        });
    }

    public ActionResult modifyEntity(String uuid, String attributeName, double value) {
        return MainThreadHelper.callSync(() -> {
            Entity entity = findEntity(uuid);
            if (entity == null) {
                return new ActionResult(false, "Entity not found: " + uuid);
            }
            if (!(entity instanceof LivingEntity)) {
                return new ActionResult(false, "Entity is not a living entity");
            }

            Attribute attr = EnumValidator.attribute(attributeName);
            LivingEntity living = (LivingEntity) entity;
            AttributeInstance instance = living.getAttribute(attr);
            if (instance == null) {
                return new ActionResult(false, "Attribute not available: " + attributeName);
            }

            double before = instance.getBaseValue();
            instance.setBaseValue(value);
            double after = instance.getBaseValue();

            boolean achieved = after == value;
            TouchedObject touched = new TouchedObject("entity", uuid,
                    TouchedObject.STATUS_MODIFIED, entityDetailSnapshot(entity));
            return ActionResult.write(achieved, "Set " + attributeName + " to " + value,
                    achieved, before, after, after - before, Collections.singletonList(touched));
        });
    }

    /** 实体 tag：op ∈ {add, remove}，target 为实体选择器（scoreboard tag 语义）。 */
    public ActionResult tag(String target, String tag, String op) {
        return MainThreadHelper.callSync(() -> {
            if (tag == null || tag.trim().isEmpty()) {
                return new ActionResult(false, "Missing tag");
            }
            List<Entity> entities = selectEntities(target);

            List<Map<String, Object>> before = new ArrayList<>();
            List<Map<String, Object>> after = new ArrayList<>();
            for (Entity entity : entities) {
                before.add(tagState(entity));
                if ("remove".equalsIgnoreCase(op)) {
                    entity.removeScoreboardTag(tag);
                } else {
                    entity.addScoreboardTag(tag.trim());
                }
                after.add(tagState(entity));
            }

            boolean achieved = !entities.isEmpty();
            return ActionResult.write(achieved, achieved
                            ? "Tag " + op + " applied to " + entities.size() + " entities"
                            : "No entities matched selector",
                    achieved, before, after, null);
        });
    }

    /** 实体伤害：target 为实体选择器，对每个 Damageable 实体施加 amount 伤害。 */
    public ActionResult damage(String target, double amount, String worldName) {
        return MainThreadHelper.callSync(() -> {
            List<Entity> entities = selectEntities(target);

            List<Map<String, Object>> before = new ArrayList<>();
            List<Map<String, Object>> after = new ArrayList<>();
            int damaged = 0;
            for (Entity entity : entities) {
                if (!(entity instanceof Damageable)) continue;
                if (worldName != null && !worldName.isEmpty()
                        && !entity.getWorld().getName().equals(worldName)) {
                    continue;
                }
                Damageable damageable = (Damageable) entity;
                before.add(damageState(entity.getUniqueId().toString(), damageable));
                damageable.damage(amount);
                after.add(damageState(entity.getUniqueId().toString(), damageable));
                damaged++;
            }

            boolean achieved = damaged > 0;
            return ActionResult.write(achieved, achieved
                            ? "Damaged " + damaged + " entities"
                            : "No damageable entities matched",
                    achieved, before, after, damaged);
        });
    }

    // ── 观测 ─────────────────────────────────────────────────────

    public EntityState getEntity(String uuid) {
        return MainThreadHelper.callSync(() -> {
            for (World world : Bukkit.getWorlds()) {
                for (Entity entity : world.getEntities()) {
                    if (entity.getUniqueId().toString().equals(uuid)) {
                        return getEntityState(entity);
                    }
                }
            }
            return null;
        });
    }

    /** 实体详情只读端点（Phase 1 5.3）：含六槽位装备。实体不存在返回 null。 */
    public Map<String, Object> getEntityDetail(String uuid) {
        return MainThreadHelper.callSync(() -> {
            Entity entity = findEntity(uuid);
            if (entity == null) return null;

            Map<String, Object> detail = new LinkedHashMap<>();
            detail.put("uuid", entity.getUniqueId().toString());
            detail.put("type", entity.getType().name());
            detail.put("alive", !(entity instanceof LivingEntity) || !((LivingEntity) entity).isDead());
            detail.put("world", entity.getWorld().getName());

            Map<String, Object> pos = new LinkedHashMap<>();
            pos.put("x", entity.getLocation().getX());
            pos.put("y", entity.getLocation().getY());
            pos.put("z", entity.getLocation().getZ());
            detail.put("pos", pos);

            if (entity instanceof LivingEntity) {
                detail.put("equipment", equipmentMap((LivingEntity) entity));
            } else {
                detail.put("equipment", null);
            }
            return detail;
        });
    }

    // ── 内部工具 ─────────────────────────────────────────────────

    private World resolveWorld(String worldName) {
        if (worldName != null && !worldName.isEmpty()) {
            return Bukkit.getWorld(worldName);
        }
        return Bukkit.getWorlds().get(0);
    }

    private Entity findEntity(String uuid) {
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

    private Map<String, Object> locationMap(Location location) {
        Map<String, Object> map = new LinkedHashMap<>();
        map.put("world", location.getWorld().getName());
        map.put("x", location.getX());
        map.put("y", location.getY());
        map.put("z", location.getZ());
        return map;
    }

    private Map<String, Object> tagState(Entity entity) {
        Map<String, Object> map = new LinkedHashMap<>();
        map.put("uuid", entity.getUniqueId().toString());
        map.put("tags", new ArrayList<>(entity.getScoreboardTags()));
        return map;
    }

    private Map<String, Object> damageState(String uuid, Damageable damageable) {
        Map<String, Object> map = new LinkedHashMap<>();
        map.put("uuid", uuid);
        map.put("health", damageable.getHealth());
        map.put("dead", damageable.getHealth() <= 0.0);
        return map;
    }

    private Map<String, Object> entityPosSnapshot(Entity entity) {
        Map<String, Object> snapshot = new LinkedHashMap<>();
        snapshot.put("type", entity.getType().name());
        Location loc = entity.getLocation();
        snapshot.put("x", round1(loc.getX()));
        snapshot.put("y", round1(loc.getY()));
        snapshot.put("z", round1(loc.getZ()));
        return snapshot;
    }

    private Map<String, Object> entityDetailSnapshot(Entity entity) {
        Map<String, Object> snapshot = entityPosSnapshot(entity);
        if (entity instanceof LivingEntity) {
            snapshot.put("equipment", equipmentMap((LivingEntity) entity));
        }
        return snapshot;
    }

    Map<String, Object> equipmentMap(LivingEntity living) {
        Map<String, Object> map = new LinkedHashMap<>();
        map.put("head", null);
        map.put("chest", null);
        map.put("legs", null);
        map.put("feet", null);
        map.put("mainhand", null);
        map.put("offhand", null);
        EntityEquipment equipment = living.getEquipment();
        if (equipment != null) {
            map.put("head", materialName(equipment.getHelmet()));
            map.put("chest", materialName(equipment.getChestplate()));
            map.put("legs", materialName(equipment.getLeggings()));
            map.put("feet", materialName(equipment.getBoots()));
            map.put("mainhand", materialName(equipment.getItemInMainHand()));
            map.put("offhand", materialName(equipment.getItemInOffHand()));
        }
        return map;
    }

    private String materialName(ItemStack item) {
        if (item == null || item.getType().isAir()) return null;
        return item.getType().name();
    }

    private double round1(double value) {
        return Math.round(value * 10.0) / 10.0;
    }

    private EntityState getEntityState(Entity entity) {
        EntityState state = new EntityState();
        state.uuid = entity.getUniqueId().toString();
        state.type = entity.getType().name();
        state.name = entity.getName();
        state.world = entity.getWorld().getName();
        state.x = entity.getLocation().getX();
        state.y = entity.getLocation().getY();
        state.z = entity.getLocation().getZ();
        state.customName = entity.getCustomName();

        if (entity instanceof LivingEntity) {
            LivingEntity living = (LivingEntity) entity;
            state.health = living.getHealth();
            state.maxHealth = living.getMaxHealth();
            state.isAlive = !living.isDead();
            state.hasAI = living.hasAI();
        } else {
            state.health = 0;
            state.maxHealth = 0;
            state.isAlive = true;
            state.hasAI = false;
        }

        // Attributes
        state.attributes = new HashMap<>();
        if (entity instanceof LivingEntity) {
            LivingEntity living = (LivingEntity) entity;
            try {
                for (Attribute attr : Attribute.values()) {
                    try {
                        AttributeInstance instance = living.getAttribute(attr);
                        if (instance != null) {
                            state.attributes.put(attr.name(), instance.getValue());
                        }
                    } catch (Exception ignored) {}
                }
            } catch (Exception ignored) {}
        }

        // Basic metadata
        state.metadata = new HashMap<>();
        state.metadata.put("fireTicks", entity.getFireTicks());
        state.metadata.put("isOnGround", entity.isOnGround());
        state.metadata.put("isGlowing", entity.isGlowing());

        if (entity instanceof Vehicle) {
            state.metadata.put("isVehicle", true);
        }
        if (entity instanceof Tameable) {
            Tameable tameable = (Tameable) entity;
            state.metadata.put("isTamed", tameable.isTamed());
            if (tameable.getOwner() != null) {
                state.metadata.put("owner", tameable.getOwner().getUniqueId().toString());
            }
        }
        if (entity instanceof Ageable) {
            Ageable ageable = (Ageable) entity;
            state.metadata.put("isAdult", ageable.isAdult());
        }

        return state;
    }
}