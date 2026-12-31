"""Plain terminal UI for CYHOEDDUSS-SOLUS styled after CYHOEDDUSS-MNEMOS."""

from __future__ import annotations

import os
import re
import shutil
import sys
import textwrap
import threading
import time
from typing import Any

from solus import __version__
from solus.tools.events import set_file_listener, set_tool_listener
from solus.ui.commands import SLASH_COMMANDS, complete_slash_commands, handle_slash_command
from solus.ui.loader import play_model_loading_screen, silence_native_stdio

GOLD = "\033[38;5;220m"
GOLD_BOLD = "\033[1;38;5;220m"
AMBER = "\033[1;38;5;214m"
PIPE_COLOR = "\033[1;38;5;114m"
MUTED = "\033[38;5;245m"
DIM = "\033[2m"
RESET = "\033[0m"
SPINNER_FRAMES = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")


def _use_color() -> bool:
    return bool(sys.stdout.isatty()) and os.environ.get("NO_COLOR", "") == ""


def _clear_term() -> None:
    if sys.stdout.isatty():
        sys.stdout.write("\033[3J\033[2J\033[H")
        sys.stdout.flush()


def _setup_tab_autocomplete() -> bool:
    """Enable readline line-editing (Left/Right/Home/End/Delete) and Tab autocomplete."""
    try:
        import readline
    except Exception:
        return False

    def _completer(text: str, state: int) -> str | None:
        buf = readline.get_line_buffer()
        if not buf.startswith("/") and not text.startswith("/"):
            return None
        matches = complete_slash_commands(text if text.startswith("/") else buf)
        if state < len(matches):
            return matches[state]
        return None

    try:
        readline.set_completer_delims(" \t\n")
        readline.set_completer(_completer)
    except Exception:
        pass

    for binding in (
        "set editing-mode emacs",
        "set horizontal-scroll-mode off",
        "set enable-bracketed-paste off",
        r'"\e[D": backward-char',
        r'"\e[C": forward-char',
        r'"\eOD": backward-char',
        r'"\eOC": forward-char',
        r'"\e[A": previous-history',
        r'"\e[B": next-history',
        r'"\e[H": beginning-of-line',
        r'"\e[F": end-of-line',
        r'"\e[1~": beginning-of-line',
        r'"\e[4~": end-of-line',
        r'"\e[3~": delete-char',
        "tab: complete",
    ):
        try:
            readline.parse_and_bind(binding)
        except Exception:
            pass
    return True


def _read_line_tty(prompt_plain: str, color: bool, history: list[str]) -> str:
    """Fallback Termux-friendly raw line editor with Left/Right/Home/End/Delete/Tab."""
    import termios
    import tty

    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    buf: list[str] = []
    pos = 0
    hist_idx = len(history)
    saved_draft = ""
    cols = max(20, shutil.get_terminal_size((80, 24)).columns)
    prompt_vis = len(prompt_plain)

    def _render(prev_rows: int) -> int:
        text = "".join(buf)
        total_len = prompt_vis + len(text)
        cur_len = prompt_vis + pos
        cur_row = cur_len // cols
        cur_col = cur_len % cols
        total_rows = max(1, (total_len + cols - 1) // cols if total_len else 1)
        out = sys.stdout
        if prev_rows > 0:
            out.write(f"\033[{prev_rows}A")
        out.write("\r\033[J")
        out.write(f"{GOLD_BOLD}{prompt_plain}{text}{RESET}" if color else f"{prompt_plain}{text}")
        rows_after = total_rows - 1 - cur_row
        if rows_after > 0:
            out.write(f"\033[{rows_after}A")
        out.write(f"\r\033[{cur_col}C" if cur_col > 0 else "\r")
        out.flush()
        return cur_row

    cur_row = 0
    try:
        tty.setraw(fd)
        cur_row = _render(0)
        while True:
            ch = os.read(fd, 1).decode("utf-8", errors="ignore")
            if not ch:
                raise EOFError
            if ch in ("\r", "\n"):
                text = "".join(buf)
                sys.stdout.write(f"{RESET}\r\n" if color else "\r\n")
                sys.stdout.flush()
                if text.strip():
                    history.append(text)
                return text
            if ch == "\x03":
                raise KeyboardInterrupt
            if ch == "\x04":
                if not buf:
                    raise EOFError
                if pos < len(buf):
                    buf.pop(pos)
            elif ch in ("\x7f", "\x08"):
                if pos > 0:
                    pos -= 1
                    buf.pop(pos)
            elif ch == "\x01":
                pos = 0
            elif ch == "\x05":
                pos = len(buf)
            elif ch == "\t":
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
            elif ch == "\x1b":
                seq = os.read(fd, 1).decode("utf-8", errors="ignore")
                if seq in ("[", "O"):
                    code = os.read(fd, 1).decode("utf-8", errors="ignore")
                    if code == "D" and pos > 0:
                        pos -= 1
                    elif code == "C" and pos < len(buf):
                        pos += 1
                    elif code == "H":
                        pos = 0
                    elif code == "F":
                        pos = len(buf)
                    elif code == "A" and history:
                        if hist_idx == len(history):
                            saved_draft = "".join(buf)
                        if hist_idx > 0:
                            hist_idx -= 1
                            buf = list(history[hist_idx])
                            pos = len(buf)
                    elif code == "B" and history:
                        if hist_idx < len(history):
                            hist_idx += 1
                            buf = list(history[hist_idx] if hist_idx < len(history) else saved_draft)
                            pos = len(buf)
                    elif code in ("1", "3", "4"):
                        tail = os.read(fd, 1).decode("utf-8", errors="ignore")
                        if tail == "~":
                            if code == "1":
                                pos = 0
                            elif code == "4":
                                pos = len(buf)
                            elif code == "3" and pos < len(buf):
                                buf.pop(pos)
            elif ord(ch) >= 32:
                buf.insert(pos, ch)
                pos += 1
            cur_row = _render(cur_row)
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)


