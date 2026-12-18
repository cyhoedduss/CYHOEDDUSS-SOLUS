"""SOLUS modular tools package."""

from solus.tools.clock import get_current_time
from solus.tools.registry import available_tools, get_default_tools, register_tool

__all__ = ["available_tools", "get_current_time", "get_default_tools", "register_tool"]
