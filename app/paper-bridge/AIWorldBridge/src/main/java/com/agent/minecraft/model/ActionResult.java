package com.agent.minecraft.model;

import com.google.gson.annotations.SerializedName;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

public class ActionResult {
    public boolean success;
    public String message;
    public Map<String, Object> data;

    /** 本次写操作触及的持久对象（L2 捕获源）；null = 纯读/无持久变更。序列化为 snake_case。 */
    @SerializedName("touched_objects")
    public List<TouchedObject> touchedObjects;

    public ActionResult(boolean success, String message) {
        this.success = success;
        this.message = message;
    }

    public ActionResult(boolean success, String message, Map<String, Object> data) {
        this.success = success;
        this.message = message;
        this.data = data;
    }

    /**
     * 世界状态写操作统一响应：data 固定含 {achieved, state_before, state_after, diff}
     * 四字段（硬约束 5）。diff 无意义时可传 null，其余字段由调用方提供。
     */
    public static ActionResult write(boolean success, String message, boolean achieved,
                                     Object stateBefore, Object stateAfter, Object diff) {
        Map<String, Object> data = new LinkedHashMap<>();
        data.put("achieved", achieved);
        data.put("state_before", stateBefore);
        data.put("state_after", stateAfter);
        data.put("diff", diff);
        return new ActionResult(success, message, data);
    }

    /** 同 {@link #write}，并附带 touched_objects（L2 捕获）。touchedObjects 为 null 时等价于旧函数。 */
    public static ActionResult write(boolean success, String message, boolean achieved,
                                     Object stateBefore, Object stateAfter, Object diff,
                                     List<TouchedObject> touchedObjects) {
        ActionResult result = write(success, message, achieved, stateBefore, stateAfter, diff);
        result.touchedObjects = touchedObjects;
        return result;
    }
}