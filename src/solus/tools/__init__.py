"""SOLUS modular tools package."""

from solus.tools.clock import get_current_time
from solus.tools.device import device_status
from solus.tools.events import emit_tool_event, set_tool_listener
from solus.tools.registry import available_tools, get_default_tools, register_tool
from solus.tools.web import fetch_url, web_search

__all__ = [
    "available_tools",
    "device_status",
    "emit_tool_event",
    "fetch_url",
    "get_current_time",
    "get_default_tools",
    "register_tool",
    "set_tool_listener",
    "web_search",
]
