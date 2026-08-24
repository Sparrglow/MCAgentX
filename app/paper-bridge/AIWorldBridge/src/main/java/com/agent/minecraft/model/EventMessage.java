package com.agent.minecraft.model;

import java.util.Map;

public class EventMessage {
    public String type;
    public long timestamp;
    public Map<String, Object> data;

    public EventMessage() {}

    public EventMessage(String type, long timestamp, Map<String, Object> data) {
        this.type = type;
        this.timestamp = timestamp;
        this.data = data;
    }
}