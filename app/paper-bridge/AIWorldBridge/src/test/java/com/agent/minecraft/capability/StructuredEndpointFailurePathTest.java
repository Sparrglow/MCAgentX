package com.agent.minecraft.capability;

import com.agent.minecraft.model.ActionResult;
import org.bukkit.Bukkit;
import org.bukkit.World;
import org.junit.jupiter.api.Test;
import org.mockito.MockedStatic;

import java.util.List;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

/**
 * 结构化端点失败路径单测（REFACTOR_TASK.md 第 9 章第 1 条）：
 * 世界不存在 / 区块未加载 / 选择器语法错误。
 *
 * <p>通过 {@code mockStatic(Bukkit.class)} 桩住静态方法，并把主线程直通
 * （{@code Bukkit.isPrimaryThread()} 返回 true）让 callSync 直接执行 lambda，
 * 因此无需真实 Paper 服务器。成功路径（真实方块写入等）依赖真实服务器，由
 * 端到端冒烟覆盖。</p>
 */
class StructuredEndpointFailurePathTest {

    @Test
    void setBlockWorldNotFoundReturnsFailure() {
        try (MockedStatic<Bukkit> bukkit = mockStatic(Bukkit.class)) {
            bukkit.when(Bukkit::isPrimaryThread).thenReturn(true);
            bukkit.when(() -> Bukkit.getWorld("nonexistent")).thenReturn(null);

            BlockCapability cap = new BlockCapability();
            ActionResult result = cap.setBlock("nonexistent", 0, 64, 0, "stone", null);

            assertFalse(result.success);
            assertTrue(result.message.contains("World not found"), result.message);
        }
    }

    @Test
    void selectorSyntaxErrorThrowsValidationException() {
        try (MockedStatic<Bukkit> bukkit = mockStatic(Bukkit.class)) {
            bukkit.when(Bukkit::isPrimaryThread).thenReturn(true);
            bukkit.when(() -> Bukkit.selectEntities(any(), anyString()))
                    .thenThrow(new IllegalArgumentException("invalid selector"));

            EntityCapability cap = new EntityCapability();
            ValidationException e = assertThrows(ValidationException.class,
                    () -> cap.tag("@e[type=!!!]", "t", "add"));

            assertEquals("INVALID_SELECTOR", e.getErrorCode());
            assertEquals("@e[type=!!!]", e.getInput());
        }
    }

    @Test
    void scanAreaChunkNotLoadedSkipsChunk() {
        World world = mock(World.class);
        when(world.getMinHeight()).thenReturn(-64);
        when(world.getMaxHeight()).thenReturn(320);
        when(world.isChunkLoaded(anyInt(), anyInt())).thenReturn(false);

        try (MockedStatic<Bukkit> bukkit = mockStatic(Bukkit.class)) {
            bukkit.when(Bukkit::isPrimaryThread).thenReturn(true);
            bukkit.when(() -> Bukkit.getWorld("world")).thenReturn(world);

            BlockCapability cap = new BlockCapability();
            ActionResult result = cap.scanArea("world", 0, 64, 0, 15, 64, 15);

            assertTrue(result.success);
            @SuppressWarnings("unchecked")
            List<List<Integer>> skipped = (List<List<Integer>>) result.data.get("skipped_chunks");
            assertNotNull(skipped);
            assertEquals(1, skipped.size());
            assertEquals(List.of(0, 0), skipped.get(0));
            assertTrue(((List<?>) result.data.get("blocks")).isEmpty());
        }
    }
}