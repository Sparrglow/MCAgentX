package com.agent.minecraft.debug;

import com.agent.minecraft.capability.CaptureSender;
import com.agent.minecraft.capability.CommandCapability;
import com.agent.minecraft.capability.EntityCapability;
import com.agent.minecraft.model.ActionResult;
import org.bukkit.Bukkit;
import org.bukkit.command.Command;
import org.bukkit.command.CommandExecutor;
import org.bukkit.command.CommandSender;
import org.bukkit.plugin.Plugin;

import java.util.ArrayList;
import java.util.List;

/**
 * 一键诊断 CaptureSender 全链路。
 *
 * <p>在游戏内或控制台输入 {@code /captest} 即可运行全套 8 项检查，
 * 结果同时输出到服务器日志和命令执行者聊天框。</p>
 *
 * <h3>诊断项</h3>
 * <ol>
 *   <li>T1 线程检查 — 确认命令在主线程执行</li>
 *   <li>T2 基础捕获 — {@code time query day}（必有输出），验证 capture 回调触发</li>
 *   <li>T3 vanilla 无输出命令 — {@code summon zombie}，验证 dispatch 返回 true 但 output 为空</li>
 *   <li>T4 错误输出捕获 — 故意执行未知命令，验证错误文本被捕获</li>
 *   <li>T5 颜色码剥离 — {@code tellraw} 输出带 § 格式码文本，验证被剥离</li>
 *   <li>T6 输出截断 — {@code help} 大量输出，验证 truncated 标记</li>
 *   <li>T7 EntityCapability 路径 — 直接调用 spawnEntity，验证结构化端点（不经过 CaptureSender）</li>
 *   <li>T8 CommandCapability 完整路径 — 调用 commandCap.execute，模拟 HTTP 层完整调用</li>
 * </ol>
 */
public final class CaptureTestCommand implements CommandExecutor {

    private final Plugin plugin;
    private final CommandCapability commandCap;
    private final EntityCapability entityCap;

    public CaptureTestCommand(Plugin plugin) {
        this.plugin = plugin;
        this.commandCap = new CommandCapability();
        this.entityCap = new EntityCapability();
    }

    @Override
    public boolean onCommand(CommandSender sender, Command command, String label, String[] args) {
        List<String> report = new ArrayList<>();
        report.add("========== CaptureSender 链路诊断 ==========");

        int pass = 0, fail = 0, warn = 0;

        // T1 线程检查
        Result r1 = testThread();
        report.add(r1.format());
        pass += r1.pass ? 1 : 0; fail += r1.pass ? 0 : 1;

        // T2 基础捕获（time query day — 必有输出）
        Result r2 = testBasicCapture();
        report.add(r2.format());
        pass += r2.pass ? 1 : 0; fail += r2.pass ? 0 : 1;

        // T3 vanilla 无输出命令（summon zombie — 成功但无反馈）
        Result r3 = testVanillaNoOutput();
        report.add(r3.format());
        pass += r3.pass ? 1 : 0; fail += r3.pass ? 0 : 1;
        if (r3.warning) warn++;

        // T4 错误输出捕获
        Result r4 = testErrorCapture();
        report.add(r4.format());
        pass += r4.pass ? 1 : 0; fail += r4.pass ? 0 : 1;

        // T5 颜色码剥离
        Result r5 = testColorStripping();
        report.add(r5.format());
        pass += r5.pass ? 1 : 0; fail += r5.pass ? 0 : 1;

        // T6 输出截断（help）
        Result r6 = testTruncation();
        report.add(r6.format());
        pass += r6.pass ? 1 : 0; fail += r6.pass ? 0 : 1;
        if (r6.warning) warn++;

        // T7 EntityCapability.spawnEntity 路径（结构化端点，不经过 CaptureSender）
        Result r7 = testEntityCapabilityPath();
        report.add(r7.format());
        pass += r7.pass ? 1 : 0; fail += r7.pass ? 0 : 1;

        // T8 CommandCapability.execute 完整路径（模拟 HTTP 调用）
        Result r8 = testCommandCapabilityFullPath();
        report.add(r8.format());
        pass += r8.pass ? 1 : 0; fail += r8.pass ? 0 : 1;

        // 清理测试生成的僵尸
        cleanupTestEntities();

        report.add("");
        report.add(String.format("结果: %d 通过 / %d 失败 / %d 警告", pass, fail, warn));
        report.add("==============================================");

        // 输出到日志和执行者
        for (String line : report) {
            plugin.getLogger().info(line);
            sender.sendMessage(line);
        }

        if (fail > 0) {
            sender.sendMessage("§c存在失败项，请查看上方详情排查。");
        } else {
            sender.sendMessage("§a全部通过！CaptureSender 链路工作正常。");
            if (warn > 0) {
                sender.sendMessage("§e注意：存在警告项（如 summon 无输出是原版正常行为，非 bug）。");
            }
        }

        return true;
    }

    // ── T1 线程检查 ──────────────────────────────────────────────

