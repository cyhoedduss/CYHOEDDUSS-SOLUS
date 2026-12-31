"""Web search (DuckDuckGo HTML, no API key) with auto fetch_url enrichment for SOLUS."""

from __future__ import annotations

import html
import ipaddress
import json
import re
import time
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

_CLIMATE_DOMAINS = ("climate-data.org", "weatherspark.com", "weather-atlas.com", "climatestotravel.com")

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
    r"\b(hari ini|sekarang|malam ini|pagi ini|siang ini|sore ini|tadi|breaking)\b",
    re.I,
)
_FRESH_WEEK_RE = re.compile(
    r"\b(terbaru|terkini|update|rilis|minggu ini|pekan ini|seminggu terakhir|7 hari terakhir)\b",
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
    """Validasi URL http/https publik berbasis literal IP/host (aman terhadap DNS/VPN Android)."""
    parsed = urllib.parse.urlparse((url or "").strip())
    if parsed.scheme not in ("http", "https"):
        return False, "Hanya URL http/https yang diizinkan."
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        return False, "Host URL kosong."
    if host in ("localhost", "127.0.0.1", "0.0.0.0", "::1") or host.endswith((".localhost", ".local")):
        return False, "Akses ke alamat lokal/privat diblokir."
    try:
        ip = ipaddress.ip_address(host)
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
            or ip.is_unspecified
        ):
            return False, "Akses ke IP privat/lokal diblokir."
    except ValueError:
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


def _freshness_chain(initial: str) -> list[str]:
    if initial == "d":
        return ["d", "w", ""]
    if initial == "w":
        return ["w", "m", ""]
    if initial == "m":
        return ["m", ""]
    return [""]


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



