#!/bin/bash
# ad-hoc 签名 .app（不依赖 Apple 开发者证书）。
#
# electron-builder 在找不到签名身份时会跳过签名，而 Electron 预编译二进制
# 自带 linker-signed 签名——往包里加入 sidecar 与 app.asar 之后，原签名失效，
# macOS 会拒绝启动（"code has no resources but signature indicates they must
# be present"）。
#
# 签名顺序有讲究：必须先内层再外层，且所有组件用同一身份（ad-hoc），
# 否则 helper 进程加载 framework 时会报 "different Team IDs"。
#
# 注意：ad-hoc 签名只保证本机能运行。分发给他人需要 Apple Developer ID
# 签名加公证（notarization），否则对方会被 Gatekeeper 拦下。
set -euo pipefail

APP="${1:?用法: sign-adhoc.sh <path/to/App.app>}"

if [ ! -d "$APP" ]; then
  echo "找不到应用: $APP" >&2
  exit 1
fi

echo "ad-hoc 签名 $APP"

# 1. sidecar 可执行文件（最先签，它在最内层）
SIDECAR="$APP/Contents/Resources/sidecar/kindletool"
if [ -f "$SIDECAR" ]; then
  echo "  sidecar"
  codesign --force --sign - --timestamp=none "$SIDECAR"
fi

# 2. Frameworks：先签散落的 Mach-O 文件，再签 bundle
FW="$APP/Contents/Frameworks"
if [ -d "$FW" ]; then
  find "$FW" -type f | while read -r f; do
    if file "$f" | grep -q "Mach-O"; then
      codesign --force --sign - --timestamp=none "$f" 2>/dev/null || true
    fi
  done
  # Electron Framework 的各个版本目录都要签
  for bundle in "$FW"/*.framework "$FW"/*.app; do
    [ -e "$bundle" ] || continue
    echo "  $(basename "$bundle")"
    codesign --force --sign - --timestamp=none "$bundle"
  done
fi

# 3. 主程序可执行文件
MAIN_BIN="$APP/Contents/MacOS/$(basename "$APP" .app)"
if [ -f "$MAIN_BIN" ]; then
  echo "  主程序"
  codesign --force --sign - --timestamp=none "$MAIN_BIN"
fi

# 4. 最外层 app
echo "  app"
codesign --force --sign - --timestamp=none "$APP"

echo "验证签名..."
if codesign --verify --deep --strict "$APP" 2>&1; then
  echo "签名有效"
else
  echo "签名验证失败" >&2
  exit 1
fi