def _divider(color: bool, stream=None) -> None:
    out = stream or sys.stdout
    cols = shutil.get_terminal_size((80, 24)).columns
    bar = "─" * max(20, min(cols - 1, 72))
    out.write(f"\033[38;5;94m{bar}{RESET}\n" if color else f"{bar}\n")
    out.flush()


def _model_divider(model_label: str, color: bool, stream=None) -> None:
    out = stream or sys.stdout
    cols = shutil.get_terminal_size((80, 24)).columns
    total = max(24, min(cols - 1, 72))
    label = f" {model_label} "
    rem = max(4, total - len(label))
    left = rem // 2
    right = rem - left
    lbar = "─" * left
    rbar = "─" * right
    if color:
        out.write(f"\033[38;5;94m{lbar}{RESET}{GOLD}{label}{RESET}\033[38;5;94m{rbar}{RESET}\n")
    else:
        out.write(f"{lbar}{label}{rbar}\n")
    out.flush()


def wrap_hanging_plain(text: str, width: int = 78) -> str:
    """Wrap bullets and key: value lines with clean hanging indentation."""
    out_lines: list[str] = []
    cols = max(32, width)
    for raw in (text or "").splitlines():
        if not raw.strip():
            out_lines.append("")
            continue
        m_list = re.match(r"^(\s*(?:[-*]|\d+\.)\s+)(.*)$", raw)
        if m_list:
            prefix, body = m_list.group(1), m_list.group(2)
            wrapped = textwrap.wrap(
                body,
                width=cols,
                initial_indent=prefix,
                subsequent_indent=" " * len(prefix),
            )
            out_lines.extend(wrapped or [raw])
            continue
        m_kv = re.match(r"^(\s*[A-Za-z0-9_ /-]{2,22}:\s+)(.*)$", raw)
        if m_kv and len(raw) > cols:
            prefix, body = m_kv.group(1), m_kv.group(2)
            wrapped = textwrap.wrap(
                body,
                width=cols,
                initial_indent=prefix,
                subsequent_indent=" " * len(prefix),
            )
            out_lines.extend(wrapped or [raw])
            continue
        out_lines.extend(textwrap.wrap(raw, width=cols) or [raw])
    return "\n".join(out_lines)


def colorize_plain_line(text: str, *, color: bool = True) -> str:
    """Highlight numbers, bullet symbols, **bold**, and `code`."""
    if not color:
        return text
    out = re.sub(r"(?m)^(\s*)(\d+\.)(\s+)", f"\\1{AMBER}\\2{RESET}\\3", text)
    out = re.sub(r"(?m)^(\s*)([-*])(\s+)", f"\\1{AMBER}\\2{RESET}\\3", out)
    out = re.sub(r"\*\*([^*]+)\*\*", f"{GOLD_BOLD}\\1{RESET}", out)
    out = re.sub(r"`([^`]+)`", f"{GOLD}\\1{RESET}", out)
    return out


