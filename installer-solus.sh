#!/usr/bin/env bash
set -euo pipefail

SOLUS_DIR="$HOME/SOLUS"
MODEL_ROOT="/sdcard/Download/cyhoedduss-solus"
REPO_URL="https://github.com/cyhoedduss/CYHOEDDUSS-SOLUS.git"
DEFAULT_MODEL_NAME="gemma-4-E2B-it.litertlm"
DEFAULT_MODEL_URL="https://huggingface.co/litert-community/gemma-4-E2B-it-litert-lm/resolve/6b78abd019e61a1ca4cbe3b212d2c9ce8ff38a94/gemma-4-E2B-it.litertlm"

echo "=== CYHOEDDUSS-SOLUS Installer (Termux) ==="

echo "[1/5] Memasang paket sistem Termux..."
pkg update -y
pkg install -y git curl python python-numpy

echo "[2/5] Memeriksa akses penyimpanan..."
if [ ! -d "/sdcard/Download" ]; then
  echo "  Menjalankan termux-setup-storage..."
  termux-setup-storage || true
fi
mkdir -p "$MODEL_ROOT" "$MODEL_ROOT/uploads" "$MODEL_ROOT/outputs" 2>/dev/null || true

echo "[3/5] Mengambil source CYHOEDDUSS-SOLUS..."
if [ -d "$SOLUS_DIR/.git" ]; then
  git -C "$SOLUS_DIR" pull --ff-only origin main
else
  if [ -d "$SOLUS_DIR" ]; then
    BACKUP_DIR="$HOME/SOLUS_backup_data_$(date +%Y%m%d_%H%M%S)"
    if [ -d "$SOLUS_DIR/data" ]; then
      echo "  Membackup data lama ke $BACKUP_DIR..."
      cp -r "$SOLUS_DIR/data" "$BACKUP_DIR"
    fi
    rm -rf "$SOLUS_DIR"
  fi
  git clone --depth 1 "$REPO_URL" "$SOLUS_DIR"
fi
mkdir -p "$SOLUS_DIR/data"

echo "[4/5] Memasang dependensi Python (LiteRT-LM + prompt_toolkit + build tools)..."
python3 -m pip install --no-cache-dir --upgrade pip setuptools wheel
python3 -m pip install --no-cache-dir --upgrade litert-lm "prompt_toolkit>=3.0"

echo "[5/5] Memasang CYHOEDDUSS-SOLUS..."
python3 -m pip install --no-build-isolation --no-deps -e "$SOLUS_DIR"

echo ""
if ls "$MODEL_ROOT"/*.litertlm >/dev/null 2>&1; then
  echo "✦ Model sudah tersedia di $MODEL_ROOT:"
  ls -lh "$MODEL_ROOT"/*.litertlm
else
  echo "Model default: $DEFAULT_MODEL_NAME (~2.59 GB)"
  read -r -p "Unduh model default ke $MODEL_ROOT sekarang? [Y/n]: " ANS
  ANS="${ANS:-Y}"
  if [[ "$ANS" =~ ^[Yy]$ ]]; then
    echo "  Mengunduh $DEFAULT_MODEL_NAME (bisa dilanjutkan jika terputus)..."
    curl -L -C - --fail --progress-bar -o "$MODEL_ROOT/$DEFAULT_MODEL_NAME" "$DEFAULT_MODEL_URL"
    echo "  ✓ Model tersimpan di $MODEL_ROOT/$DEFAULT_MODEL_NAME"
  else
    echo "  Dilewati. Letakkan file .litertlm manual ke $MODEL_ROOT nanti."
  fi
fi

VIEW_URL="https://github.com/cyhoedduss/mnemos-view/releases/latest/download/mnemos-view.apk"
VIEW_SHA_URL="https://github.com/cyhoedduss/mnemos-view/releases/latest/download/mnemos-view.apk.sha256"
VIEW_STATUS="tidak dipasang (memakai browser)"
if command -v pkg >/dev/null 2>&1; then
  INSTALL_VIEW="${SOLUS_INSTALL_VIEW:-${CYHOEDDUSS_INSTALL_VIEW:-}}"
  if [ -z "$INSTALL_VIEW" ] && [ -t 0 ]; then
    read -r -p "Pasang aplikasi MNEMOS View untuk Web UI (Android 10+)? [y/N]: " ANS || ANS=""
    case "${ANS,,}" in y|ya|yes) INSTALL_VIEW="1" ;; esac
  fi
  if [ "$INSTALL_VIEW" = "1" ]; then
    VIEW_DIR="$HOME/storage/downloads"
    [ -d "$VIEW_DIR" ] || VIEW_DIR="$HOME"
    VIEW_APK="$VIEW_DIR/mnemos-view.apk"
    VIEW_SHA="$(curl -fsSL --retry 3 "$VIEW_SHA_URL" | awk '{print $1}' | tr -d '\r\n' || true)"
    if [[ "$VIEW_SHA" =~ ^[0-9a-fA-F]{64}$ ]] && curl -fsSL --retry 3 -o "$VIEW_APK" "$VIEW_URL"       && echo "$VIEW_SHA  $VIEW_APK" | sha256sum -c - >/dev/null 2>&1; then
      VIEW_STATUS="APK diunduh ke $VIEW_APK (ketuk Instal untuk memasang)"
      termux-open "$VIEW_APK" || echo "  -> Buka APK secara manual: $VIEW_APK"
    else
      rm -f "$VIEW_APK"
      VIEW_STATUS="gagal (unduhan atau SHA-256 tidak cocok)"
    fi
  fi
fi

echo ""
echo "✦ Instalasi selesai!"
echo "  Web UI  : MNEMOS View - $VIEW_STATUS"
echo "  Jalankan SOLUS dengan perintah: solus"
echo "  Shortcut mode: solus --web | solus --curses | solus --plain"
