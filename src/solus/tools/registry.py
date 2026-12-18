"""Modular tool registry so future tools can be plugged in easily."""

from __future__ import annotations

from typing import Callable

from solus.tools.clock import get_current_time
from solus.tools.web import fetch_url, web_search

ToolFn = Callable[..., object]

_TOOLS: dict[str, ToolFn] = {}


def register_tool(func: ToolFn, name: str | None = None) -> ToolFn:
    key = (name or getattr(func, "__name__", "")).strip()
    if not key:
        raise ValueError("Nama tool tidak boleh kosong.")
    _TOOLS[key] = func
    return func


def get_default_tools() -> list[ToolFn]:
    return list(_TOOLS.values())


def available_tools() -> list[str]:
    return sorted(_TOOLS.keys())


register_tool(get_current_time)
register_tool(web_search)
register_tool(fetch_url)
