package com.agent.minecraft.capability;

import java.util.LinkedHashMap;
import java.util.Map;

/**
 * 枚举解析失败的结构化异常。
 *
 * <p>由 {@link EnumValidator} 抛出，携带 {@code error_code} / {@code input} /
 * {@code hint} 三要素（见 REFACTOR_TASK.md 3.4 第 3 条）。Router 捕获后转换为
 * HTTP 400 结构化错误，且保证此时未发生任何世界变更（校验先于写操作执行）。
 */
public class ValidationException extends RuntimeException {

    private final String errorCode;
    private final String input;
    private final String hint;

    public ValidationException(String errorCode, String input, String hint) {
        super(buildMessage(errorCode, input, hint));
        this.errorCode = errorCode;
        this.input = input;
        this.hint = hint;
    }

    public String getErrorCode() {
        return errorCode;
    }

    public String getInput() {
        return input;
    }

    public String getHint() {
        return hint;
    }

    /** 序列化为契约要求的 {error_code, input, hint} 结构。 */
    public Map<String, Object> toData() {
        Map<String, Object> data = new LinkedHashMap<>();
        data.put("error_code", errorCode);
        data.put("input", input);
        data.put("hint", hint);
        return data;
    }

    private static String buildMessage(String errorCode, String input, String hint) {
        String type = errorCode.startsWith("INVALID_")
                ? errorCode.substring("INVALID_".length()).toLowerCase()
                : errorCode.toLowerCase();
        StringBuilder sb = new StringBuilder("Invalid ")
                .append(type).append(": '").append(input).append('\'');
        if (hint != null && !hint.isEmpty()) {
            sb.append(" (").append(hint).append(')');
        }
        return sb.toString();
    }
}