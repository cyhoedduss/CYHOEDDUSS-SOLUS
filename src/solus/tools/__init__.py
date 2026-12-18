"""SOLUS modular tools package."""

from solus.tools.clock import get_current_time
from solus.tools.registry import available_tools, get_default_tools, register_tool
from solus.tools.web import fetch_url, web_search

__all__ = [
    "available_tools",
    "fetch_url",
    "get_current_time",
    "get_default_tools",
    "register_tool",
    "web_search",
]
