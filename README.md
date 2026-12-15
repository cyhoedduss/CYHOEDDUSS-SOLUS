# CYHOEDDUSS-SOLUS

Asisten AI pribadi **100% offline & local-first** untuk perangkat seluler (Android Termux), dirancang untuk model GGUF ringan (`Qwen3-1.7B-Q4_K_M.gguf` default) melalui `llama.cpp` (`llama-server`).

## Fitur Utama
- **Runtime Lokal (`src/solus/runtime/`)**: Pengelola siklus hidup `llama-server` (`q8_0` KV cache, `--jinja`, auto-shutdown) dan klien streaming SSE (`httpx`) dengan metrik `tok/s`.
- **Konteks & Memori (`src/solus/session/`, `src/solus/memory/`)**: `SessionCompass` untuk kesinambungan topik, `ContextBuilder` 3-lapis untuk *prefix caching*, serta `MemoryStore` (SQLite FTS5 + riwayat obrolan terenkripsi Fernet + deduplikasi).
- **Daily Tools (`src/solus/tools/daily.py`)**: Alat harian ringan (`note_list`, `reminder`, `quick_calc`, `memory_recall`) dengan eksekusi instan, auto-split `due_at` pengingat, dan dukungan operator `x`, `×`, `÷`.
- **Mode Jaringan Server/Client (`src/solus/runtime/network.py`)**: Hubungkan HP luar (Client) ke HP rumah (Server) via Tailscale *userspace* atau LAN dengan PIN 6 digit; model lokal di HP Client otomatis dimatikan untuk menghemat RAM. Lihat [Panduan Mode Server & Client](docs/REMOTE_SERVER_GUIDE.md).
- **Web UI Amber-Gold (`src/solus/web/server.py`)**: Tampilan responsif adaptasi CYHOEDDUSS-MNEMOS, auto-buka browser saat `solus` dijalankan, tombol **Fullscreen** (`⛶`/`🗗`), tab **Memori** & **Harian** (edit `✎`, hapus `🗑`, dan **Rapikan**), manajemen sesi, serta tombol **Keluar** yang mematikan server secara bersih.

## Instalasi di Android Termux

> **Prasyarat:** Gunakan **Termux versi F-Droid** (Android 10+, ruang kosong minimal ~3 GB untuk build `llama.cpp` dan model `Qwen3-1.7B-Q4_K_M.gguf` ~1.1 GB).

### 1. Instalasi Otomatis (Direkomendasikan)

Karena repositori berstatus **private**, gunakan GitHub CLI (`gh`) untuk mengunduh installer dari release `v0.1.0`:
```bash
pkg update -y && pkg install -y gh
gh auth login
gh release download v0.1.0 -R cyhoedduss/CYHOEDDUSS-SOLUS -p installer-solus.sh
bash installer-solus.sh
```

Skrip `installer-solus.sh` akan otomatis menginstal dependensi Termux (`python`, `git`, `cmake`, `ninja`, `clang`), mengompilasi `llama-server` dari `llama.cpp`, mengunduh model starter `Qwen3-1.7B-Q4_K_M.gguf` ke `~/SOLUS/models/`, serta memasang paket `cyhoedduss-solus`.

### 2. Instalasi Manual
```bash
pkg update -y && pkg install -y python git cmake ninja clang
git clone https://github.com/cyhoedduss/CYHOEDDUSS-SOLUS.git ~/SOLUS
cd ~/SOLUS
pip install -e .
```
Setelah itu, kompilasi `llama-server` dari `[https://github.com/ggml-org/llama.cpp.git](https://github.com/ggml-org/llama.cpp.git)` dan letakkan file `.gguf` ke `~/SOLUS/models/`.

## Menjalankan & Menguji
- Jalankan Web UI (otomatis menyalakan `llama-server` & membuka browser di `[http://127.0.0.1:8765](http://127.0.0.1:8765)`):
  ```bash
  solus
  ```
- Jalankan mode terminal (CLI):
  ```bash
  solus --cli
  ```
- Jalankan unit test:
  ```bash
  python3 -m unittest discover -s tests -v
  ```

## Mode Server & Client Jarak Jauh

Ingin menjalankan model di HP rumah dan mengaksesnya dari luar rumah lewat HP lain? Baca panduan lengkapnya di [docs/REMOTE_SERVER_GUIDE.md](docs/REMOTE_SERVER_GUIDE.md).
