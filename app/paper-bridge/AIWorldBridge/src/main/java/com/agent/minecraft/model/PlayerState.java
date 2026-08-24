package com.agent.minecraft.model;

import java.util.Map;

public class PlayerState {
    public String name;
    public String uuid;
    public String displayName;
    public double health;
    public double maxHealth;
    public int foodLevel;
    public float saturation;
    public int level;
    public float experience;
    public String gameMode;
    public String world;
    public double x;
    public double y;
    public double z;
    public float yaw;
    public float pitch;
    public boolean isSneaking;
    public boolean isSprinting;
    public boolean isFlying;
    public boolean isOnline;
    public String address;
    public long lastPlayed;
    public Map<String, Object> equipment;
    public int inventorySize;
}