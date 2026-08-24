package com.agent.minecraft.capability;

import org.bukkit.Bukkit;
import org.bukkit.Difficulty;
import org.bukkit.GameMode;
import org.bukkit.Material;
import org.bukkit.Particle;
import org.bukkit.attribute.Attribute;
import org.bukkit.block.data.BlockData;
import org.bukkit.entity.EntityType;

import java.util.Locale;

/**
 * 全部枚举解析的唯一入口。
 *
 * <p>测试通过版本：<b>Paper 1.20.1</b>（1.20.1-R0.1-SNAPSHOT）。未来升级 MC
 * 版本时只允许改这一个文件（含枚举名映射），其余 Capability 禁止直接调用
 * {@code Material.getMaterial()} / {@code Particle.valueOf()} 等解析方法。</p>
 *
 * <p>解析失败抛出 {@link ValidationException}，hint 使用编辑距离给出最近候选
 * （如输入 "stone_s_lab" → "closest: minecraft:stone_slab"）。</p>
 */
public final class EnumValidator {

    private EnumValidator() {}

    /** 不带前缀、不区分大小写的宽容匹配，失败时给最近候选。 */
    public static Material material(String input) {
        if (isBlank(input)) {
            throw new ValidationException("INVALID_MATERIAL", input, null);
        }
        Material material = Material.matchMaterial(input, false);
        if (material == null) {
            throw new ValidationException("INVALID_MATERIAL", input, closestMaterial(input));
        }
        return material;
    }

    /**
     * 解析完整 block state 串（含 '['，如 {@code "minecraft:oak_stairs[facing=east]"}）。
     *
     * <p>材质段（'[' 之前）先经 {@link Material#matchMaterial(String, boolean)} 校验，
     * 失败给出最近候选；随后用 {@link Bukkit#createBlockData(String)} 解析完整串。
     * 状态段非法时同样抛 {@code INVALID_MATERIAL}，hint/候选规则与 {@link #material(String)}
     * 一致。仅用于方块写入上下文（含 '[' 即视为 block state 串），物品/玩家路径仍走
     * {@link #material(String)}。</p>
     */
    public static BlockData blockData(String input) {
        if (isBlank(input)) {
            throw new ValidationException("INVALID_MATERIAL", input, null);
        }
        String trimmed = input.trim();
        int bracket = trimmed.indexOf('[');
        String materialSegment = bracket > 0 ? trimmed.substring(0, bracket).trim() : "";
        Material material = Material.matchMaterial(materialSegment, false);
        if (material == null) {
            throw new ValidationException("INVALID_MATERIAL", input, closestMaterial(materialSegment));
        }
        try {
            return Bukkit.createBlockData(trimmed);
        } catch (IllegalArgumentException ex) {
            throw new ValidationException("INVALID_MATERIAL", input, closestMaterial(materialSegment));
        }
    }

    public static Particle particle(String input) {
        if (isBlank(input)) {
            throw new ValidationException("INVALID_PARTICLE", input, null);
        }
        Particle value = enumByName(Particle.values(), input);
        if (value == null) {
            throw new ValidationException("INVALID_PARTICLE", input, closestEnum(Particle.values(), input, "particle"));
        }
        return value;
    }

    public static EntityType entityType(String input) {
        if (isBlank(input)) {
            throw new ValidationException("INVALID_ENTITY_TYPE", input, null);
        }
        EntityType value = enumByName(EntityType.values(), input);
        if (value == null) {
            throw new ValidationException("INVALID_ENTITY_TYPE", input, closestEnum(EntityType.values(), input, "entity type"));
        }
        return value;
    }

    public static Difficulty difficulty(String input) {
        if (isBlank(input)) {
            throw new ValidationException("INVALID_DIFFICULTY", input, null);
        }
        Difficulty value = enumByName(Difficulty.values(), input);
        if (value == null) {
            throw new ValidationException("INVALID_DIFFICULTY", input, closestEnum(Difficulty.values(), input, "difficulty"));
        }
        return value;
    }

    public static GameMode gameMode(String input) {
        if (isBlank(input)) {
            throw new ValidationException("INVALID_GAMEMODE", input, null);
        }
        GameMode value = enumByName(GameMode.values(), input);
        if (value == null) {
            throw new ValidationException("INVALID_GAMEMODE", input, closestEnum(GameMode.values(), input, "gamemode"));
        }
        return value;
    }

    public static Attribute attribute(String input) {
        if (isBlank(input)) {
            throw new ValidationException("INVALID_ATTRIBUTE", input, null);
        }
        Attribute value = enumByName(Attribute.values(), input);
        if (value == null) {
            throw new ValidationException("INVALID_ATTRIBUTE", input, closestEnum(Attribute.values(), input, "attribute"));
        }
        return value;
    }

    // ── 内部工具 ─────────────────────────────────────────────────

    private static boolean isBlank(String s) {
        return s == null || s.trim().isEmpty();
    }

    private static String normalize(String input) {
        String s = input.trim();
        int colon = s.lastIndexOf(':');
        if (colon >= 0 && colon < s.length() - 1) {
            s = s.substring(colon + 1);
        }
        return s.toUpperCase(Locale.ROOT);
    }

    private static <E extends Enum<E>> E enumByName(E[] values, String input) {
        String name = normalize(input);
        for (E value : values) {
            if (value.name().equals(name)) {
                return value;
            }
        }
        return null;
    }

    private static String closestMaterial(String input) {
        String target = normForDistance(input);
        String best = null;
        int bestDistance = Integer.MAX_VALUE;
        for (Material material : Material.values()) {
            // 跳过 Legacy 材料：getKey() 对 LEGACY_* 会抛
            // IllegalArgumentException（"Cannot get key of Legacy Material"），
            // 它们只在旧版数据结构迁移路径出现，不属于 1.20.1 候选域。
            if (material.isLegacy()) continue;
            int distance = levenshtein(target, material.getKey().getKey());
            if (distance < bestDistance) {
                bestDistance = distance;
                best = material.getKey().toString();
            }
        }
        return best == null ? null : "closest: " + best;
    }

    private static <E extends Enum<E>> String closestEnum(E[] values, String input, String typeLabel) {
        String target = normForDistance(input);
        String best = null;
        int bestDistance = Integer.MAX_VALUE;
        for (E value : values) {
            int distance = levenshtein(target, value.name().toLowerCase(Locale.ROOT));
            if (distance < bestDistance) {
                bestDistance = distance;
                best = value.name();
            }
        }
        return best == null ? null : "closest: " + typeLabel + "=" + best;
    }

    private static String normForDistance(String input) {
        String s = input.trim().toLowerCase(Locale.ROOT);
        int colon = s.lastIndexOf(':');
        if (colon >= 0 && colon < s.length() - 1) {
            s = s.substring(colon + 1);
        }
        return s;
    }

    /** 经典 Levenshtein 编辑距离。 */
    private static int levenshtein(String a, String b) {
        int n = a.length();
        int m = b.length();
        int[] prev = new int[m + 1];
        int[] curr = new int[m + 1];
        for (int j = 0; j <= m; j++) {
            prev[j] = j;
        }
        for (int i = 1; i <= n; i++) {
            curr[0] = i;
            for (int j = 1; j <= m; j++) {
                int cost = a.charAt(i - 1) == b.charAt(j - 1) ? 0 : 1;
                curr[j] = Math.min(Math.min(curr[j - 1] + 1, prev[j] + 1), prev[j - 1] + cost);
            }
            int[] tmp = prev;
            prev = curr;
            curr = tmp;
        }
        return prev[m];
    }
}