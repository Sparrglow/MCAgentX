"""Event type constants for Minecraft real-time events."""


class EventTypes:
    """String constants for all event types broadcast by the bridge.

    Usage:
        from minecraft_sdk import EventTypes

        client.on(EventTypes.PLAYER_JOIN, lambda e: print(f"{e.data['name']} joined"))
    """

    # Player events
    PLAYER_JOIN = "player_join"
    PLAYER_QUIT = "player_quit"
    PLAYER_CHAT = "player_chat"
    PLAYER_MOVE = "player_move"
    PLAYER_DEATH = "player_death"
    PLAYER_RESPAWN = "player_respawn"
    PLAYER_DAMAGE = "player_damage"
    PLAYER_LEVEL_CHANGE = "player_level_change"

    # Entity events
    ENTITY_SPAWN = "entity_spawn"
    ENTITY_DEATH = "entity_death"
    ENTITY_DAMAGE = "entity_damage"
    ENTITY_TARGET = "entity_target"

    # Block events
    BLOCK_BREAK = "block_break"
    BLOCK_PLACE = "block_place"
    BLOCK_EXPLODE = "block_explode"
    BLOCK_BURN = "block_burn"

    # World events
    WORLD_TIME_CHANGE = "world_time_change"
    WORLD_WEATHER_CHANGE = "world_weather_change"