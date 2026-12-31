"""Router niat tanpa AI: kalimat natural -> aksi pasti. Pola sengaja ketat."""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from solus.tools.clock import _MONTHS

_PREFIX_RE = re.compile(r"^\s*(?:(?:hai\s+|halo\s+)?solus[,:]?\s+)?(?:(?:tolong|coba)\s+)?", re.I)
_TIME = r"(?:hari ini|besok|lusa|sekarang|nanti|malam ini|sore ini|pagi ini)"

_ADD_RE = re.compile(r"(?:catat(?:kan)?|(?:buat|tambah)(?:kan)?\s+catatan)(?:\s+ya)?\s*[:,]?\s+(?:bahwa\s+)?(.+)", re.I | re.S)
_LIST_RE = re.compile(
    r"(?:(?:lihat|tampilkan|cek|baca(?:kan)?)\s+catatan(?:ku| saya)?|(?:apa\s+)?catatan(?:ku| saya)?(?=\s+(?:hari|besok|kemarin)))"
    r"(?:\s+(hari ini|besok|kemarin))?\s*[?.!]*",
    re.I,
)
_DONE_RE = re.compile(r"(?:selesaikan|hapus|tandai selesai)\s+catatan\s+(?:nomor\s+|no\.?\s*)?(\d+)\s*[.!]*", re.I)
_REMEMBER_RE = re.compile(r"ingat\s+(?:bahwa|kalau)\s+(.+)", re.I | re.S)

_EXPLICIT_RE = re.compile(
    r"(?:/cari|cari(?:kan)?\s+(?:di\s+)?(?:internet|web|google))(?![\w])\s*[:,]?\s*(?:(?:tentang|soal)\s+)?(.*)",
    re.I | re.S,
)
_NEWS_RE = re.compile(
    r"(?:(?:apa|ada|cek|lihat|minta|kasih)\s+)?"
    r"(?:(?:berita|info|kabar|update)\s+(?:terbaru|terkini|hari ini|minggu ini)"
    r"|(?:berita|info|kabar|update)\s+(?:teknologi|ai|hp|android|gadget|sains)(?:\s+(?:terbaru|terkini|hari ini|minggu ini))?)"
    r"(?:\s+.+)?",
    re.I,
)
_WEATHER_RE = re.compile(
    r"(?:(?:bagaimana|gimana|cek|info|lihat)\s+)?(?:prakiraan\s+)?cuaca"
    rf"(?:\s+(?:{_TIME}|di\s+[\w .'-]+?))*\s*[?.!]*",
    re.I,
)
_RAIN_RE = re.compile(
    rf"(?:apakah\s+)?(?:{_TIME}\s+(?:akan\s+|bakal\s+)?hujan(?:\s+(?:tidak|nggak|enggak|gak|ga))?"
    rf"|(?:akan\s+|bakal\s+)?hujan\s+(?:(?:tidak|nggak|enggak|gak|ga)\s+)?{_TIME}(?:\s+(?:tidak|nggak|enggak|gak|ga))?)"
    r"(?:\s+di\s+[\w .'-]+?)?\s*[?.!]*",
    re.I,
)
_PLACE_RE = re.compile(r"\b(?:tinggal|domisili|rumah(?:ku| saya)?|lokasi(?:ku| saya)?|kota(?:ku| saya)?)\b[^.,;]*?\bdi\s+([A-Za-z][A-Za-z '-]*)", re.I)


def _strip(text: str) -> str:
    return _PREFIX_RE.sub("", text or "", count=1).strip()


def to_command(text: str) -> str | None:
    """Kembalikan perintah slash yang setara, atau None bila bukan perintah jelas."""
    t = _strip(text)
    if not t or t.startswith("/"):
        return None
    if m := _LIST_RE.fullmatch(t):
        return f"/catatan {m.group(1) or ''}".strip().lower()
    if m := _DONE_RE.fullmatch(t):
        return f"/selesai {m.group(1)}"
    if t.endswith("?"):
        return None
    if m := _ADD_RE.fullmatch(t):
        return f"/catat {m.group(1).strip()}"
    if m := _REMEMBER_RE.fullmatch(t):
        return f"/ingat {m.group(1).strip()}"
    return None


def web_intent(text: str) -> tuple[str, str] | None:
    """('search'|'news'|'weather', query) bila kalimat jelas butuh internet."""
    t = _strip(text)
    if m := _EXPLICIT_RE.fullmatch(t):
        return "search", m.group(1).strip(" ?.!")
    if len(t.split()) > 14:
        return None
    if _NEWS_RE.fullmatch(t):
        return "news", t.strip(" ?.!")
    if _WEATHER_RE.fullmatch(t) or _RAIN_RE.fullmatch(t):
        return "weather", t.strip(" ?.!")
    return None


