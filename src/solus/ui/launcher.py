"""Minimalist CYHOEDDUSS obsidian-gold main launcher & settings menu for SOLUS."""

from __future__ import annotations

import io
import os
import select
import shutil
import sys
import threading
import time
from typing import Any

from solus import __version__
from solus.config import VALID_BACKENDS, VALID_CACHE_MODES, VALID_ENGINES
from solus.tools import available_tools
from solus.ui.commands import COMMAND_SPECS, format_help_text
from solus.ui.loader import play_star_wave_loader, silence_native_stdio

GOLD = "\033[38;5;220m"
GOLD_BOLD = "\033[1;38;5;220m"
AMBER = "\033[1;38;5;214m"
GREEN = "\033[1;38;5;114m"
DIVIDER = "\033[38;5;94m"
MUTED = "\033[38;5;245m"
RED = "\033[1;38;5;203m"
RESET = "\033[0m"


def _use_color() -> bool:
    return bool(sys.stdout.isatty()) and os.environ.get("NO_COLOR", "") == ""


def _clear() -> None:
    if sys.stdout.isatty():
        sys.stdout.write("\033[3J\033[2J\033[H")
        sys.stdout.flush()


def _line(color: bool, width: int = 36) -> str:
    bar = "─" * width
    return f"  {DIVIDER}{bar}{RESET}" if color else f"  {bar}"


def _width() -> int:
    cols = shutil.get_terminal_size((48, 24)).columns
    return max(30, min(42, cols - 4))


_WAVE_DURATION = 1.4


def play_closing_wave(app: Any, *, min_duration: float = _WAVE_DURATION) -> None:
    """Close app cleanly inside silence_native_stdio while playing the gold star wave."""
    is_tty = _use_color()
    done = threading.Event()

    def _close_bg() -> None:
        t0 = time.monotonic()
        try:
            app.close()
        except Exception:
            pass
        rem = min_duration - (time.monotonic() - t0)
        if rem > 0 and is_tty:
            time.sleep(rem)
        done.set()

    _clear()
    with silence_native_stdio() as real_out:
        t = threading.Thread(target=_close_bg, daemon=True)
        t.start()
        play_star_wave_loader("Closing SOLUS", stop_event=done, stream=real_out)
        t.join(timeout=2.0)

    _clear()
    color = _use_color()
    print(f"{GOLD_BOLD}✦{RESET} {MUTED}SOLUS closed.{RESET}" if color else "SOLUS closed.")
    sys.stdout.flush()


def _prompt(label: str, color: bool) -> str:
    p = f"\n  {GOLD_BOLD}❯{RESET} {MUTED}{label}{RESET}" if (color and label) else (f"\n  {GOLD_BOLD}❯ {RESET}" if color else "\n  > ")
    try:
        return input(p).strip()
    except (EOFError, KeyboardInterrupt):
        return "0"


def _pause_notice(msg: str, color: bool, *, is_err: bool = False) -> None:
    col = RED if is_err else GREEN
    print(f"\n  {col}{msg}{RESET}" if color else f"\n  {msg}")
    time.sleep(0.9)


def _short_model(app: Any) -> str:
    st = app.engine.status()
    name = st.model or os.path.basename(app.settings.model_path or "") or "-"
    return name


