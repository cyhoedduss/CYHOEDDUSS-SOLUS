"""Full-screen Curses Terminal UI for CYHOEDDUSS-SOLUS styled after CYHOEDDUSS-MNEMOS."""

from __future__ import annotations

import curses
import os
import re
import sys
import threading
import time
from typing import Any

from solus import __version__
from solus.tools.events import set_file_listener, set_tool_listener
from solus.ui.commands import (
    COMMAND_SPECS,
    complete_slash_commands,
    handle_slash_command,
)
from contextlib import contextmanager
import io
import math
from solus.ui.loader import play_star_wave_loader, silence_native_stdio

SPINNER_FRAMES = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")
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


def _init_colors() -> dict[int, int]:
    """Initialize 256-color obsidian-gold pairs with safe 16-color fallback."""
    styles: dict[int, int] = {i: curses.A_NORMAL for i in range(9)}
    if not curses.has_colors():
        styles[_S_GOLD_BOLD] = curses.A_BOLD
        styles[_S_AMBER] = curses.A_BOLD
        styles[_S_GREEN] = curses.A_BOLD
        styles[_S_DIM] = curses.A_DIM
        return styles

    curses.start_color()
    try:
        curses.use_default_colors()
        bg = -1
    except Exception:
        bg = curses.COLOR_BLACK

    if curses.COLORS >= 256:
        curses.init_pair(1, 220, bg)  # gold
        curses.init_pair(2, 214, bg)  # amber
        curses.init_pair(3, 114, bg)  # sage green
        curses.init_pair(4, 94, bg)   # dark gold divider
        curses.init_pair(5, 245, bg)  # muted gray
        curses.init_pair(6, 203, bg)  # soft red
    else:
        curses.init_pair(1, curses.COLOR_YELLOW, bg)
        curses.init_pair(2, curses.COLOR_YELLOW, bg)
        curses.init_pair(3, curses.COLOR_GREEN, bg)
        curses.init_pair(4, curses.COLOR_YELLOW, bg)
        curses.init_pair(5, curses.COLOR_WHITE, bg)
        curses.init_pair(6, curses.COLOR_RED, bg)

    styles[_S_DEFAULT] = curses.A_NORMAL
    styles[_S_GOLD] = curses.color_pair(1)
    styles[_S_GOLD_BOLD] = curses.color_pair(1) | curses.A_BOLD
    styles[_S_AMBER] = curses.color_pair(2) | curses.A_BOLD
    styles[_S_GREEN] = curses.color_pair(3) | curses.A_BOLD
    styles[_S_DIVIDER] = curses.color_pair(4)
    styles[_S_MUTED] = curses.color_pair(5)
    styles[_S_RED] = curses.color_pair(6) | curses.A_BOLD
    styles[_S_DIM] = curses.color_pair(5) | curses.A_DIM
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
        elif "214" in code_str:
            style = _S_AMBER
        elif "114" in code_str:
            style = _S_GREEN
        elif "203" in code_str:
            style = _S_RED
        elif "245" in code_str:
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
    """Tokenize a single Markdown line into styled segments (amber lists, gold bold/code)."""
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

    pattern = re.compile(r"(\*\*[^*]+\*\*|`[^`]+`)")
    pos = 0
    for m in pattern.finditer(rest):
        if m.start() > pos:
            segs.append((rest[pos : m.start()], _S_DEFAULT))
        tok = m.group(0)
        if tok.startswith("**") and tok.endswith("**"):
            segs.append((tok[2:-2], _S_GOLD_BOLD))
        elif tok.startswith("`") and tok.endswith("`"):
            segs.append((tok[1:-1], _S_GOLD))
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


def _model_divider_segments(label: str, width: int) -> list[tuple[str, int]]:
    total = max(20, width)
    text = f" {label} "
    rem = max(4, total - len(text))
    left = rem // 2
    right = rem - left
    return [
        ("─" * left, _S_DIVIDER),
        (text, _S_GOLD),
        ("─" * right, _S_DIVIDER),
    ]


