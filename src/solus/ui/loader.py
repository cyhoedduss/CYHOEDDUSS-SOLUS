"""60 FPS Pure-Star RGB Wave loader inspired by CYHOEDDUSS-MNEMOS v2.3.4."""

from __future__ import annotations

import contextlib
import math
import os
import random
import shutil
import textwrap
import sys
import threading
import time
from typing import Iterator, TextIO

STAR_COUNT = 11
STAR_CHAR = "✦"
DIM_RGB = (42, 32, 14)
GOLD_RGB = (255, 215, 0)
BRIGHT_RGB = (255, 242, 185)
SIGMA2 = 4.2
FRAME_INTERVAL = 0.066


def _lerp(a: int, b: int, t: float) -> int:
    return int(round(a + (b - a) * t))


def _rgb_stop(intensity: float) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, intensity))
    if t < 0.65:
        u = t / 0.65
        return (
            _lerp(DIM_RGB[0], GOLD_RGB[0], u),
            _lerp(DIM_RGB[1], GOLD_RGB[1], u),
            _lerp(DIM_RGB[2], GOLD_RGB[2], u),
        )
    u = (t - 0.65) / 0.35
    return (
        _lerp(GOLD_RGB[0], BRIGHT_RGB[0], u),
        _lerp(GOLD_RGB[1], BRIGHT_RGB[1], u),
        _lerp(GOLD_RGB[2], BRIGHT_RGB[2], u),
    )


def _ease_in_out_cubic(x: float) -> float:
    if x < 0.5:
        return 4.0 * x * x * x
    return 1.0 - ((-2.0 * x + 2.0) ** 3) / 2.0


def render_star_wave_frame(phase: float) -> str:
    """Return one ANSI Truecolor frame of 11 fixed stars with a Gaussian gold wave."""
    p = phase % 2.0
    pos = _ease_in_out_cubic(p if p <= 1.0 else 2.0 - p) * (STAR_COUNT - 1)
    parts: list[str] = []
    for i in range(STAR_COUNT):
        dist = i - pos
        intensity = math.exp(-(dist * dist) / SIGMA2)
        r, g, b = _rgb_stop(intensity)
        parts.append(f"\033[38;2;{r};{g};{b}m{STAR_CHAR}")
    return " ".join(parts) + "\033[0m"


