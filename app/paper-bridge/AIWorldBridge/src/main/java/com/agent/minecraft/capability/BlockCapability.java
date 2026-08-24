package com.agent.minecraft.capability;

import com.agent.minecraft.communication.MainThreadHelper;
import com.agent.minecraft.communication.EventBroadcaster;
import com.agent.minecraft.model.ActionResult;
import com.agent.minecraft.model.BlockState;
import com.agent.minecraft.model.EventMessage;
import com.agent.minecraft.model.TouchedObject;
import org.bukkit.Bukkit;
import org.bukkit.ChunkSnapshot;
import org.bukkit.Material;
import org.bukkit.World;
import org.bukkit.block.Block;
import org.bukkit.block.data.BlockData;

import java.util.*;

public class BlockCapability {

    private static final int SCAN_AREA_LIMIT = 32768;
    private static final int REGION_LIMIT = 32768;

    private final EventBroadcaster broadcaster = EventBroadcaster.getInstance();

    public BlockState getBlock(String worldName, int x, int y, int z) {
        return MainThreadHelper.callSync(() -> {
            World world = resolveWorld(worldName);
            if (world == null) return null;
            return buildBlockState(world.getBlockAt(x, y, z), world);
        });
    }

    public ActionResult scanArea(String worldName, int x1, int y1, int z1, int x2, int y2, int z2) {
        return MainThreadHelper.callSync(() -> {
            World world = resolveWorld(worldName);
            if (world == null) {
                return new ActionResult(true, "", emptyScanData());
            }

            int minX = Math.min(x1, x2), maxX = Math.max(x1, x2);
            int minY = Math.min(y1, y2), maxY = Math.max(y1, y2);
            int minZ = Math.min(z1, z2), maxZ = Math.max(z1, z2);

            // Y 边界裁剪到世界高度范围（getMaxHeight 是排他上界）
            minY = Math.max(minY, world.getMinHeight());
            maxY = Math.min(maxY, world.getMaxHeight() - 1);
            if (minY > maxY) {
                return new ActionResult(true, "", emptyScanData());
            }

            long totalBlocks = (long) (maxX - minX + 1) * (maxY - minY + 1) * (maxZ - minZ + 1);
            if (totalBlocks > SCAN_AREA_LIMIT) {
                Map<String, Object> data = new LinkedHashMap<>();
                data.put("error_code", "AREA_TOO_LARGE");
                data.put("limit", SCAN_AREA_LIMIT);
                data.put("requested", totalBlocks);
                return new ActionResult(false,
                        "Scan area of " + totalBlocks + " blocks exceeds limit " + SCAN_AREA_LIMIT,
                        data);
            }

            List<Map<String, Object>> blocks = new ArrayList<>();
            List<List<Integer>> skippedChunks = new ArrayList<>();

            int minCX = minX >> 4, maxCX = maxX >> 4;
            int minCZ = minZ >> 4, maxCZ = maxZ >> 4;
            for (int cx = minCX; cx <= maxCX; cx++) {
                for (int cz = minCZ; cz <= maxCZ; cz++) {
                    if (!world.isChunkLoaded(cx, cz)) {
                        skippedChunks.add(Arrays.asList(cx, cz));
                        continue;
                    }
                    ChunkSnapshot snapshot = world.getChunkAt(cx, cz).getChunkSnapshot();
                    int xs = Math.max(minX, cx << 4);
                    int xe = Math.min(maxX, (cx << 4) + 15);
                    int zs = Math.max(minZ, cz << 4);
                    int ze = Math.min(maxZ, (cz << 4) + 15);
                    for (int x = xs; x <= xe; x++) {
                        for (int z = zs; z <= ze; z++) {
                            for (int y = minY; y <= maxY; y++) {
                                Material type = snapshot.getBlockType(x & 15, y, z & 15);
                                if (type.isAir()) continue;
                                Map<String, Object> b = new LinkedHashMap<>();
                                b.put("x", x);
                                b.put("y", y);
                                b.put("z", z);
                                b.put("type", type.name());
                                blocks.add(b);
                            }
                        }
                    }
                }
            }

            Map<String, Object> data = new LinkedHashMap<>();
            data.put("blocks", blocks);
            data.put("skipped_chunks", skippedChunks);
            return new ActionResult(true, "Scanned " + blocks.size() + " blocks", data);
        });
    }

