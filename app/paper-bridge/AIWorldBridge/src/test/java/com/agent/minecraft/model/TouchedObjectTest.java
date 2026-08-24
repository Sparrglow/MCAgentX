package com.agent.minecraft.model;

import com.google.gson.Gson;
import org.junit.jupiter.api.Test;

import java.util.LinkedHashMap;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;

class TouchedObjectTest {

    @Test
    void snapshotUnderLimitReturnedUnchanged() {
        Map<String, Object> snapshot = new LinkedHashMap<>();
        snapshot.put("type", "SKELETON");
        snapshot.put("x", 1.0);
        assertSame(snapshot, TouchedObject.truncateSnapshot(snapshot));
    }

    @Test
    void snapshotOverLimitTruncatedAndMarked() {
        Map<String, Object> snapshot = new LinkedHashMap<>();
        snapshot.put("note", "x".repeat(1000));
        snapshot.put("type", "SKELETON");

        Map<String, Object> result = TouchedObject.truncateSnapshot(snapshot);

        assertEquals(Boolean.TRUE, result.get("_truncated"));
        String json = new Gson().toJson(result);
        assertTrue(json.length() <= TouchedObject.MAX_SNAPSHOT_CHARS,
                "截断后仍超过上限: " + json.length() + " -> " + json);
    }

    @Test
    void nullSnapshotStaysNull() {
        assertNull(TouchedObject.truncateSnapshot(null));
    }

    @Test
    void constructorTruncatesOversizedSnapshot() {
        Map<String, Object> snapshot = new LinkedHashMap<>();
        snapshot.put("note", "y".repeat(2000));
        TouchedObject touched = new TouchedObject("block", "world:0,0,0",
                TouchedObject.STATUS_MODIFIED, snapshot);
        assertEquals(Boolean.TRUE, touched.snapshot.get("_truncated"));
    }
}