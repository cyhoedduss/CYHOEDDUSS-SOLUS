"""Modular tool registry so future tools can be plugged in easily."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from solus.tools.clock import get_current_time
from solus.tools.device import device_status
from solus.tools.files import make_file_tools
from solus.tools.memory_tools import make_memory_tools
from solus.tools.notes import make_note_tools
from solus.tools.web import fetch_url, web_search

ToolFn = Callable[..., object]

_TOOLS: dict[str, ToolFn] = {}


def register_tool(func: ToolFn, name: str | None = None) -> ToolFn:
    key = (name or getattr(func, "__name__", "")).strip()
    if not key:
        raise ValueError("Nama tool tidak boleh kosong.")
    _TOOLS[key] = func
    return func


def get_default_tools(
    store: Any = None,
    outputs_dir: Path | None = None,
    notes_path: Path | None = None,
) -> list[ToolFn]:
    tools = list(_TOOLS.values())
    if store is not None:
        tools.extend(make_memory_tools(store))
    if outputs_dir is not None:
        tools.extend(make_file_tools(Path(outputs_dir)))
    if notes_path is not None:
        tools.extend(make_note_tools(Path(notes_path)))
    return tools


def select_tools_for_message(
    user_text: str,
    store: Any = None,
    outputs_dir: Path | None = None,
    notes_path: Path | None = None,
) -> tuple[list[ToolFn], set[str]]:
    """Pilih subset tool paling relevan berdasarkan niat pesan untuk menghemat konteks Gemma."""
    from solus.chat.intents import detect_tool_groups

    groups = detect_tool_groups(user_text)
    if not groups:
        all_groups = {"notes", "files", "web", "memory", "device"}
        return get_default_tools(store=store, outputs_dir=outputs_dir, notes_path=notes_path), all_groups

    selected: list[ToolFn] = []
    seen: set[str] = set()

    def _add(fn: ToolFn) -> None:
        name = getattr(fn, "__name__", "")
        if name and name not in seen:
            seen.add(name)
            selected.append(fn)

    if "device" in groups or "notes" in groups:
        if "get_current_time" in _TOOLS:
            _add(_TOOLS["get_current_time"])
    if "device" in groups and "device_status" in _TOOLS:
        _add(_TOOLS["device_status"])
    if "web" in groups:
        for key in ("web_search", "fetch_url"):
            if key in _TOOLS:
                _add(_TOOLS[key])
    if store is not None and ("memory" in groups or "web" in groups):
        mem_tools = {getattr(t, "__name__", ""): t for t in make_memory_tools(store)}
        if "memory" in groups and "save_memory" in mem_tools:
            _add(mem_tools["save_memory"])
        if "search_memories" in mem_tools:
            _add(mem_tools["search_memories"])
    if outputs_dir is not None and "files" in groups:
        for fn in make_file_tools(Path(outputs_dir)):
            _add(fn)
    if notes_path is not None and "notes" in groups:
        for fn in make_note_tools(Path(notes_path)):
            _add(fn)

    if not selected:
        all_groups = {"notes", "files", "web", "memory", "device"}
        return get_default_tools(store=store, outputs_dir=outputs_dir, notes_path=notes_path), all_groups
    return selected, groups


def available_tools(
    include_memory: bool = True,
    include_files: bool = True,
    include_notes: bool = True,
) -> list[str]:
    names = list(_TOOLS.keys())
    if include_memory:
        names.extend(["save_memory", "search_memories"])
    if include_files:
        names.extend(["create_file", "delete_file", "edit_file", "list_files", "read_file"])
    if include_notes:
        names.extend(["add_note", "complete_note", "edit_note", "read_notes"])
    return sorted(names)


register_tool(get_current_time)
register_tool(web_search)
register_tool(fetch_url)
register_tool(device_status)
