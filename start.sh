#!/usr/bin/env bash
# BOSS Beurs Borrel - start (macOS / Linux)
# First run downloads a portable Python + cloudflared into ./tools (nothing is
# installed system-wide), then asks a few setup questions. After that it just starts.
set -euo pipefail
cd "$(dirname "$0")"
TOOLS="$PWD/tools"; mkdir -p "$TOOLS"
OS=$(uname -s); ARCH=$(uname -m)
case "$OS-$ARCH" in
  Linux-x86_64)   UV=uv-x86_64-unknown-linux-gnu;  CF=cloudflared-linux-amd64 ;;
  Linux-aarch64)  UV=uv-aarch64-unknown-linux-gnu; CF=cloudflared-linux-arm64 ;;
  Darwin-arm64)   UV=uv-aarch64-apple-darwin;      CF=cloudflared-darwin-arm64.tgz ;;
  Darwin-x86_64)  UV=uv-x86_64-apple-darwin;       CF=cloudflared-darwin-amd64.tgz ;;
  *) echo "Unsupported system: $OS $ARCH"; exit 1 ;;
esac
if [ ! -x "$TOOLS/uv" ]; then
  echo " Downloading portable Python manager (one time)..."
  curl -fsSL "https://github.com/astral-sh/uv/releases/latest/download/$UV.tar.gz" | tar -xz -C "$TOOLS" --strip-components=1
fi
if [ ! -x "$TOOLS/cloudflared" ]; then
  echo " Downloading cloudflared for the public link (one time)..."
  if [[ "$CF" == *.tgz ]]; then
    curl -fsSL "https://github.com/cloudflare/cloudflared/releases/latest/download/$CF" | tar -xz -C "$TOOLS" || true
  else
    curl -fsSL -o "$TOOLS/cloudflared" "https://github.com/cloudflare/cloudflared/releases/latest/download/$CF" || true
  fi
  chmod +x "$TOOLS/cloudflared" 2>/dev/null || echo " (cloudflared download failed - screens only on the local network)"
fi
export UV_PYTHON_INSTALL_DIR="$TOOLS/python" UV_CACHE_DIR="$TOOLS/cache" UV_PYTHON_PREFERENCE=only-managed
exec "$TOOLS/uv" run --quiet --python 3.12 --with-requirements requirements.txt run.py "$@"