class _ForwardStreamColorizer:
    """Pure forward-append terminal stream renderer with gold bold, numbers, and bullets."""

    def __init__(self, color: bool) -> None:
        self.color = color
        self._in_bold = False
        self._pending_star = False
        self._in_code = False
        self._at_line_start = True
        self._num_buf = ""

    def feed(self, chunk: str) -> str:
        if not self.color:
            return chunk
        out: list[str] = []
        for ch in chunk:
            if ch == "\n":
                if self._pending_star:
                    out.append("*")
                    self._pending_star = False
                if self._num_buf:
                    out.append(self._num_buf)
                    self._num_buf = ""
                if self._in_bold or self._in_code:
                    out.append(RESET)
                    self._in_bold = False
                    self._in_code = False
                out.append("\n")
                self._at_line_start = True
                continue

            if self._at_line_start:
                if ch in (" ", "\t"):
                    out.append(ch)
                    continue
                if ch.isdigit() and len(self._num_buf) < 4:
                    self._num_buf += ch
                    continue
                if self._num_buf:
                    if ch == ".":
                        out.append(f"{AMBER}{self._num_buf}.{RESET}")
                        self._num_buf = ""
                        self._at_line_start = False
                        continue
                    out.append(self._num_buf)
                    self._num_buf = ""
                if ch in ("-", "*"):
                    if ch == "*":
                        self._pending_star = True
                        self._at_line_start = False
                        continue
                    out.append(f"{AMBER}{ch}{RESET}")
                    self._at_line_start = False
                    continue
                self._at_line_start = False

            if self._pending_star:
                if ch == "*":
                    self._pending_star = False
                    if self._in_bold:
                        out.append(RESET)
                        self._in_bold = False
                    else:
                        out.append(GOLD_BOLD)
                        self._in_bold = True
                    continue
                if ch == " ":
                    out.append(f"{AMBER}*{RESET} ")
                    self._pending_star = False
                    continue
                out.append("*")
                self._pending_star = False

            if ch == "*":
                self._pending_star = True
                continue
            if ch == "`" and not self._in_bold:
                if self._in_code:
                    out.append(RESET)
                    self._in_code = False
                else:
                    out.append(GOLD)
                    self._in_code = True
                continue
            out.append(ch)
        return "".join(out)

    def flush(self) -> str:
        out: list[str] = []
        if self._num_buf:
            out.append(self._num_buf)
            self._num_buf = ""
        if self._pending_star:
            out.append("*")
            self._pending_star = False
        if self._in_bold or self._in_code:
            out.append(RESET)
            self._in_bold = False
            self._in_code = False
        return "".join(out)



class _StreamWordWrapper:
    """ANSI-aware word wrapper for live terminal streaming (prevents mid-word splits)."""

    def __init__(self, width: int) -> None:
        self.width = max(20, int(width or 80))
        self._col = 0
        self._word: list[str] = []
        self._word_vis = 0
        self._esc_buf = ""

    def _emit_word(self, out: list[str]) -> None:
        if not self._word:
            return
        if self._col > 0 and self._col + self._word_vis > self.width:
            out.append("\n")
            self._col = 0
        out.append("".join(self._word))
        self._col += self._word_vis
        self._word.clear()
        self._word_vis = 0

    def feed(self, chunk: str) -> str:
        out: list[str] = []
        for ch in chunk:
            if self._esc_buf:
                self._esc_buf += ch
                if ch == "m":
                    self._word.append(self._esc_buf)
                    self._esc_buf = ""
                continue
            if ch == "\x1b":
                self._esc_buf = ch
                continue
            if ch == "\n":
                self._emit_word(out)
                out.append("\n")
                self._col = 0
                continue
            if ch in (" ", "\t"):
                self._emit_word(out)
                if self._col >= self.width:
                    out.append("\n")
                    self._col = 0
                else:
                    out.append(" ")
                    self._col += 1
                continue
            self._word.append(ch)
            self._word_vis += 1
            if self._word_vis >= self.width:
                self._emit_word(out)
        return "".join(out)

    def flush(self) -> str:
        out: list[str] = []
        if self._esc_buf:
            self._word.append(self._esc_buf)
            self._esc_buf = ""
        self._emit_word(out)
        return "".join(out)


def _print_banner(app: Any, color: bool) -> None:
    st = app.engine.status()
    cols = shutil.get_terminal_size((80, 24)).columns
    line = "─" * min(56, max(24, cols - 2))
    if color:
        print(f"{GOLD_BOLD}✦ CYHOEDDUSS-SOLUS v{__version__}{RESET}  {MUTED}Plain Terminal UI{RESET}")
        print(f"{MUTED}{line}{RESET}")
        print(f"{GOLD}Engine:{RESET} {st.engine} · {app.settings.backend.upper()}  {MUTED}|{RESET}  {GOLD}Model:{RESET} {st.model or '-'}")
        print(f"{MUTED}Type /help for commands (Tab autocomplete), /exit to quit.{RESET}\n")
    else:
        print(f"CYHOEDDUSS-SOLUS v{__version__} - Plain Terminal UI")
        print(line)
        print(f"Engine: {st.engine} ({app.settings.backend.upper()}) | Model: {st.model or '-'}")
        print("Type /help for commands, /exit to quit.\n")


