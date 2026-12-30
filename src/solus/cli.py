"""Command-line entry point for CYHOEDDUSS-SOLUS v2."""

from __future__ import annotations

import argparse
import os
import socket
import sys
import threading
import webbrowser
from pathlib import Path

from solus import __version__
from solus.config import SolusConfig, default_base_dir
from solus.web.server import SolusApp, create_server

_DEFAULT_VIEW_PACKAGES = (
    "com.cyhoedduss.view",        # MNEMOS View (APK khusus, tanpa address bar)
)
_AM_ERROR_MARKERS = (
    "error:",
    "activity not started",
    "does not exist",
    "unable to resolve",
    "securityexception",
    "exception",
)


def _try_open_android_package(url: str, package: str, subprocess_mod) -> bool:
    try:
        proc = subprocess_mod.run(
            [
                "am",
                "start",
                "-a",
                "android.intent.action.VIEW",
                "-d",
                url,
                "-p",
                package,
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=8,
        )
    except Exception:
        return False
    if proc.returncode != 0:
        return False
    combined = f"{proc.stdout or ''}\n{proc.stderr or ''}".lower()
    if any(marker in combined for marker in _AM_ERROR_MARKERS):
        return False
    return True


def _open_browser_async(url: str) -> None:
    def _open_browser() -> None:
        import shutil
        import subprocess
        import time

        time.sleep(0.4)
        am_bin = shutil.which("am")
        if am_bin:
            env_pkg = os.environ.get("SOLUS_BROWSER_PACKAGE", "").strip()
            candidates = (env_pkg,) if env_pkg else _DEFAULT_VIEW_PACKAGES
            for pkg in candidates:
                if pkg and _try_open_android_package(url, pkg, subprocess):
                    return
        if shutil.which("termux-open-url"):
            try:
                subprocess.run(
                    ["termux-open-url", url],
                    check=False,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                return
            except Exception:
                pass
        if am_bin:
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

    threading.Thread(target=_open_browser, daemon=True).start()


def _is_port_in_use(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.35):
            return True
    except OSError:
        return False


def _run_web_ui(app: SolusApp, cfg: SolusConfig, *, open_browser: bool) -> int:
    if _is_port_in_use(cfg.host, cfg.port):
        print(
            f"[SOLUS] Port {cfg.host}:{cfg.port} sudah dipakai sesi SOLUS lain. "
            "Tutup sesi lama terlebih dahulu atau gunakan --port lain."
        )
        return 10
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

        threading.Thread(target=_preload_model, daemon=True).start()
    if open_browser:
        _open_browser_async(url)
    back_to_menu = False
    try:
        server.serve_forever()
        back_to_menu = True
    except KeyboardInterrupt:
        back_to_menu = False
    finally:
        try:
            server.server_close()
        except Exception:
            pass
    return 10 if back_to_menu else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CYHOEDDUSS-SOLUS v2 (LiteRT-LM)")
    parser.add_argument("--host", default=os.environ.get("SOLUS_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("SOLUS_PORT", "8765")))
    parser.add_argument("--home", default=os.environ.get("SOLUS_HOME", ""))
    parser.add_argument("--no-browser", action="store_true", help="Jangan buka browser otomatis")
    parser.add_argument("--web", action="store_true", help="Langsung buka Web UI")
    parser.add_argument("--plain", action="store_true", help="Jalankan Plain Terminal UI ala MNEMOS")
    parser.add_argument("--cli", action="store_true", help="Alias untuk --plain")
    parser.add_argument("--curses", action="store_true", help="Jalankan Curses Terminal UI penuh ala MNEMOS Hermes")
    args = parser.parse_args(argv)

    base_dir = Path(args.home).expanduser().resolve() if args.home else default_base_dir()
    cfg = SolusConfig(base_dir=base_dir, host=args.host, port=args.port)
    app = SolusApp(cfg)

    from solus.ui.launcher import play_closing_wave, run_launcher

    if args.web:
        mode = "web"
    elif args.curses:
        mode = "curses"
    elif args.plain or args.cli:
        mode = "plain"
    else:
        mode = run_launcher(app)

    rc = 0
    while True:
        if mode == "curses":
            try:
                from solus.ui.hermes_ui import run_hermes_ui
            except ImportError:
                from solus.ui.curses_ui import run_curses_ui
                rc = run_curses_ui(app)
            else:
                rc = run_hermes_ui(app)
        elif mode == "plain":
            from solus.ui.plain import run_plain_ui
            rc = run_plain_ui(app)
        elif mode == "web":
            rc = _run_web_ui(app, cfg, open_browser=not args.no_browser)
        else:
            rc = 0
            break
        if rc == 10:
            mode = run_launcher(app)
            continue
        break

    play_closing_wave(app)
    sys.stdout.flush()
    sys.stderr.flush()
    if rc == 0:
        os._exit(0)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
