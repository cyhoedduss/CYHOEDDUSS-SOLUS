"""Hermes-style Classic CLI for CYHOEDDUSS-SOLUS ported from CYHOEDDUSS-MNEMOS.

Uses ``prompt_toolkit`` (``Application`` + ``HSplit`` + ``patch_stdout`` +
thread-safe ``run_in_terminal`` scrollback + live shimmer ``spinner_widget`` +
pinned ``status_bar`` + dual bronze composer rules + boxed line-buffered streaming
``╭─ ... ─╮`` / ``╰───╯``) for native Termux scrollback & copy-paste.
"""

from __future__ import annotations

import asyncio
import inspect
import io
import os
import re
import shutil
import sys
import textwrap
import threading
import time
from collections import deque
from contextlib import contextmanager
from typing import Any

from prompt_toolkit import print_formatted_text
from prompt_toolkit.application import Application, run_in_terminal
from prompt_toolkit.completion import Completer, Completion
from prompt_toolkit.filters import Condition
from prompt_toolkit.formatted_text import ANSI
from prompt_toolkit.history import InMemoryHistory
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import (
    ConditionalContainer,
    Dimension,
    FormattedTextControl,
    HSplit,
    Layout,
    Window,
)
from prompt_toolkit.layout.menus import CompletionsMenu
from prompt_toolkit.patch_stdout import patch_stdout
from prompt_toolkit.styles import Style
from prompt_toolkit.utils import get_cwidth
from prompt_toolkit.widgets import TextArea

try:
    from prompt_toolkit.cursor_shapes import CursorShape

    _STEADY_CURSOR = CursorShape.BLOCK
except (ImportError, AttributeError):
    _STEADY_CURSOR = None

from solus import __version__
from solus.tools.events import set_file_listener, set_tool_listener
from solus.ui.commands import COMMAND_SPECS, handle_slash_command
from solus.ui.loader import play_model_loading_screen, silence_native_stdio

# CYHOEDDUSS bright gold / bronze / cream / emerald / teal palette
_RST = "\033[0m"
_BOLD = "\033[1m"
_DIM = "\033[2m"
_GOLD_RGB = (255, 215, 0)
_BRONZE_RGB = (205, 127, 50)
_CREAM_RGB = (255, 245, 175)
_GOLD = "\033[38;5;220m"
_BRONZE = "\033[38;5;172m"
_BORDER = "\033[38;5;94m"
_EMERALD = "\033[38;5;108m"
_MUTED = "\033[38;5;244m"
_TEXT = "\033[38;5;252m"
_TEAL = "\033[38;5;73m"
_ERROR = "\033[38;5;167m"

_INLINE_MD_RE = re.compile(r"(\*\*[^*]+\*\*|`[^`]+`|\[\d+\])")
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
SPINNER_FRAMES = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")


def _lerp_rgb(
    a: tuple[int, int, int],
    b: tuple[int, int, int],
    t: float,
) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, t))
    return (
        int(a[0] + (b[0] - a[0]) * t),
        int(a[1] + (b[1] - a[1]) * t),
        int(a[2] + (b[2] - a[2]) * t),
    )


