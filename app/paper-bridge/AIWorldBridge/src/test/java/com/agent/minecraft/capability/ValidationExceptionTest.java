package com.agent.minecraft.capability;

import org.junit.jupiter.api.Test;

import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;

/**
 * ValidationException 纯单元测试：三要素（error_code / input / hint）存取
 * 与 toData() 序列化结构（Router 捕获后转 HTTP 400 结构化错误所用的契约）。
 */
class ValidationExceptionTest {

    @Test
    void carriesStructuredFields() {
        ValidationException e = new ValidationException(
                "INVALID_MATERIAL", "stone_s_lab", "closest: minecraft:stone_slab");
        assertEquals("INVALID_MATERIAL", e.getErrorCode());
        assertEquals("stone_s_lab", e.getInput());
        assertEquals("closest: minecraft:stone_slab", e.getHint());
    }

    @Test
    void toDataSerializesContractShape() {
        ValidationException e = new ValidationException("INVALID_SELECTOR", "@e[bad", "syntax error");
        Map<String, Object> data = e.toData();
        assertEquals("INVALID_SELECTOR", data.get("error_code"));
        assertEquals("@e[bad", data.get("input"));
        assertEquals("syntax error", data.get("hint"));
        assertEquals(3, data.size());
    }

    @Test
    void messageFormatIncludesTypeAndInput() {
        ValidationException e = new ValidationException("INVALID_MATERIAL", "stone_s_lab", null);
        assertTrue(e.getMessage().contains("Invalid material: 'stone_s_lab'"), e.getMessage());
        assertFalse(e.getMessage().contains("("));
    }

    @Test
    void nullHintOmitsParenthetical() {
        ValidationException e = new ValidationException("INVALID_PARTICLE", "nope", "");
        assertEquals("INVALID_PARTICLE", e.getErrorCode());
        assertFalse(e.getMessage().contains("("));
    }
}