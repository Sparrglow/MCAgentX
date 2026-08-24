"""ToolRegistry — unified tool registration and execution.

Provides:
- Registration of tool definitions with group metadata
- Group-based tool filtering for LLM context
- Strategy auto-registration from Strategy classes
- Unified tool execution with error handling
"""

from typing import Dict, Any, Callable, List, Optional

from .groups import ToolGroup


class ToolRegistry:
    """Central registry for all tools available to the LLM.

    Each tool has:
    - A JSON schema definition (OpenAI function calling format)
    - An execution function (callable)
    - A group classification (observation/action/strategy/command)

    Usage:
        registry = ToolRegistry()
        registry.register(tool_def, executor_func, ToolGroup.OBSERVATION)

        # Get tools for a specific sub-goal
        tools = registry.get_tools_for_groups([ToolGroup.OBSERVATION, ToolGroup.ACTION])

        # Execute a tool call
        result = registry.execute("get_server_status", {})
    """

    def __init__(self):
        self._definitions: Dict[str, Dict[str, Any]] = {}   # name -> schema
        self._executors: Dict[str, Callable] = {}            # name -> callable
        self._groups: Dict[str, ToolGroup] = {}              # name -> group
        self._effect_types: Dict[str, str] = {}              # name -> effect_type

    # ── Registration ───────────────────────────────────────────────

    def register(
        self,
        tool_def: Dict[str, Any],
        executor: Callable,
        group: ToolGroup = ToolGroup.ACTION,
        effect_type: Optional[str] = None,
    ) -> None:
        """Register a single tool.

        Args:
            tool_def: OpenAI function calling tool definition
            executor: Callable(**kwargs) -> str
            group: Tool group classification
            effect_type: 动态效果类型元数据（BLOCK_CHANGE 等），供 executor
                事件验证（8.3）；None 表示非结构化变更工具
        """
        name = tool_def["function"]["name"]
        self._definitions[name] = tool_def
        self._executors[name] = executor
        self._groups[name] = group
        if effect_type:
            self._effect_types[name] = effect_type

    def register_all(
        self,
        definitions: List[Dict[str, Any]],
        executor_map: Dict[str, Callable],
        group_map: Dict[str, ToolGroup],
        effect_type_map: Optional[Dict[str, str]] = None,
    ) -> None:
        """Bulk-register tools from existing definitions and executor maps.

        Args:
            definitions: List of tool definition dicts
            executor_map: Dict mapping tool name -> callable
            group_map: Dict mapping tool name -> ToolGroup
            effect_type_map: 动态效果类型元数据（tool name -> effect_type）
        """
        effect_type_map = effect_type_map or {}
        for tool_def in definitions:
            name = tool_def["function"]["name"]
            executor = executor_map.get(name)
            if executor is None:
                # 缺 executor 是启动期配置错误，不能静默跳过（约束 11）
                raise ValueError(f"Tool '{name}' 缺少 executor，无法注册")
            group = group_map.get(name, ToolGroup.ACTION)
            self.register(tool_def, executor, group, effect_type_map.get(name))

    def register_strategy(self, strategy_class, instance=None) -> None:
        """Auto-register a Strategy class as a tool.

        The tool definition is generated from the Strategy's docstring
        and execute() parameter signature.

        Args:
            strategy_class: Strategy class (not instance)
            instance: Optional strategy instance. If provided, uses the
                bound method; otherwise uses the unbound class method.
        """
        tool_def = strategy_class.to_tool_definition()
        name = tool_def["function"]["name"]
        self._definitions[name] = tool_def
        self._executors[name] = instance.execute if instance else strategy_class.execute
        self._groups[name] = ToolGroup.STRATEGY

    # ── Query ──────────────────────────────────────────────────────

    def get_tools_for_groups(self, groups: List[ToolGroup]) -> List[Dict[str, Any]]:
        """Get tool definitions filtered by group membership.

        Args:
            groups: List of ToolGroup values to include

        Returns:
            List of tool definition dicts
        """
        result = []
        for name, group in self._groups.items():
            if group in groups:
                result.append(self._definitions[name])
        return result

    def get_all_tools(self) -> List[Dict[str, Any]]:
        """Get all registered tool definitions."""
        return list(self._definitions.values())

    def get_group(self, name: str) -> Optional[ToolGroup]:
        """Get the group of a specific tool by name."""
        return self._groups.get(name)

    def get_effect_type(self, name: str) -> Optional[str]:
        """Get the dynamic effect type of a tool (8.3 metadata)."""
        return self._effect_types.get(name)

    def get_tool_names_by_group(self) -> Dict[ToolGroup, List[str]]:
        """Get all tool names organized by group."""
        result: Dict[ToolGroup, List[str]] = {g: [] for g in ToolGroup}
        for name, group in self._groups.items():
            result[group].append(name)
        return result

    # ── Execution ──────────────────────────────────────────────────

    def execute(self, name: str, args: Dict[str, Any]) -> str:
        """Execute a tool by name with the given arguments.

        Args:
            name: Tool name (must be registered)
            args: Keyword arguments for the tool function

        Returns:
            Result string (always a string, never raises)
        """
        func = self._executors.get(name)
        if func is None:
            return f"未知工具: {name}"
        try:
            result = func(**args)
            # ToolResult 是 str 子类并结构化携带 touched_objects；
            # str(result) 会剥离子类属性，导致 executor 的注册表捕获钩子丢掉
            # touched_objects。这里对已是 str 的结果原样返回，保留结构化捕获。
            return result if isinstance(result, str) else str(result)
        except Exception as e:
            return f"工具执行失败 ({name}): {e}"

    def has_tool(self, name: str) -> bool:
        """Check if a tool is registered."""
        return name in self._executors

    def get_definition(self, name: str) -> Optional[Dict[str, Any]]:
        """Get the JSON schema definition of a tool by name.

        Used for schema-driven parameter handling (e.g. detecting whether a
        tool accepts a `world` parameter without hardcoding tool names).
        """
        return self._definitions.get(name)

    @property
    def tool_count(self) -> int:
        return len(self._executors)

    @property
    def group_counts(self) -> Dict[ToolGroup, int]:
        counts: Dict[ToolGroup, int] = {g: 0 for g in ToolGroup}
        for group in self._groups.values():
            counts[group] += 1
        return counts