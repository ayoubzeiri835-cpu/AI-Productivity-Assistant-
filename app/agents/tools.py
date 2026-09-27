"""Tool registration and invocation.

    AI model -> AIToolCall -> ToolRegistry -> handler (a service method)
             -> result -> AI model

Only explicitly registered tools may be invoked. A handler is a plain
Python callable representing an existing application/service capability
(e.g. a future "create_task" tool would call into app.crud.task, scoped
to the authenticated user) - never raw SQL, arbitrary Python, or direct
database access. No tools are registered by this ticket; it only
establishes the mechanism later tickets will register real tools with.
"""

from collections.abc import Callable
from typing import Any

from app.infrastructure.ai.errors import AIToolCallError
from app.schemas.ai import AITool, AIToolCall

ToolHandler = Callable[[dict[str, Any]], Any]


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, AITool] = {}
        self._handlers: dict[str, ToolHandler] = {}

    def register(self, tool: AITool, handler: ToolHandler) -> None:
        if tool.name in self._tools:
            raise AIToolCallError(f"Tool already registered: {tool.name}")
        self._tools[tool.name] = tool
        self._handlers[tool.name] = handler

    def get(self, name: str) -> AITool:
        tool = self._tools.get(name)
        if tool is None:
            raise AIToolCallError(f"Unknown tool: {name}")
        return tool

    def list_tools(self) -> list[AITool]:
        return list(self._tools.values())

    def invoke(self, call: AIToolCall) -> Any:
        self.get(call.name)  # raises AIToolCallError if unregistered
        handler = self._handlers[call.name]
        try:
            return handler(call.arguments)
        except AIToolCallError:
            raise
        except Exception as exc:
            raise AIToolCallError(f"Tool '{call.name}' failed: {exc}") from exc