def _extract_structured_summary(raw_html: str) -> str:
    """Ekstrak ringkasan dari meta description/og:description dan JSON-LD (berguna untuk situs JS)."""
    parts: list[str] = []
    seen: set[str] = set()

    def _add(val: str) -> None:
        clean = re.sub(r"\s+", " ", html.unescape(str(val or ""))).strip()
        if len(clean) < 15 or clean.lower() in seen:
            return
        seen.add(clean.lower())
        parts.append(clean[:320])

    for pat in (
        r'<meta[^>]+(?:name=["\']description["\']|property=["\']og:description["\'])[^>]+content=["\']([^"\']+)["\']',
        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:name=["\']description["\']|property=["\']og:description["\'])',
    ):
        for m in re.findall(pat, raw_html, flags=re.I):
            _add(m)

    for blob in re.findall(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', raw_html, flags=re.S | re.I)[:4]:
        try:
            data = json.loads(blob.strip())
        except Exception:
            continue
        items = data if isinstance(data, list) else [data]
        for obj in items:
            if not isinstance(obj, dict):
                continue
            graph = obj.get("@graph")
            sub = graph if isinstance(graph, list) else [obj]
            for node in sub[:5]:
                if not isinstance(node, dict):
                    continue
                bits: list[str] = []
                for k in ("headline", "name", "datePublished", "dateModified", "description"):
                    v = node.get(k)
                    if isinstance(v, str) and v.strip():
                        bits.append(v.strip()[:200])
                if bits:
                    _add(" — ".join(bits))
    if not parts:
        return ""
    return "Ringkasan metadata:\n" + "\n".join(f"- {p}" for p in parts[:4])


def _extract_links(raw_html: str, base_url: str, max_links: int = 8) -> list[tuple[str, str]]:
    """Ekstrak tautan detail penting dari HTML agar model bisa lanjut membuka halaman spesifik."""
    scope = raw_html
    for pat in (r"<main\b[^>]*>(.*?)</main>", r"<article\b[^>]*>(.*?)</article>"):
        m = re.search(pat, raw_html, flags=re.S | re.I)
        if m and len(m.group(1)) >= 200:
            scope = m.group(1)
            break
    links: list[tuple[str, str]] = []
    seen_urls: set[str] = {base_url.rstrip("/")}
    for href, inner in re.findall(r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', scope, flags=re.S | re.I):
        href = html.unescape(href).strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        label = re.sub(r"<[^>]+>", " ", inner)
        label = re.sub(r"\s+", " ", html.unescape(label)).strip()
        if len(label) < 4 or len(label) > 90:
            continue
        if _BOILERPLATE_RE.search(label):
            continue
        full = urllib.parse.urljoin(base_url, href)
        parsed = urllib.parse.urlparse(full)
        if parsed.scheme not in ("http", "https") or _should_skip_auto_fetch(full):
            continue
        key = full.rstrip("/")
        if key in seen_urls:
            continue
        seen_urls.add(key)
        links.append((label, full))
        if len(links) >= max_links:
            break
    return links


_JS_PLACEHOLDER_RE = re.compile(
    r"(memuat\s+data|sedang\s+memuat|loading\s*\.{2,}|enable\s+javascript|please\s+enable\s+javascript|"
    r"javascript\s+is\s+required|mohon\s+tunggu|noscript)",
    re.I,
)
_MNEMOS_VIEW_RENDER_URL = "http://127.0.0.1:8788/fetch"
_CHROMIUM_ERROR_RE = re.compile(
    r"(halaman\s+web\s+tidak\s+tersedia|webpage\s+not\s+available|"
    r"err_name_not_resolved|err_connection_|err_internet_disconnected|"
    r"err_timed_out|err_ssl_|net::err_)",
    re.I,
)


def _looks_chromium_error(text: str) -> bool:
    return bool(_CHROMIUM_ERROR_RE.search((text or "")[:600]))


def _looks_js_placeholder(text: str) -> bool:
    """Deteksi apakah hasil HTML mentah tampak seperti kerangka JS/SPA atau daftar menu tanpa data."""
    clean = (text or "").strip()
    if len(clean) < 180:
        return True
    if _JS_PLACEHOLDER_RE.search(clean):
        return True
    # Halaman menu/indeks SPA pendek tanpa angka/data fakta (mis. hanya daftar kecamatan BMKG)
    if len(clean) < 900 and not re.search(r"\d", clean):
        return True
    return False


def _fetch_via_mnemos_view(url: str, timeout: int = 13) -> str:
    """Minta teks hasil render JS dari MNEMOS View lokal (127.0.0.1:8788). Gagal senyap bila tidak aktif."""
    try:
        endpoint = _MNEMOS_VIEW_RENDER_URL + "?" + urllib.parse.urlencode({"url": url})
        req = urllib.request.Request(endpoint, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read(256_000).decode("utf-8", errors="replace"))
        if payload.get("ok") and isinstance(payload.get("text"), str):
            cleaned = _strip_boilerplate(payload["text"])
            if _looks_chromium_error(cleaned):
                return ""
            return cleaned
    except Exception:
        return ""
    return ""


def _fetch_url_impl(
    url: str,
    max_chars: int = 3500,
    timeout: int = 10,
    *,
    allow_js_fallback: bool = True,
) -> tuple[str, bool]:
    """Ambil dan ekstrak teks bersih dari URL web publik beserta flag apakah fallback JS dipakai."""
    clean_url = (url or "").strip()
    ok, reason = _is_safe_public_url(clean_url)
    if not ok:
        return f"Tidak dapat membuka URL: {reason}", False
    emit_tool_event("fetch_url", "Membaca halaman web...")
    cap = max(500, min(8000, int(max_chars or 3500)))
    tout = max(3, min(15, int(timeout or 10)))
    req = urllib.request.Request(clean_url, headers={"User-Agent": _UA})
    try:
        with urllib.request.urlopen(req, timeout=tout) as resp:
            raw = resp.read(512_000).decode("utf-8", errors="replace")
            ctype = (resp.headers.get("Content-Type") or "").lower()
    except Exception as exc:
        return f"Gagal membuka URL '{clean_url}': {exc}", False

    is_html = "html" in ctype or "<html" in raw[:500].lower()
    text = _clean_html(raw) if is_html else raw.strip()
    text = _strip_boilerplate(text)
    used_js = False
    if allow_js_fallback and is_html and _looks_js_placeholder(text):
        used_js = True
        rendered = _fetch_via_mnemos_view(clean_url)
        if rendered and (len(rendered) > len(text) or not _looks_js_placeholder(rendered)):
            text = rendered
    meta_summary = _extract_structured_summary(raw) if is_html else ""
    links = _extract_links(raw, clean_url, max_links=8) if is_html else []
    blocks: list[str] = []
    if meta_summary:
        blocks.append(meta_summary)
    if text:
        blocks.append(text)
    body = "\n\n".join(blocks).strip()
    if len(body) > cap:
        body = body[:cap].rstrip() + "\n...(dipotong)"
    if links:
        link_lines = "\n".join(f"- {label}: {url}" for label, url in links)
        body = f"{body}\n\nTautan terkait di halaman:\n{link_lines}" if body else f"Tautan terkait di halaman:\n{link_lines}"
    result = f"Isi dari {clean_url}:\n\n{body}" if body else f"Halaman {clean_url} tidak berisi teks yang terbaca."
    return result, used_js


def fetch_url(url: str, max_chars: int = 3500, timeout: int = 10, *, allow_js_fallback: bool = True) -> str:
    """Ambil dan ekstrak teks bersih dari URL web publik."""
    result, _used_js = _fetch_url_impl(
        url,
        max_chars=max_chars,
        timeout=timeout,
        allow_js_fallback=allow_js_fallback,
    )
    return result


def web_search(query: str, max_results: int = 5) -> str:
    """Cari info terkini di web lewat DuckDuckGo dan otomatis baca halaman teratas."""
    q = (query or "").strip()
    if not q:
        return "Kata kunci pencarian tidak boleh kosong."
    limit = max(1, min(8, int(max_results or 5)))
    freshness = _infer_ddg_freshness(q)
    is_weather = "cuaca" in q.lower()
    emit_tool_event("web_search", f'Mencari di web: "{q[:36]}"...')
    results: list[tuple[str, str, str]] = []
    try:
        for df in _freshness_chain(freshness):
            cand = _fetch_ddg_results(q, limit=limit, freshness=df)
            if is_weather:  # halaman iklim bukan prakiraan
                cand = [r for r in cand if not any(d in r[1] for d in _CLIMATE_DOMAINS)]
            if cand:
                results = cand
                break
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
    js_used = 0
    deadline = time.monotonic() + 14.0
    fetched_blocks: list[str] = []
    for title, link, _ in results:
        if len(fetched_blocks) >= fetch_cap or attempts >= max_attempts:
            break
        if time.monotonic() >= deadline and fetched_blocks:
            break
        remaining = max(3, min(6, int(deadline - time.monotonic())))
        if _should_skip_auto_fetch(link):
            continue
        ok, _ = _is_safe_public_url(link)
        if not ok:
            continue
        attempts += 1
        allow_js = js_used < 1
        body, used_js = _fetch_url_impl(link, max_chars=4500, timeout=remaining, allow_js_fallback=allow_js)
        if used_js:
            js_used += 1
        if not body.startswith("Isi dari "):
            continue
        prefix = f"Isi dari {link}:\n\n"
        raw_text = body[len(prefix) :] if body.startswith(prefix) else body
        excerpt = _select_relevant_excerpt(raw_text, q, max_chars=1300)
        if len(excerpt) < 120:
            continue
        fetched_blocks.append(f"[{title}]\nIsi dari {link}:\n\n{excerpt}")

    if fetched_blocks:
        lines.append("\nIsi halaman teratas:")
        lines.extend(fetched_blocks)
    else:
        lines.append("\nCatatan: isi halaman teratas gagal dibaca otomatis; coba panggil fetch_url ke URL lain di daftar.")

    return "\n".join(lines)
