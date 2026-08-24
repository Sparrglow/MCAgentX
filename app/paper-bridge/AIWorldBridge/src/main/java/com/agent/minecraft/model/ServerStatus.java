package com.agent.minecraft.model;

import java.util.List;

public class ServerStatus {
    public String version;
    public String bukkitVersion;
    public String motd;
    public int onlinePlayers;
    public int maxPlayers;
    public double tps;
    public long uptimeSeconds;
    public List<String> worlds;
    public String difficulty;
    public String gamemode;
}