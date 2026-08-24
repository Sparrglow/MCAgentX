package com.agent.minecraft.event;

import java.util.Map;
import java.util.UUID;

/**
 * A reactive rule: when [eventType] fires and [condition] matches,
 * execute [action] with [actionType].
 *
 * Supported event types:
 *   projectile_hit       — arrow/trident/snowball hits something
 *   projectile_launch    — projectile is fired
 *   entity_damage_by_entity — one entity damages another
 *   entity_damage        — entity takes damage
 *   player_join / player_quit / player_move
 *   block_break / block_place
 *
 * Supported action types:
 *   command   — execute a Minecraft command (supports ~target~, ~x~, ~y~, ~z~ placeholders)
 *   particle  — spawn particles
 *   sound     — play a sound
 *   explosion — create an explosion
 *   lightning — summon a lightning bolt
 */
public class ReactiveRule {
    private final String id;
    private final String eventType;
    private final Map<String, Object> condition;
    private final String actionType;
    private final Map<String, Object> actionData;

    public ReactiveRule(String eventType, Map<String, Object> condition,
                        String actionType, Map<String, Object> actionData) {
        this.id = UUID.randomUUID().toString().substring(0, 8);
        this.eventType = eventType;
        this.condition = condition;
        this.actionType = actionType;
        this.actionData = actionData;
    }

    public String getId() { return id; }
    public String getEventType() { return eventType; }
    public Map<String, Object> getCondition() { return condition; }
    public String getActionType() { return actionType; }
    public Map<String, Object> getActionData() { return actionData; }

    /** Check if a condition key-value matches the event data. */
    public boolean matchesCondition(String key, Object value) {
        if (condition == null || condition.isEmpty()) return true;
        Object expected = condition.get(key);
        if (expected == null) return true; // no condition on this key
        return expected.toString().equalsIgnoreCase(value.toString());
    }
}