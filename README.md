# CYHOEDDUSS-SOLUS v2.4.2

Asisten AI offline & lokal-pertama untuk Android Termux, dirancang modular dengan fokus utama pada model **`.litertlm`** (`LiteRT-LM` GPU-first) yang ringan di ponsel tanpa mengorbankan animasi maupun 60 FPS.

## Fitur Utama
- **Arsitektur Engine Fleksibel (`BaseEngine`)**:
  - `LiteRTEngine`: memakai `litert_lm.Engine` bawaan Android ARM64 secara langsung (`backend=gpu`, `cache=disk` di Helio G99 / Mali-G57), lengkap dengan reuse objek percakapan (`_active_conv`), batas karakter dinamis berbasis `max_num_tokens`/`max_tokens`, dan pembatalan native `conversation.cancel_process()`.
  - `OpenAIEngine`: adapter `/v1/chat/completions` untuk `litert-lm serve`, server SOLUS lain, atau backend OpenAI-compatible di LAN.
- **Auto-Discovery Model `.litertlm`**: memindai `/sdcard/Download/cyhoedduss-solus/` (dengan cache 15 detik) otomatis tanpa perlu menyalin file model.
- **3 Antarmuka Terintegrasi**:
  - **Web UI Obsidian-Gold**: 5 tab (`Sesi`, `Memori`, `Persona`, `Model`, `Jaringan`), peluncur default Webview Kiosk F-Droid (`uk.nktnet.webviewkiosk`) dengan fallback otomatis, pagination 35 pesan + **Muat pesan lebih lama**, dan incremental Markdown render 60 FPS.
  - **Hermes Classic CLI (`solus --curses`)**: antarmuka `prompt_toolkit` dengan live streaming & scrollback progresif (fallback `curses_ui.py`).
  - **Plain UI (`solus --cli`)**: terminal ringan dengan riwayat sesi dan perintah `/back` untuk kembali ke menu utama.
- **Hemat RAM & Respons Cepat (Default)**: toggle **Vision** dan **Tool Calling** default **`OFF`**, dapat diubah lewat Web UI Settings, Menu Utama & Settings (`11`, `12`), atau CLI (`/vision [on|off]`, `/tool [on|off]`, `/status`).
- **Memori Lokal (SQLite + FTS5)**: mode `WAL` + `synchronous=NORMAL` + `temp_store=MEMORY` untuk sesi chat dan memori jangka panjang.
- **Persona Standar Bahasa Indonesia**: natural, ramah, langsung ke inti, dan dapat diedit dari tab `Persona` atau `/persona`.

## Instalasi di Termux
Pastikan dependensi sudah terpasang di Python sistem Termux:

```bash
pkg install python-numpy -y
python3 -m pip install litert-lm prompt_toolkit
```

Lalu pasang dan jalankan SOLUS:

```bash
cd ~/SOLUS
python3 -m pip install --no-build-isolation --no-deps -e .
solus
```

Opsi CLI:
- `solus --host 127.0.0.1 --port 8765`
- `solus --no-browser`
- `solus --curses` (Hermes Classic CLI)
- `solus --cli` (Plain UI)

## Menjalankan Unit Test
```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```
