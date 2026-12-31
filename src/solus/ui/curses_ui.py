"""Full-screen Curses Terminal UI for CYHOEDDUSS-SOLUS adapted from MNEMOS Hermes UI.

Adapts CYHOEDDUSS-MNEMOS's Hermes Classic CLI visual design (centered ``✦ ◈ ✦`` header,
``── model · online ──`` turn dividers, ``● `` user prompt, boxed ``╭─ ... ─╮`` / ``╰───╯``
streaming responses, italic plain-text ``thinking`` bronze→gold→cream shimmer with zero
braille spinner glyphs, pinned status bar, toggleable ``[TAB]`` tool execution drawer, and
dual horizontal composer rules) onto zero-dependency stdlib ``curses`` with Termux-safe
``fd 2``-only silencing and dirty-only redraws.
"""

from __future__ import annotations

import curses
import io
import os
import re
import sys
import threading
import time
from contextlib import contextmanager
from typing import Any

from solus import __version__
from solus.tools.events import set_file_listener, set_tool_listener
from solus.ui.commands import (
    COMMAND_SPECS,
    complete_slash_commands,
    handle_slash_command,
)
from solus.ui.loader import play_star_wave_loader, silence_native_stdio

_ANSI_RE = re.compile(r"\x1b\[([0-9;]*)m")

# Style IDs
_S_DEFAULT = 0
_S_GOLD = 1
_S_GOLD_BOLD = 2
_S_AMBER = 3
_S_GREEN = 4
_S_DIVIDER = 5
_S_MUTED = 6
_S_RED = 7
_S_DIM = 8
_S_CREAM_ITALIC = 9
_S_GOLD_ITALIC = 10
_S_BRONZE_ITALIC = 11
_S_TEAL = 12
_S_TEAL_BOLD = 13


@contextmanager
def _silence_worker_logs():
    """Silence C++ stderr (fd 2) and Python stdout/stderr without blocking curses fd 1."""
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


def _clear_term_scrollback() -> None:
    if sys.stdout.isatty():
        sys.stdout.write("\033[3J\033[2J\033[H")
        sys.stdout.flush()