def _format_elapsed(seconds: float) -> str:
    sec = max(0.0, float(seconds))
    if sec < 60:
        return f"{sec:.1f}s"
    mins = int(sec // 60)
    rem = int(sec % 60)
    return f"{mins}m{rem:02d}s"


@contextmanager
def _silence_worker_logs():
    """Silence C++ stderr (fd 2) and Python stdout/stderr without blocking terminal fd 1."""
    saved_fd2 = None
    devnull_fd = None
    old_out, old_err = sys.stdout, sys.stderr
    try:
        sys.stdout = io.StringIO()
        sys.stderr = io.StringIO()
        try:
            saved_fd2 = os.dup(2)
            devnull_fd = os.open(os.devnull, os.O_WRONLY)
            os.dup2(devnull_fd, 2)
        except Exception:
            pass
        yield
    finally:
        sys.stdout = old_out
        sys.stderr = old_err
        if saved_fd2 is not None:
            try:
                os.dup2(saved_fd2, 2)
            except Exception:
                pass
            try:
                os.close(saved_fd2)
            except Exception:
                pass
        if devnull_fd is not None:
            try:
                os.close(devnull_fd)
            except Exception:
                pass


class _SlashCompleter(Completer):
    def __init__(self, specs: list[tuple[str, str, str, str]]) -> None:
        self._items = sorted(
            {(base, desc) for _cat, base, _usage, desc in specs if base.startswith("/")},
            key=lambda x: x[0],
        )

    def get_completions(self, document, complete_event):
        text = document.text_before_cursor.lstrip()
        if not text.startswith("/") or " " in text:
            return
        low = text.lower()
        for cmd, desc in self._items:
            if cmd.lower().startswith(low):
                yield Completion(
                    cmd,
                    start_position=-len(text),
                    display=cmd,
                    display_meta=desc,
                )


class SolusHermesUI:
    """MNEMOS Hermes-style Classic CLI wired directly to SolusApp."""

    def __init__(self, solus_app: Any) -> None:
        self.solus_app = solus_app
        self.session = solus_app.chat.ensure_session(None)
        self.session_id: str = self.session["id"]

        self._lock = threading.Lock()
        self._history = InMemoryHistory()
        self._scrollback_buffer: deque[str] = deque(maxlen=400)
        self._app: Application | None = None
        self._last_invalidate = 0.0
        self._last_term_size: tuple[int, int] | None = None
        self._resizing = False

        self._return_code = 0
        self._busy = False
        self._cancel_event = threading.Event()
        self._turn_count = 0
        self._turn_start = 0.0
        self._last_elapsed = 0.0

        self._activity_active = False
        self._activity_label = "thinking"
        self._activity_tool_label = ""
        self._activity_step = 0
        self._activity_start = 0.0
        self._spinner_thread: threading.Thread | None = None

        self._tool_details_open = False
        self._tool_calls_turn: list[dict[str, str]] = []
        self._tool_calls_last: list[dict[str, str]] = []

        self._stream_open = False
        self._stream_buf = ""
        self._stream_header_emitted = False
        self._stream_committed_count = 0
        self._stream_cache_key: tuple[str, int] | None = None
        self._stream_cache_lines: list[str] = []
        self._pending_invalidate = False

        self._prompt_style = Style.from_dict(
            {
                "input-area": "fg:#ffd700 bold",
                "input-rule": "fg:#875f00",
                "prompt": "fg:#ffd700 bold",
                "prompt-working": "fg:#8a8a8a",
                "spinner-dim": "fg:#767676 italic",
                "status-bar": "fg:#9e9e9e",
                "status-bar-good": "fg:#87af87 bold",
                "status-bar-bad": "fg:#cd7f32 bold",
                "status-bar-dim": "fg:#767676",
                "completion-menu": "bg:#1c1c1c fg:#d0d0d0",
                "completion-menu.completion": "bg:#1c1c1c fg:#ffd700",
                "completion-menu.completion.current": "bg:#3a2f0b fg:#fff5af bold",
                "completion-menu.meta.completion": "bg:#1c1c1c fg:#9e9e9e",
                "completion-menu.meta.completion.current": "bg:#3a2f0b fg:#d0d0d0",
            }
        )

    def _term_width(self) -> int:
        app = self._app
        if app is not None:
            try:
                return max(28, int(app.output.get_size().columns))
            except Exception:
                pass
        try:
            return max(28, shutil.get_terminal_size((72, 24)).columns)
        except Exception:
            return 72

    def _box_width(self) -> int:
        return max(26, self._term_width() - 1)

    def _short_model(self) -> str:
        st = self.solus_app.engine.status()
        raw = str(st.model or self.solus_app.settings.engine or "solus").strip()
        if raw.endswith(".litertlm"):
            raw = raw[: -len(".litertlm")]
        return raw[:26] if len(raw) > 26 else raw

    def _is_online(self) -> bool:
        st = self.solus_app.engine.status()
        if st.engine == "litert":
            return bool(st.extra.get("loaded", False))
        return True

    def _term_height(self) -> int:
        app = self._app
        if app is not None:
            try:
                return max(12, int(app.output.get_size().rows))
            except Exception:
                pass
        try:
            return max(12, shutil.get_terminal_size((72, 24)).lines)
        except Exception:
            return 24

    def _invalidate(self, min_interval: float = 0.06) -> None:
        app = self._app
        if app is None or not getattr(app, "is_running", False):
            return
        now = time.monotonic()
        wait = min_interval - (now - self._last_invalidate) if min_interval > 0 else 0.0
        if wait > 0:
            if not self._pending_invalidate:
                loop = getattr(app, "loop", None)
                if loop is not None and loop.is_running():
                    self._pending_invalidate = True

                    def _flush() -> None:
                        self._pending_invalidate = False
                        self._last_invalidate = time.monotonic()
                        try:
                            if getattr(app, "is_running", False):
                                app.invalidate()
                        except Exception:
                            pass

                    try:
                        loop.call_soon_threadsafe(loop.call_later, wait, _flush)
                    except Exception:
                        self._pending_invalidate = False
            return
        self._pending_invalidate = False
        self._last_invalidate = now
        try:
            app.invalidate()
        except Exception:
            pass

    def _emit_scrollback(self, text: str) -> None:
        if not text:
            return
        with self._lock:
            for ln in text.splitlines():
                self._scrollback_buffer.append(ln)
        app = self._app
        if app is None or not getattr(app, "is_running", False):
            try:
                out = getattr(sys, "__stdout__", sys.stdout)
                out.write(text + "\n")
                out.flush()
            except Exception:
                pass
            return

        loop = getattr(app, "loop", None)
        if loop is None:
            try:
                print_formatted_text(ANSI(text))
            except Exception:
                pass
            return

        try:
            current_loop = asyncio.get_running_loop()
        except Exception:
            current_loop = None

        if current_loop is loop and loop.is_running():
            try:
                print_formatted_text(ANSI(text))
            except Exception:
                pass
            return

        def _schedule() -> None:
            try:
                coro = run_in_terminal(lambda: print_formatted_text(ANSI(text)))
                if coro is not None and (inspect.isawaitable(coro) or inspect.iscoroutine(coro)):
                    asyncio.ensure_future(coro)
            except Exception:
                pass

        try:
            loop.call_soon_threadsafe(_schedule)
        except Exception:
            try:
                print_formatted_text(ANSI(text))
            except Exception:
                pass

    def _centered_divider(self, label: str = "✦ ◈ ✦") -> str:
        w = self._box_width()
        core = f" {label} " if label else ""
        if get_cwidth(core) >= w:
            return f"{_BORDER}{'─' * w}{_RST}"
        left = (w - get_cwidth(core)) // 2
        right = w - get_cwidth(core) - left
        return f"{_BORDER}{'─' * left}{_GOLD}{core}{_BORDER}{'─' * right}{_RST}"

    def _status_divider(self, include_timer: bool = False) -> str:
        w = self._box_width()
        model = self._short_model()
        online = self._is_online()
        st = "online" if online else "standby"
        s_col = _EMERALD if online else _BRONZE
        suffix = (
            f" · {_format_elapsed(self._last_elapsed)}"
            if include_timer and self._last_elapsed > 0
            else ""
        )
        plain = f" {model} · {st}{suffix} "
        rem = max(0, w - 2 - get_cwidth(plain))
        return (
            f"{_BORDER}──{_RST}{_BOLD}{_BRONZE} {model} {_MUTED}· "
            f"{s_col}{st}{_MUTED}{suffix} {_BORDER}{'─' * rem}{_RST}"
        )

    def _box_top(self, label: str) -> str:
        w = self._box_width()
        plain_label = _ANSI_RE.sub("", label).strip()
        title = f" {plain_label} " if plain_label else ""
        fill = max(0, w - 3 - get_cwidth(title))
        return f"{_BORDER}╭─{_BOLD}{_BRONZE}{title}{_RST}{_BORDER}{'─' * fill}╮{_RST}"

    def _box_bottom(self) -> str:
        w = self._box_width()
        return f"{_BORDER}╰{'─' * max(0, w - 2)}╯{_RST}"

    def _style_inline(self, text: str) -> str:
        def _repl(match: re.Match[str]) -> str:
            tok = match.group(0)
            if tok.startswith("**") and tok.endswith("**"):
                return f"{_BOLD}{_GOLD}{tok[2:-2]}{_RST}"
            if tok.startswith("`") and tok.endswith("`"):
                return f"{_TEAL}{tok[1:-1]}{_RST}"
            return f"{_GOLD}{tok}{_RST}"

        return _INLINE_MD_RE.sub(_repl, text)

    def _wrap_md_line(self, raw_line: str) -> str:
        avail = max(16, self._box_width() - 2)
        if not raw_line.strip():
            return ""
        wrapped = textwrap.wrap(
            raw_line,
            width=avail,
            break_long_words=True,
            break_on_hyphens=False,
            replace_whitespace=False,
        ) or [raw_line]
        return "\n".join(self._style_inline(ln) for ln in wrapped)

    def _render_header(self, *, include_history: bool = True) -> None:
        st = self.solus_app.engine.status()
        online = self._is_online()
        s_col = _EMERALD if online else _BRONZE
        s_lbl = "ONLINE" if online else "STANDBY"
        block = (
            f"{_BOLD}{_GOLD}✦ CYHOEDDUSS-SOLUS v{__version__}{_RST} {_MUTED}· Hermes UI{_RST}\n"
            f"{_BRONZE}Model: {_GOLD}{self._short_model()}{_RST}\n"
            f"{_BRONZE}Engine: {_TEXT}{st.engine} · {self.solus_app.settings.backend.upper()}{_RST}"
            f"{_BRONZE} | Status: {_RST}{s_col}{s_lbl}{_RST}\n"
            f"{self._centered_divider('✦ ◈ ✦')}\n"
            f"{_MUTED}Type a message or {_GOLD}/{_MUTED} for commands "
            f"({_GOLD}Tab{_MUTED} autocomplete / tool drawer).{_RST}"
        )
        self._emit_scrollback(block)
        if include_history:
            self._render_history()

    def _render_history(self) -> None:
        try:
            rows = self.solus_app.store.list_messages(self.session_id, limit=40)
        except Exception:
            rows = []
        if not rows:
            return
        model = self._short_model()
        chunks: list[str] = []
        for row in rows:
            role = str(row.get("role") or "")
            raw = str(row.get("content") or "").strip()
            if not raw:
                continue
            if role == "user":
                cleaned = re.sub(r"\[FILE:[^\]]+\]\s*", "", raw).strip() or raw
                wrapped_user = "\n".join(
                    textwrap.wrap(
                        cleaned,
                        width=max(20, self._box_width()),
                        initial_indent="● ",
                        subsequent_indent="  ",
                        break_long_words=False,
                        break_on_hyphens=False,
                    )
                    or [f"● {cleaned}"]
                )
                chunks.append(
                    f"{self._status_divider(include_timer=False)}\n"
                    f"{_BOLD}{_GOLD}{wrapped_user}{_RST}"
                )
            elif role == "assistant":
                lines = [self._box_top(model)]
                for ln in raw.splitlines():
                    lines.append(self._wrap_md_line(ln))
                lines.append(self._box_bottom())
                chunks.append("\n".join(lines))
        if chunks:
            self._emit_scrollback("\n".join(chunks))

    def _shimmer_thinking_fragments(self, text: str, step: int) -> list[tuple[str, str]]:
        dots = "." * ((step // 3) % 4)
        label = f"{text}{dots}"
        phase = (step * 0.9) % (len(label) + 10) - 5
        frags: list[tuple[str, str]] = []
        for idx, ch in enumerate(label):
            dist = abs(idx - phase)
            t = max(0.0, 1.0 - dist / 4.5)
            color = (
                _lerp_rgb(_BRONZE_RGB, _CREAM_RGB, (t - 0.5) * 2.0)
                if t > 0.5
                else _lerp_rgb(_BRONZE_RGB, _GOLD_RGB, t * 2.0)
            )
            hex_c = f"#{color[0]:02x}{color[1]:02x}{color[2]:02x}"
            frags.append((f"{hex_c} italic", ch))
        return frags

    def _get_spinner_fragments(self) -> list[tuple[str, str]]:
        with self._lock:
            if not self._activity_active:
                return []
            lbl = self._activity_label
            tool_lbl = self._activity_tool_label
            step = self._activity_step
            elapsed = time.monotonic() - self._activity_start if self._activity_start > 0 else 0.0
        frame = SPINNER_FRAMES[step % len(SPINNER_FRAMES)]
        frags: list[tuple[str, str]] = [
            ("#ffd700", f"{frame} "),
            ("#8a8a8a", f"{lbl}..."),
        ]
        if tool_lbl:
            frags.extend([
                ("#6C6C6C", "  · "),
                ("#5FAFAF", f"⚙ {tool_lbl}"),
            ])
        frags.append(("class:spinner-dim", f" ({int(elapsed)}s)"))
        return frags

    def _wrap_stream_visual_lines(self, text: str) -> list[str]:
        wrap_w = max(16, self._box_width() - 2)
        key = (text, wrap_w)
        if self._stream_cache_key == key:
            return self._stream_cache_lines
        visual_lines: list[str] = []
        for raw_ln in text.splitlines():
            if not raw_ln.strip():
                visual_lines.append("")
            else:
                wrapped = textwrap.wrap(
                    raw_ln,
                    width=wrap_w,
                    break_long_words=True,
                    break_on_hyphens=False,
                    replace_whitespace=False,
                ) or [raw_ln]
                visual_lines.extend(wrapped)
        if text.endswith("\n"):
            visual_lines.append("")
        self._stream_cache_key = key
        self._stream_cache_lines = visual_lines
        return visual_lines

    def _get_live_stream_fragments(self) -> list[tuple[str, str]]:
        with self._lock:
            if not self._stream_open or not self._stream_buf:
                return []
            text = self._stream_buf
            committed = self._stream_committed_count
            header_done = self._stream_header_emitted
            model = self._short_model()
        w = self._box_width()
        visual_lines = self._wrap_stream_visual_lines(text)
        shown = visual_lines[committed:]
        if not shown:
            return []
        frags: list[tuple[str, str]] = []
        if not header_done:
            title = f" {model} "
            fill = max(0, w - 3 - get_cwidth(title))
            frags.extend([
                ("#875f00", "╭─"),
                ("#cd7f32 bold", title),
                ("#875f00", "─" * fill + "╮"),
                ("", "\n"),
            ])
        for idx, ln in enumerate(shown):
            pos = 0
            for m in _INLINE_MD_RE.finditer(ln):
                if m.start() > pos:
                    frags.append(("", ln[pos : m.start()]))
                tok = m.group(0)
                if tok.startswith("**") and tok.endswith("**"):
                    frags.append(("#ffd700 bold", tok[2:-2]))
                elif tok.startswith("`") and tok.endswith("`"):
                    frags.append(("#5fafaf", tok[1:-1]))
                else:
                    frags.append(("#ffd700", tok))
                pos = m.end()
            if pos < len(ln):
                frags.append(("", ln[pos:]))
            if idx == len(shown) - 1:
                frags.append(("#ffd700 bold", "▌"))
            else:
                frags.append(("", "\n"))
        return frags

    def _live_stream_height(self) -> int:
        with self._lock:
            if not self._stream_open or not self._stream_buf:
                return 0
            text = self._stream_buf
            committed = self._stream_committed_count
            header_done = self._stream_header_emitted
        visual_lines = self._wrap_stream_visual_lines(text)
        rem = len(visual_lines) - committed
        if rem <= 0:
            return 0
        return rem + (0 if header_done else 1)

    def _get_tool_detail_fragments(self) -> list[tuple[str, str]]:
        with self._lock:
            items = list(self._tool_calls_turn or self._tool_calls_last)
            width = max(24, self._term_width())
        if not items:
            return [("class:status-bar-dim", " [Detail Tool] Belum ada tool yang dijalankan. (TAB untuk tutup)")]
        shown = items[-6:]
        start_idx = len(items) - len(shown) + 1
        lines: list[tuple[str, str]] = [
            ("#5FAFAF bold", f" ── Detail Eksekusi Tool ({len(items)}) [TAB: tutup] "),
            ("class:status-bar-dim", "─" * max(0, width - 48)),
            ("", "\n"),
        ]
        for offset, item in enumerate(shown):
            idx = start_idx + offset
            ts = item.get("time") or "--:--:--"
            tool = item.get("tool") or "-"
            detail = (item.get("detail") or "").strip()
            line_txt = f"  {idx}. [{ts}] {tool}"
            if detail:
                line_txt += f" — {detail}"
            if len(line_txt) > width - 1:
                line_txt = line_txt[: width - 4] + "..."
            lines.append(("#5FAFAF", line_txt))
            if offset < len(shown) - 1:
                lines.append(("", "\n"))
        return lines

    def _get_status_bar_fragments(self) -> list[tuple[str, str]]:
        with self._lock:
            width = self._term_width()
            model = self._short_model()
            online = self._is_online()
            st_label = "online" if online else "standby"
            st_style = "class:status-bar-good" if online else "class:status-bar-bad"
            turn_txt = f"turn {self._turn_count}"
            active_tools = len(self._tool_calls_turn)
            last_tools = len(self._tool_calls_last)
            is_active = self._activity_active
            last_name = self._tool_calls_turn[-1].get("tool", "") if self._tool_calls_turn else ""
        if is_active and active_tools > 0:
            short_name = last_name if len(last_name) <= 18 else last_name[:15] + "..."
            if width < 48:
                return [
                    ("#5FAFAF", f" ⚙ [{active_tools}] {short_name} "),
                    ("class:status-bar-dim", "[TAB] "),
                ]
            return [
                ("#5FAFAF", f" ⚙ [STATUS] Tool #{active_tools}: {short_name} "),
                ("class:status-bar-dim", "[TAB: detail] "),
            ]
        frags: list[tuple[str, str]] = [
            ("class:status-bar", " "),
            (st_style, model),
            ("class:status-bar-dim", " · "),
            (st_style, st_label),
        ]
        if last_tools > 0:
            frags.append(("#5F875F", f" · ✓ {last_tools} tool [TAB]"))
        else:
            frags.append(("class:status-bar-dim", f" · {turn_txt}"))
        frags.append(("class:status-bar", " "))
        return frags

    def _start_spinner(self, label: str = "thinking") -> None:
        with self._lock:
            self._activity_active = True
            self._activity_label = label
            self._activity_tool_label = ""
            self._activity_step = 0
            self._activity_start = time.monotonic()
            self._tool_calls_turn = []

        def _spin() -> None:
            while True:
                with self._lock:
                    if not self._activity_active:
                        break
                    self._activity_step += 1
                self._invalidate(min_interval=0.07)
                time.sleep(0.08)

        t = threading.Thread(target=_spin, daemon=True)
        self._spinner_thread = t
        t.start()
        self._invalidate(min_interval=0.0)

    def _stop_spinner(self) -> None:
        with self._lock:
            self._activity_active = False
            if self._tool_calls_turn:
                self._tool_calls_last = list(self._tool_calls_turn)
            self._activity_tool_label = ""
        self._invalidate(min_interval=0.0)

    def _open_stream_box(self) -> None:
        with self._lock:
            self._stream_open = True
            self._stream_buf = ""
            self._stream_header_emitted = False
            self._stream_committed_count = 0
            self._stream_cache_key = None
            self._stream_cache_lines = []
        self._invalidate(min_interval=0.0)

    def _write_stream_chunk(self, chunk: str) -> None:
        if not chunk:
            return
        flush_lines: list[str] = []
        with self._lock:
            if not self._stream_open:
                self._stream_open = True
                self._stream_buf = ""
                self._stream_header_emitted = False
                self._stream_committed_count = 0
            self._stream_buf += chunk
            visual_lines = self._wrap_stream_visual_lines(self._stream_buf)
            max_live = min(16, max(8, self._term_height() - 8))
            uncommitted = len(visual_lines) - self._stream_committed_count
            if uncommitted > max_live:
                flush_to = max(self._stream_committed_count, len(visual_lines) - (max_live - 2))
                if not self._stream_header_emitted:
                    flush_lines.append(self._box_top(self._short_model()))
                    self._stream_header_emitted = True
                for ln in visual_lines[self._stream_committed_count : flush_to]:
                    flush_lines.append(self._style_inline(ln) if ln.strip() else "")
                self._stream_committed_count = flush_to
        if flush_lines:
            self._emit_scrollback("\n".join(flush_lines))
        self._invalidate(min_interval=0.012)

    def _close_stream_box(self, footer_note: str = "") -> None:
        with self._lock:
            if not self._stream_open:
                return
            full_text = self._stream_buf
            committed = self._stream_committed_count
            header_done = self._stream_header_emitted
            self._stream_buf = ""
            self._stream_open = False
            self._stream_header_emitted = False
            self._stream_committed_count = 0
            self._stream_cache_key = None
            self._stream_cache_lines = []
        visual_lines = self._wrap_stream_visual_lines(full_text)
        lines_to_emit: list[str] = []
        if not header_done:
            lines_to_emit.append(self._box_top(self._short_model()))
        for ln in visual_lines[committed:]:
            lines_to_emit.append(self._style_inline(ln) if ln.strip() else "")
        if footer_note:
            lines_to_emit.append(footer_note)
        lines_to_emit.append(self._box_bottom())
        self._emit_scrollback("\n".join(lines_to_emit))
        self._invalidate(min_interval=0.0)

    def _clear_screen_sync(self) -> None:
        with self._lock:
            self._scrollback_buffer.clear()
        app = self._app

        def _do_clear() -> None:
            out = getattr(app, "output", None) if app is not None else None
            if out is not None:
                try:
                    out.write_raw("\033[3J\033[2J\033[H")
                    out.flush()
                except Exception:
                    pass
            else:
                raw_out = getattr(sys, "__stdout__", sys.stdout)
                raw_out.write("\033[3J\033[2J\033[H")
                raw_out.flush()
            if app is not None:
                try:
                    app.renderer.reset()
                except Exception:
                    pass

        if app is not None and getattr(app, "is_running", False):
            loop = getattr(app, "loop", None)
            if loop is not None and loop.is_running():
                done = threading.Event()

                def _sched() -> None:
                    try:
                        coro = run_in_terminal(_do_clear)
                        if coro is not None and (inspect.isawaitable(coro) or inspect.iscoroutine(coro)):
                            fut = asyncio.ensure_future(coro)
                            fut.add_done_callback(lambda _f: done.set())
                            return
                    except Exception:
                        pass
                    done.set()

                try:
                    loop.call_soon_threadsafe(_sched)
                    done.wait(timeout=1.5)
                    return
                except Exception:
                    pass
        _do_clear()

    def _handle_turn(self, text: str) -> bool:
        """Process one user input line; return False to exit."""
        if text.startswith("/"):
            with _silence_worker_logs():
                res = handle_slash_command(text, self.solus_app, self.session_id, color=True)
            if res.back_to_menu:
                self._return_code = 10
                return False
            if res.should_exit:
                self._return_code = 0
                return False
            if res.clear_screen:
                self._clear_screen_sync()
                self._render_header(include_history=False)
                return True
            switched = bool(res.new_session_id and res.new_session_id != self.session_id)
            if res.new_session_id:
                self.session_id = res.new_session_id
            if res.output:
                self._emit_scrollback(res.output)
            if switched:
                self._render_history()
            if res.prompt_override is None:
                return True
            prompt = res.prompt_override
            display_text = res.display_override
            images = res.images
            pre_tools = res.tool_events
        else:
            prompt = text
            display_text = None
            images = None
            pre_tools = None

        self._cancel_event.clear()
        self._start_spinner("thinking")
        if pre_tools:
            with self._lock:
                for tname in pre_tools:
                    self._tool_calls_turn.append(
                        {"time": time.strftime("%H:%M:%S"), "tool": tname, "detail": ""}
                    )

        saved_files: list[str] = []

        def _on_tool(tool_name: str, label: str = "", state: str = "running") -> None:
            detail = (label or "").strip()
            with self._lock:
                self._activity_tool_label = tool_name
                if state in ("running", "start", "done", "ok") or not self._tool_calls_turn:
                    self._tool_calls_turn.append(
                        {"time": time.strftime("%H:%M:%S"), "tool": tool_name, "detail": detail}
                    )
            self._invalidate(min_interval=0.05)

        def _on_file(meta: dict[str, Any] | str) -> None:
            if isinstance(meta, dict):
                label = str(meta.get("filename") or meta.get("name") or meta.get("path") or "")
            else:
                label = str(meta or "")
            if label:
                saved_files.append(label)

        set_tool_listener(_on_tool)
        set_file_listener(_on_file)
        started = time.perf_counter()
        emitted_any = False
        try:
            with _silence_worker_logs():
                _, gen = self.solus_app.chat.stream_turn(
                    self.session_id,
                    prompt,
                    display_text=display_text,
                    images=images or None,
                    cancel_check=self._cancel_event.is_set,
                )
                for piece in gen:
                    if self._cancel_event.is_set():
                        break
                    if piece:
                        if not emitted_any:
                            emitted_any = True
                            self._stop_spinner()
                            self._open_stream_box()
                        if len(piece) <= 4:
                            self._write_stream_chunk(piece)
                        else:
                            for ch in piece:
                                if self._cancel_event.is_set():
                                    break
                                self._write_stream_chunk(ch)
                                time.sleep(0.012)
        except Exception as exc:
            self._stop_spinner()
            if emitted_any:
                self._close_stream_box(f"{_ERROR}Error: {exc}{_RST}")
            else:
                self._emit_scrollback(f"{_ERROR}Error: {exc}{_RST}")
        finally:
            set_tool_listener(None)
            set_file_listener(None)
            self._stop_spinner()
            elapsed = max(0.0, time.perf_counter() - started)
            self._last_elapsed = elapsed
            if emitted_any:
                notes: list[str] = [f"{_MUTED}({_format_elapsed(elapsed)}){_RST}"]
                for fpath in saved_files:
                    notes.append(f"{_GOLD}↳ Saved: {_TEXT}{fpath}{_RST}")
                if self._cancel_event.is_set():
                    notes.append(f"{_MUTED}(stopped){_RST}")
                self._close_stream_box("\n".join(notes))
            elif self._cancel_event.is_set():
                self._emit_scrollback(f"{_MUTED}Cancelled.{_RST}")
        return True

    def run(self) -> int:
        self._render_header()
        completer = _SlashCompleter(list(COMMAND_SPECS))

        def _get_prompt() -> list[tuple[str, str]]:
            if self._busy:
                return [("class:prompt-working", "· ")]
            return [("class:prompt", "❯ ")]

        input_area = TextArea(
            height=Dimension(min=1, max=6, preferred=1),
            prompt=_get_prompt,
            style="class:input-area",
            multiline=False,
            wrap_lines=True,
            history=self._history,
            completer=completer,
            complete_while_typing=True,
        )

        def _spinner_height() -> int:
            return 1 if self._activity_active else 0

        def _detail_panel_height() -> int:
            if not self._tool_details_open:
                return 0
            items = self._tool_calls_turn or self._tool_calls_last
            if not items:
                return 1
            return min(len(items), 6) + 1

        spinner_widget = ConditionalContainer(
            Window(
                content=FormattedTextControl(self._get_spinner_fragments),
                height=_spinner_height,
                wrap_lines=False,
            ),
            filter=Condition(lambda: bool(self._activity_active)),
        )
        tool_detail_panel = ConditionalContainer(
            Window(
                content=FormattedTextControl(self._get_tool_detail_fragments),
                height=_detail_panel_height,
                wrap_lines=False,
            ),
            filter=Condition(lambda: bool(self._tool_details_open)),
        )
        status_bar = Window(
            content=FormattedTextControl(self._get_status_bar_fragments),
            height=1,
            wrap_lines=False,
        )
        input_rule_top = Window(char="─", height=1, style="class:input-rule")
        input_rule_bot = Window(char="─", height=1, style="class:input-rule")
        completions_menu = CompletionsMenu(max_height=6, scroll_offset=1)

        live_stream_widget = ConditionalContainer(
            Window(
                content=FormattedTextControl(self._get_live_stream_fragments),
                height=self._live_stream_height,
                wrap_lines=False,
            ),
            filter=Condition(lambda: bool(self._stream_open and self._stream_buf)),
        )

        layout = Layout(
            HSplit(
                [
                    Window(height=0),
                    live_stream_widget,
                    spinner_widget,
                    tool_detail_panel,
                    status_bar,
                    input_rule_top,
                    input_area,
                    input_rule_bot,
                    completions_menu,
                ]
            ),
            focused_element=input_area,
        )

        kb = KeyBindings()

        def _submit_worker(cleaned: str) -> None:
            should_exit = False
            try:
                if cleaned.strip().lower() != "/clear":
                    self._turn_count += 1
                    self._turn_start = time.monotonic()
                    wrapped_user = "\n".join(
                        textwrap.wrap(
                            cleaned,
                            width=max(20, self._box_width()),
                            initial_indent="● ",
                            subsequent_indent="  ",
                            break_long_words=False,
                            break_on_hyphens=False,
                        )
                        or [f"● {cleaned}"]
                    )
                    self._emit_scrollback(
                        f"{self._status_divider(include_timer=False)}\n"
                        f"{_BOLD}{_GOLD}{wrapped_user}{_RST}"
                    )
                cont = self._handle_turn(cleaned)
                if not cont:
                    should_exit = True
            except Exception as exc:
                self._stop_spinner()
                self._emit_scrollback(f"{_ERROR}Error: {exc}{_RST}")
            finally:
                self._stop_spinner()
                if self._turn_start > 0:
                    self._last_elapsed = time.monotonic() - self._turn_start
                self._busy = False
                self._invalidate(min_interval=0.0)
                if should_exit and self._app is not None and getattr(self._app, "is_running", False):
                    try:
                        self._app.exit()
                    except Exception:
                        pass

        @kb.add("enter")
        def _handle_enter(event) -> None:
            buf = input_area.buffer
            if buf.complete_state and buf.complete_state.current_completion is not None:
                comp = buf.complete_state.current_completion
                buf.apply_completion(comp)
                if not comp.text.startswith("/"):
                    return
            cleaned = buf.text.strip()
            buf.reset()
            if not cleaned:
                return
            if self._busy:
                self._emit_scrollback(f"{_MUTED}Still processing previous request...{_RST}")
                return
            self._tool_details_open = False
            self._history.append_string(cleaned)
            self._busy = True
            self._invalidate(min_interval=0.0)
            threading.Thread(target=_submit_worker, args=(cleaned,), daemon=True).start()

        @kb.add("tab", eager=True)
        def _handle_tab(event) -> None:
            buf = input_area.buffer
            if buf.complete_state:
                buf.complete_next()
                return
            if buf.text.lstrip().startswith("/"):
                buf.start_completion(select_first=True)
                return
            with self._lock:
                has_items = bool(
                    self._tool_calls_turn or self._tool_calls_last or self._activity_active
                )
                if has_items or self._tool_details_open:
                    self._tool_details_open = not self._tool_details_open
            self._invalidate(min_interval=0.0)

        @kb.add("c-c")
        def _handle_ctrl_c(event) -> None:
            if self._busy:
                self._cancel_event.set()
                cancel_fn = getattr(self.solus_app.engine, "cancel_active", None)
                if callable(cancel_fn):
                    try:
                        cancel_fn()
                    except Exception:
                        pass
                self._emit_scrollback(f"{_MUTED}Cancelling...{_RST}")
                return
            if input_area.buffer.text:
                input_area.buffer.reset()
                return
            event.app.exit()

        @kb.add("c-d")
        def _handle_ctrl_d(event) -> None:
            if not self._busy and not input_area.buffer.text:
                event.app.exit()

        app = Application(
            layout=layout,
            key_bindings=kb,
            style=self._prompt_style,
            full_screen=False,
            mouse_support=False,
            **({"cursor": _STEADY_CURSOR} if _STEADY_CURSOR is not None else {}),
        )
        self._app = app

        # Anti-shake patch ported from MNEMOS hermes_terminal_ui.py
        try:
            import prompt_toolkit.renderer as _pt_renderer
            from prompt_toolkit.renderer import _output_screen_diff as _orig_osd

            if not getattr(_pt_renderer, "_solus_osd_patched", False):
                def _patched_output_screen_diff(
                    _app, output, screen, current_pos, color_depth,
                    previous_screen, last_style, is_done, full_screen,
                    attrs_for_style_string, style_string_has_style,
                    size, previous_width,
                ):
                    try:
                        if (
                            previous_screen is not None
                            and hasattr(previous_screen, "height")
                            and previous_width == getattr(size, "columns", previous_width)
                            and previous_screen.height < screen.height
                        ):
                            previous_screen.height = screen.height
                    except Exception:
                        pass
                    return _orig_osd(
                        _app, output, screen, current_pos, color_depth,
                        previous_screen, last_style, is_done, full_screen,
                        attrs_for_style_string, style_string_has_style,
                        size, previous_width,
                    )

                _pt_renderer._output_screen_diff = _patched_output_screen_diff
                _pt_renderer._solus_osd_patched = True
        except Exception:
            pass

        try:
            with patch_stdout():
                app.run()
        except (EOFError, KeyboardInterrupt, BrokenPipeError):
            pass
        finally:
            self._stop_spinner()
            self._app = None
        return self._return_code


def run_hermes_ui(app: Any) -> int:
    """Launch the prompt_toolkit Hermes UI (ported from CYHOEDDUSS-MNEMOS)."""
    if sys.stdout.isatty():
        sys.stdout.write("\033[3J\033[2J\033[H")
        sys.stdout.flush()

    if app.settings.engine == "litert" and not bool(app.engine.status().extra.get("loaded")):
        done = threading.Event()

        def _bg_load() -> None:
            try:
                app.engine.load()
            except Exception:
                pass
            finally:
                done.set()

        with silence_native_stdio() as real_out:
            t = threading.Thread(target=_bg_load, daemon=True)
            t.start()
            play_model_loading_screen(app, done, stream=real_out, tip_interval=5.0)
            t.join(timeout=1.0)
        if sys.stdout.isatty():
            sys.stdout.write("\033[3J\033[2J\033[H")
            sys.stdout.flush()

    ui = SolusHermesUI(app)
    rc = ui.run()
    if rc != 10:
        sys.stdout.write(f"{_BOLD}{_GOLD}✦{_RST} {_MUTED}SOLUS closed.{_RST}\n")
        sys.stdout.flush()
    return rc
