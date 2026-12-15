# CYHOEDDUSS-SOLUS

Asisten AI pribadi **100% offline & local-first** untuk perangkat seluler (Android Termux), dirancang untuk model GGUF ringan (`Qwen3-1.7B-Q4_K_M.gguf` default) melalui `llama.cpp` (`llama-server`).

## Fitur Utama
- **Runtime Lokal (`src/solus/runtime/`)**: Pengelola siklus hidup `llama-server` (`q8_0` KV cache, `--jinja`, auto-shutdown) dan klien streaming SSE (`httpx`) dengan metrik `tok/s`.
- **Konteks & Memori (`src/solus/session/`, `src/solus/memory/`)**: `SessionCompass` untuk kesinambungan topik, `ContextBuilder` 3-lapis untuk *prefix caching*, serta `MemoryStore` (SQLite FTS5 + riwayat obrolan terenkripsi Fernet).
- **Daily Tools (`src/solus/tools/daily.py`)**: Alat harian ringan (`note_list`, `reminder`, `quick_calc`, `memory_recall`) dengan injeksi dinamis sesuai niat pesan.
- **Web UI Amber-Gold (`src/solus/web/server.py`)**: Tampilan responsif adaptasi CYHOEDDUSS-MNEMOS, auto-buka browser saat `solus` dijalankan, tombol **Fullscreen** (`⛶`/`🗗`), manajemen sesi (buat, ganti nama, hapus), serta tombol **Keluar** yang mematikan server dan membebaskan RAM secara bersih.

## Menjalankan & Menguji
- Jalankan Web UI (otomatis menyalakan `llama-server` & membuka browser): `solus`
- Jalankan mode terminal (CLI): `solus --cli`
- Jalankan unit test: `python3 -m unittest discover -s tests -v`
