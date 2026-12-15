#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail

# ==============================================================================
# CYHOEDDUSS-SOLUS - Termux One-Shot Installer
# Offline, local-first personal AI assistant (Qwen3-1.7B + llama.cpp + Web UI)
# ==============================================================================

SOLUS_REPO="${SOLUS_REPO:-https://github.com/cyhoedduss/CYHOEDDUSS-SOLUS.git}"
SOLUS_DIR="${SOLUS_DIR:-$HOME/SOLUS}"
LLAMA_DIR="${LLAMA_DIR:-$HOME/llama.cpp}"
MODEL_NAME="Qwen3-1.7B-Q4_K_M.gguf"
MODEL_URL="https://huggingface.co/unsloth/Qwen3-1.7B-GGUF/resolve/main/${MODEL_NAME}"

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m'

log()  { printf "${GREEN}[SOLUS]${NC} %s\n" "$*"; }
warn() { printf "${YELLOW}[PERINGATAN]${NC} %s\n" "$*"; }
err()  { printf "${RED}[ERROR]${NC} %s\n" "$*" >&2; }

if ! command -v pkg >/dev/null 2>&1; then
  err "Skrip ini dirancang khusus untuk Termux di Android (perintah 'pkg' tidak ditemukan)."
  exit 1
fi

log "1/6 Memperbarui paket Termux dan memasang dependensi..."
pkg update -y
pkg install -y python python-cryptography git cmake ninja clang curl termux-tools

if ! command -v python3 >/dev/null 2>&1; then
  err "python3 gagal terpasang."
  exit 1
fi

log "2/6 Menyiapkan repositori CYHOEDDUSS-SOLUS di $SOLUS_DIR..."
if [ -d "$SOLUS_DIR/.git" ]; then
  log "Repo sudah ada, menarik pembaruan terbaru..."
  git -C "$SOLUS_DIR" pull --ff-only || warn "Gagal git pull (lanjut pakai salinan lokal)."
else
  git clone --depth 1 "$SOLUS_REPO" "$SOLUS_DIR"
fi

mkdir -p "$SOLUS_DIR/models" "$SOLUS_DIR/data"

log "3/6 Memeriksa llama-server (llama.cpp)..."
if command -v llama-server >/dev/null 2>&1; then
  log "llama-server sudah tersedia di: $(command -v llama-server)"
else
  if [ ! -d "$LLAMA_DIR/.git" ]; then
    log "Mengkloning ggml-org/llama.cpp..."
    git clone --depth 1 https://github.com/ggml-org/llama.cpp.git "$LLAMA_DIR"
  else
    log "Memperbarui llama.cpp..."
    git -C "$LLAMA_DIR" pull --ff-only || true
  fi

  JOBS="$(nproc 2>/dev/null || echo 4)"
  log "Membangun llama-server (-j$JOBS)... proses ini butuh beberapa menit."
  cmake -S "$LLAMA_DIR" -B "$LLAMA_DIR/build" -G Ninja \
    -DBUILD_SHARED_LIBS=OFF \
    -DLLAMA_CURL=OFF \
    -DLLAMA_BUILD_TESTS=OFF \
    -DLLAMA_BUILD_EXAMPLES=OFF
  cmake --build "$LLAMA_DIR/build" --target llama-server -j"$JOBS"

  BIN_PATH="$LLAMA_DIR/build/bin/llama-server"
  if [ ! -x "$BIN_PATH" ]; then
    err "Build selesai tetapi $BIN_PATH tidak ditemukan."
    exit 1
  fi
  ln -sf "$BIN_PATH" "$PREFIX/bin/llama-server"
  log "llama-server terpasang ke $PREFIX/bin/llama-server"
fi

log "4/6 Menyiapkan Python virtualenv & memasang CYHOEDDUSS-SOLUS..."
if [ ! -d "$SOLUS_DIR/.venv" ]; then
  python3 -m venv --system-site-packages "$SOLUS_DIR/.venv"
fi
"$SOLUS_DIR/.venv/bin/python" -m pip install --upgrade pip
"$SOLUS_DIR/.venv/bin/pip" install -e "$SOLUS_DIR"

cat > "$PREFIX/bin/solus" << WRAPPER
#!/data/data/com.termux/files/usr/bin/bash
exec "$SOLUS_DIR/.venv/bin/solus" "\$@"
WRAPPER
chmod +x "$PREFIX/bin/solus"

log "5/6 Menyiapkan model starter ($MODEL_NAME ~1.1 GB)..."
MODEL_PATH="$SOLUS_DIR/models/$MODEL_NAME"
if [ -f "$MODEL_PATH" ]; then
  log "Model sudah ada di $MODEL_PATH"
else
  printf "Unduh %s sekarang? [Y/n]: " "$MODEL_NAME"
  read -r ans || ans="Y"
  case "${ans:-Y}" in
    [Yy]*|"")
      log "Mengunduh $MODEL_NAME (mendukung resume jika terputus)..."
      curl -L --progress-bar -C - -o "${MODEL_PATH}.part" "$MODEL_URL"
      mv "${MODEL_PATH}.part" "$MODEL_PATH"
      log "Model tersimpan di $MODEL_PATH"
      ;;
    *)
      warn "Unduhan model dilewati. Taruh file .gguf Anda ke $SOLUS_DIR/models/ sebelum menjalankan solus."
      ;;
  esac
fi

log "6/6 Memverifikasi instalasi..."
if "$SOLUS_DIR/.venv/bin/python" -m unittest discover -s "$SOLUS_DIR/tests" -q; then
  log "Semua unit test SOLUS lulus!"
else
  warn "Sebagian test gagal; periksa log di atas."
fi

printf "\n${GREEN}Instalasi CYHOEDDUSS-SOLUS selesai!${NC}\n"
printf "Cara menjalankan:\n"
printf "  • Mode Web UI (otomatis buka browser):  solus\n"
printf "  • Mode Terminal (CLI):                  solus --cli\n"
printf "  • Lokasi model GGUF:                    %s/models/\n\n" "$SOLUS_DIR"
