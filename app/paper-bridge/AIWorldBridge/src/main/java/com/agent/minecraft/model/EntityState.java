package com.agent.minecraft.model;

import java.util.Map;

public class EntityState {
    public String uuid;
    public String type;
    public String name;
    public String world;
    public double x;
    public double y;
    public double z;
    public double health;
    public double maxHealth;
    public boolean isAlive;
    public boolean hasAI;
    public String customName;
    public Map<String, Object> attributes;
    public Map<String, Object> metadata;
}