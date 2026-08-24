package com.agent.minecraft.model;

import java.util.List;

/**
 * Result of a batch command execution.
 *
 * Unlike a single {@link ActionResult}, batch execution reports per-item
 * outcomes so the caller can pinpoint which command failed and why. This is
 * an execution-layer contract only — it carries no perception semantics.
 */
public class BatchResult {

    public int total;
    public int successCount;
    public int failedCount;
    public List<ItemResult> results;

    /**
     * Per-command outcome inside a batch.
     */
    public static class ItemResult {
        public int index;
        public boolean success;
        public String errorCode;
        public String message;
    }
}