def _edit_openai_settings(app: Any, color: bool) -> None:
    _clear()
    w = _width()
    s = app.settings
    key_state = "configured" if s.openai_api_key else "not set"
    if color:
        print(f"\n  {GOLD_BOLD}✦  OpenAI-Compatible Settings  ✦{RESET}")
    else:
        print("\n  OpenAI-Compatible Settings")
    print(_line(color, w))
    print(f"  {GOLD}Base URL{RESET} : {s.openai_base_url or '-'}" if color else f"  Base URL : {s.openai_base_url or '-'}")
    print(f"  {GOLD}Model{RESET}    : {s.openai_model or '-'}" if color else f"  Model    : {s.openai_model or '-'}")
    print(f"  {GOLD}API Key{RESET}  : {key_state}" if color else f"  API Key  : {key_state}")
    print(_line(color, w))
    print(f"  {MUTED}Leave blank to keep current value.{RESET}" if color else "  Leave blank to keep current value.")

    url = _prompt("Base URL: ", color)
    if url == "0":
        return
    model = _prompt("Model: ", color)
    if model == "0":
        return
    api_key = _prompt("API Key (type '-' to clear): ", color)
    if api_key == "0":
        return

    patch: dict[str, Any] = {}
    if url:
        patch["openai_base_url"] = url
    if model:
        patch["openai_model"] = model
    if api_key == "-":
        patch["openai_api_key"] = ""
    elif api_key:
        patch["openai_api_key"] = api_key

    if patch:
        app.apply_settings(patch)
        _pause_notice("✓ OpenAI settings saved", color)