    private Result testThread() {
        boolean isMain = Bukkit.isPrimaryThread();
        if (isMain) {
            return Result.pass("T1 线程检查", "当前在主线程执行 (Bukkit.isPrimaryThread=true)");
        } else {
            return Result.fail("T1 线程检查", "不在主线程！dispatchCommand 必须在主线程调用");
        }
    }

    // ── T2 基础捕获 ──────────────────────────────────────────────

    private Result testBasicCapture() {
        try {
            CaptureSender cap = new CaptureSender();
            boolean ok = Bukkit.dispatchCommand(cap.asCommandSender(), "time query day");
            String output = cap.getOutput().trim();

            if (!ok) {
                return Result.fail("T2 基础捕获(time query day)",
                        "dispatchCommand 返回 false，命令未被识别");
            }
            if (output.isEmpty()) {
                return Result.fail("T2 基础捕获(time query day)",
                        "dispatch 返回 true 但捕获输出为空！capture 回调可能未触发");
            }
            // time query day 输出形如 "The time is 1234"
            return Result.pass("T2 基础捕获(time query day)",
                    String.format("dispatch=true, output.length=%d, output=[%s]",
                            output.length(), truncate(output, 80)));
        } catch (Exception e) {
            return Result.fail("T2 基础捕获(time query day)", "异常: " + e.getMessage());
        }
    }

    // ── T3 vanilla 无输出命令 ────────────────────────────────────

    private Result testVanillaNoOutput() {
        try {
            CaptureSender cap = new CaptureSender();
            boolean ok = Bukkit.dispatchCommand(cap.asCommandSender(), "summon zombie ~ ~1 ~");
            String output = cap.getOutput().trim();

            if (!ok) {
                return Result.fail("T3 vanilla无输出(summon zombie)",
                        "dispatchCommand 返回 false，summon 命令执行失败");
            }
            // summon 成功时原版不输出任何反馈，这是正常行为
            if (output.isEmpty()) {
                return Result.pass("T3 vanilla无输出(summon zombie)",
                        "dispatch=true, output为空 — 这是原版 summon 成功的正常行为（无反馈）。" +
                        "⚠️ LLM 若依赖 output 判断成功会误判，需用 dispatch 返回值或实体计数补偿。")
                        .withWarning();
            }
            // 有些版本/配置下 summon 可能有输出
            return Result.pass("T3 vanilla无输出(summon zombie)",
                    String.format("dispatch=true, output.length=%d, output=[%s]（此版本有输出）",
                            output.length(), truncate(output, 80)));
        } catch (Exception e) {
            return Result.fail("T3 vanilla无输出(summon zombie)", "异常: " + e.getMessage());
        }
    }

    // ── T4 错误输出捕获 ──────────────────────────────────────────

    private Result testErrorCapture() {
        try {
            CaptureSender cap = new CaptureSender();
            // 故意用一个不存在的命令
            boolean ok = Bukkit.dispatchCommand(cap.asCommandSender(), "thisisnotarealcommandxyz123");
            String output = cap.getOutput().trim();

            // Brigadier 对未知命令可能返回 true（被识别为不完整命令）但输出错误文本
            if (output.isEmpty()) {
                return Result.fail("T4 错误输出捕获(未知命令)",
                        "未捕获到错误输出！未知命令应该有错误反馈文本");
            }
            return Result.pass("T4 错误输出捕获(未知命令)",
                    String.format("dispatch=%b, output.length=%d, output=[%s]",
                            ok, output.length(), truncate(output, 80)));
        } catch (Exception e) {
            return Result.fail("T4 错误输出捕获(未知命令)", "异常: " + e.getMessage());
        }
    }

    // ── T5 颜色码剥离 ────────────────────────────────────────────

    private Result testColorStripping() {
        try {
            CaptureSender cap = new CaptureSender();
            // tellraw 输出带颜色和格式的文本
            String tellraw = "tellraw @s {\"text\":\"GREEN_BOLD_TEXT\",\"color\":\"green\",\"bold\":true}";
            boolean ok = Bukkit.dispatchCommand(cap.asCommandSender(), tellraw);
            String output = cap.getOutput().trim();

            if (!ok) {
                return Result.fail("T5 颜色码剥离(tellraw)", "dispatchCommand 返回 false");
            }
            if (output.isEmpty()) {
                return Result.fail("T5 颜色码剥离(tellraw)", "捕获输出为空");
            }
            // 检查是否还有 § 格式码残留
            boolean hasLegacy = output.contains("\u00a7");
            if (hasLegacy) {
                return Result.fail("T5 颜色码剥离(tellraw)",
                        String.format("输出中仍有 § 格式码残留！output=[%s]", truncate(output, 80)));
            }
            // 检查纯文本是否保留
            if (!output.contains("GREEN_BOLD_TEXT")) {
                return Result.fail("T5 颜色码剥离(tellraw)",
                        String.format("纯文本内容丢失！output=[%s]", truncate(output, 80)));
            }
            return Result.pass("T5 颜色码剥离(tellraw)",
                    String.format("§ 码已剥离, 纯文本保留, output=[%s]", truncate(output, 80)));
        } catch (Exception e) {
            return Result.fail("T5 颜色码剥离(tellraw)", "异常: " + e.getMessage());
        }
    }

