# CYHOEDDUSS-SOLUS v2.0

Asisten AI offline & lokal-pertama untuk Android Termux, dirancang ulang dari nol dengan arsitektur modular dan fokus utama pada model **`.litertlm`** (`LiteRT-LM` GPU-first).

## Fitur Utama
- **Arsitektur Engine Fleksibel (`BaseEngine`)**:
  - `LiteRTEngine`: memakai `litert_lm.Engine` bawaan Android ARM64 secara langsung (default `backend=gpu`, `cache=disk` di Helio G99 / Mali-G57).
  - `OpenAIEngine`: adapter `/v1/chat/completions` untuk `litert-lm serve`, server SOLUS lain, atau backend OpenAI-compatible apa pun di LAN.
- **Auto-Discovery Model `.litertlm`**: memindai `~/SOLUS/models` dan `/sdcard/Download` otomatis tanpa perlu menyalin file 2.5 GB.
- **Memori Lokal (SQLite + FTS5)**: sesi chat dan memori jangka panjang dengan pencarian FTS5.
- **Web UI Obsidian-Gold Terpisah**: `index.html`, `style.css`, dan `app.js` terpisah dari Python server, lengkap dengan 5 tab (`Sesi`, `Memori`, `Persona`, `Model`, `Jaringan`).
- **Persona Standar Bahasa Indonesia**: natural, ramah, langsung ke inti, dan dapat diedit dari tab `Persona`.

## Instalasi di Termux
Pastikan `python-numpy` dan `litert-lm` sudah terpasang di Python sistem Termux:

```bash
pkg install python-numpy -y
python3 -m pip install litert-lm
```

Lalu jalankan SOLUS langsung dengan Python sistem (atau venv `--system-site-packages`):

```bash
cd ~/SOLUS
python3 -m pip install --no-build-isolation --no-deps -e .
solus
```

Opsi CLI:
- `solus --host 127.0.0.1 --port 8765`
- `solus --no-browser`
- `solus --cli` (mode terminal interaktif)

## Menjalankan Unit Test
```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```
