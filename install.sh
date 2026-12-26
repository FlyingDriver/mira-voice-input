#!/bin/sh
set -e

HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
DEST="$HOME/.local/share/mira-voice-input"
APP_FILES="voice_mic.py overlay_linux.py overlay_windows.py common.py transcribe.mjs"
UNIT_DIR="$HOME/.config/systemd/user"
AUTOSTART="$HOME/.config/autostart/mira-voice-mic.desktop"

systemd_user_ok() {
  command -v systemctl >/dev/null 2>&1 && systemctl --user show-environment >/dev/null 2>&1
}

stop_running() {
  if systemd_user_ok; then
    systemctl --user stop mira-voice-input.service >/dev/null 2>&1 || true
    systemctl --user stop mira-voice-input.path >/dev/null 2>&1 || true
  fi
  ps -eo pid,args | awk '$2=="python3" && $3 ~ /voice_mic\.py$/ {print $1}' | xargs -r kill 2>/dev/null || true
}

if [ "$1" = "--uninstall" ] || [ "$1" = "uninstall" ]; then
  rm -f "$AUTOSTART"
  if systemd_user_ok; then
    systemctl --user disable --now mira-voice-input.path >/dev/null 2>&1 || true
    systemctl --user disable --now mira-voice-input.service >/dev/null 2>&1 || true
  fi
  rm -f "$UNIT_DIR/mira-voice-input.path" "$UNIT_DIR/mira-voice-input.service"
  if systemd_user_ok; then
    systemctl --user daemon-reload >/dev/null 2>&1 || true
  fi
  stop_running
  rm -rf "$DEST"
  rm -f "$HOME/.config/mira-voice-mic.json" "$HOME/.config/mira-voice-mic.lock"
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

stop_running
mkdir -p "$DEST"
for f in $APP_FILES; do
  cp "$HERE/$f" "$DEST/"
done
chmod +x "$DEST/voice_mic.py"
rm -f "$AUTOSTART"

if systemd_user_ok; then
  mkdir -p "$UNIT_DIR"
  cat > "$UNIT_DIR/mira-voice-input.service" <<EOF
[Unit]
Description=Mira voice input floating mic button
After=graphical-session.target

[Service]
Type=simple
ExecStart=/usr/bin/python3 $DEST/voice_mic.py
Restart=on-failure
RestartSec=2
EOF
  cat > "$UNIT_DIR/mira-voice-input.path" <<EOF
[Unit]
Description=Watch Mira runtime to launch the voice input button

[Path]
PathExistsGlob=%h/.mirasim/run/local-*.token
Unit=mira-voice-input.service

[Install]
WantedBy=default.target
EOF
  systemctl --user daemon-reload
  systemctl --user enable mira-voice-input.path >/dev/null
  systemctl --user restart mira-voice-input.path
  echo "已安装到 $DEST，并注册 systemd 用户级监听：Mira 运行时自动启动，Mira 退出后自动结束。"
else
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
  echo "未检测到可用的 systemd 用户会话，已退回登录自启动方式（按钮仍会在 Mira 退出后自动结束）。"
  if [ -f "$HOME/.mirasim/run/local-4970.token" ] || ls "$HOME"/.mirasim/run/local-*.token >/dev/null 2>&1; then
    setsid -f python3 "$DEST/voice_mic.py" >> "$DEST/voice-mic.log" 2>&1 < /dev/null
  fi
fi

echo "用法：左键点按开始/结束录音，按住拖动调位置，右键退出。"
echo "卸载： sh $HERE/install.sh --uninstall"
