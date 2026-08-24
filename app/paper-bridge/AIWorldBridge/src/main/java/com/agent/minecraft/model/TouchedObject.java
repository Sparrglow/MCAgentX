package com.agent.minecraft.model;

import com.google.gson.Gson;

import java.util.LinkedHashMap;
import java.util.Map;

/**
 * 对象注册表条目（L2）：任务级对象工作集的最小单元。
 * 由各 Capability 在写操作成功后机械产生（不经过 LLM），
 * Python 侧对 kind 是不透明字符串（零硬编码红线验收对象）。
 */
public class TouchedObject {

    public static final String STATUS_CREATED = "created";
    public static final String STATUS_MODIFIED = "modified";
    public static final String STATUS_REMOVED = "removed";

    /** snapshot 序列化上限（任务书 2.3）。 */
    public static final int MAX_SNAPSHOT_CHARS = 300;

    private static final Gson GSON = new Gson();

    public String kind;
    public String id;
    public String status;
    public Map<String, Object> snapshot;

    public TouchedObject(String kind, String id, String status, Map<String, Object> snapshot) {
        this.kind = kind;
        this.id = id;
        this.status = status;
        this.snapshot = truncateSnapshot(snapshot);
    }

    /**
     * 通用截断：保证 snapshot 序列化后不超过 {@link #MAX_SNAPSHOT_CHARS}。
     * 未超限原样返回；超限时截断超长字符串值并打入 {@code _truncated} 标记。
     */
    public static Map<String, Object> truncateSnapshot(Map<String, Object> snapshot) {
        if (snapshot == null) {
            return null;
        }
        String full = GSON.toJson(snapshot);
        if (full.length() <= MAX_SNAPSHOT_CHARS) {
            return snapshot;
        }
        Map<String, Object> result = new LinkedHashMap<>();
        for (Map.Entry<String, Object> entry : snapshot.entrySet()) {
            Object value = entry.getValue();
            if (value instanceof String && ((String) value).length() > 60) {
                result.put(entry.getKey(), ((String) value).substring(0, 60) + "…");
            } else {
                result.put(entry.getKey(), value);
            }
        }
        result.put("_truncated", true);
        return result;
    }
}