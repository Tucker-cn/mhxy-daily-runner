#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT_DIR="${1:-$HOME/Desktop}"
APP="$OUT_DIR/梦幻助手.app"
ICONSET="$SCRIPT_DIR/AppIcon.iconset"

echo "正在构建 梦幻助手.app -> $APP"

rm -rf "$APP" "$ICONSET"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"

# 1. 生成应用图标 (.icns)
swift "$SCRIPT_DIR/gen_icon.swift" "$ICONSET"
iconutil -c icns "$ICONSET" -o "$APP/Contents/Resources/AppIcon.icns"
rm -rf "$ICONSET"

# 2. 生成 Info.plist
cat > "$APP/Contents/Info.plist" << 'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleDevelopmentRegion</key>
    <string>zh_CN</string>
    <key>CFBundleDisplayName</key>
    <string>梦幻助手</string>
    <key>CFBundleExecutable</key>
    <string>MHXYAssistant</string>
    <key>CFBundleIconFile</key>
    <string>AppIcon</string>
    <key>CFBundleIdentifier</key>
    <string>com.folder.mhxy-assistant</string>
    <key>CFBundleInfoDictionaryVersion</key>
    <string>6.0</string>
    <key>CFBundleName</key>
    <string>梦幻助手</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleShortVersionString</key>
    <string>1.0.0</string>
    <key>CFBundleVersion</key>
    <string>1</string>
    <key>LSMinimumSystemVersion</key>
    <string>14.0</string>
    <key>NSHighResolutionCapable</key>
    <true/>
    <key>NSAppleEventsUsageDescription</key>
    <string>梦幻助手需要访问系统事件以获取梦幻西游游戏窗口位置并执行自动任务。</string>
    <key>NSScreenCaptureUsageDescription</key>
    <string>梦幻助手需要屏幕录制权限以在本地离线识别梦幻西游游戏画面文字。</string>
</dict>
</plist>
EOF

# 3. 编译原生 SwiftUI 二进制
swiftc -O -parse-as-library \
  -framework SwiftUI -framework AppKit -framework Foundation \
  "$SCRIPT_DIR/MHXYAssistant.swift" \
  -o "$APP/Contents/MacOS/MHXYAssistant"

# 4. 本地自签名（让 macOS 录屏与辅助功能权限稳定绑定）
codesign --force --deep --sign - "$APP"
xattr -dr com.apple.quarantine "$APP" 2>/dev/null || true

# 5. 刷新 macOS LaunchServices 图标缓存，确保桌面立即显示新图标
touch "$APP" "$APP/Contents/Info.plist" "$APP/Contents/Resources/AppIcon.icns"
/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister -f "$APP" 2>/dev/null || true

echo "✅ 构建完成：$APP"