def _print_history(app: Any, session_id: str, color: bool) -> None:
    """Print prior messages of the active session in MNEMOS Plain UI style."""
    try:
        rows = app.store.list_messages(session_id, limit=40)
    except Exception:
        return
    if not rows:
        return
    model_lbl = app.engine.status().model or app.settings.engine or "solus"
    cols = shutil.get_terminal_size((80, 24)).columns
    wrap_w = min(82, max(24, cols - 2))
    for row in rows:
        role = str(row.get("role") or "")
        raw = str(row.get("content") or "").strip()
        if not raw:
            continue
        if role == "user":
            cleaned = re.sub(r"\[FILE:[^\]]+\]\s*", "", raw).strip() or raw
            if color:
                print(f"{GOLD_BOLD}❯ {cleaned}{RESET}")
            else:
                print(f"> {cleaned}")
        elif role == "assistant":
            _divider(color)
            if color:
                print(f"{PIPE_COLOR}┃ {model_lbl}{RESET}")
            else:
                print(f"| {model_lbl}")
            for ln in raw.splitlines():
                if not ln.strip():
                    print()
                else:
                    wrapped = wrap_hanging_plain(ln, width=wrap_w)
                    print(colorize_plain_line(wrapped, color=color))
            _model_divider(model_lbl, color)