    // ── 结构化写端点（Phase 3） ──────────────────────────────────

    /** 统一方块写入：type=air 等价于移除方块。achieved 通过执行后回读比对。 */
    public ActionResult setBlock(String worldName, int x, int y, int z, String type, String tool) {
        return MainThreadHelper.callSync(() -> {
            World world = resolveWorld(worldName);
            if (world == null) return new ActionResult(false, "World not found: " + worldName);

            BlockData blockData = null;
            Material material;
            if (type != null && type.contains("[")) {
                // 完整 block state 串（如 oak_stairs[facing=east]）：走 createBlockData 解析
                blockData = EnumValidator.blockData(type);
                material = blockData.getMaterial();
            } else {
                material = EnumValidator.material(type);
            }
            if (!material.isBlock()) return new ActionResult(false, "Not a block type: " + type);

            Block block = world.getBlockAt(x, y, z);
            Material beforeType = block.getType();
            Object before = snapshot(block);
            emitVerifyStart(tool, before);
            if (blockData != null) {
                block.setBlockData(blockData);
            } else {
                block.setType(material);
            }
            Object after = snapshot(block);

            boolean achieved = blockData != null
                    ? block.getBlockData().matches(blockData)
                    : block.getType() == material;
            Map<String, Object> diffData = diff(before, after);
            emitVerifyEnd(tool, achieved, diffData);
            TouchedObject touched = new TouchedObject("block",
                    blockId(world.getName(), x, y, z),
                    beforeType.isAir() ? TouchedObject.STATUS_CREATED : TouchedObject.STATUS_MODIFIED,
                    blockSnapshot(world.getName(), x, y, z, material.name()));
            return ActionResult.write(achieved, achieved
                    ? "Set block at " + x + "," + y + "," + z + " to " + material.name()
                    : "Failed to set block at " + x + "," + y + "," + z, achieved, before, after,
                    diffData, Collections.singletonList(touched));
        });
    }

    /** 区域填充：fromType 非空时仅替换匹配方块；否则整区域填充。 */
    public ActionResult fill(String worldName,
                             int x1, int y1, int z1,
                             int x2, int y2, int z2,
                             String toType, String fromType, String tool) {
        return MainThreadHelper.callSync(() -> {
            World world = resolveWorld(worldName);
            if (world == null) return new ActionResult(false, "World not found: " + worldName);

            BlockData toData = null;
            Material to;
            if (toType != null && toType.contains("[")) {
                toData = EnumValidator.blockData(toType);
                to = toData.getMaterial();
            } else {
                to = EnumValidator.material(toType);
            }
            if (!to.isBlock()) return new ActionResult(false, "Not a block type: " + toType);
            Material from = null;
            if (fromType != null && !fromType.trim().isEmpty()) {
                from = EnumValidator.material(fromType);
                if (!from.isBlock()) return new ActionResult(false, "Not a block type: " + fromType);
            }

            int minX = Math.min(x1, x2), maxX = Math.max(x1, x2);
            int minY = Math.min(y1, y2), maxY = Math.max(y1, y2);
            int minZ = Math.min(z1, z2), maxZ = Math.max(z1, z2);
            long total = (long) (maxX - minX + 1) * (maxY - minY + 1) * (maxZ - minZ + 1);
            if (total > REGION_LIMIT) {
                Map<String, Object> data = new LinkedHashMap<>();
                data.put("error_code", "AREA_TOO_LARGE");
                data.put("limit", REGION_LIMIT);
                data.put("requested", total);
                return new ActionResult(false, "Fill area exceeds limit " + REGION_LIMIT, data);
            }

            Map<String, Integer> beforeCounts = countBlockTypes(world, minX, minY, minZ, maxX, maxY, maxZ);
            emitVerifyStart(tool, typeCountsMap(beforeCounts));
            int changed = 0;
            for (int x = minX; x <= maxX; x++) {
                for (int y = minY; y <= maxY; y++) {
                    for (int z = minZ; z <= maxZ; z++) {
                        Block block = world.getBlockAt(x, y, z);
                        if (from == null || block.getType() == from) {
                            if (toData != null) {
                                block.setBlockData(toData);
                            } else {
                                block.setType(to);
                            }
                            changed++;
                        }
                    }
                }
            }
            Map<String, Integer> afterCounts = countBlockTypes(world, minX, minY, minZ, maxX, maxY, maxZ);

            Object before = typeCountsMap(beforeCounts);
            Object after = typeCountsMap(afterCounts);
            emitVerifyEnd(tool, changed > 0, changed);
            TouchedObject touched = new TouchedObject("block_region",
                    regionId(world.getName(), minX, minY, minZ, maxX, maxY, maxZ),
                    TouchedObject.STATUS_MODIFIED,
                    regionSnapshot(world.getName(), minX, minY, minZ, maxX, maxY, maxZ,
                            to.name(), changed, afterCounts));
            return ActionResult.write(true, "Filled " + changed + " blocks with " + to.name(),
                    true, before, after, changed, Collections.singletonList(touched));
        });
    }