def place_from_memories(memories: list[dict]) -> str:
    for mem in memories:
        if m := _PLACE_RE.search(str(mem.get("content", ""))):
            return m.group(1).strip()
    return ""


_TIME_NOW_RE = re.compile(
    r"(?:(?:sekarang|saat ini)\s+)?(?:jam|pukul)\s+berapa(?:\s+(?:sekarang|saat ini))?"
    r"|(?:tanggal|hari)\s+(?:berapa|apa)(?:\s+hari\s+ini)?"
    r"|hari\s+ini\s+(?:tanggal\s+berapa|hari\s+apa)"
    r"|(?:cek|lihat)\s+(?:jam|waktu|tanggal)",
    re.I,
)
_DEVICE_RE = re.compile(
    r"(?:(?:cek|lihat|info|berapa)\s+)?(?:status\s+(?:perangkat|hp|ponsel)"
    r"|(?:sisa|persen(?:tase)?|kondisi|kapasitas)?\s*(?:baterai|batrai|batre|ram|penyimpanan|storage|memori\s+hp))",
    re.I,
)
_FILES_LIST_RE = re.compile(
    r"(?:(?:lihat|tampilkan|cek|daftar|list)\s+(?:semua\s+)?file(?:\s+(?:di\s+)?(?:workspace|storage|outputs?))?"
    r"|file\s+apa\s+saja(?:\s+(?:di\s+)?(?:workspace|storage|outputs?))?)",
    re.I,
)

_GROUP_NOTES_RE = re.compile(r"\b(catat\w*|catatan|agenda|tugas|todo|deadline|besok|lusa|kemarin|selesai(?:kan)?|ringkas\w*)\b", re.I)
_GROUP_FILES_RE = re.compile(r"\b(file|berkas|storage|workspace|outputs?|dokumen|skrip|script|kode|html|css|json|csv|svg|markdown)\b|\.(?:md|txt|py|js|html|csv|json)\b", re.I)
_GROUP_WEB_RE = re.compile(r"\b(cari(?:kan)?|internet|web|google|berita|kabar\s+(?:terbaru|terkini|hari\s+ini)|terbaru|terkini|harga|kurs|cuaca|hujan|suhu|bmkg|jadwal|sholat|shalat|salat|skor)\b|https?://|www\.", re.I)
_GROUP_MEMORY_RE = re.compile(r"\b(ingat\w*|memori|preferensi|suka|alergi|tinggal|domisili|namaku|nama saya|profil|kebiasaan)\b", re.I)
_GROUP_DEVICE_RE = re.compile(r"\b(baterai|batrai|batre|ram|penyimpanan|storage|perangkat|hp|ponsel|jam berapa|pukul berapa|waktu sekarang)\b", re.I)


def quick_tool(text: str) -> str | None:
    """Kembalikan nama aksi lokal 0-token ('time'|'device'|'files') untuk perintah deterministik."""
    t = _strip(text).rstrip(" ?.!")
    if not t or t.startswith("/"):
        return None
    if len(t.split()) > 8:
        return None
    if re.search(r"\b(cara|bagaimana|gimana|apa itu|buka|tutup|tujuan|membuat)\b", t, re.I):
        return None
    if _TIME_NOW_RE.fullmatch(t):
        return "time"
    if _DEVICE_RE.fullmatch(t):
        return "device"
    if _FILES_LIST_RE.fullmatch(t):
        return "files"
    return None


def detect_tool_groups(text: str) -> set[str]:
    """Deteksi grup tool yang relevan agar Gemma hanya melihat subset tool yang tepat sasaran."""
    t = text or ""
    groups: set[str] = set()
    if _GROUP_NOTES_RE.search(t):
        groups.add("notes")
    if _GROUP_FILES_RE.search(t):
        groups.add("files")
    if _GROUP_WEB_RE.search(t):
        groups.add("web")
    if _GROUP_MEMORY_RE.search(t):
        groups.add("memory")
    if _GROUP_DEVICE_RE.search(t):
        groups.add("device")
    return groups


def add_date(query: str, now: datetime | None = None) -> str:
    ref = now or datetime.now().astimezone()
    low = query.lower()
    ref += timedelta(days=2 if "lusa" in low else 1 if "besok" in low else 0)
    return f"{query} {ref.day} {_MONTHS[ref.month]} {ref.year}"
