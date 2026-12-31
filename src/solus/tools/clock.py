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


def format_time_context(now: datetime | None = None) -> str:
    """Compact live local date+time line (kemarin/hari ini/besok/lusa) for the current user turn."""
    ref = now if now is not None else datetime.now().astimezone()
    yst = ref - timedelta(days=1)
    tmr = ref + timedelta(days=1)
    day2 = ref + timedelta(days=2)
    tz_name = ref.tzname() or ""
    tz_part = f" {tz_name}" if tz_name else ""
    def _short(dt: datetime) -> str:
        return f"{dt.day} {_MONTHS[dt.month][:3]}"
    return (
        f"Waktu saat ini: {_DAYS[ref.weekday()][:3]}, {_short(ref)} {ref.year} {ref.strftime('%H:%M')}{tz_part} "
        f"(Kemarin: {_short(yst)}, Besok: {_short(tmr)}, Lusa: {_short(day2)})."
    )


def get_current_time() -> str:
    """Ambil tanggal, hari, jam, dan zona waktu lokal pengguna saat ini."""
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