def run_plain_ui(app: Any) -> int:
    """Run the MNEMOS-style Plain Terminal UI for CYHOEDDUSS-SOLUS."""
    color = _use_color()
    has_readline = _setup_tab_autocomplete()
    tty_history: list[str] = []
    _clear_term()
    session = app.chat.ensure_session(None)
    session_id = session["id"]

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
            play_model_loading_screen(app, done, stream=real_out, tip_interval=5.0)
            t.join(timeout=1.0)
        _clear_term()
        if err_box:
            print(f"{MUTED}[SOLUS] Auto-load skipped: {err_box[0]}{RESET}" if color else f"[SOLUS] Auto-load skipped: {err_box[0]}")

    _print_banner(app, color)
    _print_history(app, session_id, color)

    while True:
        try:
            if has_readline or not sys.stdin.isatty():
                prompt = f"\001{GOLD_BOLD}\002❯ " if color else "> "
                raw = input(prompt).strip()
                if color:
                    sys.stdout.write(RESET)
                    sys.stdout.flush()
            else:
                raw = _read_line_tty("❯ " if color else "> ", color, tty_history).strip()
        except (EOFError, KeyboardInterrupt):
            if color:
                sys.stdout.write(RESET)
            _clear_term()
            print(f"{GOLD_BOLD}✦{RESET} {MUTED}SOLUS closed.{RESET}" if color else "SOLUS closed.")
            return 0
        if not raw:
            continue

        user_text = raw
        display_text: str | None = None
        images: list[str] = []
        pre_tools: list[tuple[str, str]] = []

        if raw.startswith("/"):
            res = handle_slash_command(raw, app, session_id, color=color)
            if res.back_to_menu:
                return 10
            if res.should_exit:
                _clear_term()
                print(f"{GOLD_BOLD}✦{RESET} {MUTED}SOLUS closed.{RESET}" if color else "SOLUS closed.")
                return 0
            if res.clear_screen:
                _clear_term()
                _print_banner(app, color)
                continue
            switched = bool(res.new_session_id and res.new_session_id != session_id)
            if res.new_session_id:
                session_id = res.new_session_id
            if res.output:
                if res.preformatted:
                    print(res.output)
                    model_lbl = app.engine.status().model or app.settings.engine or "solus"
                    _model_divider(model_lbl, color)
                else:
                    cols = shutil.get_terminal_size((80, 24)).columns
                    wrapped = wrap_hanging_plain(res.output, width=min(82, cols - 2))
                    print(colorize_plain_line(wrapped, color=color))
            if switched:
                _print_history(app, session_id, color)
            if res.prompt_override is None:
                continue
            user_text = res.prompt_override
            display_text = res.display_override
            images = res.images
            pre_tools = res.tool_events

        used_tools: list[str] = [t_name for t_name, _ in pre_tools]
        created_files: list[dict[str, Any]] = []
        colorizer = _ForwardStreamColorizer(color=color)
        stream_cols = max(20, shutil.get_terminal_size((80, 24)).columns - 1)
        wrapper = _StreamWordWrapper(width=min(82, stream_cols))
        model_label = app.engine.status().model or app.settings.engine or "solus"

        with silence_native_stdio() as real_out:
            _divider(color, real_out)
            spin_stop = threading.Event()
            spin_lock = threading.Lock()
            state_box = {"status": "thinking...", "closed": False}
            started = time.perf_counter()

            def _on_tool(tool_name: str, _label: str, state: str = "running") -> None:
                with spin_lock:
                    if tool_name not in used_tools:
                        used_tools.append(tool_name)
                    state_box["status"] = f"⚙ {tool_name}" if state != "done" else f"✓ {tool_name}"

            def _on_file(meta: dict[str, Any]) -> None:
                created_files.append(meta)

            def _spin_loop() -> None:
                idx = 0
                while not spin_stop.is_set():
                    elapsed_s = int(time.perf_counter() - started)
                    with spin_lock:
                        if state_box["closed"]:
                            return
                        status_txt = state_box["status"]
                        frame = SPINNER_FRAMES[idx % len(SPINNER_FRAMES)]
                        real_out.write(
                            f"\r\033[2K{PIPE_COLOR}┃ {model_label}{RESET}  "
                            f"{GOLD}{frame}{RESET} {MUTED}{status_txt} ({elapsed_s}s){RESET}"
                        )
                        real_out.flush()
                    idx += 1
                    spin_stop.wait(0.09)

            def _finish_header() -> None:
                spin_stop.set()
                with spin_lock:
                    if state_box["closed"]:
                        return
                    state_box["closed"] = True
                    tools_note = ""
                    if used_tools:
                        joined = ", ".join(used_tools)
                        tools_note = f"  {MUTED}· {GOLD}{joined}{RESET}" if color else f"  - {joined}"
                    if color:
                        real_out.write(f"\r\033[2K{PIPE_COLOR}┃ {model_label}{RESET}{tools_note}\n")
                    else:
                        real_out.write(f"| {model_label}{tools_note}\n")
                    real_out.flush()

            if color:
                spin_thread = threading.Thread(target=_spin_loop, daemon=True)
                spin_thread.start()
            else:
                spin_thread = None
                _finish_header()

            set_tool_listener(_on_tool)
            set_file_listener(_on_file)
            tok_est = 0
            try:
                _, stream = app.chat.stream_turn(
                    session_id,
                    user_text,
                    display_text=display_text,
                    images=images or None,
                )
                for delta in stream:
                    if not state_box["closed"]:
                        _finish_header()
                    tok_est += max(1, len(delta.split()))
                    rendered = wrapper.feed(colorizer.feed(delta))
                    if not rendered:
                        continue
                    if len(rendered) <= 4 or not color:
                        real_out.write(rendered)
                        real_out.flush()
                    else:
                        for ch in rendered:
                            real_out.write(ch)
                            real_out.flush()
                            time.sleep(0.008)
                _finish_header()
                tail = wrapper.feed(colorizer.flush()) + wrapper.flush()
                if tail:
                    real_out.write(tail)
                elapsed = max(0.05, time.perf_counter() - started)
                tps = tok_est / elapsed
                real_out.write(f"\n{MUTED}{DIM}  ({tps:.1f} tok/s){RESET}\n" if color else f"\n  ({tps:.1f} tok/s)\n")
                for fmeta in created_files:
                    fname = fmeta.get("saved_name") or fmeta.get("name") or "file"
                    out_path = app.config.outputs_dir / str(fname)
                    if color:
                        real_out.write(f"  {GOLD}↳ Saved file:{RESET} {out_path}\n")
                    else:
                        real_out.write(f"  -> Saved file: {out_path}\n")
                _model_divider(model_label, color, real_out)
                real_out.flush()
            except KeyboardInterrupt:
                cancel_fn = getattr(app.engine, "cancel_active", None)
                if callable(cancel_fn):
                    try:
                        cancel_fn()
                    except Exception:
                        pass
                _finish_header()
                real_out.write(colorizer.flush() + (f"\n{MUTED}(stopped){RESET}\n" if color else "\n(stopped)\n"))
                real_out.flush()
            except Exception as exc:
                _finish_header()
                real_out.write(colorizer.flush() + f"\nError: {exc}\n")
                real_out.flush()
            finally:
                spin_stop.set()
                if spin_thread is not None:
                    spin_thread.join(timeout=0.3)
                set_tool_listener(None)
                set_file_listener(None)
