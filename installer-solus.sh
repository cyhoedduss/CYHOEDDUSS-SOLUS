#!/usr/bin/env bash
set -euo pipefail

REPO_URL="https://github.com/cyhoedduss/CYHOEDDUSS-SOLUS.git"
SOLUS_DIR="$HOME/SOLUS"

echo "=== CYHOEDDUSS-SOLUS v2 Installer (Termux) ==="

echo "[1/5] Memasang paket dasar Termux..."
pkg update -y
pkg install git python python-numpy -y

echo "[2/5] Memastikan izin penyimpanan (/sdcard/Download)..."
if [ ! -d "$HOME/storage/downloads" ]; then
  termux-setup-storage || true
fi

echo "[3/5] Menyiapkan repo di $SOLUS_DIR..."
if [ -d "$SOLUS_DIR/.git" ]; then
  git -C "$SOLUS_DIR" pull --ff-only origin main
else
  if [ -d "$SOLUS_DIR" ]; then
    BACKUP="$HOME/SOLUS_backup_$(date +%Y%m%d_%H%M%S)"
    echo "Folder $SOLUS_DIR non-git ditemukan, memindahkan ke $BACKUP..."
    mv "$SOLUS_DIR" "$BACKUP"
  fi
  git clone --depth 1 "$REPO_URL" "$SOLUS_DIR"
fi

mkdir -p "$SOLUS_DIR/models" "$SOLUS_DIR/data"

echo "[4/5] Memasang LiteRT-LM di Python sistem Termux..."
python3 -m pip install --upgrade litert-lm

echo "[5/5] Memasang CYHOEDDUSS-SOLUS..."
python3 -m pip install --no-build-isolation --no-deps -e "$SOLUS_DIR"

echo ""
echo "Selesai! Jalankan SOLUS dengan perintah:"
echo "  solus"
echo "Catatan: letakkan file .litertlm di ~/SOLUS/models atau /sdcard/Download"