def _settings_menu(app: Any, color: bool) -> None:
    while True:
        _clear()
        w = _width()
        s = app.settings
        persona = app.config.load_persona().replace("\n", " ").strip()
        persona_short = (persona[:24] + "...") if len(persona) > 24 else persona
        api_short = s.openai_model or s.openai_base_url or "(not set)"
        if len(api_short) > 22:
            api_short = api_short[:19] + "..."

        if color:
            print(f"\n  {GOLD_BOLD}✦  SOLUS Settings  ✦{RESET}")
        else:
            print("\n  SOLUS Settings")
        print(_line(color, w))

        rows = [
            ("1", "Engine", s.engine),
            ("2", "Model", _short_model(app)),
            ("3", "Backend", s.backend.upper()),
            ("4", "Cache", s.cache),
            ("5", "Max Context", str(s.max_num_tokens)),
            ("6", "CPU Threads", str(s.cpu_threads)),
            ("7", "Max Tokens", str(s.max_tokens)),
            ("8", "Temperature", f"{s.temperature:.2f}"),
            ("9", "Persona", persona_short or "-"),
            ("10", "OpenAI API", api_short),
            ("11", "Vision", "ON" if getattr(s, "vision_enabled", False) else "OFF"),
            ("12", "Tool Call", "ON" if getattr(s, "tools_enabled", False) else "OFF"),
        ]
        for num, label, val in rows:
            num_s = num.rjust(2)
            lbl_s = label.ljust(11)
            if color:
                val_col = GREEN if val in ("GPU", "disk", "litert", "ON") else (MUTED if val == "OFF" else "")
                val_fmt = f"{val_col}{val}{RESET}" if val_col else val
                print(f"  {GOLD_BOLD}{num_s}{RESET}  {GOLD}{lbl_s}{RESET} {MUTED}:{RESET} {val_fmt}")
            else:
                print(f"  {num_s}  {lbl_s} : {val}")

        print(_line(color, w))
        if color:
            print(f"  {MUTED} 0  Back        ·  Return to menu{RESET}")
        else:
            print("   0  Back        -  Return to menu")
        print(_line(color, w))

        choice = _prompt("", color)
        if choice in ("0", "b", "back", ""):
            return

        if choice == "1":
            idx = VALID_ENGINES.index(s.engine) if s.engine in VALID_ENGINES else 0
            nxt = VALID_ENGINES[(idx + 1) % len(VALID_ENGINES)]
            app.apply_settings({"engine": nxt})
            _pause_notice(f"✓ Engine set to {nxt}", color)
        elif choice == "2":
            models = app.engine.list_models()
            if not models:
                _pause_notice("No .litertlm models found in /sdcard/Download/cyhoedduss-solus/", color, is_err=True)
                continue
            print()
            for i, m in enumerate(models, 1):
                size_mb = round(int(m.get("size_bytes") or 0) / (1024 * 1024), 1)
                print(f"  {GOLD_BOLD}{i}{RESET}  {m['name']} {MUTED}({size_mb} MB){RESET}" if color else f"  {i}  {m['name']} ({size_mb} MB)")
            pick = _prompt("Model number (0 cancel): ", color)
            if pick.isdigit() and 1 <= int(pick) <= len(models):
                chosen = models[int(pick) - 1]
                app.apply_settings({"model_path": chosen["path"]})
                _pause_notice(f"✓ Model set to {chosen['name']}", color)
        elif choice == "3":
            idx = VALID_BACKENDS.index(s.backend) if s.backend in VALID_BACKENDS else 0
            nxt = VALID_BACKENDS[(idx + 1) % len(VALID_BACKENDS)]
            app.apply_settings({"backend": nxt})
            _pause_notice(f"✓ Backend set to {nxt.upper()}", color)
        elif choice == "4":
            idx = VALID_CACHE_MODES.index(s.cache) if s.cache in VALID_CACHE_MODES else 0
            nxt = VALID_CACHE_MODES[(idx + 1) % len(VALID_CACHE_MODES)]
            app.apply_settings({"cache": nxt})
            _pause_notice(f"✓ Cache set to {nxt}", color)
        elif choice == "5":
            val = _prompt("Max Context (512..131072): ", color)
            if val.isdigit():
                app.apply_settings({"max_num_tokens": int(val)})
                _pause_notice(f"✓ Max Context set to {app.settings.max_num_tokens}", color)
            elif val and val != "0":
                _pause_notice("Invalid number", color, is_err=True)
        elif choice == "6":
            val = _prompt("CPU Threads (1..16): ", color)
            if val.isdigit():
                app.apply_settings({"cpu_threads": int(val)})
                _pause_notice(f"✓ CPU Threads set to {app.settings.cpu_threads}", color)
            elif val and val != "0":
                _pause_notice("Invalid number", color, is_err=True)
        elif choice == "7":
            val = _prompt("Max Tokens (64..8192): ", color)
            if val.isdigit():
                app.apply_settings({"max_tokens": int(val)})
                _pause_notice(f"✓ Max Tokens set to {app.settings.max_tokens}", color)
            elif val and val != "0":
                _pause_notice("Invalid number", color, is_err=True)
        elif choice == "8":
            val = _prompt("Temperature (0.0..2.0): ", color)
            try:
                num = float(val)
                app.apply_settings({"temperature": num})
                _pause_notice(f"✓ Temperature set to {app.settings.temperature:.2f}", color)
            except ValueError:
                if val and val != "0":
                    _pause_notice("Invalid number", color, is_err=True)
        elif choice == "9":
            print(f"\n  {MUTED}Current: {app.config.load_persona()}{RESET}" if color else f"\n  Current: {app.config.load_persona()}")
            val = _prompt("New persona (blank cancel): ", color)
            if val and val != "0":
                app.config.save_persona(val)
                _pause_notice("✓ Persona saved", color)
        elif choice == "10":
            _edit_openai_settings(app, color)
        elif choice == "11":
            nxt = not bool(getattr(s, "vision_enabled", False))
            app.apply_settings({"vision_enabled": nxt})
            _pause_notice(f"✓ Vision set to {'ON' if nxt else 'OFF'}", color)
        elif choice == "12":
            nxt = not bool(getattr(s, "tools_enabled", False))
            app.apply_settings({"tools_enabled": nxt})
            _pause_notice(f"✓ Tool Calling set to {'ON' if nxt else 'OFF'}", color)


def _start_bg_preload(app: Any, load_done: threading.Event, load_err: list[str]) -> None:
    """Preload LiteRT-LM model in background while silencing C++ stderr fd 2."""
    if app.settings.engine != "litert":
        load_done.set()
        return
    if bool(app.engine.status().extra.get("loaded")):
        load_done.set()
        return

    def _worker() -> None:
        saved_fd2 = None
        devnull_fd = None
        try:
            try:
                saved_fd2 = os.dup(2)
                devnull_fd = os.open(os.devnull, os.O_WRONLY)
                os.dup2(devnull_fd, 2)
            except Exception:
                pass
            try:
                app.engine.load(quiet=True)
            except TypeError:
                app.engine.load()
        except Exception as exc:
            load_err.append(str(exc))
        finally:
            if saved_fd2 is not None:
                try:
                    os.dup2(saved_fd2, 2)
                    os.close(saved_fd2)
                except Exception:
                    pass
            if devnull_fd is not None:
                try:
                    os.close(devnull_fd)
                except Exception:
                    pass
            load_done.set()

    threading.Thread(target=_worker, daemon=True).start()


