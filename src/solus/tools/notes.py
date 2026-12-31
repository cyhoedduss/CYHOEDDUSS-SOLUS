"""Single living Markdown daily notes tool (catatan.md) with dynamic countdown for SOLUS."""

from __future__ import annotations

import os
import re
import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from solus.tools.events import emit_tool_event

_ID_DAYS = ("Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu")
_ID_MONTHS_SHORT = (
    "", "Jan", "Feb", "Mar", "Apr", "Mei", "Jun",
    "Jul", "Agu", "Sep", "Okt", "Nov", "Des",
)
_MONTH_MAP = {
    "jan": 1, "januari": 1,
    "feb": 2, "februari": 2,
    "mar": 3, "maret": 3,
    "apr": 4, "april": 4,
    "mei": 5, "may": 5,
    "jun": 6, "juni": 6,
    "jul": 7, "juli": 7,
    "agu": 8, "ags": 8, "agustus": 8, "aug": 8,
    "sep": 9, "sept": 9, "september": 9,
    "okt": 10, "oktober": 10, "oct": 10,
    "nov": 11, "november": 11,
    "des": 12, "desember": 12, "dec": 12,
}

_HEADER = "# Catatan Aktif"
MAX_READ_CHARS = 2500

_DATE_TOKEN = r"(?:\d{4}-\d{2}-\d{2}|\d{1,2}\s+[A-Za-z]+\s+\d{4})"
_NOTE_LINE_RE = re.compile(
    rf"^\s*(?:\d+\.\s+|[-*]\s+)?\[(?P<day>[A-Za-z]+),\s*(?P<date>{_DATE_TOKEN})\s+(?P<time>\d{{2}}:\d{{2}})"
    rf"(?P<meta>[^\]]*)\]\s*(?P<text>.*)$"
)
_EDITED_META_RE = re.compile(rf"diedit\s+(?P<date>{_DATE_TOKEN})\s+(?P<time>\d{{2}}:\d{{2}})", re.I)
_TARGET_META_RE = re.compile(rf"target:\s*(?P<date>{_DATE_TOKEN})", re.I)
_DONE_CHECKBOX_RE = re.compile(r"^\s*(?:[-*]\s+)?\[[xX]\]\s+")

_REL_DAYS_RE = re.compile(r"\b(\d{1,3})\s+hari\s+(?:lagi|ke\s*depan|mendatang)\b", re.I)
_REL_WEEKS_RE = re.compile(r"\b(\d{1,2})\s+minggu\s+(?:lagi|ke\s*depan|mendatang)\b", re.I)
_REL_LUSA_RE = re.compile(r"\blusa\b", re.I)
_REL_BESOK_RE = re.compile(r"\bbesok\b", re.I)


def _now_local(now: datetime | None = None) -> datetime:
    return now if now is not None else datetime.now()


def _day_name(dt: datetime) -> str:
    return _ID_DAYS[dt.weekday()]


def _format_id_date(iso_date: str) -> str:
    """Convert 'YYYY-MM-DD' to TTS- & Gemma-friendly '31 Des 2026'."""
    try:
        dt = datetime.strptime(iso_date, "%Y-%m-%d")
        return f"{dt.day} {_ID_MONTHS_SHORT[dt.month]} {dt.year}"
    except ValueError:
        return iso_date


def _parse_any_date(raw: str) -> str:
    """Normalize 'YYYY-MM-DD' or '31 Des 2026' into 'YYYY-MM-DD'. Returns '' if invalid."""
    text = re.sub(r"\s+", " ", str(raw or "").strip())
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        try:
            datetime.strptime(text, "%Y-%m-%d")
            return text
        except ValueError:
            return ""
    m = re.fullmatch(r"(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})", text)
    if m:
        month = _MONTH_MAP.get(m.group(2).lower())
        if month:
            try:
                dt = datetime(int(m.group(3)), month, int(m.group(1)))
                return dt.strftime("%Y-%m-%d")
            except ValueError:
                return ""
    return ""


