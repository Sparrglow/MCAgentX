package com.agent.minecraft.capability;

import com.agent.minecraft.communication.MainThreadHelper;
import com.agent.minecraft.model.ActionResult;
import com.agent.minecraft.model.TouchedObject;
import org.bukkit.Bukkit;
import org.bukkit.scoreboard.Objective;
import org.bukkit.scoreboard.Score;
import org.bukkit.scoreboard.Scoreboard;

import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * 计分板能力：统一收敛到 /api/v1/scoreboard/op 一个端点，
 * op ∈ {create_objective, set_score, add_score, reset_score}。
 */
public class ScoreboardCapability {

    public ActionResult op(String op, String objectiveName, String target, Integer value, String criteria) {
        return MainThreadHelper.callSync(() -> doOp(op, objectiveName, target, value, criteria));
    }

    private ActionResult doOp(String op, String objectiveName, String target, Integer value, String criteria) {
        if (op == null || op.trim().isEmpty()) {
            return new ActionResult(false, "Missing scoreboard op");
        }
        Scoreboard board = Bukkit.getScoreboardManager().getMainScoreboard();

        switch (op.trim().toLowerCase()) {
            case "create_objective":
                return createObjective(board, objectiveName, criteria);
            case "set_score":
                return setScore(board, objectiveName, target, value);
            case "add_score":
                return addScore(board, objectiveName, target, value);
            case "reset_score":
                return resetScore(board, objectiveName, target);
            default:
                return new ActionResult(false, "Unknown scoreboard op: " + op);
        }
    }

    private ActionResult createObjective(Scoreboard board, String name, String criteria) {
        if (name == null || name.trim().isEmpty()) {
            return new ActionResult(false, "Missing objective name");
        }
        String criterion = (criteria == null || criteria.trim().isEmpty()) ? "dummy" : criteria.trim().toLowerCase();

        Objective existing = board.getObjective(name);
        Map<String, Object> data = new LinkedHashMap<>();
        data.put("state_before", existing != null ? name : null);
        data.put("state_after", name);

        if (existing == null) {
            board.registerNewObjective(name, criterion);
        }
        Objective created = board.getObjective(name);
        boolean achieved = created != null;
        data.put("achieved", achieved);
        data.put("diff", null);
        ActionResult result = new ActionResult(achieved, achieved
                ? "Objective " + name + " ready (criteria=" + criterion + ")"
                : "Failed to create objective " + name, data);
        if (achieved) {
            result.touchedObjects = scoreboardTouched(name, "create_objective");
        }
        return result;
    }

    private ActionResult setScore(Scoreboard board, String objectiveName, String target, Integer value) {
        if (objectiveName == null || target == null || value == null) {
            return new ActionResult(false, "set_score requires objective, target and value");
        }
        Objective objective = board.getObjective(objectiveName);
        if (objective == null) {
            return new ActionResult(false, "Objective not found: " + objectiveName);
        }

        Score score = objective.getScore(target);
        int before = score.getScore();
        score.setScore(value);
        int after = score.getScore();

        Map<String, Object> data = new LinkedHashMap<>();
        data.put("achieved", after == value);
        data.put("state_before", before);
        data.put("state_after", after);
        data.put("diff", after - before);
        ActionResult result = new ActionResult(after == value, "Set score of " + target + " to " + value, data);
        if (result.success) {
            result.touchedObjects = scoreboardTouched(objectiveName, "set_score");
        }
        return result;
    }

    private ActionResult addScore(Scoreboard board, String objectiveName, String target, Integer value) {
        if (objectiveName == null || target == null || value == null) {
            return new ActionResult(false, "add_score requires objective, target and value");
        }
        Objective objective = board.getObjective(objectiveName);
        if (objective == null) {
            return new ActionResult(false, "Objective not found: " + objectiveName);
        }

        Score score = objective.getScore(target);
        int before = score.getScore();
        int expected = before + value;
        score.setScore(expected);
        int after = score.getScore();

        Map<String, Object> data = new LinkedHashMap<>();
        data.put("achieved", after == expected);
        data.put("state_before", before);
        data.put("state_after", after);
        data.put("diff", after - before);
        ActionResult result = new ActionResult(after == expected, "Added " + value + " to " + target + " => " + after, data);
        if (result.success) {
            result.touchedObjects = scoreboardTouched(objectiveName, "add_score");
        }
        return result;
    }

    private ActionResult resetScore(Scoreboard board, String objectiveName, String target) {
        if (target == null) {
            return new ActionResult(false, "reset_score requires target");
        }

        Map<String, Object> data = new LinkedHashMap<>();
        if (objectiveName != null && !objectiveName.trim().isEmpty()) {
            Objective objective = board.getObjective(objectiveName);
            if (objective == null) {
                return new ActionResult(false, "Objective not found: " + objectiveName);
            }
            Score score = objective.getScore(target);
            boolean wasSet = score.isScoreSet();
            int before = wasSet ? score.getScore() : 0;
            if (wasSet) {
                score.resetScore();
            }
            boolean achieved = !objective.getScore(target).isScoreSet();
            data.put("achieved", achieved);
            data.put("state_before", wasSet ? before : null);
            data.put("state_after", null);
            data.put("diff", wasSet ? -before : 0);
            ActionResult result = new ActionResult(achieved, "Reset score of " + target + " in " + objectiveName, data);
            if (achieved) {
                result.touchedObjects = scoreboardTouched(objectiveName, "reset_score");
            }
            return result;
        }

        board.resetScores(target);
        data.put("achieved", true);
        data.put("state_before", null);
        data.put("state_after", null);
        data.put("diff", null);
        ActionResult result = new ActionResult(true, "Reset all scores of " + target, data);
        result.touchedObjects = scoreboardTouched(target, "reset_score");
        return result;
    }

    private List<TouchedObject> scoreboardTouched(String objective, String op) {
        Map<String, Object> snapshot = new LinkedHashMap<>();
        snapshot.put("objective", objective);
        snapshot.put("op", op);
        return Collections.singletonList(new TouchedObject("scoreboard", objective,
                TouchedObject.STATUS_MODIFIED, snapshot));
    }
}