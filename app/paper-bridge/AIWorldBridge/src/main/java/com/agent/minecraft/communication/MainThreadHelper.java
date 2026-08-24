package com.agent.minecraft.communication;

import org.bukkit.Bukkit;
import org.bukkit.plugin.Plugin;

import java.util.concurrent.Callable;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.logging.Level;
import java.util.logging.Logger;

/**
 * Dispatches synchronous work to the Minecraft main thread.
 * <p>
 * Capability classes use this for any Bukkit API call that is not
 * thread-safe (getEntities, getBlockAt, setTime, etc.).
 * Router stays on the HTTP thread for routing/auth/parsing.
 */
public final class MainThreadHelper {

    private static Plugin plugin;
    private static Logger logger;

    private MainThreadHelper() {}

    public static void init(Plugin plugin) {
        MainThreadHelper.plugin = plugin;
        MainThreadHelper.logger = plugin.getLogger();
    }

    /**
     * Run a Callable on the main thread and return its result.
     * Blocks the calling thread until the main thread completes.
     *
     * 超时从 10s 放宽到 30s：命令坐标已由 CommandCapability 预加载区块，
     * 正常路径毫秒级完成；30s 仅为极端情况（大区块生成/磁盘 I/O）兜底，
     * 避免把慢任务误判为失败导致 Agent 重复重试。
     */
    public static <T> T callSync(Callable<T> task) {
        // 已在主线程时直接执行，避免自死锁：若此处再投递同步调度任务，
        // 主线程正阻塞等待外层任务完成、永远等不到自己 → 固定等满超时。
        if (Bukkit.isPrimaryThread()) {
            try {
                return task.call();
            } catch (Exception e) {
                throw wrap(e);
            }
        }
        try {
            return Bukkit.getScheduler().callSyncMethod(plugin, task).get(30, TimeUnit.SECONDS);
        } catch (ExecutionException e) {
            throw wrap(e.getCause());
        } catch (Exception e) {
            throw wrap(e);
        }
    }

    /**
     * Run a Runnable on the main thread.
     * Blocks the calling thread until the main thread completes.
     */
    public static void runSync(Runnable task) {
        callSync(() -> {
            task.run();
            return null;
        });
    }

    private static RuntimeException wrap(Throwable t) {
        if (t instanceof RuntimeException) return (RuntimeException) t;
        return new RuntimeException("Main thread task failed: " + t.getMessage(), t);
    }
}