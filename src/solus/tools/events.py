"""Lightweight tool-event and output-file hooks so the Web UI can render live activity."""

from __future__ import annotations

import threading
from typing import Any, Callable

ToolListener = Callable[[str, str, str], None]
FileListener = Callable[[dict[str, Any]], None]

_local = threading.local()
_global_lock = threading.Lock()
_global_listener: tuple[object, ToolListener] | None = None
_global_file_listener: tuple[object, FileListener] | None = None


def set_tool_listener(listener: ToolListener | None) -> None:
    """Attach or clear a tool listener for the active chat turn (thread-local + owner-safe global fallback)."""
    global _global_listener
    if listener is not None:
        token = object()
        _local.listener_token = token
        _local.listener = listener
        with _global_lock:
            _global_listener = (token, listener)
    else:
        token = getattr(_local, "listener_token", None)
        _local.listener = None
        _local.listener_token = None
        with _global_lock:
            if _global_listener is not None and (token is None or _global_listener[0] is token):
                _global_listener = None


def emit_tool_event(tool_name: str, label: str, state: str = "running") -> None:
    fn = getattr(_local, "listener", None)
    if fn is None:
        with _global_lock:
            fn = _global_listener[1] if _global_listener is not None else None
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
    """Attach or clear a listener for files created by tools during the active chat turn."""
    global _global_file_listener
    if listener is not None:
        token = object()
        _local.file_listener_token = token
        _local.file_listener = listener
        with _global_lock:
            _global_file_listener = (token, listener)
    else:
        token = getattr(_local, "file_listener_token", None)
        _local.file_listener = None
        _local.file_listener_token = None
        with _global_lock:
            if _global_file_listener is not None and (token is None or _global_file_listener[0] is token):
                _global_file_listener = None


def emit_file_event(meta: dict[str, Any]) -> None:
    fn = getattr(_local, "file_listener", None)
    if fn is None:
        with _global_lock:
            fn = _global_file_listener[1] if _global_file_listener is not None else None
    if fn is None:
        return
    try:
        fn(meta)
    except Exception:
        return