def _prompt_with_preload_refresh(color: bool, load_done: threading.Event, was_loading: bool) -> str | None:
    """Prompt user for menu choice; return None once when background load finishes so menu can refresh."""
    if not was_loading or not sys.stdin.isatty():
        return _prompt("", color)
    p = f"\n  {GOLD_BOLD}❯ {RESET}" if color else "\n  > "
    sys.stdout.write(p)
    sys.stdout.flush()
    while True:
        try:
            ready, _, _ = select.select([sys.stdin], [], [], 0.25)
        except (OSError, ValueError):
            return _prompt("", color)
        if ready:
            try:
                line = sys.stdin.readline()
            except (EOFError, KeyboardInterrupt):
                return "0"
            return line.strip() if line else "0"
        if load_done.is_set():
            return None


def _status_label(app: Any, color: bool, load_done: threading.Event, load_err: list[str]) -> str:
    st = app.engine.status()
    if st.engine != "litert":
        return f"{GREEN}● READY{RESET}" if color else "READY"
    if bool(st.extra.get("loaded")):
        return f"{GREEN}● READY{RESET}" if color else "READY"
    if bool(st.extra.get("loading")) or not load_done.is_set():
        return f"{AMBER}Loading model...{RESET}" if color else "Loading model..."
    if load_err:
        return f"{MUTED}STANDBY{RESET}" if color else "STANDBY"
    return f"{MUTED}STANDBY{RESET}" if color else "STANDBY"


def _show_help_menu(color: bool) -> None:
    """Show all SOLUS slash commands neatly grouped and numbered; 0 returns to main menu."""
    w = _width()
    while True:
        _clear()
        if color:
            print(f"\n  {GOLD_BOLD}✦  HELP  ·  ALL COMMANDS  ✦{RESET}")
        else:
            print("\n  HELP - ALL COMMANDS")
        print(_line(color, w))
        print(format_help_text(color=color))
        print(_line(color, w))
        if color:
            print(f"  {MUTED} 0  Back        ·  Return to menu{RESET}")
        else:
            print("   0  Back        -  Return to menu")
        print(_line(color, w))

        pick = _prompt("Nomor perintah (0 kembali): ", color)
        if pick.lower() in ("0", "b", "back", ""):
            return
        if pick.isdigit():
            idx = int(pick) - 1
            if 0 <= idx < len(COMMAND_SPECS):
                cat, _base, usage, desc = COMMAND_SPECS[idx]
                print()
                if color:
                    print(f"  {GOLD_BOLD}{idx + 1}. {usage}{RESET}  {MUTED}[{cat}]{RESET}")
                    print(f"     {desc}")
                else:
                    print(f"  {idx + 1}. {usage} [{cat}]")
                    print(f"     {desc}")
                _prompt("Tekan Enter untuk lanjut...", color)
                continue
        _pause_notice(f"Pilih 1..{len(COMMAND_SPECS)} atau 0 untuk kembali.", color, is_err=True)


