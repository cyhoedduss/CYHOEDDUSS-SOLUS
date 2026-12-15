"""Minimalist daily tools and dynamic intent injection for lightweight models."""

from solus.tools.daily import (
    DailyToolset,
    ToolExecution,
    detect_needed_tools,
    parse_tool_call,
    safe_calc,
)

__all__ = [
    "DailyToolset",
    "ToolExecution",
    "detect_needed_tools",
    "parse_tool_call",
    "safe_calc",
]
