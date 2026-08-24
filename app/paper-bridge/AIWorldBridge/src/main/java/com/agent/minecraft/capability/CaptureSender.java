package com.agent.minecraft.capability;

import net.kyori.adventure.text.Component;
import net.kyori.adventure.text.serializer.legacy.LegacyComponentSerializer;
import org.bukkit.Bukkit;
import org.bukkit.command.CommandSender;

import java.util.regex.Pattern;

/**
 * Captures the feedback emitted by a command into a private buffer, instead of
 * letting it land in the server's global log stream.
 *
 * <h3>为何不直接实现 {@code CommandSender}（对 REFACTOR_TASK.md §5.1 的偏离）</h3>
 * 初版方案是让本类直接 {@code implements CommandSender} 并重写
 * {@code sendMessage(String)} 来承接输出。但 Paper 1.20.1 的
 * {@code org.bukkit.craftbukkit.v1_20_R1.command.VanillaCommandWrapper#getListener}
 * 只接受 Player / BlockCommandSender / 控制台 sender /
 * {@code ProxiedNativeCommandSender} / Paper 的 {@code FeedbackForwardingSender}
 * 等少数几种内置 sender，对自定义 {@code CommandSender} 直接抛
 * {@code IllegalArgumentException: Cannot make ... a vanilla command listener}，
 * 导致 vanilla 命令（time / locate / setblock / fill ...）全部失败。
 *
 * <p>Paper 提供的公共 API {@link Bukkit#createCommandSender} 返回的
 * {@code FeedbackForwardingSender} 恰被 {@code getListener} 识别，且其反馈以
 * {@link Component} 形式转发给消费者。因此本类改为<b>包装</b>一个
 * {@code createCommandSender} 返回的 sender，把每条 {@code Component} 反馈用
 * {@link LegacyComponentSerializer}（与 {@code CommandSender} 默认的
 * {@code sendMessage(Component)} → {@code sendMessage(String)} 转换一致）序列化后
 * 追加进缓冲区。捕获语义不变，只是绕开了 vanilla 命令 listener 的类型限制。</p>
 */
public final class CaptureSender {

    /** 输出字符上限（沿用原命令捕获的 10,000）：防止 /help 之类命令把缓冲区撑爆。 */
    private static final int MAX_CHARS = 10_000;

    /** Legacy 格式化码（§[0-9a-fk-or]）：剥离后得到纯文本，避免给 LLM 下发无效装饰字符。 */
    private static final Pattern LEGACY_FORMAT = Pattern.compile("\u00a7[0-9a-fk-or]");

    private final StringBuilder buffer = new StringBuilder();
    private boolean truncated = false;
    private final CommandSender delegate;

    public CaptureSender() {
        this.delegate = Bukkit.createCommandSender(this::capture);
    }

    private void capture(Component message) {
        if (message == null || truncated) {
            return;
        }
        String line = LegacyComponentSerializer.legacySection().serialize(message);
        if (line == null) {
            return;
        }
        line = LEGACY_FORMAT.matcher(line).replaceAll("");
        buffer.append(line).append('\n');
        if (buffer.length() > MAX_CHARS) {
            buffer.setLength(MAX_CHARS);
            truncated = true;
        }
    }

    /** 返回真正用于 {@link Bukkit#dispatchCommand} 的 sender。 */
    public CommandSender asCommandSender() {
        return delegate;
    }

    /** 返回捕获到的原始输出（按消息换行），末尾可能有空白，调用方自行 trim。 */
    public String getOutput() {
        return buffer.toString();
    }

    /** 输出是否因超过 {@link #MAX_CHARS} 被截断。 */
    public boolean isTruncated() {
        return truncated;
    }
}