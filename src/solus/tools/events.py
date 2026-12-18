"""Lightweight tool-event and output-file hooks so the Web UI can render live activity."""

from __future__ import annotations

import threading
from typing import Any, Callable

ToolListener = Callable[[str, str, str], None]
FileListener = Callable[[dict[str, Any]], None]

_local = threading.local()
_global_lock = threading.Lock()
_global_listener: ToolListener | None = None
_global_file_listener: FileListener | None = None


def set_tool_listener(listener: ToolListener | None) -> None:
    """Attach a tool listener for the active chat turn (thread-local + fallback for SDK threads)."""
    global _global_listener
    _local.listener = listener
    with _global_lock:
        _global_listener = listener


def emit_tool_event(tool_name: str, label: str, state: str = "running") -> None:
    fn = getattr(_local, "listener", None)
    if fn is None:
        with _global_lock:
            fn = _global_listener
    if fn is None:
        return
    try:
        fn(tool_name, label, state)
    except TypeError:
        try:
            fn(tool_name, label)  # type: ignore[call-arg]
        except Exception:
            return
    except Exception:
        return


def set_file_listener(listener: FileListener | None) -> None:
    """Attach a listener for files created by tools during the active chat turn."""
    global _global_file_listener
    _local.file_listener = listener
    with _global_lock:
        _global_file_listener = listener


def emit_file_event(meta: dict[str, Any]) -> None:
    fn = getattr(_local, "file_listener", None)
    if fn is None:
        with _global_lock:
            fn = _global_file_listener
    if fn is None:
        return
    try:
        fn(meta)
    except Exception:
        return