def _format_elapsed(seconds: float) -> str:
    sec = max(0.0, float(seconds))
    if sec < 60:
        return f"{sec:.1f}s"
    mins = int(sec // 60)
    rem = int(sec % 60)
    return f"{mins}m{rem:02d}s"


def _init_colors() -> dict[int, int]:
    """Initialize 256-color Hermes obsidian-gold pairs with safe 16-color fallback."""
    styles: dict[int, int] = {i: curses.A_NORMAL for i in range(14)}
    italic_attr = getattr(curses, "A_ITALIC", curses.A_NORMAL)
    if not curses.has_colors():
        styles[_S_GOLD_BOLD] = curses.A_BOLD
        styles[_S_AMBER] = curses.A_BOLD
        styles[_S_GREEN] = curses.A_BOLD
        styles[_S_DIM] = curses.A_DIM
        styles[_S_CREAM_ITALIC] = curses.A_BOLD | italic_attr
        styles[_S_GOLD_ITALIC] = italic_attr
        styles[_S_BRONZE_ITALIC] = curses.A_DIM | italic_attr
        styles[_S_TEAL_BOLD] = curses.A_BOLD
        return styles

    curses.start_color()
    try:
        curses.use_default_colors()
        bg = -1
    except Exception:
        bg = curses.COLOR_BLACK

    if curses.COLORS >= 256:
        curses.init_pair(1, 220, bg)  # bright gold
        curses.init_pair(2, 172, bg)  # bronze / amber
        curses.init_pair(3, 108, bg)  # emerald / sage green
        curses.init_pair(4, 94, bg)   # dark bronze border
        curses.init_pair(5, 244, bg)  # muted gray
        curses.init_pair(6, 167, bg)  # soft red
        curses.init_pair(7, 229, bg)  # cream shimmer peak
        curses.init_pair(8, 73, bg)   # teal tool detail
    else:
        curses.init_pair(1, curses.COLOR_YELLOW, bg)
        curses.init_pair(2, curses.COLOR_YELLOW, bg)
        curses.init_pair(3, curses.COLOR_GREEN, bg)
        curses.init_pair(4, curses.COLOR_YELLOW, bg)
        curses.init_pair(5, curses.COLOR_WHITE, bg)
        curses.init_pair(6, curses.COLOR_RED, bg)
        curses.init_pair(7, curses.COLOR_YELLOW, bg)
        curses.init_pair(8, curses.COLOR_CYAN, bg)

    styles[_S_DEFAULT] = curses.A_NORMAL
    styles[_S_GOLD] = curses.color_pair(1)
    styles[_S_GOLD_BOLD] = curses.color_pair(1) | curses.A_BOLD
    styles[_S_AMBER] = curses.color_pair(2) | curses.A_BOLD
    styles[_S_GREEN] = curses.color_pair(3) | curses.A_BOLD
    styles[_S_DIVIDER] = curses.color_pair(4)
    styles[_S_MUTED] = curses.color_pair(5)
    styles[_S_RED] = curses.color_pair(6) | curses.A_BOLD
    styles[_S_DIM] = curses.color_pair(5) | curses.A_DIM
    styles[_S_CREAM_ITALIC] = curses.color_pair(7) | curses.A_BOLD | italic_attr
    styles[_S_GOLD_ITALIC] = curses.color_pair(1) | italic_attr
    styles[_S_BRONZE_ITALIC] = curses.color_pair(2) | italic_attr
    styles[_S_TEAL] = curses.color_pair(8)
    styles[_S_TEAL_BOLD] = curses.color_pair(8) | curses.A_BOLD
    return styles


def parse_ansi_segments(text: str) -> list[tuple[str, int]]:
    """Convert ANSI-colored command output into (substring, style_id) segments."""
    segments: list[tuple[str, int]] = []
    style = _S_DEFAULT
    pos = 0
    for m in _ANSI_RE.finditer(text):
        if m.start() > pos:
            segments.append((text[pos : m.start()], style))
        code_str = m.group(1)
        if not code_str or code_str == "0":
            style = _S_DEFAULT
        elif "220" in code_str:
            style = _S_GOLD_BOLD if code_str.startswith("1;") else _S_GOLD
        elif "214" in code_str or "172" in code_str:
            style = _S_AMBER
        elif "114" in code_str or "108" in code_str:
            style = _S_GREEN
        elif "203" in code_str or "167" in code_str:
            style = _S_RED
        elif "73" in code_str:
            style = _S_TEAL
        elif "245" in code_str or "244" in code_str:
            style = _S_MUTED
        elif "94" in code_str:
            style = _S_DIVIDER
        elif code_str == "2":
            style = _S_DIM
        pos = m.end()
    if pos < len(text):
        segments.append((text[pos:], style))
    return segments


def tokenize_markdown_line(line: str) -> list[tuple[str, int]]:
    """Tokenize a single Markdown line into Hermes-styled segments."""
    segs: list[tuple[str, int]] = []
    rest = line

    m_num = re.match(r"^(\s*)(\d+\.)(\s+)(.*)$", rest)
    if m_num:
        if m_num.group(1):
            segs.append((m_num.group(1), _S_DEFAULT))
        segs.append((m_num.group(2), _S_AMBER))
        segs.append((m_num.group(3), _S_DEFAULT))
        rest = m_num.group(4)
    else:
        m_bul = re.match(r"^(\s*)([-*])(\s+)(.*)$", rest)
        if m_bul:
            if m_bul.group(1):
                segs.append((m_bul.group(1), _S_DEFAULT))
            segs.append((m_bul.group(2), _S_AMBER))
            segs.append((m_bul.group(3), _S_DEFAULT))
            rest = m_bul.group(4)

    pattern = re.compile(r"(\*\*[^*]+\*\*|`[^`]+`|\[\d+\])")
    pos = 0
    for m in pattern.finditer(rest):
        if m.start() > pos:
            segs.append((rest[pos : m.start()], _S_DEFAULT))
        tok = m.group(0)
        if tok.startswith("**") and tok.endswith("**"):
            segs.append((tok[2:-2], _S_GOLD_BOLD))
        elif tok.startswith("`") and tok.endswith("`"):
            segs.append((tok[1:-1], _S_TEAL))
        elif tok.startswith("[") and tok.endswith("]"):
            segs.append((tok, _S_GOLD))
        pos = m.end()
    if pos < len(rest):
        segs.append((rest[pos:], _S_DEFAULT))
    return segs


def _wrap_segments(segs: list[tuple[str, int]], width: int) -> list[list[tuple[str, int]]]:
    """Wrap styled segments cleanly to terminal column width."""
    cols = max(12, width)
    if not segs:
        return [[]]
    lines: list[list[tuple[str, int]]] = [[]]
    cur_len = 0
    for text, style in segs:
        if not text:
            continue
        remaining = text
        while remaining:
            space = cols - cur_len
            if space <= 0:
                lines.append([])
                cur_len = 0
                space = cols
            if len(remaining) <= space:
                lines[-1].append((remaining, style))
                cur_len += len(remaining)
                remaining = ""
            else:
                split_at = remaining.rfind(" ", 0, space + 1)
                if split_at <= 0:
                    split_at = space
                chunk = remaining[:split_at]
                lines[-1].append((chunk, style))
                remaining = (
                    remaining[split_at:].lstrip(" ")
                    if split_at < len(remaining) and remaining[split_at] == " "
                    else remaining[split_at:]
                )
                lines.append([])
                cur_len = 0
    return lines


def _centered_divider_segments(label: str, width: int) -> list[tuple[str, int]]:
    total = max(20, width)
    text = f" {label} " if label else ""
    if len(text) >= total:
        return [("─" * total, _S_DIVIDER)]
    rem = total - len(text)
    left = rem // 2
    right = rem - left
    return [
        ("─" * left, _S_DIVIDER),
        (text, _S_GOLD),
        ("─" * right, _S_DIVIDER),
    ]


def _status_divider_segments(
    model: str,
    status: str,
    width: int,
    elapsed: float = 0.0,
) -> list[tuple[str, int]]:
    total = max(20, width)
    st_low = (status or "online").lower()
    s_style = _S_GREEN if st_low == "online" else _S_AMBER
    suffix = f" · {_format_elapsed(elapsed)}" if elapsed > 0 else ""
    plain = f" {model} · {st_low}{suffix} "
    rem = max(0, total - 2 - len(plain))
    return [
        ("──", _S_DIVIDER),
        (f" {model} ", _S_AMBER),
        ("· ", _S_MUTED),
        (st_low, s_style),
        (f"{suffix} ", _S_MUTED),
        ("─" * rem, _S_DIVIDER),
    ]


def _box_top_segments(label: str, width: int, right_note: str = "") -> list[tuple[str, int]]:
    total = max(20, width)
    title = f" {label.strip()} " if label.strip() else ""
    note = f" {right_note.strip()} " if right_note.strip() else ""
    if len(title) + len(note) + 4 >= total:
        note = ""
    fill = max(0, total - 3 - len(title) - len(note))
    segs: list[tuple[str, int]] = [
        ("╭─", _S_DIVIDER),
        (title, _S_AMBER),
        ("─" * fill, _S_DIVIDER),
    ]
    if note:
        segs.append((note, _S_MUTED))
    segs.append(("╮", _S_DIVIDER))
    return segs


def _box_bottom_segments(width: int) -> list[tuple[str, int]]:
    total = max(20, width)
    return [("╰" + ("─" * (total - 2)) + "╯", _S_DIVIDER)]


def _box_line(inner: list[tuple[str, int]], width: int) -> list[tuple[str, int]]:
    """Frame a single wrapped line inside Hermes ``│ ... │`` borders."""
    total = max(20, width)
    inner_max = max(8, total - 4)
    used = sum(len(t) for t, _ in inner)
    pad = max(0, inner_max - used)
    out: list[tuple[str, int]] = [("│ ", _S_DIVIDER)]
    out.extend(inner)
    if pad > 0:
        out.append((" " * pad, _S_DEFAULT))
    out.append((" │", _S_DIVIDER))
    return out


def _shimmer_thinking_segments(text: str, step: int) -> list[tuple[str, int]]:
    """Hermes italic plain-text shimmer wave (bronze → gold → cream, zero emojis/braille)."""
    dots = "." * ((step // 3) % 4)
    label = f"{text}{dots}"
    phase = (step * 0.9) % (len(label) + 10) - 5
    segs: list[tuple[str, int]] = []
    for idx, ch in enumerate(label):
        dist = abs(idx - phase)
        t = max(0.0, 1.0 - dist / 4.5)
        if t > 0.65:
            style = _S_CREAM_ITALIC
        elif t > 0.25:
            style = _S_GOLD_ITALIC
        else:
            style = _S_BRONZE_ITALIC
        segs.append((ch, style))
    return segs


def _draw_segments(
    win: Any,
    y: int,
    x: int,
    segs: list[tuple[str, int]],
    styles: dict[int, int],
    max_w: int,
) -> None:
    cx = x
    for text, sid in segs:
        if cx >= max_w:
            break
        avail = max_w - cx
        piece = text[:avail]
        try:
            win.addstr(y, cx, piece, styles.get(sid, curses.A_NORMAL))
        except curses.error:
            pass
        cx += len(piece)


def _matching_specs(prefix: str, limit: int = 6) -> tuple[list[tuple[str, str]], int]:
    low = (prefix or "").strip().lower()
    if not low.startswith("/") or " " in low:
        return [], 0
    matches = sorted(
        ((base, desc) for _cat, base, _usage, desc in COMMAND_SPECS if base.startswith(low)),
        key=lambda item: item[0],
    )
    shown = matches[:limit]
    return shown, max(0, len(matches) - len(shown))


def _curses_main(stdscr: Any, app: Any) -> int:
    styles = _init_colors()
    stdscr.timeout(250)
    stdscr.keypad(True)
    curses.curs_set(1)
    try:
        curses.set_escdelay(25)
    except Exception:
        pass

    session = app.chat.ensure_session(None)
    session_id = session["id"]

    messages: list[dict[str, Any]] = []
    history: list[str] = []
    hist_idx = 0
    saved_draft = ""

    buf: list[str] = []
    pos = 0
    scroll_offset = 0
    turn_count = 0
    last_elapsed = 0.0
    tool_details_open = False
    tool_calls_last: list[dict[str, str]] = []

    gen_lock = threading.Lock()
    gen_active = False
    gen_stop = threading.Event()
    gen_started = 0.0
    gen_status = "thinking"
    gen_tools: list[str] = []
    gen_tool_records: list[dict[str, str]] = []
    gen_text = ""
    gen_shown_len = 0
    gen_model = app.engine.status().model or app.settings.engine or "solus"
    gen_files: list[str] = []
    gen_error = ""
    gen_done = False

    def _short_model(name: str | None) -> str:
        raw = str(name or app.settings.engine or "solus").strip()
        if raw.endswith(".litertlm"):
            raw = raw[: -len(".litertlm")]
        return raw[:26] if len(raw) > 26 else raw

    def _build_visual_lines(width: int) -> list[list[tuple[str, int]]]:
        vlines: list[list[tuple[str, int]]] = []
        wrap_w = max(20, width - 1)
        box_inner_w = max(12, wrap_w - 4)
        total_msgs = len(messages)
        for msg_i, msg in enumerate(messages):
            is_last = (msg_i == total_msgs - 1) and not gen_active
            kind = msg["kind"]
            if kind == "user":
                m_lbl = _short_model(msg.get("model") or gen_model)
                vlines.append(_status_divider_segments(m_lbl, "online", wrap_w))
                segs = [("● ", _S_GOLD_BOLD), (msg["text"], _S_GOLD_BOLD)]
                vlines.extend(_wrap_segments(segs, wrap_w))
            elif kind == "divider":
                vlines.append(_centered_divider_segments(msg["label"], wrap_w))
            elif kind == "raw":
                for rline in msg["text"].splitlines():
                    vlines.extend(_wrap_segments(parse_ansi_segments(rline), wrap_w))
                if msg.get("divider_after") and not is_last:
                    vlines.append(_centered_divider_segments("✦ ◈ ✦", wrap_w))
            elif kind == "assistant":
                m_lbl = _short_model(msg.get("model") or "solus")
                note_parts: list[str] = []
                if msg.get("elapsed"):
                    note_parts.append(_format_elapsed(msg["elapsed"]))
                if msg.get("tps") is not None:
                    note_parts.append(f"{msg['tps']:.1f} tok/s")
                vlines.append(_box_top_segments(m_lbl, wrap_w, " · ".join(note_parts)))
                tools = msg.get("tools") or []
                if tools:
                    tline = [("⚙ ", _S_TEAL), (", ".join(tools), _S_TEAL)]
                    for wline in _wrap_segments(tline, box_inner_w):
                        vlines.append(_box_line(wline, wrap_w))
                for rline in (msg.get("text") or "").splitlines():
                    if not rline.strip():
                        vlines.append(_box_line([], wrap_w))
                    else:
                        for wline in _wrap_segments(tokenize_markdown_line(rline), box_inner_w):
                            vlines.append(_box_line(wline, wrap_w))
                for fpath in msg.get("files") or []:
                    fsegs = [("↳ Saved: ", _S_GOLD), (str(fpath), _S_DEFAULT)]
                    for wline in _wrap_segments(fsegs, box_inner_w):
                        vlines.append(_box_line(wline, wrap_w))
                if msg.get("error"):
                    esegs = [(f"Error: {msg['error']}", _S_RED)]
                    for wline in _wrap_segments(esegs, box_inner_w):
                        vlines.append(_box_line(wline, wrap_w))
                vlines.append(_box_bottom_segments(wrap_w))

        with gen_lock:
            if gen_active:
                m_lbl = _short_model(gen_model)
                elapsed_f = max(0.0, time.perf_counter() - gen_started)
                shown = gen_text[:gen_shown_len]
                vlines.append(_box_top_segments(m_lbl, wrap_w, _format_elapsed(elapsed_f)))
                if gen_tools:
                    tline = [("⚙ ", _S_TEAL), (", ".join(gen_tools), _S_TEAL)]
                    for wline in _wrap_segments(tline, box_inner_w):
                        vlines.append(_box_line(wline, wrap_w))
                if not shown:
                    step = int(elapsed_f * 8)
                    shimmer = _shimmer_thinking_segments(gen_status, step)
                    shimmer.append((f"  ({_format_elapsed(elapsed_f)})", _S_DIM))
                    vlines.append(_box_line(shimmer, wrap_w))
                else:
                    raw_lines = shown.splitlines()
                    if shown.endswith("\n"):
                        raw_lines.append("")
                    for idx, rline in enumerate(raw_lines):
                        if not rline.strip() and idx < len(raw_lines) - 1:
                            vlines.append(_box_line([], wrap_w))
                        else:
                            wrapped = _wrap_segments(tokenize_markdown_line(rline), box_inner_w)
                            for wline in wrapped:
                                vlines.append(_box_line(wline, wrap_w))
                    blink_on = (int(time.perf_counter() * 2.5) % 2) == 0
                    if blink_on and vlines:
                        last = vlines[-1]
                        if len(last) >= 2 and last[-1][0] == " │":
                            inner_only = last[1:-1]
                            used = sum(len(t) for t, _ in inner_only)
                            if used < box_inner_w:
                                inner_only.append(("▌", _S_GOLD_BOLD))
                                vlines[-1] = _box_line(inner_only, wrap_w)
                vlines.append(_box_bottom_segments(wrap_w))
        return vlines

    def _build_tool_drawer_lines(width: int) -> list[list[tuple[str, int]]]:
        with gen_lock:
            items = list(gen_tool_records if gen_active else tool_calls_last)
        if not items:
            return [[(" [Detail Tool] Belum ada tool yang dijalankan. (TAB untuk tutup)", _S_DIM)]]
        shown = items[-6:]
        start_idx = len(items) - len(shown) + 1
        title = f" ── Detail Eksekusi Tool ({len(items)}) [TAB: tutup] "
        fill = max(0, width - 1 - len(title))
        lines: list[list[tuple[str, int]]] = [
            [(title, _S_TEAL_BOLD), ("─" * fill, _S_DIVIDER)]
        ]
        for offset, item in enumerate(shown):
            idx = start_idx + offset
            ts = item.get("time") or "--:--:--"
            tool = item.get("tool") or "-"
            detail = (item.get("detail") or "").strip()
            line_txt = f"  {idx}. [{ts}] {tool}"
            if detail:
                line_txt += f" — {detail}"
            if len(line_txt) > width - 2:
                line_txt = line_txt[: max(8, width - 5)] + "..."
            lines.append([(line_txt, _S_TEAL)])
        return lines

    def _advance_typewriter() -> bool:
        nonlocal gen_shown_len
        with gen_lock:
            if not gen_active or gen_shown_len >= len(gen_text):
                return False
            remaining = len(gen_text) - gen_shown_len
            if gen_done:
                step = max(2, (remaining + 5) // 6)
            elif remaining > 120:
                step = (remaining + 7) // 8
            elif remaining > 40:
                step = 4
            elif remaining > 12:
                step = 2
            else:
                step = 1
            gen_shown_len = min(len(gen_text), gen_shown_len + step)
            return True

    def _finalize_generation_if_done() -> None:
        nonlocal gen_active, last_elapsed, tool_calls_last
        with gen_lock:
            if not gen_active or not gen_done or gen_shown_len < len(gen_text):
                return
            elapsed = max(0.0, time.perf_counter() - gen_started)
            last_elapsed = elapsed
            words = max(1, len(gen_text.split()))
            tps = words / elapsed if gen_text.strip() and elapsed > 0.2 else None
            tool_calls_last = list(gen_tool_records)
            messages.append(
                {
                    "kind": "assistant",
                    "model": gen_model,
                    "text": gen_text,
                    "tools": list(gen_tools),
                    "files": list(gen_files),
                    "error": gen_error,
                    "elapsed": elapsed,
                    "tps": tps,
                }
            )
            gen_active = False

    def _start_generation(
        prompt: str,
        *,
        display_text: str | None = None,
        images: list[str] | None = None,
        pre_tools: list[str] | None = None,
    ) -> None:
        nonlocal gen_active, gen_started, gen_status, gen_tools, gen_tool_records
        nonlocal gen_text, gen_shown_len, gen_model, gen_files, gen_error, gen_done
        nonlocal turn_count

        turn_count += 1
        st = app.engine.status()
        gen_stop.clear()
        with gen_lock:
            gen_active = True
            gen_started = time.perf_counter()
            gen_status = "thinking"
            gen_tools = list(pre_tools or [])
            gen_tool_records = [
                {"time": time.strftime("%H:%M:%S"), "tool": t, "detail": ""}
                for t in (pre_tools or [])
            ]
            gen_text = ""
            gen_shown_len = 0
            gen_model = st.model or app.settings.engine or "solus"
            gen_files = []
            gen_error = ""
            gen_done = False

        def _worker() -> None:
            nonlocal gen_text, gen_status, gen_error, gen_done, gen_model

            def _on_tool(name: str, detail: str = "") -> None:
                with gen_lock:
                    if name not in gen_tools:
                        gen_tools.append(name)
                    gen_tool_records.append(
                        {
                            "time": time.strftime("%H:%M:%S"),
                            "tool": name,
                            "detail": (detail or "").strip(),
                        }
                    )
                    gen_status = f"using {name}"

            def _on_file(meta: dict[str, Any] | str) -> None:
                if isinstance(meta, dict):
                    label = str(meta.get("saved_name") or meta.get("name") or meta.get("path") or "")
                else:
                    label = str(meta or "")
                if label:
                    with gen_lock:
                        gen_files.append(label)

            set_tool_listener(_on_tool)
            set_file_listener(_on_file)
            try:
                with _silence_worker_logs():
                    gen = app.chat.stream_turn(
                        session_id,
                        prompt,
                        images=images,
                        display_text=display_text,
                        cancel_check=gen_stop.is_set,
                    )[1]
                    for piece in gen:
                        if gen_stop.is_set():
                            break
                        if piece:
                            with gen_lock:
                                gen_text += piece
                                if not gen_tools:
                                    gen_status = "writing"
            except Exception as exc:
                with gen_lock:
                    gen_error = str(exc)
            finally:
                set_tool_listener(None)
                set_file_listener(None)
                with gen_lock:
                    st_after = app.engine.status()
                    if st_after.model:
                        gen_model = st_after.model
                    gen_done = True

        threading.Thread(target=_worker, daemon=True).start()

    def _status_bar_segments(width: int) -> list[tuple[str, int]]:
        st = app.engine.status()
        model = _short_model(gen_model if gen_active else st.model)
        online = bool(st.extra.get("loaded", True)) if st.engine == "litert" else True
        st_label = "online" if online else "standby"
        st_style = _S_GREEN if online else _S_AMBER
        with gen_lock:
            is_act = gen_active
            act_tools = list(gen_tool_records)
        if is_act and act_tools:
            last_name = act_tools[-1].get("tool", "")
            short_name = last_name if len(last_name) <= 18 else last_name[:15] + "..."
            if width < 48:
                return [
                    (f" ⚙ [{len(act_tools)}] {short_name} ", _S_TEAL),
                    ("[TAB]", _S_DIM),
                ]
            return [
                (f" ⚙ [STATUS] Tool #{len(act_tools)}: {short_name} ", _S_TEAL),
                ("[TAB: detail]", _S_DIM),
            ]
        segs: list[tuple[str, int]] = [
            (" ", _S_DEFAULT),
            (model, st_style),
            (" · ", _S_DIM),
            (st_label, st_style),
        ]
        if tool_calls_last:
            segs.append((f" · ✓ {len(tool_calls_last)} tool [TAB]", _S_GREEN))
        else:
            segs.append((f" · turn {turn_count}", _S_DIM))
        return segs

    def _render() -> None:
        nonlocal scroll_offset
        h, w = stdscr.getmaxyx()
        if h < 8 or w < 20:
            stdscr.erase()
            stdscr.refresh()
            return
        stdscr.erase()

        st = app.engine.status()
        sess = app.store.get_session(session_id)
        sess_title = (sess["title"] if sess else "-")[:20]

        header_segs = [
            (f"✦ CYHOEDDUSS-SOLUS v{__version__}", _S_GOLD_BOLD),
            ("  Hermes Curses", _S_MUTED),
        ]
        _draw_segments(stdscr, 0, 0, header_segs, styles, w)
        if w > 48:
            tag = f"[{sess_title}]"
            _draw_segments(stdscr, 0, max(0, w - len(tag) - 1), [(tag, _S_MUTED)], styles, w)

        info_segs = [
            ("Engine: ", _S_AMBER),
            (f"{st.engine} · {app.settings.backend.upper()}", _S_DEFAULT),
            ("  |  ", _S_MUTED),
            ("Model: ", _S_AMBER),
            (_short_model(st.model), _S_GOLD),
        ]
        _draw_segments(stdscr, 1, 0, info_segs, styles, w)
        _draw_segments(stdscr, 2, 0, _centered_divider_segments("✦ ◈ ✦", w - 1), styles, w)

        input_text = "".join(buf)
        popup_specs, popup_more = _matching_specs(input_text, limit=6) if not gen_active else ([], 0)
        popup_rows = len(popup_specs) + (1 if popup_more > 0 else 0)

        drawer_lines = _build_tool_drawer_lines(w) if tool_details_open else []
        drawer_rows = len(drawer_lines)

        prompt_str = "· " if gen_active else "❯ "
        prompt_style = _S_MUTED if gen_active else _S_GOLD_BOLD
        prompt_len = len(prompt_str)
        input_total_len = prompt_len + len(input_text)
        eff_w = max(10, w - 1)
        input_rows = max(1, min(4, (input_total_len + eff_w - 1) // eff_w if input_total_len else 1))

        rule_bot_y = h - 1
        input_start_y = rule_bot_y - input_rows
        rule_top_y = input_start_y - 1
        status_y = rule_top_y - 1
        drawer_top_y = status_y - drawer_rows
        popup_top_y = drawer_top_y - popup_rows

        chat_top_y = 3
        chat_bottom_y = max(chat_top_y, popup_top_y)
        chat_h = max(1, chat_bottom_y - chat_top_y)

        vlines = _build_visual_lines(w)
        total_v = len(vlines)
        max_scroll = max(0, total_v - chat_h)
        scroll_offset = max(0, min(scroll_offset, max_scroll))
        start_idx = max(0, total_v - chat_h - scroll_offset)
        visible = vlines[start_idx : start_idx + chat_h]
        for row_i, segs in enumerate(visible):
            _draw_segments(stdscr, chat_top_y + row_i, 0, segs, styles, w)

        if scroll_offset > 0 and w > 24:
            badge = f" ↑ scrolled ({scroll_offset}) "
            _draw_segments(stdscr, 2, max(0, w - len(badge) - 1), [(badge, _S_AMBER)], styles, w)

        if popup_rows > 0 and popup_top_y >= chat_top_y:
            col_w = max(14, max(len(b) for b, _ in popup_specs) + 2)
            for idx, (cmd_name, desc) in enumerate(popup_specs):
                psegs = [
                    ("  ", _S_DEFAULT),
                    (cmd_name.ljust(col_w), _S_GOLD_BOLD),
                    ("│ ", _S_MUTED),
                    (desc, _S_DEFAULT),
                ]
                _draw_segments(stdscr, popup_top_y + idx, 0, psegs, styles, w)
            if popup_more > 0:
                _draw_segments(
                    stdscr,
                    popup_top_y + len(popup_specs),
                    0,
                    [(f"  ... (+{popup_more} more, press Enter on / or /help)", _S_MUTED)],
                    styles,
                    w,
                )

        if drawer_rows > 0 and drawer_top_y >= chat_top_y:
            for idx, dsegs in enumerate(drawer_lines):
                _draw_segments(stdscr, drawer_top_y + idx, 0, dsegs, styles, w)

        if status_y >= chat_top_y:
            _draw_segments(stdscr, status_y, 0, _status_bar_segments(w - 1), styles, w)
        if rule_top_y >= chat_top_y:
            _draw_segments(stdscr, rule_top_y, 0, [("─" * (w - 1), _S_DIVIDER)], styles, w)

        full_str = prompt_str + input_text
        for r in range(input_rows):
            ry = input_start_y + r
            if ry >= rule_bot_y:
                break
            chunk = full_str[r * eff_w : (r + 1) * eff_w]
            if r == 0 and chunk.startswith(prompt_str):
                _draw_segments(
                    stdscr,
                    ry,
                    0,
                    [(prompt_str, prompt_style), (chunk[len(prompt_str) :], _S_DEFAULT)],
                    styles,
                    w,
                )
            else:
                _draw_segments(stdscr, ry, 0, [(chunk, _S_DEFAULT)], styles, w)

        if rule_bot_y >= chat_top_y:
            _draw_segments(stdscr, rule_bot_y, 0, [("─" * (w - 1), _S_DIVIDER)], styles, w)

        cur_abs = prompt_len + pos
        cur_r = min(input_rows - 1, cur_abs // eff_w)
        cur_c = min(w - 1, cur_abs % eff_w)
        cy = min(h - 1, max(0, input_start_y + cur_r))
        try:
            curses.curs_set(0 if gen_active else 1)
            stdscr.move(cy, cur_c)
        except curses.error:
            pass
        stdscr.noutrefresh()
        curses.doupdate()

    messages.append(
        {
            "kind": "raw",
            "text": (
                "\033[38;5;244mType \033[1;38;5;220m/\033[38;5;244m for commands "
                "(\033[1;38;5;220mTab\033[38;5;244m autocomplete / tool drawer)\033[0m\n"
                "\033[1;38;5;220mPgUp/PgDn\033[38;5;244m to scroll · "
                "\033[1;38;5;220m/exit\033[38;5;244m to quit.\033[0m"
            ),
        }
    )

    stdscr.nodelay(True)

    dirty = True
    last_render_sig: tuple[Any, ...] | None = None

    def _current_gen_sig() -> tuple[Any, ...]:
        with gen_lock:
            if not gen_active:
                return (False, tool_details_open)
            elapsed_tick = int((time.perf_counter() - gen_started) * 8)
            blink_tick = int(time.perf_counter() * 2.5) % 2
            return (
                True,
                elapsed_tick if gen_shown_len == 0 else blink_tick,
                gen_shown_len,
                gen_status,
                tuple(gen_tools),
                len(gen_tool_records),
                gen_done,
                tool_details_open,
            )

    while True:
        if _advance_typewriter():
            dirty = True
        was_active = gen_active
        _finalize_generation_if_done()
        if was_active != gen_active:
            dirty = True

        sig = _current_gen_sig()
        if gen_active and sig != last_render_sig:
            dirty = True

        if dirty:
            _render()
            last_render_sig = sig
            dirty = False

        try:
            key = stdscr.get_wch()
        except curses.error:
            with gen_lock:
                has_backlog = gen_active and gen_shown_len < len(gen_text)
            curses.napms(18 if has_backlog else (40 if gen_active else 30))
            continue

        dirty = True

        if key == curses.KEY_RESIZE:
            try:
                curses.update_lines_cols()
            except Exception:
                pass
            dirty = True
            continue

        if key == curses.KEY_PPAGE:
            scroll_offset += 6
            continue
        if key == curses.KEY_NPAGE:
            scroll_offset = max(0, scroll_offset - 6)
            continue

        if gen_active:
            if key == "\t":
                tool_details_open = not tool_details_open
                continue
            if key == "\x03":
                gen_stop.set()
            continue

        if key in ("\n", "\r", curses.KEY_ENTER):
            raw = "".join(buf).strip()
            buf.clear()
            pos = 0
            hist_idx = len(history)
            if not raw:
                continue
            tool_details_open = False
            history.append(raw)
            hist_idx = len(history)
            messages.append({"kind": "user", "text": raw, "model": gen_model})
            scroll_offset = 0

            if raw.startswith("/"):
                res = handle_slash_command(raw, app, session_id, color=True)
                if res.should_exit:
                    return 0
                if res.clear_screen:
                    messages.clear()
                    continue
                if res.new_session_id:
                    session_id = res.new_session_id
                if res.output:
                    m_lbl = app.engine.status().model or app.settings.engine or "solus"
                    messages.append(
                        {
                            "kind": "raw",
                            "text": res.output,
                            "divider_after": m_lbl if res.preformatted else None,
                        }
                    )
                if res.prompt_override is None:
                    continue
                _start_generation(
                    res.prompt_override,
                    display_text=res.display_override,
                    images=res.images,
                    pre_tools=res.tool_events,
                )
            else:
                _start_generation(raw)
            continue

        if key in (curses.KEY_BACKSPACE, "\x7f", "\x08"):
            if pos > 0:
                pos -= 1
                buf.pop(pos)
            continue
        if key == curses.KEY_DC:
            if pos < len(buf):
                buf.pop(pos)
            continue
        if key == curses.KEY_LEFT:
            if pos > 0:
                pos -= 1
            continue
        if key == curses.KEY_RIGHT:
            if pos < len(buf):
                pos += 1
            continue
        if key in (curses.KEY_HOME, "\x01"):
            pos = 0
            continue
        if key in (curses.KEY_END, "\x05"):
            pos = len(buf)
            continue
        if key == curses.KEY_UP and history:
            if hist_idx == len(history):
                saved_draft = "".join(buf)
            if hist_idx > 0:
                hist_idx -= 1
                buf = list(history[hist_idx])
                pos = len(buf)
            continue
        if key == curses.KEY_DOWN and history:
            if hist_idx < len(history):
                hist_idx += 1
                buf = list(history[hist_idx] if hist_idx < len(history) else saved_draft)
                pos = len(buf)
            continue
        if key == "\t":
            prefix = "".join(buf)
            if prefix.startswith("/"):
                matches = complete_slash_commands(prefix)
                if len(matches) == 1:
                    buf = list(matches[0])
                    pos = len(buf)
                elif matches:
                    common = os.path.commonprefix(matches)
                    if len(common) > len(prefix):
                        buf = list(common)
                        pos = len(buf)
            else:
                tool_details_open = not tool_details_open
            continue
        if key in ("\x03", "\x04"):
            if buf:
                buf.clear()
                pos = 0
            elif tool_details_open:
                tool_details_open = False
            else:
                return 0
            continue
        if isinstance(key, str) and len(key) == 1 and ord(key) >= 32:
            buf.insert(pos, key)
            pos += 1


def run_curses_ui(app: Any) -> int:
    """Launch the full-screen Hermes-adapted Curses Terminal UI for CYHOEDDUSS-SOLUS."""
    _clear_term_scrollback()

    if app.settings.engine == "litert" and not bool(app.engine.status().extra.get("loaded")):
        done = threading.Event()
        err_box: list[str] = []

        def _bg_load() -> None:
            try:
                app.engine.load()
            except Exception as exc:
                err_box.append(str(exc))
            finally:
                done.set()

        with silence_native_stdio() as real_out:
            t = threading.Thread(target=_bg_load, daemon=True)
            t.start()
            play_star_wave_loader("Loading model", stop_event=done, stream=real_out)
            t.join(timeout=1.0)
        _clear_term_scrollback()

    rc = 0
    try:
        rc = curses.wrapper(_curses_main, app)
    finally:
        _clear_term_scrollback()
        sys.stdout.write("\033[1;38;5;220m✦\033[0m \033[38;5;244mSOLUS closed.\033[0m\n")
        sys.stdout.flush()
    return rc
