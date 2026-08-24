package com.agent.minecraft.capability;

import com.agent.minecraft.communication.MainThreadHelper;
import com.agent.minecraft.model.ActionResult;
import com.agent.minecraft.model.BatchResult;
import org.bukkit.Bukkit;
import org.bukkit.World;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.TimeUnit;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Execute Minecraft console commands via {@link Bukkit#dispatchCommand}.
 *
 * <p>输出捕获由 {@link CaptureSender} 直接承接：命令反馈进入 sender 的私有缓冲区，
 * 天然无其他插件日志混入，也不需要轮询等待异步日志落地。</p>
 */
public class CommandCapability {

    // 命令语义失败判定：dispatchCommand 返回 true 不代表命令真正成功 ——
    // Brigadier 语法错误时仍返回 true，错误文本会作为失败信息进入 sender。
    // 因此基于捕获到的输出做语义匹配，把这类情况判为失败。
    // 每条规则的文案以 Paper 1.20.1 真实服务器冒烟实测为准（见 REFACTOR_TASK.md §3.3
    // "仅凭实测输出补充规则，禁止凭记忆加正则"）：
    //   - CHUNK_NOT_LOADED / SETBLOCK_FAILED：区块未加载是 fallback 高频失败。
    //     实测 setblock 远距离未加载坐标输出 "Could not set the block"；
    //     "is not loaded" 仍保留为 Paper 部分未加载区块操作的防御性匹配。
    //   - OUT_OF_WORLD：实测越世界边界输出 "That position is out of this world!"。
    //   - UNKNOWN_COMMAND：未知命令 / 参数不完整（两条 Brigadier 文本互不包含，都保留）。
    //   - INVALID_ARGUMENT：命令参数类型错误（"Incorrect argument for command"），
    //     以及非法方块名（"Unknown block type '<id>'"）等参数级错误。
    //   - NO_PLAYER / NO_ENTITY：命令目标玩家 / 实体不存在（实测 "No entity was found"）。
    //   - UNKNOWN_STRUCTURE：实测 "There is no structure with type \"...\""。
    //   - UNKNOWN_BIOME：实测 "Can't find element '...' of type 'minecraft:worldgen/biome'"。
    //   - NO_TARGET：@e/@p 选择器无匹配。
    //   - 刻意不把 "No blocks were filled" 判为错误：fill air 清理空区域时该提示
    //     是正常成功（区域本就没有方块需替换），判错会让 Agent 误以为失败而陷入重试。
    private static final class ErrorRule {
        final String code;
        final Pattern pattern;

        ErrorRule(String code, String regex) {
            this.code = code;
            this.pattern = Pattern.compile(regex);
        }
    }

    private static final List<ErrorRule> COMMAND_ERROR_RULES = List.of(
        new ErrorRule("CHUNK_NOT_LOADED", "is not loaded"),
        new ErrorRule("SETBLOCK_FAILED", "Could not set the block"),
        new ErrorRule("OUT_OF_WORLD", "out of this world"),
        new ErrorRule("UNKNOWN_COMMAND", "Unknown command"),
        new ErrorRule("UNKNOWN_COMMAND", "Unknown or incomplete command"),
        new ErrorRule("INVALID_ARGUMENT", "Incorrect argument for command"),
        new ErrorRule("INVALID_ARGUMENT", "Unknown block type"),
        new ErrorRule("NO_PLAYER", "No player was found"),
        new ErrorRule("NO_ENTITY", "No entity was found"),
        new ErrorRule("UNKNOWN_STRUCTURE", "There is no structure with type"),
        new ErrorRule("UNKNOWN_BIOME", "Can't find element"),
        new ErrorRule("NO_TARGET", "No targets matched selector"),
        // data get block 作用于非方块实体（stone/air 等无 NBT）时返回
        // "The target block is not a block entity"，属运行期 NBT 失败（§3.3 实测补充）。
        new ErrorRule("NO_DATA", "is not a block entity")
    );

    // ─────────────────────────────────────────────────────────────

    public ActionResult execute(String command) {
        if (command == null || command.trim().isEmpty()) {
            return new ActionResult(false, "Command cannot be empty");
        }
        // 预加载目标区块（HTTP 线程，非 main thread）：setblock/fill/clone/data merge block
        // 等命令在未加载区块上会触发同步区块加载，冻结 main thread 导致 callSync 超时
        // （实测 TPS 正常时每次仍固定卡 10s 并返回 500）。先加载区块，命令执行时毫秒完成。
        preloadCommandChunks(command);
        return MainThreadHelper.callSync(() -> executeCore(command));
    }

    /**
     * Execute a batch of commands. Each command is dispatched on the main thread
     * independently; individual failures do not abort the batch and are reported
     * per-item via {@link BatchResult}.
     */
    public BatchResult executeBatch(List<String> commands) {
        if (commands == null || commands.isEmpty()) {
            return new BatchResult();
        }

        BatchResult batch = new BatchResult();
        batch.total = commands.size();
        batch.results = new ArrayList<>();

        for (int i = 0; i < commands.size(); i++) {
            // 每条命令单独 callSync，而不是把整批循环包进一次 callSync：
            // 否则批内任何一条命令触发的长耗时操作都会让 main thread 长时间被占用，
            // 服务器 tick 冻结、后续命令全部排队等待。批内不做 sleep，
            // 节奏由 Python 端已有的批间隔控制。
            final int index = i;
            ActionResult r = MainThreadHelper.callSync(() -> executeCore(commands.get(index)));

            BatchResult.ItemResult item = new BatchResult.ItemResult();
            item.index = index;
            item.success = r.success;
            item.message = r.message;
            if (!r.success) {
                item.errorCode = classifyErrorCode(r.message);
            }
            batch.results.add(item);
            if (r.success) {
                batch.successCount++;
            } else {
                batch.failedCount++;
            }
        }
        return batch;
    }

    /**
     * Execute a single command. Must be invoked on the Minecraft main thread.
     */
    private ActionResult executeCore(String command) {
        final String cmd = stripLeadingSlash(command.trim());
        CaptureSender sender = new CaptureSender();

        try {
            boolean result = Bukkit.dispatchCommand(sender.asCommandSender(), cmd);
            String output = sender.getOutput().trim();

            Map<String, Object> data = null;
            if (sender.isTruncated()) {
                data = new HashMap<>();
                data.put("isTruncated", true);
            }

            // dispatchCommand 返回 true 可能只是"命令被识别并调度"，
            // 语义失败（如区块未加载 / 越界）仍需根据输出判为失败。
            boolean semanticFailure = isErrorOutput(output);

            if (result && !semanticFailure) {
                if (!output.isEmpty()) {
                    return new ActionResult(true, output, data);
                }
                return new ActionResult(true, "Command executed: " + cmd, data);
            } else {
                if (!output.isEmpty()) {
                    return new ActionResult(false, output, data);
                }
                return new ActionResult(false, "Command failed: " + cmd, data);
            }
        } catch (Exception e) {
            return new ActionResult(false, "Command error: " + e.getMessage());
        }
    }

    // ── Helpers ─────────────────────────────────────────────────────

    /** 玩家习惯在命令前加 '/'，但 Bukkit.dispatchCommand 不接受带 '/' 的命令
     *  （带 '/' 会被 SimpleCommandMap 解析为未知命令）。统一在此规范化。 */
    private static String stripLeadingSlash(String command) {
        return command.startsWith("/") ? command.substring(1).trim() : command;
    }

    // ── 命令坐标区块预加载 ──────────────────────────────────────────
    // 匹配命令文本中任意位置的坐标（支持 execute ... run 嵌套），只处理绝对整数坐标，
    // 相对坐标（~）与实体坐标（^）无法预加载，跳过（多在玩家附近已加载区块内）。

    private static final Pattern PRELOAD_SETBLOCK = Pattern.compile(
        "setblock\\s+(-?\\d+)\\s+(-?\\d+)\\s+(-?\\d+)", Pattern.CASE_INSENSITIVE);
    private static final Pattern PRELOAD_DATA_MERGE = Pattern.compile(
        "data\\s+merge\\s+block\\s+(-?\\d+)\\s+(-?\\d+)\\s+(-?\\d+)", Pattern.CASE_INSENSITIVE);
    private static final Pattern PRELOAD_FILL = Pattern.compile(
        "fill\\s+(-?\\d+)\\s+(-?\\d+)\\s+(-?\\d+)\\s+(-?\\d+)\\s+(-?\\d+)\\s+(-?\\d+)",
        Pattern.CASE_INSENSITIVE);
    private static final Pattern PRELOAD_CLONE = Pattern.compile(
        "clone\\s+(-?\\d+)\\s+(-?\\d+)\\s+(-?\\d+)\\s+(-?\\d+)\\s+(-?\\d+)\\s+(-?\\d+)",
        Pattern.CASE_INSENSITIVE);

    /** 预加载区块数上限：超过视为大面积 fill/clone，交给命令自身处理（加载本身会消耗大量时间）。 */
    private static final int MAX_PRELOAD_CHUNKS = 25;

    private void preloadCommandChunks(String command) {
        if (command == null || command.isEmpty()) return;
        try {
            // 与 resolveWorld(null) 语义一致：命令默认作用主世界
            World world = Bukkit.getWorlds().get(0);
            Set<Long> chunks = new HashSet<>();
            // fill/clone 用 groupOffset=1（第一角）与 groupOffset=4（第二角）
            collectChunkCoords(PRELOAD_SETBLOCK, command, 1, chunks);
            collectChunkCoords(PRELOAD_DATA_MERGE, command, 1, chunks);
            collectChunkCoords(PRELOAD_FILL, command, 1, chunks);
            collectChunkCoords(PRELOAD_FILL, command, 4, chunks);
            collectChunkCoords(PRELOAD_CLONE, command, 1, chunks);
            collectChunkCoords(PRELOAD_CLONE, command, 4, chunks);
            if (chunks.isEmpty() || chunks.size() > MAX_PRELOAD_CHUNKS) return;

            for (long key : chunks) {
                int cx = (int) (key >> 32);
                int cz = (int) key;
                if (!world.isChunkLoaded(cx, cz)) {
                    // 异步加载并有限等待（HTTP 线程）：必须用 getChunkAtAsync，
                    // 不能用同步 loadChunk —— 同步加载远端未生成区块时，
                    // chunk 生成 finalize 需要 main thread，而 HTTP 线程持锁等待
                    // 会与 main thread 形成循环等待死锁（实测 main thread 冻结、
                    // 后续所有命令全挂）。异步加载期间不持 chunkMap 锁，安全。
                    // 5s 内未完成则放弃：命令层仍有 CHUNK_NOT_LOADED 错误规则兜底。
                    try {
                        world.getChunkAtAsync(cx, cz).get(5, TimeUnit.SECONDS);
                    } catch (Exception ignored) {
                        break;
                    }
                }
            }
        } catch (Exception ignored) {
            // 预加载失败不阻断命令执行，命令层仍有 CHUNK_NOT_LOADED 错误规则兜底
        }
    }

    private void collectChunkCoords(Pattern pattern, String command, int groupOffset, Set<Long> out) {
        Matcher m = pattern.matcher(command);
        while (m.find()) {
            try {
                int x = Integer.parseInt(m.group(groupOffset));
                int z = Integer.parseInt(m.group(groupOffset + 2));
                out.add((((long) (x >> 4)) << 32) | (z >> 4 & 0xFFFFFFFFL));
            } catch (NumberFormatException ignored) {}
        }
    }

    private static String classifyErrorCode(String output) {
        if (output == null || output.isEmpty()) return null;
        for (ErrorRule rule : COMMAND_ERROR_RULES) {
            if (rule.pattern.matcher(output).find()) return rule.code;
        }
        return null;
    }

    private static boolean isErrorOutput(String output) {
        return classifyErrorCode(output) != null;
    }
}