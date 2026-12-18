#!/usr/bin/env bash
set -euo pipefail

SOLUS_DIR="$HOME/SOLUS"
BACKUP_DIR="$HOME/SOLUS_backup_data_$(date +%Y%m%d_%H%M%S)"

echo "=== CYHOEDDUSS-SOLUS v2 Fresh Setup ==="

if [ -d "$SOLUS_DIR" ]; then
  if [ -d "$SOLUS_DIR/data" ]; then
    echo "Membackup data lama ke $BACKUP_DIR..."
    cp -r "$SOLUS_DIR/data" "$BACKUP_DIR"
  fi
  echo "Menghapus direktori SOLUS lama..."
  rm -rf "$SOLUS_DIR"
fi

echo "Membuat direktori baru $SOLUS_DIR..."
mkdir -p "$SOLUS_DIR/models" "$SOLUS_DIR/data"

echo "Memasang dependensi LiteRT-LM di Python sistem Termux..."
pkg install python-numpy -y
python3 -m pip install --upgrade litert-lm

echo "Selesai! Salin isi SOLUS_v2 ke $SOLUS_DIR lalu jalankan:"
echo "  cd ~/SOLUS && python3 -m pip install --no-build-isolation --no-deps -e . && solus"
