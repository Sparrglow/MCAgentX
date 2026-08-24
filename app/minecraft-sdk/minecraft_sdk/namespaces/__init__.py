"""BridgeClient 子命名空间（组合式持有，非继承）。

每个子模块只依赖一个共享的 ``_request`` 私有方法，低耦合。
"""

from .blocks import BlocksNamespace
from .entities import EntitiesNamespace
from .players import PlayersNamespace
from .world import WorldNamespace
from .scoreboard import ScoreboardNamespace
from .inventory import InventoryNamespace
from .structures import StructuresNamespace
from .reactive import ReactiveNamespace
from .utils import UtilsNamespace
from .nbt import NbtNamespace
from .plugins import PluginsNamespace

__all__ = [
    "BlocksNamespace",
    "EntitiesNamespace",
    "PlayersNamespace",
    "WorldNamespace",
    "ScoreboardNamespace",
    "InventoryNamespace",
    "StructuresNamespace",
    "ReactiveNamespace",
    "UtilsNamespace",
    "NbtNamespace",
    "PluginsNamespace",
]