    /** 区域克隆：把源区域 BlockData 复制到偏移 (dx,dy,dz) 后，先整体快照再回写，避免源/目标重叠污染。 */
    public ActionResult clone(String worldName,
                              int x1, int y1, int z1,
                              int x2, int y2, int z2,
                              int dx, int dy, int dz, boolean mask, String tool) {
        return MainThreadHelper.callSync(() -> {
            World world = resolveWorld(worldName);
            if (world == null) return new ActionResult(false, "World not found: " + worldName);

            int minX = Math.min(x1, x2), maxX = Math.max(x1, x2);
            int minY = Math.min(y1, y2), maxY = Math.max(y1, y2);
            int minZ = Math.min(z1, z2), maxZ = Math.max(z1, z2);
            int sx = maxX - minX + 1, sy = maxY - minY + 1, sz = maxZ - minZ + 1;
            long total = (long) sx * sy * sz;
            if (total > REGION_LIMIT) {
                Map<String, Object> data = new LinkedHashMap<>();
                data.put("error_code", "AREA_TOO_LARGE");
                data.put("limit", REGION_LIMIT);
                data.put("requested", total);
                return new ActionResult(false, "Clone area exceeds limit " + REGION_LIMIT, data);
            }

            BlockData[][][] source = new BlockData[sx][sy][sz];
            for (int x = 0; x < sx; x++) {
                for (int y = 0; y < sy; y++) {
                    for (int z = 0; z < sz; z++) {
                        source[x][y][z] = world.getBlockAt(minX + x, minY + y, minZ + z).getBlockData();
                    }
                }
            }

            emitVerifyStart(tool, null);
            int copied = 0;
            for (int x = 0; x < sx; x++) {
                for (int y = 0; y < sy; y++) {
                    for (int z = 0; z < sz; z++) {
                        BlockData data = source[x][y][z];
                        if (mask && data.getMaterial().isAir()) continue;
                        world.getBlockAt(minX + x + dx, minY + y + dy, minZ + z + dz).setBlockData(data);
                        copied++;
                    }
                }
            }

            emitVerifyEnd(tool, copied > 0, copied);
            TouchedObject touched = new TouchedObject("block_region",
                    regionId(world.getName(), minX, minY, minZ, maxX, maxY, maxZ),
                    TouchedObject.STATUS_MODIFIED,
                    cloneSnapshot(world.getName(), minX, minY, minZ, maxX, maxY, maxZ,
                            dx, dy, dz, copied));
            return ActionResult.write(true, "Cloned " + copied + " blocks", true, null, null, copied,
                    Collections.singletonList(touched));
        });
    }

    // ── 内部工具 ─────────────────────────────────────────────────

    private void emitVerifyStart(String tool, Object expectedState) {
        if (tool == null || tool.isEmpty()) return;
        Map<String, Object> data = new LinkedHashMap<>();
        data.put("tool", tool);
        data.put("expected_state", expectedState);
        broadcastVerify("verify_start", data);
    }

    private void emitVerifyEnd(String tool, boolean achieved, Object diffSummary) {
        if (tool == null || tool.isEmpty()) return;
        Map<String, Object> data = new LinkedHashMap<>();
        data.put("tool", tool);
        data.put("achieved", achieved);
        data.put("diff_summary", diffSummary);
        broadcastVerify("verify_end", data);
    }

    private void broadcastVerify(String eventType, Map<String, Object> data) {
        if (!broadcaster.isConnected()) return;
        broadcaster.broadcast(new EventMessage(eventType, System.currentTimeMillis() / 1000, data));
    }

    private World resolveWorld(String worldName) {
        if (worldName != null && !worldName.isEmpty()) {
            return Bukkit.getWorld(worldName);
        }
        return Bukkit.getWorlds().get(0);
    }

