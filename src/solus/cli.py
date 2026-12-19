"""Command-line entry point for CYHOEDDUSS-SOLUS v2."""

from __future__ import annotations

import argparse
import os
import webbrowser
from pathlib import Path

from solus import __version__
from solus.config import SolusConfig
from solus.web.server import SolusApp, create_server


def _run_cli_chat(app: SolusApp) -> None:
    session = app.chat.ensure_session(None)
    print(f"CYHOEDDUSS-SOLUS v{__version__} (mode CLI). Ketik 'keluar' untuk berhenti.")
    while True:
        try:
            text = input("\nPartner> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not text:
            continue
        if text.lower() in ("keluar", "exit", "quit"):
            break
        quick = app.chat.maybe_quick_action(text)
        if quick.handled:
            print(f"SOLUS> {quick.reply}")
            continue
        print("SOLUS> ", end="", flush=True)
        _, stream = app.chat.stream_turn(session["id"], text)
        for delta in stream:
            print(delta, end="", flush=True)
        print()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CYHOEDDUSS-SOLUS v2 (LiteRT-LM)")
    parser.add_argument("--host", default=os.environ.get("SOLUS_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("SOLUS_PORT", "8765")))
    parser.add_argument("--home", default=os.environ.get("SOLUS_HOME", ""))
    parser.add_argument("--no-browser", action="store_true", help="Jangan buka browser otomatis")
    parser.add_argument("--plain", action="store_true", help="Jalankan Plain Terminal UI ala MNEMOS")
    parser.add_argument("--cli", action="store_true", help="Alias untuk --plain")
    parser.add_argument("--curses", action="store_true", help="Jalankan Curses Terminal UI penuh ala MNEMOS")
    args = parser.parse_args(argv)

    base_dir = Path(args.home).expanduser().resolve() if args.home else Path.cwd().resolve()
    cfg = SolusConfig(base_dir=base_dir, host=args.host, port=args.port)
    app = SolusApp(cfg)

    try:
        if args.curses or args.plain or args.cli:
            if args.curses:
                from solus.ui.curses_ui import run_curses_ui
                rc = run_curses_ui(app)
            else:
                from solus.ui.plain import run_plain_ui
                rc = run_plain_ui(app)
            try:
                from solus.ui.loader import silence_native_stdio
                with silence_native_stdio():
                    app.close()
            except Exception:
                pass
            import sys
            sys.stdout.flush()
            sys.stderr.flush()
            if rc == 0:
                os._exit(0)
            return rc

        server = create_server(app)
        url = f"http://{cfg.host}:{cfg.port}"
        print(f"CYHOEDDUSS-SOLUS v{__version__} berjalan di {url}")
        print(f"Engine: {app.settings.engine} | Backend: {app.settings.backend} | Home: {cfg.base_dir}")
        if app.settings.engine == "litert":
            def _preload_model() -> None:
                try:
                    st = app.engine.load()
                    print(f"[SOLUS] Model siap otomatis: {st.model} ({st.backend})")
                except Exception as exc:
                    print(f"[SOLUS] Auto-load dilewati: {exc}")

            import threading
            threading.Thread(target=_preload_model, daemon=True).start()
        if not args.no_browser:
            def _open_browser() -> None:
                import shutil, subprocess, time
                time.sleep(0.4)
                if shutil.which("termux-open-url"):
                    try:
                        subprocess.run(["termux-open-url", url], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                        return
                    except Exception:
                        pass
                if shutil.which("am"):
                    try:
                        subprocess.run(
                            ["am", "start", "-a", "android.intent.action.VIEW", "-d", url],
                            check=False,
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                        )
                        return
                    except Exception:
                        pass
                try:
                    webbrowser.open(url)
                except Exception:
                    pass

            import threading
            threading.Thread(target=_open_browser, daemon=True).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\nMematikan SOLUS...")
        try:
            from solus.ui.loader import silence_native_stdio
            with silence_native_stdio():
                app.close()
        except Exception:
            pass
        import sys
        sys.stdout.write("\033[3J\033[2J\033[H✦ SOLUS closed.\n")
        sys.stdout.flush()
        os._exit(0)
    finally:
        try:
            from solus.ui.loader import silence_native_stdio
            with silence_native_stdio():
                app.close()
        except Exception:
            try:
                app.close()
            except Exception:
                pass


if __name__ == "__main__":
    raise SystemExit(main())