def _draw_segments(win: Any, y: int, x: int, segs: list[tuple[str, int]], styles: dict[int, int], max_w: int) -> None:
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

    gen_lock = threading.Lock()
    gen_active = False
    gen_stop = threading.Event()
    gen_started = 0.0
    gen_status = "thinking..."
    gen_tools: list[str] = []
    gen_text = ""
    gen_shown_len = 0
    gen_model = app.engine.status().model or app.settings.engine or "solus"
    gen_files: list[str] = []
    gen_error = ""
    gen_done = False

    def _build_visual_lines(width: int) -> list[list[tuple[str, int]]]:
        vlines: list[list[tuple[str, int]]] = []
        wrap_w = max(20, width - 1)
        total_msgs = len(messages)
        for msg_i, msg in enumerate(messages):
            is_last = (msg_i == total_msgs - 1) and not gen_active
            kind = msg["kind"]
            if kind == "user":
                segs = [("❯ ", _S_GOLD_BOLD), (msg["text"], _S_GOLD_BOLD)]
                vlines.extend(_wrap_segments(segs, wrap_w))
            elif kind == "divider":
                vlines.append(_model_divider_segments(msg["label"], wrap_w))
            elif kind == "raw":
                for rline in msg["text"].splitlines():
                    vlines.extend(_wrap_segments(parse_ansi_segments(rline), wrap_w))
                if msg.get("divider_after") and not is_last:
                    vlines.append(_model_divider_segments(msg["divider_after"], wrap_w))
            elif kind == "assistant":
                m_lbl = msg.get("model") or "solus"
                vlines.append([("─" * wrap_w, _S_DIVIDER)])
                hdr = [("┃ ", _S_GREEN), (m_lbl, _S_GREEN)]
                tools = msg.get("tools") or []
                if tools:
                    hdr.append(("  · ", _S_MUTED))
                    hdr.append((", ".join(tools), _S_GOLD))
                vlines.append(hdr)
                for rline in (msg.get("text") or "").splitlines():
                    if not rline.strip():
                        vlines.append([])
                    else:
                        vlines.extend(_wrap_segments(tokenize_markdown_line(rline), wrap_w))
                if msg.get("tps") is not None:
                    vlines.append([(f"  ({msg['tps']:.1f} tok/s)", _S_DIM)])
                for fpath in msg.get("files") or []:
                    vlines.append([("  ↳ Saved file: ", _S_GOLD), (str(fpath), _S_DEFAULT)])
                if msg.get("error"):
                    vlines.append([(f"  Error: {msg['error']}", _S_RED)])
                vlines.append([("─" * wrap_w, _S_DIVIDER)])

        with gen_lock:
            if gen_active:
                vlines.append([("─" * wrap_w, _S_DIVIDER)])
                hdr = [("┃ ", _S_GREEN), (gen_model, _S_GREEN)]
                shown = gen_text[:gen_shown_len]
                if not shown:
                    elapsed_s = int(time.perf_counter() - gen_started)
                    frame = SPINNER_FRAMES[int((time.perf_counter() - gen_started) * 10) % len(SPINNER_FRAMES)]
                    hdr.extend([("  ", _S_DEFAULT), (frame, _S_GOLD), (f" {gen_status} ({elapsed_s}s)", _S_MUTED)])
                    vlines.append(hdr)
                else:
                    if gen_tools:
                        hdr.append(("  · ", _S_MUTED))
                        hdr.append((", ".join(gen_tools), _S_GOLD))
                    vlines.append(hdr)
                    raw_lines = shown.splitlines()
                    if shown.endswith("\n"):
                        raw_lines.append("")
                    for idx, rline in enumerate(raw_lines):
                        if not rline.strip() and idx < len(raw_lines) - 1:
                            vlines.append([])
                        else:
                            wrapped = _wrap_segments(tokenize_markdown_line(rline), wrap_w)
                            vlines.extend(wrapped)
                    if not vlines:
                        vlines.append([])
                    blink_on = (int(time.perf_counter() * 2.5) % 2) == 0
                    if blink_on:
                        vlines[-1].append(("▌", _S_GOLD_BOLD))
        return vlines

    def _advance_typewriter() -> bool:
        nonlocal gen_shown_len
        with gen_lock:
            if not gen_active:
                return False
            remaining = len(gen_text) - gen_shown_len
            if remaining <= 0:
                return False
            if remaining <= 12:
                step = 1
            elif remaining <= 30:
                step = 2
            elif remaining <= 80:
                step = 4
            else:
                step = max(4, math.ceil(remaining / 8))
            gen_shown_len = min(len(gen_text), gen_shown_len + step)
            return True

    def _finalize_generation_if_done() -> None:
        nonlocal gen_active, gen_done
        with gen_lock:
            if not gen_done or (not gen_stop.is_set() and gen_shown_len < len(gen_text)):
                return
            elapsed = max(0.05, time.perf_counter() - gen_started)
            tok_est = max(1, len(gen_text.split())) if gen_text else 0
            messages.append(
                {
                    "kind": "assistant",
                    "model": gen_model,
                    "tools": list(gen_tools),
                    "text": gen_text,
                    "tps": tok_est / elapsed if gen_text else None,
                    "files": list(gen_files),
                    "error": gen_error,
                }
            )
            gen_active = False
            gen_done = False

    def _start_generation(
        user_text: str,
        display_text: str | None = None,
        images: list[str] | None = None,
        pre_tools: list[tuple[str, str]] | None = None,
    ) -> None:
        nonlocal gen_active, gen_started, gen_status, gen_tools, gen_text, gen_model, gen_files, gen_error, gen_done, scroll_offset
        gen_stop.clear()
        model_lbl = app.engine.status().model or app.settings.engine or "solus"
        with gen_lock:
            gen_active = True
            gen_done = False
            gen_started = time.perf_counter()
            gen_status = "thinking..."
            gen_tools = [t_name for t_name, _ in (pre_tools or [])]
            gen_text = ""
            gen_shown_len = 0
            gen_model = model_lbl
            gen_files = []
            gen_error = ""
        scroll_offset = 0

        def _worker() -> None:
            nonlocal gen_status, gen_text, gen_error, gen_done

            def _on_tool(tool_name: str, _label: str, state: str = "running") -> None:
                with gen_lock:
                    if tool_name not in gen_tools:
                        gen_tools.append(tool_name)
                    gen_status = f"⚙ {tool_name}" if state != "done" else f"✓ {tool_name}"

            def _on_file(meta: dict[str, Any]) -> None:
                fname = meta.get("saved_name") or meta.get("name") or "file"
                with gen_lock:
                    gen_files.append(str(app.config.outputs_dir / str(fname)))

            with _silence_worker_logs():
                set_tool_listener(_on_tool)
                set_file_listener(_on_file)
                try:
                    _, stream = app.chat.stream_turn(
                        session_id,
                        user_text,
                        display_text=display_text,
                        images=images or None,
                    )
                    for delta in stream:
                        if gen_stop.is_set():
                            break
                        with gen_lock:
                            gen_text += delta
                except Exception as exc:
                    with gen_lock:
                        gen_error = str(exc)
                finally:
                    set_tool_listener(None)
                    set_file_listener(None)
                    with gen_lock:
                        gen_done = True

        threading.Thread(target=_worker, daemon=True).start()

    def _render() -> None:
        nonlocal scroll_offset
        h, w = stdscr.getmaxyx()
        if h < 6 or w < 20:
            stdscr.erase()
            stdscr.refresh()
            return
        stdscr.erase()

        st = app.engine.status()
        sess = app.store.get_session(session_id)
        sess_title = (sess["title"] if sess else "-")[:20]
        header_segs = [
            (f"✦ CYHOEDDUSS-SOLUS v{__version__}", _S_GOLD_BOLD),
            ("  Curses UI", _S_MUTED),
        ]
        _draw_segments(stdscr, 0, 0, header_segs, styles, w)
        if w > 48:
            tag = f"[{sess_title}]"
            _draw_segments(stdscr, 0, max(0, w - len(tag) - 1), [(tag, _S_MUTED)], styles, w)

        info_segs = [
            ("Engine: ", _S_GOLD),
            (f"{st.engine} · {app.settings.backend.upper()}", _S_DEFAULT),
            ("  |  ", _S_MUTED),
            ("Model: ", _S_GOLD),
            (str(st.model or "-"), _S_DEFAULT),
        ]
        _draw_segments(stdscr, 1, 0, info_segs, styles, w)
        _draw_segments(stdscr, 2, 0, [("─" * (w - 1), _S_DIVIDER)], styles, w)

        input_text = "".join(buf)
        popup_specs, popup_more = _matching_specs(input_text, limit=6) if not gen_active else ([], 0)
        popup_rows = len(popup_specs) + (1 if popup_more > 0 else 0)

        prompt_str = "❯ "
        prompt_len = len(prompt_str)
        input_total_len = prompt_len + len(input_text)
        input_rows = max(1, min(4, (input_total_len + w - 2) // max(1, w - 1) if input_total_len else 1))

        input_div_y = h - input_rows - 1
        popup_top_y = input_div_y - popup_rows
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

        model_lbl = gen_model if gen_active else (st.model or app.settings.engine or "solus")
        if input_div_y >= chat_top_y:
            _draw_segments(stdscr, input_div_y, 0, _model_divider_segments(model_lbl, w - 1), styles, w)

        eff_w = max(10, w - 1)
        full_str = prompt_str + input_text
        for r in range(input_rows):
            ry = input_div_y + 1 + r
            if ry >= h:
                break
            chunk = full_str[r * eff_w : (r + 1) * eff_w]
            _draw_segments(stdscr, ry, 0, [(chunk, _S_GOLD_BOLD)], styles, w)

        cur_abs = prompt_len + pos
        cur_r = min(input_rows - 1, cur_abs // eff_w)
        cur_c = min(w - 1, cur_abs % eff_w)
        cy = min(h - 1, max(0, input_div_y + 1 + cur_r))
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
                "\033[38;5;245mType \033[1;38;5;220m/\033[38;5;245m for commands "
                "(\033[1;38;5;220mTab\033[38;5;245m autocomplete)\033[0m\n"
                "\033[1;38;5;220mPgUp/PgDn\033[38;5;245m to scroll · "
                "\033[1;38;5;220m/exit\033[38;5;245m to quit.\033[0m"
            ),
        }
    )

    stdscr.nodelay(True)

    dirty = True
    last_render_sig: tuple[Any, ...] | None = None

    def _current_gen_sig() -> tuple[Any, ...]:
        with gen_lock:
            if not gen_active:
                return (False,)
            elapsed_tick = int((time.perf_counter() - gen_started) * 10)
            blink_tick = int(time.perf_counter() * 2.5) % 2
            return (
                True,
                elapsed_tick if gen_shown_len == 0 else blink_tick,
                gen_shown_len,
                gen_status,
                tuple(gen_tools),
                gen_done,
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
            history.append(raw)
            hist_idx = len(history)
            messages.append({"kind": "user", "text": raw})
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
            continue
        if key in ("\x03", "\x04"):
            if buf:
                buf.clear()
                pos = 0
            else:
                return 0
            continue
        if isinstance(key, str) and len(key) == 1 and ord(key) >= 32:
            buf.insert(pos, key)
            pos += 1


def run_curses_ui(app: Any) -> int:
    """Launch the full-screen MNEMOS-style Curses Terminal UI for CYHOEDDUSS-SOLUS."""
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
        sys.stdout.write("\033[1;38;5;220m✦\033[0m \033[38;5;245mSOLUS closed.\033[0m\n")
        sys.stdout.flush()
    return rc
