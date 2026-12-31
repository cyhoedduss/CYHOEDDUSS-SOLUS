"""Local device date/time tool for SOLUS."""

from __future__ import annotations

from datetime import datetime, timedelta

from solus.tools.events import emit_tool_event

_DAYS = ("Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu")
_MONTHS = (
    "",
    "Januari", "Februari", "Maret", "April", "Mei", "Juni",
    "Juli", "Agustus", "September", "Oktober", "November", "Desember",
)


def format_date_context(now: datetime | None = None) -> str:
    """Compact date-only local context line (stable all day for KV-cache reuse)."""
    ref = now if now is not None else datetime.now().astimezone()
    tmr = ref + timedelta(days=1)
    tz_name = ref.tzname() or ""
    tz_part = f" ({tz_name})" if tz_name else ""
    today_s = f"{_DAYS[ref.weekday()]}, {ref.day} {_MONTHS[ref.month]} {ref.year}"
    tmr_s = f"{_DAYS[tmr.weekday()]}, {tmr.day} {_MONTHS[tmr.month]} {tmr.year}"
    return f"Tanggal lokal: {today_s}{tz_part}. Besok: {tmr_s}."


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
    return f"{day_name}, {now.day} {month_name} {now.year} pukul {now.strftime('%H:%M')}{tz_label}"
