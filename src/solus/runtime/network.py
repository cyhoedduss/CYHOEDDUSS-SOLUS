"""Tailscale (userspace-networking on Termux) and LAN IP helpers for CYHOEDDUSS-SOLUS."""

from __future__ import annotations

import inspect
import json
import os
import secrets
import shutil
import socket
import subprocess
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

_PREFIX = os.environ.get("PREFIX", "/data/data/com.termux/files/usr")
_TS_SOCK = f"{_PREFIX}/var/run/tailscale/tailscaled.sock"
_TS_DIR = Path.home() / ".local" / "share" / "tailscale"
_TS_STATE = str(_TS_DIR / "tailscaled.state")
_TS_BIN = shutil.which("tailscale") or f"{_PREFIX}/bin/tailscale"
_TSD_BIN = shutil.which("tailscaled") or f"{_PREFIX}/bin/tailscaled"
_TS_PROXY_PORT = 1055


def generate_pin(length: int = 6) -> str:
    """Generate a numeric pairing PIN for remote server access."""
    return "".join(str(secrets.randbelow(10)) for _ in range(length))


def has_tailscale() -> bool:
    return shutil.which("tailscale") is not None or Path(_TS_BIN).is_file()


def has_root() -> bool:
    return shutil.which("su") is not None


def get_lan_ip() -> str | None:
    """Best-effort local Wi-Fi/Hotspot IPv4 address without sending packets."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            ip = sock.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
    except OSError:
        pass
    return None


def _run_ts(args: list[str], timeout: float = 12.0) -> tuple[int, str, str]:
    """Run tailscale CLI against the Termux userspace socket."""
    try:
        proc = subprocess.run(
            [_TS_BIN, f"--socket={_TS_SOCK}", *args],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return proc.returncode, (proc.stdout or "").strip(), (proc.stderr or "").strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, "", str(exc)


def is_tailscale_proxy_ready() -> bool:
    """Return True if tailscaled's local HTTP outbound proxy is listening."""
    try:
        with socket.create_connection(("127.0.0.1", _TS_PROXY_PORT), timeout=0.3):
            return True
    except OSError:
        return False


def make_remote_http_client(target_url: str = "") -> httpx.Client:
    """Build an httpx.Client, routing Tailscale 100.x targets via userspace HTTP proxy if active."""
    host = (urlparse(target_url).hostname or "").strip()
    use_proxy = host.startswith("100.") and is_tailscale_proxy_ready()
    if not use_proxy:
        return httpx.Client(timeout=120.0)
    proxy_url = f"http://127.0.0.1:{_TS_PROXY_PORT}"
    params = inspect.signature(httpx.Client.__init__).parameters
    if "proxy" in params:
        return httpx.Client(timeout=120.0, proxy=proxy_url)
    return httpx.Client(timeout=120.0, proxies=proxy_url)  # type: ignore[call-arg]


def get_tailscale_ip() -> str | None:
    """Return the active IPv4 Tailscale address (100.x.y.z) only when Running."""
    if not has_tailscale():
        return None
    rc, out, _ = _run_ts(["status", "--json"], timeout=5.0)
    if rc != 0 or not out:
        return None
    try:
        data = json.loads(out)
        if data.get("BackendState") != "Running":
            return None
        for ip in data.get("TailscaleIPs") or []:
            if isinstance(ip, str) and "." in ip:
                return ip
    except Exception:
        pass
    return None


def tailscale_up() -> tuple[bool, str]:
    """Ensure userspace tailscaled daemon is running and bring Tailscale up."""
    if not has_tailscale():
        return False, "Tailscale belum terpasang di Termux."

    _TS_DIR.mkdir(parents=True, exist_ok=True)
    Path(_TS_SOCK).parent.mkdir(parents=True, exist_ok=True)

    rc_pg = subprocess.run(["pgrep", "-x", "tailscaled"], capture_output=True).returncode
    if rc_pg == 0 and not is_tailscale_proxy_ready():
        _run_ts(["down"], timeout=5.0)
        subprocess.run(["pkill", "-x", "tailscaled"], capture_output=True)
        time.sleep(0.5)
        rc_pg = 1
    if rc_pg != 0:
        subprocess.Popen(
            [
                _TSD_BIN,
                "--tun=userspace-networking",
                f"--outbound-http-proxy-listen=127.0.0.1:{_TS_PROXY_PORT}",
                f"--state={_TS_STATE}",
                f"--socket={_TS_SOCK}",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        time.sleep(1.5)

    rc, out, err = _run_ts(["up"], timeout=20.0)
    if rc != 0:
        detail = err or out or "Gagal menjalankan tailscale up."
        return False, detail
    ip = get_tailscale_ip()
    if ip:
        return True, f"Tailscale aktif ({ip})."
    return True, "Tailscale up dijalankan. Jika baru pertama kali, selesaikan login di URL yang muncul."


def tailscale_down() -> tuple[bool, str]:
    """Bring Tailscale connection down and stop userspace daemon."""
    if not has_tailscale():
        return False, "Tailscale belum terpasang."
    _run_ts(["down"], timeout=8.0)
    subprocess.run(["pkill", "-x", "tailscaled"], capture_output=True)
    return True, "Tailscale dimatikan."


def get_network_status() -> dict[str, Any]:
    """Inspect local LAN IP and Tailscale readiness."""
    ts_installed = has_tailscale()
    ts_ip = get_tailscale_ip() if ts_installed else None
    return {
        "tailscale_installed": ts_installed,
        "root_available": has_root(),
        "tailscale_connected": bool(ts_ip),
        "tailscale_ip": ts_ip,
        "lan_ip": get_lan_ip(),
    }
