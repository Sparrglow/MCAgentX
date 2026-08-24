package com.agent.minecraft.capability;

import org.bukkit.Bukkit;
import org.bukkit.Difficulty;
import org.bukkit.GameMode;
import org.bukkit.Material;
import org.bukkit.Particle;
import org.bukkit.attribute.Attribute;
import org.bukkit.block.data.BlockData;
import org.bukkit.entity.EntityType;
import org.junit.jupiter.api.Test;
import org.mockito.MockedStatic;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.mockStatic;

/**
 * EnumValidator 纯单元测试：只依赖 paper-api 枚举的静态解析，无需 Bukkit 服务器。
 * 覆盖成功解析与失败抛 ValidationException（含 error_code / input / hint 三要素）。
 */
class EnumValidatorTest {

    @Test
    void materialResolvesLeniently() {
        assertEquals(Material.STONE, EnumValidator.material("stone"));
        assertEquals(Material.STONE, EnumValidator.material("minecraft:stone"));
    }

    @Test
    void materialInvalidThrowsWithClosestHint() {
        ValidationException e = assertThrows(ValidationException.class,
                () -> EnumValidator.material("stone_s_lab"));
        assertEquals("INVALID_MATERIAL", e.getErrorCode());
        assertEquals("stone_s_lab", e.getInput());
        assertNotNull(e.getHint());
        assertTrue(e.getHint().startsWith("closest:"));
        assertTrue(e.getHint().contains("stone_slab"), "hint 应给出最近候选 stone_slab，实际: " + e.getHint());
    }

    @Test
    void materialBlankThrows() {
        ValidationException e = assertThrows(ValidationException.class,
                () -> EnumValidator.material("   "));
        assertEquals("INVALID_MATERIAL", e.getErrorCode());
    }

    @Test
    void blockDataResolvesFullBlockState() {
        try (MockedStatic<Bukkit> bukkit = mockStatic(Bukkit.class)) {
            BlockData parsed = mock(BlockData.class);
            bukkit.when(() -> Bukkit.createBlockData("minecraft:spruce_log[axis=z]"))
                    .thenReturn(parsed);
            assertSame(parsed, EnumValidator.blockData("minecraft:spruce_log[axis=z]"));
        }
    }

    @Test
    void blockDataInvalidMaterialSegmentThrowsWithHint() {
        // 材质段解析失败发生在调用 Bukkit.createBlockData 之前，无需 mock Bukkit。
        ValidationException e = assertThrows(ValidationException.class,
                () -> EnumValidator.blockData("oak_stair[facing=east]"));
        assertEquals("INVALID_MATERIAL", e.getErrorCode());
        assertEquals("oak_stair[facing=east]", e.getInput());
        assertNotNull(e.getHint());
        assertTrue(e.getHint().contains("oak_stairs"), "hint 应指向最近候选 oak_stairs，实际: " + e.getHint());
    }

    @Test
    void blockDataInvalidStateThrowsWithHint() {
        try (MockedStatic<Bukkit> bukkit = mockStatic(Bukkit.class)) {
            bukkit.when(() -> Bukkit.createBlockData("oak_stairs[facing=sideways]"))
                    .thenThrow(new IllegalArgumentException("bad block state"));
            ValidationException e = assertThrows(ValidationException.class,
                    () -> EnumValidator.blockData("oak_stairs[facing=sideways]"));
            assertEquals("INVALID_MATERIAL", e.getErrorCode());
            assertNotNull(e.getHint());
            assertTrue(e.getHint().contains("oak_stairs"), "hint 应保留材质段候选 oak_stairs，实际: " + e.getHint());
        }
    }

    @Test
    void particleResolvesOldEnumNames() {
        assertEquals(Particle.FLAME, EnumValidator.particle("flame"));
        assertEquals(Particle.REDSTONE, EnumValidator.particle("minecraft:redstone"));
    }

    @Test
    void particleInvalidThrows() {
        ValidationException e = assertThrows(ValidationException.class,
                () -> EnumValidator.particle("no_such_particle"));
        assertEquals("INVALID_PARTICLE", e.getErrorCode());
        assertNotNull(e.getHint());
    }

    @Test
    void entityTypeResolves() {
        assertEquals(EntityType.ZOMBIE, EnumValidator.entityType("zombie"));
        assertEquals(EntityType.CREEPER, EnumValidator.entityType("minecraft:creeper"));
    }

    @Test
    void difficultyResolves() {
        assertEquals(Difficulty.PEACEFUL, EnumValidator.difficulty("peaceful"));
        assertEquals(Difficulty.HARD, EnumValidator.difficulty("hard"));
    }

    @Test
    void gameModeResolves() {
        assertEquals(GameMode.SURVIVAL, EnumValidator.gameMode("survival"));
        assertEquals(GameMode.CREATIVE, EnumValidator.gameMode("creative"));
    }

    @Test
    void attributeResolves() {
        assertEquals(Attribute.GENERIC_MOVEMENT_SPEED,
                EnumValidator.attribute("generic_movement_speed"));
    }
}