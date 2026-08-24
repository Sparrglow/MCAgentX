package com.agent.minecraft.model;

import com.google.gson.Gson;
import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;

/**
 * ActionResult 写操作四字段契约（硬约束 5）：{achieved, state_before, state_after, diff}。
 */
class ActionResultTest {

    @Test
    void writeIncludesAllFourFields() {
        ActionResult r = ActionResult.write(true, "ok", true,
                Map.of("type", "AIR"), Map.of("type", "STONE"), 1);
        assertTrue(r.success);
        assertEquals("ok", r.message);
        assertEquals(Boolean.TRUE, r.data.get("achieved"));
        assertEquals(Map.of("type", "AIR"), r.data.get("state_before"));
        assertEquals(Map.of("type", "STONE"), r.data.get("state_after"));
        assertEquals(1, r.data.get("diff"));
    }

    @Test
    void writeAllowsNullDiff() {
        // diff 在无意义场景可省（硬约束 5），但字段仍应存在
        ActionResult r = ActionResult.write(true, "spawned", true, null, Map.of("x", 1), null);
        assertEquals(4, r.data.size());
        assertTrue(r.data.containsKey("diff"));
        assertNull(r.data.get("diff"));
        assertEquals(Map.of("x", 1), r.data.get("state_after"));
    }

    @Test
    void failureResultCarriesNoData() {
        ActionResult r = new ActionResult(false, "World not found: foo");
        assertFalse(r.success);
        assertEquals("World not found: foo", r.message);
        assertNull(r.data);
    }

    @Test
    void writeWithoutTouchedObjectsOmitsField() {
        ActionResult r = ActionResult.write(true, "ok", true, null, Map.of("x", 1), null);
        assertNull(r.touchedObjects);
        String json = new Gson().toJson(r);
        assertFalse(json.contains("touched_objects"), json);
    }

    @Test
    void writeWithTouchedObjectsSerializesSnakeCase() {
        TouchedObject touched = new TouchedObject("entity", "uuid-1", "created",
                Map.of("type", "SKELETON", "x", 1.0));
        ActionResult r = ActionResult.write(true, "spawned", true, null, null, null,
                List.of(touched));

        assertNotNull(r.touchedObjects);
        assertEquals(1, r.touchedObjects.size());

        String json = new Gson().toJson(r);
        assertTrue(json.contains("\"touched_objects\""), json);
        assertTrue(json.contains("\"kind\":\"entity\""), json);
        assertTrue(json.contains("\"status\":\"created\""), json);
        assertTrue(json.contains("\"id\":\"uuid-1\""), json);
    }
}