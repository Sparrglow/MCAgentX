package com.agent.minecraft.event;

import com.agent.minecraft.BridgePlugin;
import com.google.gson.Gson;
import com.google.gson.reflect.TypeToken;
import org.bukkit.*;
import org.bukkit.entity.Player;

import java.lang.reflect.Type;
import java.util.*;
import java.util.concurrent.ConcurrentHashMap;

/**
 * Manages reactive rules — server-side event-action mappings.
 *
 * When a Bukkit event fires, the ReactiveEventListener checks all registered
 * rules. If a rule matches (correct event type + condition), the action is
 * executed immediately on the main thread.
 */
public class ReactiveCapability {

    private static final Gson GSON = new Gson();
    private static final Type MAP_TYPE = new TypeToken<Map<String, Object>>() {}.getType();

    private final BridgePlugin plugin;
    private final Map<String, ReactiveRule> rules = new ConcurrentHashMap<>();

    public ReactiveCapability(BridgePlugin plugin) {
        this.plugin = plugin;
    }

    // ── Rule Management ──────────────────────────────────────────

    public ReactiveRule register(String eventType, Map<String, Object> condition,
                                 String actionType, Map<String, Object> actionData) {
        ReactiveRule rule = new ReactiveRule(eventType, condition, actionType, actionData);
        rules.put(rule.getId(), rule);
        plugin.getLogger().info("[Reactive] Registered rule " + rule.getId()
                + " | event=" + eventType + " action=" + actionType);
        return rule;
    }

    public boolean remove(String ruleId) {
        ReactiveRule removed = rules.remove(ruleId);
        if (removed != null) {
            plugin.getLogger().info("[Reactive] Removed rule " + ruleId);
        }
        return removed != null;
    }

    public void clear() {
        rules.clear();
    }

    public Collection<ReactiveRule> list() {
        return Collections.unmodifiableCollection(rules.values());
    }

    public Collection<ReactiveRule> getByEvent(String eventType) {
        List<ReactiveRule> matching = new ArrayList<>();
        for (ReactiveRule rule : rules.values()) {
            if (rule.getEventType().equals(eventType)) {
                matching.add(rule);
            }
        }
        return matching;
    }

    // ── Action Execution ─────────────────────────────────────────

    /**
     * Execute the action for a matching rule.
     * Called from the main thread by ReactiveEventListener.
     *
     * @param rule       The matched rule
     * @param context    Placeholder replacements (e.g., "x", "y", "z", "world")
     */
    @SuppressWarnings("unchecked")
    public void executeAction(ReactiveRule rule, Map<String, Object> context) {
        Map<String, Object> data = rule.getActionData();
        if (data == null) return;

        World world = context.containsKey("world")
                ? Bukkit.getWorld(context.get("world").toString())
                : Bukkit.getWorlds().get(0);
        if (world == null) return;

        double x = toDouble(context.get("x"));
        double y = toDouble(context.get("y"));
        double z = toDouble(context.get("z"));
        Location loc = new Location(world, x, y, z);

        switch (rule.getActionType()) {
            case "command":
                executeCommand(data, context);
                break;
            case "particle":
                executeParticle(data, world, loc);
                break;
            case "sound":
                executeSound(data, world, loc);
                break;
            case "explosion":
                executeExplosion(data, world, loc);
                break;
            case "lightning":
                world.strikeLightning(loc);
                break;
            default:
                plugin.getLogger().warning("[Reactive] Unknown action type: " + rule.getActionType());
        }
    }

    private void executeCommand(Map<String, Object> data, Map<String, Object> context) {
        String cmd = (String) data.get("command");
        if (cmd == null) return;

        // Replace placeholders: ~x~, ~y~, ~z~, ~target~, ~world~
        for (Map.Entry<String, Object> entry : context.entrySet()) {
            cmd = cmd.replace("~" + entry.getKey() + "~", String.valueOf(entry.getValue()));
        }

        Bukkit.dispatchCommand(Bukkit.getConsoleSender(), cmd);
    }

    private void executeParticle(Map<String, Object> data, World world, Location loc) {
        String particleName = (String) data.getOrDefault("type", "FLAME");
        Particle particle;
        try {
            particle = Particle.valueOf(particleName.toUpperCase());
        } catch (IllegalArgumentException e) {
            plugin.getLogger().warning("[Reactive] Unknown particle: " + particleName);
            return;
        }

        int count = toInt(data.getOrDefault("count", 30));
        double offsetX = toDouble(data.getOrDefault("offset_x", 0.5));
        double offsetY = toDouble(data.getOrDefault("offset_y", 0.5));
        double offsetZ = toDouble(data.getOrDefault("offset_z", 0.5));
        double speed = toDouble(data.getOrDefault("speed", 0.1));

        world.spawnParticle(particle, loc, count, offsetX, offsetY, offsetZ, speed);
    }

    private void executeSound(Map<String, Object> data, World world, Location loc) {
        String soundName = (String) data.getOrDefault("type", "ENTITY_GENERIC_EXPLODE");
        Sound sound;
        try {
            sound = Sound.valueOf(soundName.toUpperCase());
        } catch (IllegalArgumentException e) {
            plugin.getLogger().warning("[Reactive] Unknown sound: " + soundName);
            return;
        }

        float volume = (float) toDouble(data.getOrDefault("volume", 1.0));
        float pitch = (float) toDouble(data.getOrDefault("pitch", 1.0));

        world.playSound(loc, sound, volume, pitch);
    }

    private void executeExplosion(Map<String, Object> data, World world, Location loc) {
        float power = (float) toDouble(data.getOrDefault("power", 4.0));
        boolean setFire = (boolean) data.getOrDefault("fire", false);
        boolean breakBlocks = (boolean) data.getOrDefault("break_blocks", true);

        world.createExplosion(loc, power, setFire, breakBlocks);
    }

    // ── Serialization ────────────────────────────────────────────

    public Map<String, Object> ruleToMap(ReactiveRule rule) {
        Map<String, Object> map = new LinkedHashMap<>();
        map.put("id", rule.getId());
        map.put("event_type", rule.getEventType());
        map.put("condition", rule.getCondition());
        map.put("action_type", rule.getActionType());
        map.put("action_data", rule.getActionData());
        return map;
    }

    public List<Map<String, Object>> listAsMaps() {
        List<Map<String, Object>> result = new ArrayList<>();
        for (ReactiveRule rule : rules.values()) {
            result.add(ruleToMap(rule));
        }
        return result;
    }

    // ── Helpers ──────────────────────────────────────────────────

    private static double toDouble(Object val) {
        if (val instanceof Number) return ((Number) val).doubleValue();
        if (val instanceof String) return Double.parseDouble((String) val);
        return 0.0;
    }

    private static int toInt(Object val) {
        if (val instanceof Number) return ((Number) val).intValue();
        if (val instanceof String) return Integer.parseInt((String) val);
        return 0;
    }
}