    // ── T6 输出截断 ──────────────────────────────────────────────

    private Result testTruncation() {
        try {
            CaptureSender cap = new CaptureSender();
            // help 命令会输出大量文本
            boolean ok = Bukkit.dispatchCommand(cap.asCommandSender(), "help");
            String output = cap.getOutput();
            boolean truncated = cap.isTruncated();

            if (!ok) {
                return Result.fail("T6 输出截断(help)", "dispatchCommand 返回 false");
            }
            if (output.length() < 100) {
                return Result.fail("T6 输出截断(help)",
                        String.format("help 输出过短 length=%d，可能 capture 未正常工作", output.length()));
            }
            if (truncated) {
                return Result.pass("T6 输出截断(help)",
                        String.format("output.length=%d, truncated=true — 截断机制正常工作",
                                output.length()))
                        .withWarning();
            }
            // 没被截断也正常（help 输出可能没到 10000 字符）
            return Result.pass("T6 输出截断(help)",
                    String.format("output.length=%d, truncated=false — 未达上限（help 输出不足 10000 字符，正常）",
                            output.length()));
        } catch (Exception e) {
            return Result.fail("T6 输出截断(help)", "异常: " + e.getMessage());
        }
    }

    // ── T7 EntityCapability.spawnEntity 路径 ─────────────────────

    private Result testEntityCapabilityPath() {
        try {
            // 直接调用结构化端点（不经过 CaptureSender）
            ActionResult result = entityCap.spawnEntity(null, "zombie", 0, 64, 0);

            if (!result.success) {
                return Result.fail("T7 EntityCapability.spawnEntity",
                        "返回失败: " + result.message);
            }
            // 结构化端点应该返回 uuid 等信息
            String uuid = result.data != null && result.data.get("uuid") != null
                    ? result.data.get("uuid").toString() : "null";
            return Result.pass("T7 EntityCapability.spawnEntity",
                    String.format("success=true, message=[%s], uuid=%s（此路径不经过 CaptureSender）",
                            truncate(result.message, 60), truncate(uuid, 40)));
        } catch (Exception e) {
            return Result.fail("T7 EntityCapability.spawnEntity", "异常: " + e.getMessage());
        }
    }

    // ── T8 CommandCapability.execute 完整路径 ─────────────────────

    private Result testCommandCapabilityFullPath() {
        try {
            // 模拟 HTTP 层调用：commandCap.execute 内部会 callSync 切主线程
            // 但我们已经在主线程，callSync 会直接执行（避免自死锁）
            ActionResult result = commandCap.execute("time query day");

            if (!result.success) {
                return Result.fail("T8 CommandCapability.execute(time query day)",
                        "返回失败: " + result.message);
            }
            if (result.message == null || result.message.isEmpty()) {
                return Result.fail("T8 CommandCapability.execute(time query day)",
                        "返回消息为空");
            }
            return Result.pass("T8 CommandCapability.execute(time query day)",
                    String.format("success=true, message=[%s]", truncate(result.message, 80)));
        } catch (Exception e) {
            return Result.fail("T8 CommandCapability.execute(time query day)",
                    "异常: " + e.getMessage() + "（注意：execute 内部会 callSync，在主线程直接执行）");
        }
    }

    // ── 清理 ──────────────────────────────────────────────────────

    private void cleanupTestEntities() {
        try {
            // 清理测试生成的僵尸（限制数量，避免误杀玩家附近正常生物）
            Bukkit.dispatchCommand(Bukkit.getConsoleSender(),
                    "kill @e[type=zombie,x=0,y=60,z=0,dx=10,dy=10,dz=10,limit=10]");
        } catch (Exception ignored) {}
    }

    // ── 工具 ──────────────────────────────────────────────────────

    private static String truncate(String s, int max) {
        if (s == null) return "null";
        if (s.length() <= max) return s;
        return s.substring(0, max) + "...(" + s.length() + "chars)";
    }

    // ── 结果模型 ──────────────────────────────────────────────────

    private static final class Result {
        final String name;
        final String detail;
        final boolean pass;
        boolean warning;

        private Result(String name, String detail, boolean pass) {
            this.name = name;
            this.detail = detail;
            this.pass = pass;
        }

        static Result pass(String name, String detail) {
            return new Result(name, detail, true);
        }

        static Result fail(String name, String detail) {
            return new Result(name, detail, false);
        }

        Result withWarning() {
            this.warning = true;
            return this;
        }

        String format() {
            String icon = pass ? "§a[PASS]§r" : "§c[FAIL]§r";
            String warnTag = warning ? " §e[WARN]§r" : "";
            return String.format("%s%s %s — %s", icon, warnTag, name, detail);
        }
    }
}
