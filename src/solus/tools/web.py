"""Web search (DuckDuckGo HTML/Lite, no API key) and safe URL reader tools for SOLUS."""

from __future__ import annotations

import html
import ipaddress
import re
import socket
import urllib.parse
import urllib.request
from html.parser import HTMLParser

from solus.tools.events import emit_tool_event

_UA = (
    "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36"
)


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._skip = 0
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in ("script", "style", "noscript", "svg", "head"):
            self._skip += 1
        elif tag in ("p", "br", "div", "li", "h1", "h2", "h3", "h4", "tr"):
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style", "noscript", "svg", "head") and self._skip > 0:
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if self._skip == 0 and data.strip():
            self.parts.append(data.strip())


def _is_safe_public_url(url: str) -> tuple[bool, str]:
    parsed = urllib.parse.urlparse((url or "").strip())
    if parsed.scheme not in ("http", "https"):
        return False, "Hanya URL http/https yang diizinkan."
    host = (parsed.hostname or "").strip().lower()
    if not host or host in ("localhost", "127.0.0.1", "0.0.0.0", "::1"):
        return False, "Akses ke alamat lokal/privat diblokir."
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            return False, "Akses ke IP privat/lokal diblokir."
    except ValueError:
        try:
            for info in socket.getaddrinfo(host, None):
                ip = ipaddress.ip_address(info[4][0])
                if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
                    return False, "Host mengarah ke IP privat/lokal."
        except Exception:
            pass
    return True, ""


def _clean_html(raw: str) -> str:
    parser = _TextExtractor()
    parser.feed(raw)
    text = " ".join(parser.parts)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _unwrap_ddg_url(href: str) -> str:
    href = html.unescape(href or "").strip()
    if href.startswith("//"):
        href = "https:" + href
    parsed = urllib.parse.urlparse(href)
    if "duckduckgo.com" in (parsed.netloc or "") and parsed.path.startswith("/l/"):
        qs = urllib.parse.parse_qs(parsed.query)
        target = (qs.get("uddg") or [""])[0]
        if target:
            return urllib.parse.unquote(target)
    return href


def web_search(query: str, max_results: int = 5) -> str:
    """Search the web using DuckDuckGo and return titles, URLs, and short snippets."""
    q = (query or "").strip()
    if not q:
        return "Kata kunci pencarian tidak boleh kosong."
    limit = max(1, min(8, int(max_results or 5)))
    emit_tool_event("web_search", f'Mencari di web: "{q[:36]}"...')
    url = "https://html.duckduckgo.com/html/?" + urllib.parse.urlencode({"q": q})
    req = urllib.request.Request(url, headers={"User-Agent": _UA})
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            page = resp.read(512_000).decode("utf-8", errors="replace")
    except Exception as exc:
        return f"Pencarian web gagal (cek koneksi internet): {exc}"

    results: list[tuple[str, str, str]] = []
    blocks = re.findall(
        r'<a[^>]*class="[^"]*result__a[^"]*"[^>]*href="([^"]+)"[^>]*>(.*?)</a>'
        r'(?:.*?class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</(?:a|div)>)?',
        page,
        flags=re.S | re.I,
    )
    for href, raw_title, raw_snip in blocks[:limit]:
        title = re.sub(r"<[^>]+>", "", html.unescape(raw_title)).strip()
        snip = re.sub(r"<[^>]+>", "", html.unescape(raw_snip or "")).strip()
        clean_url = _unwrap_ddg_url(href)
        if title and clean_url:
            results.append((title, clean_url, snip))

    if not results:
        return f"Tidak ditemukan hasil pencarian untuk: {q}"

    lines = [f"Hasil pencarian DuckDuckGo untuk '{q}':"]
    for idx, (title, link, snip) in enumerate(results, 1):
        lines.append(f"{idx}. {title}\n   URL: {link}")
        if snip:
            lines.append(f"   Ringkasan: {snip}")
    return "\n".join(lines)


def fetch_url(url: str, max_chars: int = 3500) -> str:
    """Fetch and extract clean readable text from a public web URL."""
    clean_url = (url or "").strip()
    ok, reason = _is_safe_public_url(clean_url)
    if not ok:
        return f"Tidak dapat membuka URL: {reason}"
    emit_tool_event("fetch_url", "Membaca halaman web...")
    cap = max(500, min(8000, int(max_chars or 3500)))
    req = urllib.request.Request(clean_url, headers={"User-Agent": _UA})
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            raw = resp.read(512_000).decode("utf-8", errors="replace")
            ctype = (resp.headers.get("Content-Type") or "").lower()
    except Exception as exc:
        return f"Gagal membuka URL '{clean_url}': {exc}"

    text = _clean_html(raw) if "html" in ctype or "<html" in raw[:500].lower() else raw.strip()
    if len(text) > cap:
        text = text[:cap].rstrip() + "\n...(dipotong agar hemat konteks)"
    return f"Isi dari {clean_url}:\n\n{text}" if text else f"Halaman {clean_url} tidak berisi teks yang terbaca."
