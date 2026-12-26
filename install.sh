#!/bin/sh
set -e

HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
DEST="$HOME/.local/share/mira-voice-input"
AUTOSTART="$HOME/.config/autostart/mira-voice-mic.desktop"
APP_FILES="voice_mic.py overlay_linux.py overlay_windows.py common.py transcribe.mjs"

if [ "$1" = "--uninstall" ] || [ "$1" = "uninstall" ]; then
  rm -f "$AUTOSTART"
  ps -eo pid,args | awk -v p="$DEST/voice_mic.py" '$2=="python3" && $3==p {print $1}' | xargs -r kill
  rm -rf "$DEST"
  rm -f "$HOME/.config/mira-voice-mic.json"
  echo "已卸载 Mira 语音输入"
  exit 0
fi

missing=""
python3 -c 'import gi; gi.require_version("Gtk","3.0")' 2>/dev/null || missing="$missing python3-gi"
python3 -c 'import gi; gi.require_version("Gtk","3.0")' 2>/dev/null || missing="$missing gir1.2-gtk-3.0"
python3 -c 'import Xlib' 2>/dev/null || missing="$missing python3-xlib"
command -v arecord >/dev/null 2>&1 || missing="$missing alsa-utils"
if [ -n "$missing" ]; then
  echo "缺少依赖:$missing"
  echo "请先运行: sudo apt install -y$missing"
  exit 1
fi

if ! command -v node >/dev/null 2>&1 && [ ! -f /opt/Mira/mirasim-desktop.bin ]; then
  echo "提示: 未找到 node 或 Mira 程序，语音识别可能不可用"
fi

mkdir -p "$DEST"
for f in $APP_FILES; do
  cp "$HERE/$f" "$DEST/"
done
chmod +x "$DEST/voice_mic.py"

mkdir -p "$HOME/.config/autostart"
cat > "$AUTOSTART" <<EOF
[Desktop Entry]
Type=Application
Name=Mira 语音输入
Comment=输入框旁的麦克风悬浮按钮
Exec=python3 $DEST/voice_mic.py
Terminal=false
NoDisplay=true
X-GNOME-Autostart-enabled=true
EOF

ps -eo pid,args | awk -v p="$DEST/voice_mic.py" '$2=="python3" && $3==p {print $1}' | xargs -r kill
ps -eo pid,args | awk '$2=="python3" && $3 ~ /voice_mic\.py$/ {print $1}' | xargs -r kill
sleep 0.4
setsid -f python3 "$DEST/voice_mic.py" >/tmp/mira-voice-mic.log 2>&1 < /dev/null

echo "已安装到 $DEST 并启动。"
echo "用法：左键点按开始/结束录音，按住拖动调位置，右键退出。"
echo "卸载： sh $HERE/install.sh --uninstall"