def run_launcher(app: Any) -> str:
    """Play opening wave and show minimalist CYHOEDDUSS launcher. Returns 'web'|'curses'|'plain'|'exit'."""
    color = _use_color()
    _clear()

    if sys.stdout.isatty():
        open_done = threading.Event()

        def _boot_wait() -> None:
            time.sleep(_WAVE_DURATION)
            open_done.set()

        with silence_native_stdio() as real_out:
            t = threading.Thread(target=_boot_wait, daemon=True)
            t.start()
            play_star_wave_loader("Starting SOLUS", stop_event=open_done, stream=real_out)
            t.join(timeout=1.0)

    load_done = threading.Event()
    load_err: list[str] = []
    _start_bg_preload(app, load_done, load_err)

    while True:
        _clear()
        w = _width()
        st = app.engine.status()
        tools_n = len(available_tools(include_memory=True, include_files=True))
        backend_str = (app.settings.backend or "gpu").upper()
        vision_on = bool(getattr(app.settings, "vision_enabled", False))
        tools_on = bool(getattr(app.settings, "tools_enabled", False))

        if color:
            print(f"\n  {GOLD_BOLD}✦  CYHOEDDUSS-SOLUS  v{__version__}  ✦{RESET}")
            print(_line(color, w))
            print(f"  {MUTED}Local-first AI  ·  LiteRT-LM{RESET}\n")
            print(f"  {GOLD}Engine{RESET}  {MUTED}:{RESET} {st.engine} · {GREEN}{backend_str}{RESET}")
            print(f"  {GOLD}Model{RESET}   {MUTED}:{RESET} {_short_model(app)}")
            vis_s = f"{GREEN}ON{RESET}" if vision_on else f"{MUTED}OFF{RESET}"
            tl_s = f"{GREEN}ON ({tools_n}){RESET}" if tools_on else f"{MUTED}OFF{RESET}"
            stat_s = _status_label(app, True, load_done, load_err)
            print(f"  {GOLD}Vision{RESET}  {MUTED}:{RESET} {vis_s}  {MUTED}·{RESET}  {GOLD}Tools{RESET} {MUTED}:{RESET} {tl_s}")
            print(f"  {GOLD}Status{RESET}  {MUTED}:{RESET} {stat_s}\n")
            print(_line(color, w))
            print(f"  {GOLD_BOLD}1{RESET}  Web UI     {MUTED}·  Browser chat & upload{RESET}")
            print(f"  {GOLD_BOLD}2{RESET}  Curses UI  {MUTED}·  Full-screen terminal{RESET}")
            print(f"  {GOLD_BOLD}3{RESET}  Plain UI   {MUTED}·  Lightweight scroll{RESET}")
            print(f"  {GOLD_BOLD}4{RESET}  Settings   {MUTED}·  Configure SOLUS{RESET}")
            print(f"  {GOLD_BOLD}5{RESET}  Help       {MUTED}·  All slash commands{RESET}")
            print(f"  {MUTED}0  Exit       ·  Close SOLUS{RESET}")
            print(_line(color, w))
        else:
            print(f"\n  CYHOEDDUSS-SOLUS v{__version__}")
            print(_line(color, w))
            print(f"  Engine : {st.engine} ({backend_str})")
            print(f"  Model  : {_short_model(app)}")
            stat_p = _status_label(app, False, load_done, load_err)
            print(f"  Vision : {'ON' if vision_on else 'OFF'}  ·  Tools : {'ON (' + str(tools_n) + ')' if tools_on else 'OFF'}")
            print(f"  Status : {stat_p}\n")
            print(_line(color, w))
            print("  1  Web UI     -  Browser chat & upload")
            print("  2  Curses UI  -  Full-screen terminal")
            print("  3  Plain UI   -  Lightweight scroll")
            print("  4  Settings   -  Configure SOLUS")
            print("  5  Help       -  All slash commands")
            print("  0  Exit       -  Close SOLUS")
            print(_line(color, w))

        was_loading = (app.settings.engine == "litert") and (not load_done.is_set())
        raw_choice = _prompt_with_preload_refresh(color, load_done, was_loading)
        if raw_choice is None:
            continue
        choice = raw_choice.lower()
        if choice in ("1", "web"):
            return "web"
        if choice in ("2", "curses"):
            return "curses"
        if choice in ("3", "plain", "cli"):
            return "plain"
        if choice in ("4", "settings", "setting"):
            _settings_menu(app, color)
            continue
        if choice in ("5", "help", "h"):
            _show_help_menu(color)
            continue
        if choice in ("0", "exit", "quit", "q"):
            return "exit"
