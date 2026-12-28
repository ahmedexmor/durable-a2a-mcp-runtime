"""Lightweight MCP-compatible tool registry with metadata and schema descriptors."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from .models import ToolResult

ToolCallable = Callable[[dict[str, Any], str], ToolResult]


@dataclass(frozen=True)
class RegisteredTool:
    """MCP tool descriptor paired with its Python handler."""

    name: str
    description: str
    handler: ToolCallable
    side_effecting: bool = False
    input_schema: dict[str, Any] | None = None


class MCPToolRegistry:
    """Registry exposing deterministic MCP tool handlers to the durable runtime."""

    def __init__(self) -> None:
        self._tools: dict[str, RegisteredTool] = {}

    def register(
        self,
        name: str,
        handler: ToolCallable,
        *,
        description: str = "",
        side_effecting: bool = False,
        input_schema: dict[str, Any] | None = None,
    ) -> None:
        """Register an MCP tool handler by unique name."""
        if not name or not name.strip():
            raise ValueError("tool name must be non-empty")
        self._tools[name] = RegisteredTool(
            name=name,
            description=description,
            handler=handler,
            side_effecting=side_effecting,
            input_schema=input_schema or {"type": "object"},
        )

    def get(self, name: str) -> RegisteredTool:
        """Fetch a registered tool or raise KeyError."""
        if name not in self._tools:
            raise KeyError(f"Unregistered MCP tool: {name}")
        return self._tools[name]

    def list_manifests(self) -> list[dict[str, Any]]:
        """Export MCP-compatible tool manifest dictionaries."""
        return [
            {
                "name": tool.name,
                "description": tool.description,
                "side_effecting": tool.side_effecting,
                "inputSchema": tool.input_schema,
            }
            for tool in self._tools.values()
        ]
