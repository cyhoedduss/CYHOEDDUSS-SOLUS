"""Web search (DuckDuckGo HTML, no API key) with auto fetch_url enrichment for SOLUS."""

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

_SKIP_TAGS = {
    "script",
    "style",
    "noscript",
    "svg",
    "head",
    "nav",
    "header",
    "footer",
    "aside",
    "form",
    "button",
    "select",
    "iframe",
}

_BLOCK_TAGS = {"p", "br", "div", "li", "h1", "h2", "h3", "h4", "tr", "section"}

_SKIP_FETCH_DOMAINS = (
    "youtube.com",
    "youtu.be",
    "tiktok.com",
    "instagram.com",
    "facebook.com",
    "fb.com",
    "x.com",
    "twitter.com",
    "pinterest.com",
    "reddit.com",
)

_BOILERPLATE_RE = re.compile(
    r"^\s*(?:baca juga|simak juga|lihat juga|advertisement|iklan|sponsored|"
    r"cookie|accept all|privacy policy|kebijakan privasi|syarat dan ketentuan|"
    r"terms of service|subscribe|berlangganan|ikuti kami|follow us|"
    r"bagikan artikel|share this|copyright\s*©|©\s*\d{4})\b",
    re.I,
)

_QUERY_STOPWORDS = frozenset(
    """ada adalah agar aku anda apa apakah atau bagaimana bagi bahwa banyak berapa
    bisa buat buatkan dalam dan dari dengan di dia dong ini itu jadi jangan juga
    kalau kami kamu karena ke kenapa kita lagi lalu mana mau mengapa mereka pada
    paling punya saja sama sangat saya seperti siapa sih sudah tanpa tapi tentang
    tidak tolong untuk ya yang hari ini besok sekarang terbaru""".split()
)

_FRESH_DAY_RE = re.compile(
    r"\b(hari ini|sekarang|malam ini|pagi ini|siang ini|sore ini|terbaru|tadi|breaking)\b",
    re.I,
)
_FRESH_WEEK_RE = re.compile(
    r"\b(minggu ini|pekan ini|seminggu terakhir|7 hari terakhir)\b",
    re.I,
)
_FRESH_MONTH_RE = re.compile(r"\b(bulan ini|sebulan terakhir)\b", re.I)


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._skip_stack: list[str] = []
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        t = tag.lower()
        if t in _SKIP_TAGS:
            self._skip_stack.append(t)
        elif not self._skip_stack and t in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self._skip_stack:
            idx = len(self._skip_stack) - 1 - self._skip_stack[::-1].index(t)
            del self._skip_stack[idx:]

    def handle_data(self, data: str) -> None:
        if not self._skip_stack and data.strip():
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


def _should_skip_auto_fetch(url: str) -> bool:
    host = (urllib.parse.urlparse((url or "").strip()).hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    return any(host == d or host.endswith("." + d) for d in _SKIP_FETCH_DOMAINS)


def _infer_ddg_freshness(query: str) -> str:
    q = (query or "").strip()
    if _FRESH_DAY_RE.search(q):
        return "d"
    if _FRESH_WEEK_RE.search(q):
        return "w"
    if _FRESH_MONTH_RE.search(q):
        return "m"
    return ""


def _query_keywords(query: str) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for tok in re.findall(r"[\w]+", (query or "").lower()):
        if len(tok) < 2 or tok in _QUERY_STOPWORDS or tok in seen:
            continue
        seen.add(tok)
        out.append(tok)
    return out


def _strip_boilerplate(text: str) -> str:
    seen: set[str] = set()
    kept: list[str] = []
    for raw in (text or "").splitlines():
        line = re.sub(r"[ \t]+", " ", raw).strip()
        if not line:
            continue
        if _BOILERPLATE_RE.search(line):
            continue
        key = line.lower()
        if len(line) <= 100 and key in seen:
            continue
        seen.add(key)
        kept.append(line)
    return "\n".join(kept)


def _select_relevant_excerpt(text: str, query: str, max_chars: int = 1100) -> str:
    cleaned = _strip_boilerplate(text)
    if not cleaned:
        return ""
    if len(cleaned) <= max_chars:
        return cleaned

    lines = [ln.strip() for ln in cleaned.splitlines() if ln.strip()]
    keywords = _query_keywords(query)
    if not keywords or len(lines) <= 2:
        return cleaned[:max_chars].rstrip() + "\n...(dipotong)"

    scored: list[tuple[int, int, int]] = []
    for idx, ln in enumerate(lines):
        low = ln.lower()
        kw_hits = sum(1 for kw in keywords if kw in low)
        if kw_hits <= 0:
            continue
        has_fact = 1 if re.search(r"\d+(?:[.,:]\d+)?\s*(?:°c|c|%|wib|wita|wit|rp|km|jam)?", low) else 0
        score = kw_hits * 3 + has_fact
        scored.append((score, -idx, idx))

    if not scored:
        return cleaned[:max_chars].rstrip() + "\n...(dipotong)"

    scored.sort(reverse=True)
    chosen: list[int] = []
    total = 0
    for _score, _neg_idx, idx in scored:
        ln_len = len(lines[idx]) + 1
        if total + ln_len > max_chars and chosen:
            continue
        if ln_len > max_chars and not chosen:
            chosen.append(idx)
            break
        chosen.append(idx)
        total += ln_len
        if total >= max_chars - 40:
            break

    chosen.sort()
    excerpt = "\n".join(lines[i] for i in chosen)
    if len(excerpt) > max_chars:
        excerpt = excerpt[:max_chars].rstrip() + "\n...(dipotong)"
    return excerpt


def _extract_text(fragment: str) -> str:
    parser = _TextExtractor()
    parser.feed(fragment)
    text = " ".join(parser.parts)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _clean_html(raw: str) -> str:
    for pattern in (
        r"<main\b[^>]*>(.*?)</main>",
        r"<article\b[^>]*>(.*?)</article>",
    ):
        match = re.search(pattern, raw, flags=re.S | re.I)
        if match:
            focused = _extract_text(match.group(1))
            if len(focused) >= 120:
                return focused
    return _extract_text(raw)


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


def _fetch_ddg_results(query: str, limit: int, freshness: str) -> list[tuple[str, str, str]]:
    params = {"q": query, "kl": "id-id"}
    if freshness:
        params["df"] = freshness
    url = "https://html.duckduckgo.com/html/?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": _UA})
    with urllib.request.urlopen(req, timeout=12) as resp:
        page = resp.read(512_000).decode("utf-8", errors="replace")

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
        if len(snip) > 180:
            snip = snip[:177].rstrip() + "..."
        clean_url = _unwrap_ddg_url(href)
        if title and clean_url:
            results.append((title, clean_url, snip))
    return results


