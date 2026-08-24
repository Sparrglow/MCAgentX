package com.agent.minecraft.communication;

public class JsonResponse {

    private boolean success;
    private Object data;
    private ErrorInfo error;

    public JsonResponse(boolean success, Object data, ErrorInfo error) {
        this.success = success;
        this.data = data;
        this.error = error;
    }

    public static JsonResponse success(Object data) {
        return new JsonResponse(true, data, null);
    }

    public static JsonResponse error(String code, String message) {
        return new JsonResponse(false, null, new ErrorInfo(code, message, null));
    }

    public static JsonResponse error(String code, String message, Object errorData) {
        return new JsonResponse(false, null, new ErrorInfo(code, message, errorData));
    }

    public static class ErrorInfo {
        private String code;
        private String message;
        private Object data;

        public ErrorInfo(String code, String message, Object data) {
            this.code = code;
            this.message = message;
            this.data = data;
        }

        public String getCode() {
            return code;
        }

        public String getMessage() {
            return message;
        }

        public Object getData() {
            return data;
        }
    }
}