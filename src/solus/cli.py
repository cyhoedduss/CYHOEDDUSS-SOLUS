"""Launcher for CYHOEDDUSS-SOLUS (auto-starts server + browser by default, --cli for terminal)."""

from __future__ import annotations

import argparse
import sys
import threading
import uuid

from solus import __version__
from solus.config import SolusConfig
from solus.memory import MemoryStore
from solus.runtime import LlamaServerError, LlamaServerManager, LocalLLMClient
from solus.session import ContextBuilder, SessionCompass, update_compass_and_memories
from solus.tools import DailyToolset, detect_needed_tools, parse_tool_call
from solus.web import SolusWebApp, run_web_server


def handle_slash_command(
    raw: str,
    config: SolusConfig,
    manager: LlamaServerManager,
    store: MemoryStore,
    state: dict[str, str],
    compass: SessionCompass,
) -> tuple[bool, SessionCompass]:
    """Handle slash commands. Returns (should_continue, updated_compass)."""
    parts = raw.strip().split(maxsplit=1)
    cmd = parts[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""

    if cmd in {"/exit", "/quit"}:
        return False, compass

    if cmd == "/models":
        models = config.discover_models()
        if not models:
            print(f"[SOLUS] Belum ada file .gguf di {config.model_dir}")
        else:
            print("[SOLUS] Model lokal tersedia:")
            for m in models:
                marker = " (aktif)" if manager.active_model == m.path else ""
                print(f"  - {m.name} ({m.size_gb} GB){marker}")
        return True, compass

    if cmd == "/use":
        if not arg:
            print("[SOLUS] Gunakan: /use <nama_model_atau_bagian>")
            return True, compass
        try:
            active = manager.restart(arg)
            print(f"[SOLUS] Model aktif diganti ke: {active.name}")
        except LlamaServerError as exc:
            print(f"[SOLUS] Gagal mengganti model: {exc}")
        return True, compass

    if cmd == "/mode":
        if arg not in {"chat", "precise"}:
            print(f"[SOLUS] Mode saat ini: {state['mode']}. Pilihan: /mode chat | /mode precise")
            return True, compass
        state["mode"] = arg
        print(f"[SOLUS] Mode sampling diubah ke: {arg}")
        return True, compass

    if cmd == "/remember":
        if not arg:
            print("[SOLUS] Gunakan: /remember <fakta tentang dirimu>")
            return True, compass
        key = f"manual_{uuid.uuid4().hex[:8]}"
        store.upsert_memory(key=key, content=arg, category="profile", importance=3)
        print(f"[SOLUS] Tersimpan di profil inti: {arg}")
        return True, compass

    if cmd == "/memories":
        items = store.list_memories(limit=15)
        if not items:
            print("[SOLUS] Belum ada memori pemilik yang tersimpan.")
        else:
            print("[SOLUS] Memori pemilik tersimpan:")
            for item in items:
                print(f"  - [{item.category}] {item.content}")
        return True, compass

    if cmd == "/compass":
        block = compass.to_prompt_block()
        print(block if block else "[SOLUS] Ringkasan sesi masih kosong (sesi baru).")
        return True, compass

    if cmd == "/new":
        new_id = uuid.uuid4().hex[:12]
        store.ensure_session(new_id)
        state["session_id"] = new_id
        print(f"[SOLUS] Sesi baru dimulai ({new_id}).")
        return True, SessionCompass()

    if cmd == "/status":
        healthy = manager.is_healthy()
        model_name = manager.active_model.name if manager.active_model else "belum dimuat"
        print(
            f"[SOLUS v{__version__}] server={'ONLINE' if healthy else 'OFFLINE'} "
            f"| model={model_name} | mode={state['mode']} | sesi={state['session_id']} "
            f"| ctx={config.ctx_size} | kv={config.kv_cache_type}"
        )
        return True, compass

    print(
        "[SOLUS] Perintah: /models, /use <model>, /mode <chat|precise>, "
        "/remember <fakta>, /memories, /compass, /new, /status, /exit"
    )
    return True, compass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="solus", description="CYHOEDDUSS-SOLUS Offline AI")
    parser.add_argument("--model", help="Nama file GGUF di folder models")
    parser.add_argument("--port", type=int, help="Port lokal llama-server")
    parser.add_argument("--ctx", type=int, help="Ukuran context window")
    parser.add_argument("--cli", action="store_true", help="Jalankan di mode terminal CLI saja")
    parser.add_argument("--no-browser", action="store_true", help="Jangan buka browser otomatis")
    parser.add_argument("--web-port", type=int, default=8765, help="Port Web UI (default: 8765)")
    args = parser.parse_args(argv)

    config = SolusConfig()
    if args.port:
        config.port = args.port
    if args.ctx:
        config.ctx_size = args.ctx
    config.ensure_dirs()
    assert config.data_dir is not None

    store = MemoryStore(config.data_dir / "solus.db")
    manager = LlamaServerManager(config)
    client = LocalLLMClient(config)

    print(f"CYHOEDDUSS-SOLUS v{__version__}")
    active_name = config.default_model
    try:
        active = manager.start(model_name=args.model)
        active_name = active.name
        print(f"Model aktif: {active.name} | endpoint: {config.base_url}")
    except LlamaServerError as exc:
        print(f"[Peringatan] {exc}")

    if not args.cli:
        try:
            app = SolusWebApp(config=config, store=store, manager=manager, client=client)
            run_web_server(
                app,
                host=config.host,
                port=args.web_port,
                auto_open=not args.no_browser,
            )
        finally:
            client.close()
            manager.close()
            store.close()
            print("[SOLUS] Semua server lokal dimatikan. Sampai jumpa, Partner!")
        return 0

    session_id = uuid.uuid4().hex[:12]
    session_rec = store.ensure_session(session_id)
    compass = SessionCompass.from_dict(session_rec.compass)
    context_builder = ContextBuilder(
        store=store,
        window_turns=6,
        active_model_name=active_name,
    )
    toolset = DailyToolset(store=store)
    state = {"mode": "chat", "session_id": session_id}

    try:
        while True:
            try:
                user_text = input("\nPartner> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if not user_text:
                continue
            if user_text.startswith("/"):
                keep_going, compass = handle_slash_command(
                    user_text, config, manager, store, state, compass
                )
                if not keep_going:
                    break
                continue

            needed_tools = detect_needed_tools(user_text)
            messages = context_builder.build_messages(
                session_id=state["session_id"],
                user_text=user_text,
                compass=compass,
            )
            if needed_tools:
                messages.insert(-1, {"role": "system", "content": toolset.build_tool_prompt(needed_tools)})

            print("SOLUS> ", end="", flush=True)
            reply_parts: list[str] = []
            last_tps: float | None = None

            try:
                if needed_tools:
                    first = client.chat(messages, mode="precise")
                    parsed_call = parse_tool_call(first.content)
                    if parsed_call:
                        exec_res = toolset.execute(*parsed_call)
                        print(f"[{exec_res.tool_name}: {exec_res.result}]")
                        print("SOLUS> ", end="", flush=True)
                        messages.append({"role": "assistant", "content": first.content})
                        messages.append(
                            {
                                "role": "system",
                                "content": f"[Hasil Tool {exec_res.tool_name}]: {exec_res.result}\nSampaikan hasilnya secara natural ke pengguna.",
                            }
                        )
                    else:
                        print(first.content)
                        reply_parts.append(first.content)
                        last_tps = first.tokens_per_second

                if not reply_parts:
                    for chunk in client.stream_chat(messages, mode=state["mode"]):
                        if chunk.delta:
                            print(chunk.delta, end="", flush=True)
                            reply_parts.append(chunk.delta)
                        if chunk.tokens_per_second is not None:
                            last_tps = chunk.tokens_per_second
                    print()

                if last_tps is not None:
                    print(f"  [{last_tps} tok/s]")

                assistant_text = "".join(reply_parts)
                store.append_message(state["session_id"], "user", user_text)
                store.append_message(state["session_id"], "assistant", assistant_text)
                threading.Thread(
                    target=update_compass_and_memories,
                    kwargs={
                        "client": client,
                        "store": store,
                        "session_id": state["session_id"],
                        "compass": compass,
                        "user_text": user_text,
                        "assistant_text": assistant_text,
                    },
                    daemon=True,
                ).start()
            except Exception as exc:
                print(f"\n[Error] Gagal terhubung ke llama-server: {exc}")
    finally:
        client.close()
        manager.close()
        store.close()
        print("[SOLUS] Server lokal dimatikan.")

    return 0


if __name__ == "__main__":
    sys.exit(main())
