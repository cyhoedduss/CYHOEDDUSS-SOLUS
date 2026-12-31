"""Shared English slash-command handler, MNEMOS-style formatter, and autocomplete for SOLUS Terminal UIs."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from solus.tools import available_tools

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}

_GOLD = "\033[38;5;220m"
_GOLD_BOLD = "\033[1;38;5;220m"
_AMBER = "\033[1;38;5;214m"
_GREEN = "\033[1;38;5;114m"
_RED = "\033[1;38;5;203m"
_MUTED = "\033[38;5;245m"
_RESET = "\033[0m"

# (category, base_command, usage, short_description)
COMMAND_SPECS: tuple[tuple[str, str, str, str], ...] = (
    ("Session & Chat", "/new", "/new", "Start a new chat session"),
    ("Session & Chat", "/sessions", "/sessions [num]", "List or switch chat sessions"),
    ("Session & Chat", "/delete", "/delete <num|all>", "Delete a saved chat session (or all)"),
    ("Session & Chat", "/clear", "/clear", "Clear terminal screen"),
    ("Memory & Persona", "/memory", "/memory", "List saved long-term memories"),
    ("Memory & Persona", "/remember", "/remember <text>", "Save a fact to long-term memory"),
    ("Memory & Persona", "/edit", "/edit memory <num> <text>", "Edit a saved memory by number"),
    ("Notes", "/catat", "/catat <text>", "Add a new note to catatan.md"),
    ("Notes", "/catatan", "/catatan [filter]", "List notes (all, hari ini, kemarin, besok, keyword)"),
    ("Notes", "/selesai", "/selesai <target>", "Mark note(s) done and delete from catatan.md"),
    ("Notes", "/ringkas", "/ringkas", "Daily briefing (today, overdue, tomorrow, counts)"),
    ("Memory & Persona", "/persona", "/persona [text]", "View or update system persona"),
    ("Model & Tools", "/model", "/model [num|name]", "List or switch .litertlm models"),
    ("Model & Tools", "/backend", "/backend <gpu|cpu>", "Switch backend and reload model"),
    ("Model & Tools", "/file", "/file <path> [ask]", "Attach a text file or image"),
    ("Model & Tools", "/cari", "/cari <query>", "Search the web and summarize"),
    ("Model & Tools", "/storage", "/storage [file]", "List workspace files or read a file"),
    ("Model & Tools", "/vision", "/vision [on|off]", "Toggle image vision mode"),
    ("Model & Tools", "/tool", "/tool [on|off]", "Toggle native tool calling"),
    ("Model & Tools", "/tools", "/tools [on|off]", "List or toggle native tools"),
    ("System", "/status", "/status", "Show engine, backend, and session status"),
    ("System", "/help", "/help", "Show complete command list"),
    ("System", "/back", "/back", "Return to main menu"),
    ("System", "/exit", "/exit", "Exit SOLUS cleanly"),
)

SLASH_COMMANDS: tuple[str, ...] = tuple(spec[1] for spec in COMMAND_SPECS)


@dataclass
class CommandResult:
    handled: bool = False
    output: str = ""
    preformatted: bool = False
    should_exit: bool = False
    back_to_menu: bool = False
    clear_screen: bool = False
    new_session_id: str | None = None
    prompt_override: str | None = None
    display_override: str | None = None
    images: list[str] = field(default_factory=list)
    tool_events: list[tuple[str, str]] = field(default_factory=list)


def format_help_text(*, color: bool = False) -> str:
    """Render categorized, numbered command list styled after CYHOEDDUSS-MNEMOS."""
    lines: list[str] = []
    seen_cats: list[str] = []
    grouped: dict[str, list[tuple[str, str]]] = {}
    for cat, _base, usage, desc in COMMAND_SPECS:
        if cat not in grouped:
            seen_cats.append(cat)
            grouped[cat] = []
        grouped[cat].append((usage, desc))

    idx = 1
    for cat in seen_cats:
        lines.append(f"{_GOLD_BOLD}[{cat}]{_RESET}" if color else f"[{cat}]")
        for usage, desc in grouped[cat]:
            num = f"{idx:>2}."
            if color:
                lines.append(f"  {_AMBER}{num}{_RESET} {usage} {_MUTED}—{_RESET} {desc}")
            else:
                lines.append(f"  {num} {usage} — {desc}")
            idx += 1
    return "\n".join(lines)


HELP_TEXT = format_help_text(color=False)


def format_command_table(prefix: str = "/", *, limit: int = 12, color: bool = False) -> str:
    """Render a compact 2-column slash-command table with vertical separator."""
    low = (prefix or "/").strip().lower()
    if not low.startswith("/"):
        low = "/" + low
    matches = sorted(
        ((base, desc) for _cat, base, _usage, desc in COMMAND_SPECS if base.startswith(low)),
        key=lambda item: item[0],
    )
    if not matches:
        return f"No commands matching '{prefix}'. Type /help."

    shown = matches[:limit]
    remaining = len(matches) - len(shown)
    col_w = max(18, max(len(base) for base, _ in shown) + 2)

    lines: list[str] = []
    for base, desc in shown:
        padded = base.ljust(col_w)
        if color:
            lines.append(f"  {_GOLD_BOLD}{padded}{_RESET} {_MUTED}│{_RESET} {desc}")
        else:
            lines.append(f"  {padded} | {desc}")
    if remaining > 0:
        note = f"  ... (+{remaining} more commands, type /help)"
        lines.append(f"{_MUTED}{note}{_RESET}" if color else note)
    return "\n".join(lines)


def _format_status(app: Any, session_id: str, *, color: bool = False) -> str:
    st = app.engine.status()
    sess = app.store.get_session(session_id)
    loaded = bool(st.extra.get("loaded"))
    tools_count = len(available_tools(include_memory=True, include_files=True))
    vision_on = bool(getattr(app.settings, "vision_enabled", False))
    tools_on = bool(getattr(app.settings, "tools_enabled", False))

    if color:
        online_val = f"{_GREEN}● ONLINE{_RESET}" if st.online else f"{_RED}● OFFLINE{_RESET}"
        load_val = f"{_GREEN}loaded{_RESET}" if loaded else f"{_AMBER}unloaded{_RESET}"
        vision_val = f"{_GREEN}ON{_RESET}" if vision_on else f"{_MUTED}OFF{_RESET}"
        tools_val = f"{_GREEN}ON ({tools_count}){_RESET}" if tools_on else f"{_MUTED}OFF ({tools_count} available){_RESET}"
    else:
        online_val = "● ONLINE" if st.online else "● OFFLINE"
        load_val = "loaded" if loaded else "unloaded"
        vision_val = "ON" if vision_on else "OFF"
        tools_val = f"ON ({tools_count})" if tools_on else f"OFF ({tools_count} available)"

    model_name = st.model or "-"
    rows = [
        ("Status", online_val),
        ("Engine", str(st.engine)),
        ("Backend", str(st.backend or app.settings.backend).upper()),
        ("Model", f"{model_name} ({load_val})"),
        ("Session", str(sess["title"] if sess else "-")),
        ("Vision", vision_val),
        ("Tools", tools_val),
        ("Outputs", str(app.config.outputs_dir)),
    ]
    key_w = max(len(k) for k, _ in rows)
    header = f"{_GOLD_BOLD}SOLUS Status:{_RESET}" if color else "SOLUS Status:"
    lines = [header]
    for k, v in rows:
        label = k.ljust(key_w)
        if color:
            lines.append(f"  {_GOLD}{label}{_RESET} {_MUTED}:{_RESET} {v}")
        else:
            lines.append(f"  {label} : {v}")
    return "\n".join(lines)


def complete_slash_commands(prefix: str) -> list[str]:
    """Return matching English slash commands for Tab autocomplete."""
    low = (prefix or "").strip().lower()
    if not low.startswith("/"):
        return []
    return [c for c in SLASH_COMMANDS if c.startswith(low)]


def handle_slash_command(
    raw: str,
    app: Any,
    session_id: str,
    *,
    color: bool = False,
) -> CommandResult:
    """Process a SOLUS slash command (without Harian, Vault, or cloud APIs)."""
    text = (raw or "").strip()
    if not text.startswith("/"):
        return CommandResult(handled=False)

    if text == "/":
        return CommandResult(
            handled=True,
            output=format_command_table("/", limit=12, color=color),
            preformatted=True,
        )

    parts = text.split(maxsplit=1)
    cmd = parts[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""

    if cmd in ("/back", "/menu", "/kembali"):
        return CommandResult(handled=True, output="Returning to main menu...", back_to_menu=True)

    if cmd in ("/exit", "/quit", "/keluar"):
        return CommandResult(handled=True, output="Sampai jumpa, Partner.", should_exit=True)

    if cmd in ("/help", "/bantuan"):
        return CommandResult(
            handled=True,
            output=format_help_text(color=color),
            preformatted=True,
        )

    if cmd == "/clear":
        return CommandResult(handled=True, clear_screen=True)

    if cmd in ("/new", "/baru"):
        sess = app.store.create_session("Sesi Baru")
        return CommandResult(
            handled=True,
            output=f"New session created: {sess['title']}",
            new_session_id=sess["id"],
        )

    if cmd in ("/sessions", "/sesi"):
        sessions = app.store.list_sessions()
        if not sessions:
            return CommandResult(handled=True, output="No saved sessions yet.")
        if arg and arg.isdigit():
            idx = int(arg) - 1
            if 0 <= idx < len(sessions):
                chosen = sessions[idx]
                return CommandResult(
                    handled=True,
                    output=f"Switched to session [{arg}]: {chosen['title']}",
                    new_session_id=chosen["id"],
                )
            return CommandResult(handled=True, output=f"Invalid session number (1..{len(sessions)}).")
        lines = ["Sessions (use /sessions <num> to switch):"]
        for i, s in enumerate(sessions[:15], 1):
            mark = "*" if s["id"] == session_id else " "
            lines.append(f"  {mark} {i}. {s['title']}")
        return CommandResult(handled=True, output="\n".join(lines))

    if cmd in ("/delete", "/del", "/hapus"):
        sessions = app.store.list_sessions()
        if not sessions:
            return CommandResult(handled=True, output="No saved sessions to delete.")
        if not arg:
            lines = ["Sessions (use /delete <num> or /delete all):"]
            for i, s in enumerate(sessions[:15], 1):
                mark = "*" if s["id"] == session_id else " "
                lines.append(f"  {mark} {i}. {s['title']}")
            return CommandResult(handled=True, output="\n".join(lines))
        if arg.lower() == "all":
            count = 0
            for s in sessions:
                if app.store.delete_session(s["id"]):
                    count += 1
            fresh = app.store.create_session("Sesi Baru")
            reset_fn = getattr(app.engine, "reset_conversation", None)
            if callable(reset_fn):
                reset_fn()
            return CommandResult(
                handled=True,
                output=f"Deleted {count} session(s). Started fresh session: {fresh['title']}",
                new_session_id=fresh["id"],
            )
        if not arg.isdigit():
            return CommandResult(handled=True, output="Usage: /delete <num|all>")
        idx = int(arg) - 1
        if not (0 <= idx < len(sessions)):
            return CommandResult(handled=True, output=f"Invalid session number (1..{len(sessions)}).")
        target = sessions[idx]
        app.store.delete_session(target["id"])
        if target["id"] == session_id:
            remaining = app.store.list_sessions()
            nxt = remaining[0] if remaining else app.store.create_session("Sesi Baru")
            reset_fn = getattr(app.engine, "reset_conversation", None)
            if callable(reset_fn):
                reset_fn()
            return CommandResult(
                handled=True,
                output=f"Deleted active session [{arg}]: {target['title']}. Switched to: {nxt['title']}",
                new_session_id=nxt["id"],
            )
        return CommandResult(handled=True, output=f"Deleted session [{arg}]: {target['title']}")

    if cmd in ("/memory", "/memori"):
        mems = app.store.list_memories()
        if not mems:
            return CommandResult(handled=True, output="No memories saved yet. Use /remember <text>.")
        lines = [f"Saved memories ({len(mems)}):"]
        for i, m in enumerate(mems[:20], start=1):
            lines.append(f"  {i}. [{m['tag']}] {m['content']}")
        return CommandResult(handled=True, output="\n".join(lines))

    if cmd in ("/remember", "/ingat"):
        if not arg:
            return CommandResult(handled=True, output="Usage: /remember <important fact>")
        mem = app.store.add_memory(arg, tag="umum")
        return CommandResult(handled=True, output=f"Saved to memory: {mem['content']}")

    if cmd == "/edit":
        sub = arg.strip()
        if sub.lower().startswith("memory "):
            sub = sub[len("memory ") :].strip()
        elif sub.lower().startswith("memori "):
            sub = sub[len("memori ") :].strip()
        parts = sub.split(maxsplit=1)
        if len(parts) < 2 or not parts[0].isdigit():
            return CommandResult(handled=True, output="Usage: /edit memory <num> <new text>")
        idx = int(parts[0]) - 1
        new_text = parts[1].strip()
        mems = app.store.list_memories()
        if not (0 <= idx < len(mems)):
            return CommandResult(handled=True, output=f"Invalid memory number (1..{len(mems)}).")
        updated = app.store.update_memory(mems[idx]["id"], new_text)
        if not updated:
            return CommandResult(handled=True, output="Memory not found.")
        if callable(getattr(app.engine, "reset_conversation", None)):
            app.engine.reset_conversation()
        return CommandResult(handled=True, output=f"Updated memory [{idx + 1}]: {updated['content']}")

    if cmd in ("/catat", "/catatan", "/selesai", "/ringkas"):
        qa = app.chat.maybe_quick_action(raw)
        if qa.handled:
            return CommandResult(handled=True, output=qa.reply)

    if cmd == "/cari":
        if not arg:
            return CommandResult(handled=True, output="Usage: /cari <query>")
        return CommandResult(handled=True, prompt_override=text, display_override=text)

    if cmd == "/storage":
        from solus.tools.files import make_file_tools

        _create, list_files, read_file, _edit, _delete = make_file_tools(app.config.outputs_dir)
        out = read_file(arg) if arg else list_files()
        return CommandResult(handled=True, output=out)

    if cmd == "/persona":
        if not arg:
            return CommandResult(handled=True, output=f"Active persona:\n{app.config.load_persona()}")
        saved = app.config.save_persona(arg)
        if callable(getattr(app.engine, "reset_conversation", None)):
            app.engine.reset_conversation()
        return CommandResult(handled=True, output=f"Persona updated:\n{saved}")

    if cmd == "/model":
        models = app.engine.list_models()
        st = app.engine.status()
        loaded = bool(st.extra.get("loaded"))
        if arg:
            if not models:
                return CommandResult(handled=True, output="No .litertlm models found in /sdcard/Download/cyhoedduss-solus/.")
            chosen = None
            if arg.isdigit():
                idx = int(arg) - 1
                if 0 <= idx < len(models):
                    chosen = models[idx]
                else:
                    return CommandResult(handled=True, output=f"Invalid model number (1..{len(models)}).")
            else:
                low = arg.lower()
                for m in models:
                    if low == m["name"].lower() or low == m["id"].lower() or low in m["name"].lower():
                        chosen = m
                        break
            if not chosen:
                return CommandResult(handled=True, output=f"Model not found: {arg}. Type /model to list.")
            app.apply_settings({"model_path": chosen["path"]})
            try:
                nst = app.engine.load()
                return CommandResult(handled=True, output=f"Switched model to {nst.model} ({nst.backend.upper()}).")
            except Exception as exc:
                return CommandResult(handled=True, output=f"Model set to {chosen['name']}, load failed: {exc}")
        lines = [
            f"Active model: {st.model or '-'} ({st.backend or app.settings.backend}, {'loaded' if loaded else 'unloaded'})"
        ]
        if not models:
            lines.append("No .litertlm models found in /sdcard/Download/cyhoedduss-solus/.")
        else:
            lines.append("Available models (use /model <num|name> to switch):")
            active_path = str(st.model_path or "")
            for i, m in enumerate(models, 1):
                mark = "*" if m["path"] == active_path else " "
                size_mb = round(int(m.get("size_bytes") or 0) / (1024 * 1024), 1)
                lines.append(f"  {mark} {i}. {m['name']} ({size_mb} MB)")
        return CommandResult(handled=True, output="\n".join(lines))

    if cmd == "/backend":
        choice = arg.lower()
        if choice not in ("gpu", "cpu"):
            return CommandResult(handled=True, output=f"Active backend: {app.settings.backend}. Usage: /backend gpu|cpu")
        app.apply_settings({"backend": choice})
        try:
            st = app.engine.load()
            return CommandResult(handled=True, output=f"Backend set to {st.backend.upper()} — model ready: {st.model}")
        except Exception as exc:
            return CommandResult(handled=True, output=f"Backend set to {choice.upper()}, load failed: {exc}")

    if cmd == "/vision":
        choice = arg.lower()
        if not choice:
            state = "ON" if getattr(app.settings, "vision_enabled", False) else "OFF"
            return CommandResult(handled=True, output=f"Vision mode: {state}. Usage: /vision on|off")
        if choice not in ("on", "off"):
            return CommandResult(handled=True, output="Usage: /vision on|off")
        enabled = choice == "on"
        app.apply_settings({"vision_enabled": enabled})
        msg = (
            "Vision mode: ON (model akan dimuat ulang saat pesan berikutnya)."
            if enabled
            else "Vision mode: OFF (hemat RAM, gambar diabaikan)."
        )
        return CommandResult(handled=True, output=msg)

    if cmd in ("/tool", "/tools"):
        choice = arg.lower()
        if choice in ("on", "off"):
            enabled = choice == "on"
            app.apply_settings({"tools_enabled": enabled})
            msg = (
                "Tool calling: ON (alat aktif pada giliran berikutnya)."
                if enabled
                else "Tool calling: OFF (prefill lebih cepat)."
            )
            return CommandResult(handled=True, output=msg)
        if choice and cmd == "/tool":
            return CommandResult(handled=True, output="Usage: /tool on|off")
        state = "ON" if getattr(app.settings, "tools_enabled", False) else "OFF"
        names = available_tools(include_memory=True, include_files=True)
        lines = [f"Tool calling: {state} ({len(names)} tools):"]
        for name in names:
            lines.append(f"  - {name}")
        if cmd == "/tool":
            lines.append("Usage: /tool on|off")
        return CommandResult(handled=True, output="\n".join(lines))

    if cmd == "/status":
        return CommandResult(
            handled=True,
            output=_format_status(app, session_id, color=color),
            preformatted=True,
        )

    if cmd == "/file":
        if not arg:
            return CommandResult(handled=True, output="Usage: /file <path> [question]")
        toks = arg.split(maxsplit=1)
        fpath = Path(toks[0]).expanduser()
        question = toks[1].strip() if len(toks) > 1 else ""
        if not fpath.is_file():
            return CommandResult(handled=True, output=f"File not found: {fpath}")
        if fpath.suffix.lower() in IMAGE_EXTS:
            q = question or "Jelaskan isi gambar ini."
            return CommandResult(
                handled=True,
                prompt_override=q,
                display_override=f"[Gambar: {fpath.name}] {q}",
                images=[str(fpath)],
                tool_events=[("vision", fpath.name)],
            )
        try:
            content = fpath.read_text(encoding="utf-8", errors="replace").strip()[:3000]
        except Exception as exc:
            return CommandResult(handled=True, output=f"Failed to read file: {exc}")
        if not content:
            return CommandResult(handled=True, output=f"File is empty: {fpath.name}")
        wrapper = (
            f'Berikut isi lengkap file "{fpath.name}" yang sudah dibaca sistem:\n'
            f"---\n{content}\n---\n"
            "Gunakan teks di atas untuk menjawab; jangan katakan tidak bisa mengakses file lokal."
        )
        q = question or "Ringkas isi file ini."
        return CommandResult(
            handled=True,
            prompt_override=f"{wrapper}\n\n{q}",
            display_override=f"[Lampiran: {fpath.name}] {q}",
            tool_events=[("file_reader", fpath.name)],
        )

    return CommandResult(handled=True, output=f"Unknown command: {cmd}. Type /help.")