def _extract_target_date(text: str, base_dt: datetime) -> tuple[str, str]:
    """Detect relative Indonesian date hints and return (target_iso, cleaned_text)."""
    cleaned = text
    target_dt: datetime | None = None

    m = _REL_DAYS_RE.search(cleaned)
    if m:
        days = int(m.group(1))
        if 0 <= days <= 365:
            target_dt = base_dt + timedelta(days=days)
            cleaned = (cleaned[: m.start()] + " " + cleaned[m.end() :]).strip()
    elif (m := _REL_WEEKS_RE.search(cleaned)) is not None:
        weeks = int(m.group(1))
        if 0 <= weeks <= 52:
            target_dt = base_dt + timedelta(days=weeks * 7)
            cleaned = (cleaned[: m.start()] + " " + cleaned[m.end() :]).strip()
    elif (m := _REL_LUSA_RE.search(cleaned)) is not None:
        target_dt = base_dt + timedelta(days=2)
        cleaned = (cleaned[: m.start()] + " " + cleaned[m.end() :]).strip()
    elif (m := _REL_BESOK_RE.search(cleaned)) is not None:
        target_dt = base_dt + timedelta(days=1)
        cleaned = (cleaned[: m.start()] + " " + cleaned[m.end() :]).strip()

    if target_dt is None:
        return "", text
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,.-:")
    return target_dt.strftime("%Y-%m-%d"), (cleaned or text)


def _countdown_label(target_iso: str, today_iso: str) -> str:
    try:
        diff = (datetime.strptime(target_iso, "%Y-%m-%d").date() - datetime.strptime(today_iso, "%Y-%m-%d").date()).days
    except ValueError:
        return ""
    if diff == 0:
        return "HARI INI"
    if diff == 1:
        return "besok"
    if diff > 1:
        return f"{diff} hari lagi"
    if diff == -1:
        return "kemarin"
    return f"lewat {-diff} hari"


@dataclass
class NoteEntry:
    day: str
    date: str
    time: str
    text: str
    edited_date: str = ""
    edited_time: str = ""
    target_date: str = ""

    def format_line(self, index: int, *, today_iso: str = "") -> str:
        parts = [f"{self.day}, {_format_id_date(self.date)} {self.time}"]
        if self.edited_date and self.edited_time:
            parts.append(f"diedit {_format_id_date(self.edited_date)} {self.edited_time}")
        if self.target_date:
            t_str = f"target: {_format_id_date(self.target_date)}"
            if today_iso:
                cd = _countdown_label(self.target_date, today_iso)
                if cd:
                    t_str = f"{t_str} | {cd}"
            parts.append(t_str)
        return f"{index}. [{' | '.join(parts)}] {self.text}"


def resolve_date_filter(raw: str, *, now: datetime | None = None) -> tuple[str | None, bool]:
    """Return (YYYY-MM-DD | None, is_valid). None with valid=True means all notes."""
    token = re.sub(r"\s+", " ", str(raw or "").strip().lower())
    if not token or token in ("semua", "all", "aktif"):
        return None, True
    cur = _now_local(now)
    if token in ("hari ini", "hariini", "today"):
        return cur.strftime("%Y-%m-%d"), True
    if token in ("kemarin", "yesterday"):
        return (cur - timedelta(days=1)).strftime("%Y-%m-%d"), True
    if token in ("besok", "tomorrow"):
        return (cur + timedelta(days=1)).strftime("%Y-%m-%d"), True
    if token == "lusa":
        return (cur + timedelta(days=2)).strftime("%Y-%m-%d"), True
    m_days = _REL_DAYS_RE.fullmatch(token)
    if m_days:
        days = int(m_days.group(1))
        if 0 <= days <= 365:
            return (cur + timedelta(days=days)).strftime("%Y-%m-%d"), True
    m_weeks = _REL_WEEKS_RE.fullmatch(token)
    if m_weeks:
        weeks = int(m_weeks.group(1))
        if 0 <= weeks <= 52:
            return (cur + timedelta(days=weeks * 7)).strftime("%Y-%m-%d"), True
    parsed = _parse_any_date(token)
    if parsed:
        return parsed, True
    return None, False


def _load_entries(notes_path: Path) -> tuple[list[NoteEntry], int]:
    """Load NoteEntry list and remove manually checked [x] lines. Returns (entries, removed_done)."""
    if not notes_path.exists():
        return [], 0
    raw = notes_path.read_text(encoding="utf-8", errors="replace")
    entries: list[NoteEntry] = []
    removed_done = 0
    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped or stripped == _HEADER or stripped.startswith("# "):
            continue
        if _DONE_CHECKBOX_RE.match(stripped):
            removed_done += 1
            continue
        m = _NOTE_LINE_RE.match(stripped)
        if m:
            text = m.group("text").strip()
            if _DONE_CHECKBOX_RE.match(text):
                removed_done += 1
                continue
            iso_date = _parse_any_date(m.group("date"))
            if not iso_date:
                continue
            meta = m.group("meta") or ""
            edited_date = ""
            edited_time = ""
            em = _EDITED_META_RE.search(meta)
            if em:
                edited_date = _parse_any_date(em.group("date"))
                edited_time = em.group("time")
            target_date = ""
            tm = _TARGET_META_RE.search(meta)
            if tm:
                target_date = _parse_any_date(tm.group("date"))
            entries.append(
                NoteEntry(
                    day=m.group("day"),
                    date=iso_date,
                    time=m.group("time"),
                    text=text,
                    edited_date=edited_date,
                    edited_time=edited_time,
                    target_date=target_date,
                )
            )
    return entries, removed_done


