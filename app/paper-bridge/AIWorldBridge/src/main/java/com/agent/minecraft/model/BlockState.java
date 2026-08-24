package com.agent.minecraft.model;

import java.util.Map;

public class BlockState {
    public int x;
    public int y;
    public int z;
    public String world;
    public String type;
    public String material;
    public boolean isSolid;
    public boolean isFlammable;
    public boolean isBurnable;
    public boolean isOccluding;
    public boolean isEmpty;
    public boolean isLiquid;
    public float hardness;
    public float blastResistance;
    public int lightLevel;
    public Map<String, Object> blockData;
}