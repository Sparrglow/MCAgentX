package com.agent.minecraft.integrations.adapters;

/**
 * Adapter 读端点业务异常：携带 HTTP 状态码与 Bridge 统一 error code。
 * Router 捕获后序列化为 JsonResponse.error(code, message)。
 */
public class AdapterException extends RuntimeException {

    private final int status;

    public AdapterException(int status, String code, String message) {
        super(message);
        this.status = status;
        this.code = code;
    }

    public int getStatus() {
        return status;
    }

    public String getCode() {
        return code;
    }

    private final String code;
}