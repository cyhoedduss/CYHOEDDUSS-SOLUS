"""Lightweight tool-event hook so the Web UI can display live animated tool activity."""

from __future__ import annotations

import threading
from typing import Callable

ToolListener = Callable[[str, str, str], None]

_local = threading.local()
_global_lock = threading.Lock()
_global_listener: ToolListener | None = None


def set_tool_listener(listener: ToolListener | None) -> None:
    """Attach a listener for the active chat turn (thread-local + fallback for SDK worker threads)."""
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
