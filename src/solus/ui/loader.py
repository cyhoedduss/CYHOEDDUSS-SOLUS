"""60 FPS Pure-Star RGB Wave loader inspired by CYHOEDDUSS-MNEMOS v2.3.4."""

from __future__ import annotations

import contextlib
import math
import os
import shutil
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

    cols = shutil.get_terminal_size((80, 24)).columns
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
