"""Device status tool for Android Termux (storage, RAM, optional battery)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from solus.tools.events import emit_tool_event


def _read_ram_summary() -> str:
    meminfo = Path("/proc/meminfo")
    if not meminfo.exists():
        return ""
    data: dict[str, int] = {}
    for line in meminfo.read_text(encoding="utf-8", errors="ignore").splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1].isdigit():
            data[parts[0].rstrip(":")] = int(parts[1])
    total_kb = data.get("MemTotal", 0)
    avail_kb = data.get("MemAvailable", data.get("MemFree", 0))
    if not total_kb:
        return ""
    return f"RAM tersedia: {avail_kb / 1048576:.2f} GB dari {total_kb / 1048576:.2f} GB"


def _read_storage_summary() -> str:
    target = Path("/sdcard") if Path("/sdcard").exists() else Path.home()
    try:
        usage = shutil.disk_usage(target)
        return (
            f"Penyimpanan ({target}): sisa {usage.free / (1024**3):.1f} GB "
            f"dari {usage.total / (1024**3):.1f} GB"
        )
    except OSError:
        return ""


def _read_battery_summary() -> str:
    if not shutil.which("termux-battery-status"):
        return ""
    try:
        res = subprocess.run(
            ["termux-battery-status"],
            capture_output=True,
            text=True,
            timeout=4,
            check=False,
        )
        if res.returncode != 0 or not res.stdout.strip():
            return ""
        info = json.loads(res.stdout)
        pct = info.get("percentage")
        status = info.get("status", "")
        temp = info.get("temperature")
        parts = []
        if pct is not None:
            parts.append(f"{pct}%")
        if status:
            parts.append(str(status))
        if temp is not None:
            parts.append(f"{temp}°C")
        return f"Baterai: {' · '.join(parts)}" if parts else ""
    except Exception:
        return ""


def device_status() -> str:
    """Check the phone's available storage, RAM memory, and battery status."""
    emit_tool_event("device_status", "Mengecek status perangkat...")
    lines = [x for x in (_read_battery_summary(), _read_ram_summary(), _read_storage_summary()) if x]
    if not lines:
        return "Informasi status perangkat tidak tersedia di environment ini."
    return "Status perangkat saat ini:\n" + "\n".join(f"- {line}" for line in lines)