def fetch_url(url: str, max_chars: int = 3500, timeout: int = 10) -> str:
    """Fetch and extract clean readable text from a public web URL."""
    clean_url = (url or "").strip()
    ok, reason = _is_safe_public_url(clean_url)
    if not ok:
        return f"Tidak dapat membuka URL: {reason}"
    emit_tool_event("fetch_url", "Membaca halaman web...")
    cap = max(500, min(8000, int(max_chars or 3500)))
    tout = max(3, min(15, int(timeout or 10)))
    req = urllib.request.Request(clean_url, headers={"User-Agent": _UA})
    try:
        with urllib.request.urlopen(req, timeout=tout) as resp:
            raw = resp.read(512_000).decode("utf-8", errors="replace")
            ctype = (resp.headers.get("Content-Type") or "").lower()
    except Exception as exc:
        return f"Gagal membuka URL '{clean_url}': {exc}"

    text = _clean_html(raw) if "html" in ctype or "<html" in raw[:500].lower() else raw.strip()
    text = _strip_boilerplate(text)
    if len(text) > cap:
        text = text[:cap].rstrip() + "\n...(dipotong)"
    return f"Isi dari {clean_url}:\n\n{text}" if text else f"Halaman {clean_url} tidak berisi teks yang terbaca."


def web_search(query: str, max_results: int = 5) -> str:
    """Search the web via DuckDuckGo and automatically read top results with fetch_url."""
    q = (query or "").strip()
    if not q:
        return "Kata kunci pencarian tidak boleh kosong."
    limit = max(1, min(8, int(max_results or 5)))
    freshness = _infer_ddg_freshness(q)
    emit_tool_event("web_search", f'Mencari di web: "{q[:36]}"...')
    try:
        results = _fetch_ddg_results(q, limit=limit, freshness=freshness)
        if not results and freshness:
            freshness = ""
            results = _fetch_ddg_results(q, limit=limit, freshness="")
    except Exception as exc:
        return f"Pencarian web gagal (cek koneksi internet): {exc}"

    if not results:
        return f"Tidak ditemukan hasil pencarian untuk: {q}"

    lines = [f"Hasil '{q}':"]
    for idx, (title, link, snip) in enumerate(results, 1):
        entry = f"{idx}. {title} — {link}"
        if snip:
            entry += f"\n   {snip}"
        lines.append(entry)

    fetch_cap = 2
    max_attempts = 5
    attempts = 0
    fetched_blocks: list[str] = []
    for title, link, _ in results:
        if len(fetched_blocks) >= fetch_cap or attempts >= max_attempts:
            break
        if _should_skip_auto_fetch(link):
            continue
        ok, _ = _is_safe_public_url(link)
        if not ok:
            continue
        attempts += 1
        body = fetch_url(link, max_chars=4500, timeout=6)
        if not body.startswith("Isi dari "):
            continue
        prefix = f"Isi dari {link}:\n\n"
        raw_text = body[len(prefix) :] if body.startswith(prefix) else body
        excerpt = _select_relevant_excerpt(raw_text, q, max_chars=1100)
        if len(excerpt) < 120:
            continue
        fetched_blocks.append(f"[{title}]\nIsi dari {link}:\n\n{excerpt}")

    if fetched_blocks:
        lines.append("\nIsi halaman teratas:")
        lines.extend(fetched_blocks)
    else:
        lines.append("\nCatatan: isi halaman teratas gagal dibaca otomatis; coba panggil fetch_url ke URL lain di daftar.")

    return "\n".join(lines)