def _save_entries(notes_path: Path, entries: list[NoteEntry]) -> None:
    """Atomically write catatan.md with renumbered active entries (without dynamic countdown)."""
    notes_path.parent.mkdir(parents=True, exist_ok=True)
    lines = [_HEADER, ""]
    for idx, entry in enumerate(entries, start=1):
        lines.append(entry.format_line(idx, today_iso=""))
    content = "\n".join(lines).rstrip() + "\n"

    fd, tmp_name = tempfile.mkstemp(prefix=".catatan_", suffix=".tmp", dir=str(notes_path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        os.replace(tmp_name, notes_path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _load_and_prune(notes_path: Path) -> list[NoteEntry]:
    entries, removed = _load_entries(notes_path)
    if removed > 0:
        _save_entries(notes_path, entries)
    return entries


def _find_match_indices(entries: list[NoteEntry], target: str) -> list[int]:
    raw = str(target or "").strip()
    if not raw:
        return []
    if re.fullmatch(r"\d+", raw):
        num = int(raw)
        if 1 <= num <= len(entries):
            return [num - 1]
        return []
    needle = raw.lower()
    return [i for i, e in enumerate(entries) if needle in e.text.lower()]


def _format_entries(entries: list[NoteEntry], indices: list[int] | None = None, *, today_iso: str = "") -> str:
    if not entries:
        return "Tidak ada catatan aktif."
    selected = indices if indices is not None else list(range(len(entries)))
    if not selected:
        return "Tidak ada catatan aktif yang cocok."
    out = "\n".join(entries[i].format_line(i + 1, today_iso=today_iso) for i in selected)
    if len(out) > MAX_READ_CHARS:
        out = "...\n" + out[-MAX_READ_CHARS:]
    return out


def _matches_date(entry: NoteEntry, target_iso: str) -> bool:
    return entry.date == target_iso or entry.target_date == target_iso


def format_notes_output(notes_path: Path, date_filter: str = "", *, now: datetime | None = None) -> str:
    """Read active notes with dynamic countdowns, filtered by date, number, or keyword."""
    cur = _now_local(now)
    today_iso = cur.strftime("%Y-%m-%d")
    entries = _load_and_prune(notes_path)
    if not entries:
        return "Tidak ada catatan aktif."
    target_date, valid = resolve_date_filter(date_filter, now=cur)
    if valid:
        if target_date is None:
            return _format_entries(entries, today_iso=today_iso)
        matched = [i for i, e in enumerate(entries) if _matches_date(e, target_date)]
        if not matched:
            return f"Tidak ada catatan aktif untuk tanggal {_format_id_date(target_date)}."
        return _format_entries(entries, matched, today_iso=today_iso)

    # Fallback: treat non-date input (e.g. "meeting" or "1") as keyword/number search.
    raw = str(date_filter or "").strip()
    matched = _find_match_indices(entries, raw)
    if not matched:
        return (
            f"Tidak ditemukan catatan yang cocok dengan '{raw}'.\n\n"
            f"Catatan aktif:\n{_format_entries(entries, today_iso=today_iso)}"
        )
    return _format_entries(entries, matched, today_iso=today_iso)


def add_note_entry(notes_path: Path, text: str, *, now: datetime | None = None) -> str:
    """Append a new note with natural Indonesian date and automatic relative-date target resolution."""
    raw = re.sub(r"\s+", " ", str(text or "").strip())
    if not raw:
        return "Isi catatan tidak boleh kosong."
    cur = _now_local(now)
    today_iso = cur.strftime("%Y-%m-%d")
    target_date, cleaned_text = _extract_target_date(raw, cur)
    entries = _load_and_prune(notes_path)
    entry = NoteEntry(
        day=_day_name(cur),
        date=today_iso,
        time=cur.strftime("%H:%M"),
        text=cleaned_text,
        target_date=target_date,
    )
    entries.append(entry)
    _save_entries(notes_path, entries)
    idx = len(entries)
    return f"Catatan ditambahkan:\n{entry.format_line(idx, today_iso=today_iso)}"


def edit_note_entry(notes_path: Path, target: str, new_text: str, *, now: datetime | None = None) -> str:
    """Edit an existing note while keeping its original creation date and updating edited/target metadata."""
    raw = re.sub(r"\s+", " ", str(new_text or "").strip())
    if not raw:
        return "Teks catatan baru tidak boleh kosong."
    cur = _now_local(now)
    today_iso = cur.strftime("%Y-%m-%d")
    entries = _load_and_prune(notes_path)
    if not entries:
        return "Tidak ada catatan aktif untuk diedit."
    matches = _find_match_indices(entries, target)
    if not matches:
        return f"Catatan '{target}' tidak ditemukan.\n\nCatatan aktif:\n{_format_entries(entries, today_iso=today_iso)}"
    if len(matches) > 1:
        return (
            f"Ditemukan {len(matches)} catatan yang cocok dengan '{target}'. "
            f"Sebutkan nomornya saja:\n{_format_entries(entries, matches, today_iso=today_iso)}"
        )
    idx = matches[0]
    new_target, cleaned_text = _extract_target_date(raw, cur)
    entries[idx].text = cleaned_text
    entries[idx].edited_date = today_iso
    entries[idx].edited_time = cur.strftime("%H:%M")
    if new_target:
        entries[idx].target_date = new_target
    _save_entries(notes_path, entries)
    return f"Catatan diperbarui:\n{entries[idx].format_line(idx + 1, today_iso=today_iso)}"


def complete_note_entry(notes_path: Path, target: str, *, now: datetime | None = None) -> str:
    """Remove completed note(s) by number, unique keyword, or date ('hari ini', 'kemarin', 'besok', YYYY-MM-DD)."""
    raw = str(target or "").strip()
    if not raw:
        return "Sebutkan nomor, kata kunci, atau tanggal ('hari ini'/'kemarin') catatan yang selesai."
    cur = _now_local(now)
    today_iso = cur.strftime("%Y-%m-%d")
    entries = _load_and_prune(notes_path)
    if not entries:
        return "Tidak ada catatan aktif."

    low = re.sub(r"\s+", " ", raw.lower())
    if low in ("hari ini", "hariini", "today", "kemarin", "yesterday", "besok", "tomorrow") or re.fullmatch(r"\d{4}-\d{2}-\d{2}", low):
        target_date, _ = resolve_date_filter(low, now=cur)
        removed = [e for e in entries if _matches_date(e, target_date)]
        if not removed:
            return f"Tidak ada catatan aktif untuk tanggal {_format_id_date(target_date)}."
        remaining = [e for e in entries if not _matches_date(e, target_date)]
        _save_entries(notes_path, remaining)
        summary = f"Berhasil menghapus {len(removed)} catatan tanggal {_format_id_date(target_date)}."
        if remaining:
            summary += f"\n\nSisa catatan aktif:\n{_format_entries(remaining, today_iso=today_iso)}"
        else:
            summary += "\nTidak ada catatan aktif tersisa."
        return summary

    matches = _find_match_indices(entries, raw)
    if not matches:
        return f"Catatan '{raw}' tidak ditemukan.\n\nCatatan aktif:\n{_format_entries(entries, today_iso=today_iso)}"
    if len(matches) > 1:
        return (
            f"Ditemukan {len(matches)} catatan yang cocok dengan '{raw}'. "
            f"Sebutkan nomornya saja:\n{_format_entries(entries, matches, today_iso=today_iso)}"
        )
    idx = matches[0]
    done = entries.pop(idx)
    _save_entries(notes_path, entries)
    summary = f"Catatan selesai & dihapus: {done.text}"
    if entries:
        summary += f"\n\nSisa catatan aktif:\n{_format_entries(entries, today_iso=today_iso)}"
    else:
        summary += "\nTidak ada catatan aktif tersisa."
    return summary


def make_note_tools(notes_path: Path) -> list[Callable[..., str]]:
    """Create LiteRT-LM friendly note tools backed by a single living Markdown file."""

    def read_notes(date_filter: str = "") -> str:
        """Read active daily notes with live countdowns. Accepts '', 'hari ini', 'kemarin', 'besok', YYYY-MM-DD, note number, or keyword."""
        emit_tool_event("read_notes", date_filter or "semua", "running")
        out = format_notes_output(notes_path, date_filter)
        emit_tool_event("read_notes", date_filter or "semua", "done")
        return out

    def add_note(text: str) -> str:
        """Immediately save a new note to catatan.md without asking follow-up questions. Auto-detects relative dates like '3 hari lagi' or 'besok'."""
        emit_tool_event("add_note", text[:40], "running")
        out = add_note_entry(notes_path, text)
        emit_tool_event("add_note", text[:40], "done")
        return out

    def edit_note(target: str, new_text: str) -> str:
        """Edit an existing note by its number or unique keyword while keeping the original creation date."""
        emit_tool_event("edit_note", target, "running")
        out = edit_note_entry(notes_path, target, new_text)
        emit_tool_event("edit_note", target, "done")
        return out

    def complete_note(target: str) -> str:
        """Mark note(s) done and delete them from catatan.md by number, unique keyword, 'hari ini', 'kemarin', 'besok', or 'YYYY-MM-DD'."""
        emit_tool_event("complete_note", target, "running")
        out = complete_note_entry(notes_path, target)
        emit_tool_event("complete_note", target, "done")
        return out

    return [read_notes, add_note, edit_note, complete_note]


def _greeting_for(dt: datetime) -> str:
    mins = dt.hour * 60 + dt.minute
    if 240 <= mins < 660:
        return "Selamat pagi"
    if 660 <= mins < 900:
        return "Selamat siang"
    if 900 <= mins < 1110:
        return "Selamat sore"
    return "Selamat malam"


def build_daily_briefing(
    notes_path: Path,
    *,
    memory_count: int = 0,
    file_count: int = 0,
    now: datetime | None = None,
) -> str:
    """Build an instant, zero-token, TTS-friendly daily briefing from catatan.md."""
    cur = _now_local(now)
    today_iso = cur.strftime("%Y-%m-%d")
    tomorrow_iso = (cur + timedelta(days=1)).strftime("%Y-%m-%d")

    header = f"{_greeting_for(cur)}. {_day_name(cur)}, {_format_id_date(today_iso)} pukul {cur.strftime('%H:%M')}."
    entries = _load_and_prune(notes_path)

    overdue: list[NoteEntry] = []
    today_items: list[NoteEntry] = []
    tomorrow_items: list[NoteEntry] = []
    upcoming: list[NoteEntry] = []

    for e in entries:
        if e.target_date:
            if e.target_date < today_iso:
                overdue.append(e)
            elif e.target_date == today_iso:
                today_items.append(e)
            elif e.target_date == tomorrow_iso:
                tomorrow_items.append(e)
            else:
                upcoming.append(e)
        elif e.date == today_iso:
            today_items.append(e)
        else:
            upcoming.append(e)

    upcoming.sort(key=lambda e: (e.target_date or "9999-12-31", e.date, e.time))

    sections: list[str] = [header]
    if not entries:
        sections.append("Tidak ada catatan aktif saat ini.")
    else:
        if overdue:
            lines = [f"Terlambat ({len(overdue)}):"]
            for e in overdue[:5]:
                cd = _countdown_label(e.target_date, today_iso)
                lines.append(f"- {e.text} ({cd})")
            if len(overdue) > 5:
                lines.append(f"- ...dan {len(overdue) - 5} catatan terlambat lainnya.")
            sections.append("\n".join(lines))

        if today_items:
            lines = [f"Hari ini ({len(today_items)}):"]
            for e in today_items[:6]:
                lines.append(f"- {e.text}")
            if len(today_items) > 6:
                lines.append(f"- ...dan {len(today_items) - 6} catatan hari ini lainnya.")
            sections.append("\n".join(lines))

        if tomorrow_items:
            lines = [f"Besok ({len(tomorrow_items)}):"]
            for e in tomorrow_items[:5]:
                lines.append(f"- {e.text}")
            if len(tomorrow_items) > 5:
                lines.append(f"- ...dan {len(tomorrow_items) - 5} catatan besok lainnya.")
            sections.append("\n".join(lines))

        if upcoming:
            lines = [f"Mendatang ({len(upcoming)}):"]
            for e in upcoming[:3]:
                if e.target_date:
                    cd = _countdown_label(e.target_date, today_iso)
                    lines.append(f"- {e.text} ({_format_id_date(e.target_date)}, {cd})")
                else:
                    lines.append(f"- {e.text} (dicatat {_format_id_date(e.date)})")
            if len(upcoming) > 3:
                lines.append(f"- ...dan {len(upcoming) - 3} catatan lainnya.")
            sections.append("\n".join(lines))

    meta_parts: list[str] = []
    if memory_count > 0:
        meta_parts.append(f"{memory_count} memori")
    if file_count > 0:
        meta_parts.append(f"{file_count} file di workspace")
    if meta_parts:
        sections.append("Tersimpan: " + ", ".join(meta_parts) + ".")

    return "\n\n".join(sections)
