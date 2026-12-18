"""Local device date/time tool for SOLUS."""

from __future__ import annotations

from datetime import datetime

from solus.tools.events import emit_tool_event

_DAYS = ("Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu")
_MONTHS = (
    "",
    "Januari", "Februari", "Maret", "April", "Mei", "Juni",
    "Juli", "Agustus", "September", "Oktober", "November", "Desember",
)


def get_current_time() -> str:
    """Get the user's current local date, day of week, time, and timezone."""
    emit_tool_event("get_current_time", "Mengecek waktu lokal...")
    now = datetime.now().astimezone()
    day_name = _DAYS[now.weekday()]
    month_name = _MONTHS[now.month]
    tz_name = now.tzname() or ""
    offset = now.strftime("%z")
    offset_fmt = f"UTC{offset[:3]}:{offset[3:]}" if len(offset) == 5 else ""
    tz_label = f" {tz_name}" if tz_name else ""
    if offset_fmt:
        tz_label = f"{tz_label} ({offset_fmt})"
    return f"{day_name}, {now.day} {month_name} {now.year} pukul {now.strftime('%H:%M:%S')}{tz_label}"
