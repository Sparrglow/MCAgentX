package com.agent.minecraft.model;

import java.util.Map;

public class WorldState {
    public String name;
    public String dimension;
    public long time;
    public long fullTime;
    public boolean isThundering;
    public boolean hasStorm;
    public String weather;
    public String difficulty;
    public long seed;
    public int maxHeight;
    public int seaLevel;
    public String gameMode;
    public Map<String, String> gameRules;
    public int playerCount;
    public int entityCount;
    public int loadedChunks;
}