def play_star_wave_loader(
    label: str = "Memuat SOLUS",
    stop_event: threading.Event | None = None,
    *,
    duration: float | None = None,
    stream: TextIO | None = None,
) -> None:
    """Play the centered 15 FPS Pure-Star RGB Wave loader (safe on non-TTY)."""
    out = stream or sys.stdout
    is_tty = bool(getattr(out, "isatty", lambda: False)())
    if not is_tty:
        if label:
            out.write(f"{label}...\n")
            out.flush()
        return

    cols, _ = _get_term_size(out, (80, 24))
    start = time.monotonic()
    out.write("\033[?25l")
    out.flush()
    try:
        while True:
            elapsed = time.monotonic() - start
            if stop_event is not None and stop_event.is_set():
                break
            if duration is not None and elapsed >= duration:
                break
            wave = render_star_wave_frame(elapsed * 1.15)
            vis_len = STAR_COUNT * 2 - 1
            pad = max(0, (cols - vis_len) // 2)
            suffix = f"  \033[38;5;220m{label}\033[0m" if label else ""
            out.write(f"\r\033[2K{' ' * max(0, pad - (len(label) // 2 if label else 0))}{wave}{suffix}")
            out.flush()
            time.sleep(FRAME_INTERVAL)
    finally:
        out.write("\r\033[2K\033[?25h")
        out.flush()


@contextlib.contextmanager
def silence_native_stdio() -> Iterator[TextIO]:
    """Redirect OS fd 1/2 to /dev/null (silencing litert_lm C++ logs) and yield real stdout."""
    if not bool(getattr(sys.stdout, "isatty", lambda: False)()):
        yield sys.stdout
        return
    saved_fd1 = os.dup(1)
    saved_fd2 = os.dup(2)
    devnull = os.open(os.devnull, os.O_WRONLY)
    real_out = os.fdopen(saved_fd1, "w", encoding="utf-8", errors="replace", closefd=False)
    os.dup2(devnull, 1)
    os.dup2(devnull, 2)
    try:
        yield real_out
    finally:
        try:
            real_out.flush()
        except Exception:
            pass
        os.dup2(saved_fd1, 1)
        os.dup2(saved_fd2, 2)
        os.close(devnull)
        os.close(saved_fd2)
        real_out.close()
        os.close(saved_fd1)

LOADING_TIPS: tuple[str, ...] = (
    "CYHOEDDUSS-SOLUS berjalan lokal di Termux tanpa mengirim percakapan ke cloud.",
    "Gunakan /model <num|name> untuk berganti model .litertlm langsung dari chat.",
    "Ketik /delete <num|all> untuk merapikan atau menghapus sesi obrolan lama.",
    "SOLUS memakai mesin LiteRT-LM GPU-first dengan cache disk agar muat lebih cepat.",
    "MNEMOS View menampilkan antarmuka AMOLED #000000 tanpa address bar browser.",
    "Tekan Tab setelah mengetik / untuk melihat autocomplete perintah terminal.",
    "Data lokal SOLUS tersimpan rapi di ~/SOLUS/data/ (solus.db + runtime.json).",
    "Model dilepas otomatis dari RAM jika menganggur 10 menit, dan aktif lagi saat diminta.",
    "Gunakan /tool on|off atau /vision on|off sesuai kebutuhan kecepatan dan RAM.",
    "Ekosistem CYHOEDDUSS: MNEMOS, SOLUS, dan MNEMOS View tetap ringan & terpisah.",
)


def _get_term_size(out: TextIO, fallback: tuple[int, int] = (48, 24)) -> tuple[int, int]:
    """Read terminal size from real TTY fd (not fd 1 redirected to /dev/null)."""
    for src in (out, sys.stdin, sys.__stdout__):
        if src is None:
            continue
        try:
            sz = os.get_terminal_size(src.fileno())
            if sz.columns > 0 and sz.lines > 0:
                return sz.columns, sz.lines
        except Exception:
            continue
    sz = shutil.get_terminal_size(fallback)
    return sz.columns, sz.lines


def _center_ansi_line(visible: str, styled: str, cols: int) -> str:
    pad = max(0, (cols - len(visible)) // 2)
    return (" " * pad) + styled


def play_model_loading_screen(
    app: object,
    stop_event: threading.Event,
    *,
    stream: TextIO | None = None,
    tip_interval: float = 5.0,
    done_pause: float = 0.35,
) -> None:
    """Centered Star Wave v2 with live model meta & random CYHOEDDUSS/SOLUS tips (rotates every 5s)."""
    out = stream or sys.stdout
    is_tty = bool(getattr(out, "isatty", lambda: False)())
    settings = app.settings  # type: ignore[attr-defined]
    model_name = os.path.splitext(os.path.basename(settings.model_path or ""))[0].strip()
    if not model_name:
        try:
            st = app.engine.status()  # type: ignore[attr-defined]
            model_name = (st.model or "model").strip()
        except Exception:
            model_name = "model"
    if model_name.endswith(".litertlm"):
        model_name = model_name[: -len(".litertlm")]
    backend = str(settings.backend or "gpu").upper()
    ctx = int(getattr(settings, "max_num_tokens", 4096) or 4096)
    cache = str(getattr(settings, "cache", "disk") or "disk")
    if not is_tty:
        out.write(f"Loading {model_name} ({backend}, {ctx} ctx)...\n")
        out.flush()
        stop_event.wait()
        return

    tips = list(LOADING_TIPS)
    random.shuffle(tips)
    vis_wave_len = STAR_COUNT * 2 - 1
    interval = 0.033
    start = time.monotonic()

    def _draw_block(elapsed: float, *, ready: bool = False) -> None:
        cols, rows = _get_term_size(out, (48, 24))
        max_tip_w = max(24, min(46, cols - 4))
        tip_idx = int(elapsed // max(1.0, tip_interval)) % len(tips)
        tip_lines = textwrap.wrap(tips[tip_idx], width=max_tip_w)[:3]
        block_h = 7 + len(tip_lines)
        top_pad = max(1, (rows - block_h) // 2)
        wave = render_star_wave_frame(elapsed * 1.15)
        wave_pad = max(0, (cols - vis_wave_len) // 2)
        title_txt = "CYHOEDDUSS-SOLUS"
        if ready:
            status_vis = "✓ Model ready"
            status_styled = f"\033[1;38;5;114m{status_vis}\033[0m"
        else:
            status_vis = f"Loading {model_name}"
            if len(status_vis) > cols - 2:
                status_vis = status_vis[: cols - 5] + "..."
            status_styled = f"\033[38;5;252m{status_vis}\033[0m"
        meta_vis = f"{backend} · {ctx} ctx · {cache} · {elapsed:.1f}s"
        meta_styled = f"\033[38;5;244m{meta_vis}\033[0m"

        lines = [
            _center_ansi_line(title_txt, f"\033[1;38;5;220m{title_txt}\033[0m", cols),
            "",
            (" " * wave_pad) + wave,
            "",
            _center_ansi_line(status_vis, status_styled, cols),
            _center_ansi_line(meta_vis, meta_styled, cols),
            "",
        ]
        for tl in tip_lines:
            lines.append(_center_ansi_line(tl, f"\033[3;38;5;245m{tl}\033[0m", cols))
        buf = ["\033[H\033[J", "\n" * top_pad]
        buf.append("\n".join(f"\033[2K{ln}" for ln in lines))
        out.write("".join(buf))
        out.flush()

    out.write("\033[?25l")
    out.flush()
    try:
        while not stop_event.is_set():
            elapsed = time.monotonic() - start
            _draw_block(elapsed, ready=False)
            time.sleep(interval)
        _draw_block(time.monotonic() - start, ready=True)
        if done_pause > 0:
            time.sleep(done_pause)
    finally:
        out.write("\033[?25h")
        out.flush()