    private Map<String, Object> emptyScanData() {
        Map<String, Object> data = new LinkedHashMap<>();
        data.put("blocks", Collections.emptyList());
        data.put("skipped_chunks", Collections.emptyList());
        return data;
    }

    private Map<String, Object> snapshot(Block block) {
        Map<String, Object> map = new LinkedHashMap<>();
        map.put("type", block.getType().name());
        map.put("data", block.getBlockData().getAsString());
        return map;
    }

    private Map<String, Object> diff(Object before, Object after) {
        Map<String, Object> map = new LinkedHashMap<>();
        map.put("before", before);
        map.put("after", after);
        return map;
    }

    private String blockId(String world, int x, int y, int z) {
        return world + ":" + x + "," + y + "," + z;
    }

    private String regionId(String world, int x1, int y1, int z1, int x2, int y2, int z2) {
        return world + ":" + x1 + "," + y1 + "," + z1 + ".." + x2 + "," + y2 + "," + z2;
    }

    private Map<String, Object> blockSnapshot(String world, int x, int y, int z, String materialName) {
        Map<String, Object> snapshot = new LinkedHashMap<>();
        snapshot.put("world", world);
        snapshot.put("x", x);
        snapshot.put("y", y);
        snapshot.put("z", z);
        snapshot.put("type", materialName);
        return snapshot;
    }

    private Map<String, Object> regionSnapshot(String world, int x1, int y1, int z1,
                                               int x2, int y2, int z2, String materialName, int count,
                                               Map<String, Integer> afterCounts) {
        Map<String, Object> snapshot = new LinkedHashMap<>();
        snapshot.put("world", world);
        snapshot.put("bounds", x1 + "," + y1 + "," + z1 + ".." + x2 + "," + y2 + "," + z2);
        snapshot.put("type", materialName);
        snapshot.put("count", count);
        snapshot.put("types", typeCountsMap(afterCounts));
        return snapshot;
    }

    private Map<String, Object> cloneSnapshot(String world, int x1, int y1, int z1,
                                              int x2, int y2, int z2, int dx, int dy, int dz, int count) {
        Map<String, Object> snapshot = new LinkedHashMap<>();
        snapshot.put("world", world);
        snapshot.put("bounds", x1 + "," + y1 + "," + z1 + ".." + x2 + "," + y2 + "," + z2);
        snapshot.put("dx", dx);
        snapshot.put("dy", dy);
        snapshot.put("dz", dz);
        snapshot.put("count", count);
        return snapshot;
    }

    private Map<String, Integer> countBlockTypes(World world,
                                                  int minX, int minY, int minZ,
                                                  int maxX, int maxY, int maxZ) {
        Map<String, Integer> counts = new LinkedHashMap<>();
        for (int x = minX; x <= maxX; x++) {
            for (int y = minY; y <= maxY; y++) {
                for (int z = minZ; z <= maxZ; z++) {
                    Material type = world.getBlockAt(x, y, z).getType();
                    if (type.isAir()) continue;
                    counts.merge(type.name(), 1, Integer::sum);
                }
            }
        }
        return counts;
    }

    private Map<String, Object> typeCountsMap(Map<String, Integer> counts) {
        Map<String, Object> map = new LinkedHashMap<>();
        counts.forEach(map::put);
        return map;
    }

    private BlockState buildBlockState(Block block, World world) {
        BlockState state = new BlockState();
        state.x = block.getX();
        state.y = block.getY();
        state.z = block.getZ();
        state.world = world.getName();
        state.type = block.getType().name();
        state.material = block.getType().name();
        state.isSolid = block.getType().isSolid();
        state.isFlammable = block.getType().isFlammable();
        state.isBurnable = block.getType().isBurnable();
        state.isOccluding = block.getType().isOccluding();
        state.isEmpty = block.getType().isEmpty();
        state.isLiquid = block.isLiquid();
        state.hardness = block.getType().getHardness();
        state.blastResistance = block.getType().getBlastResistance();
        state.lightLevel = block.getLightLevel();

        // Block data
        state.blockData = new HashMap<>();
        state.blockData.put("biome", block.getBiome().name());
        state.blockData.put("temperature", block.getTemperature());
        state.blockData.put("isPowered", block.isBlockPowered());

        return state;
    }
}