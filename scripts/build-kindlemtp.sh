#!/bin/bash
# 编译 kindlemtp 辅助程序（sidecar/tools/kindlemtp.c）。
# 它替代系统的 mtp-sendfile：同样调 libmtp，但在打开设备前清掉
# FORCE_RESET_ON_CLOSE，关闭会话后不会复位 USB（否则 Kindle 会退出连接页面）。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BREW_PREFIX="${BREW_PREFIX:-/opt/homebrew}"

if [ ! -f "$BREW_PREFIX/include/libmtp.h" ]; then
  echo "缺少 libmtp 头文件：先 brew install libmtp（或设 BREW_PREFIX）" >&2
  exit 1
fi

mkdir -p "$ROOT/sidecar/bin"
cd "$ROOT/sidecar/tools"
cc -O2 -Wall \
  -o "$ROOT/sidecar/bin/kindlemtp" \
  kindlemtp.c \
  -I"$BREW_PREFIX/include" -L"$BREW_PREFIX/lib" -lmtp

chmod +x "$ROOT/sidecar/bin/kindlemtp"
echo "built: sidecar/bin/kindlemtp"
