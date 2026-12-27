# Mira 语音输入悬浮按钮

在 Mira 桌面版输入框旁放一个和原生图标同风格的麦克风按钮：点一下开始录音，再点一下结束，自动把识别出的文字粘贴进当前输入框。不需要打开插件页面，不占窗口空间。

支持 **Linux (X11)** 和 **Windows**。

## 功能

- 麦克风按钮悬浮在 Mira 输入框右下角，与展开、发送图标同一水平线、间距均匀
- 点击开始录音（红色圆 + 白色停止方块），再点结束
- 识别中显示蓝色旋转弧线，识别完成后自动粘贴到当前焦点输入框
- 识别失败或没录到声音时弹出提示
- 按住按钮拖动可调整位置，位置会被记住
- 右键菜单退出
- 生命周期跟随 Mira：Mira 启动时自动出现，退出后自动结束

## 前置条件

本工具复用 Mira 自带的本地语音引擎和模型，不额外下载模型：

1. 已安装 Mira 桌面版
2. 在 Mira 的 Labs / 设置中启用「语音对话」并选择本地模型（如 X-ASR），让 `~/.mirasim/voice/` 下存在 `runtime-*` 与 `models/*`（首次启用时 Mira 会自动下载）
3. 系统里有 `node`，或者使用 Mira 自带的可执行文件调用转录脚本均可（脚本会自动查找）

### Linux 额外依赖（以 Debian/Ubuntu/Mint 为例）

```sh
sudo apt install -y python3-gi gir1.2-gtk-3.0 python3-xlib alsa-utils
```

需要 X11 会话（Wayland 下全局模拟按键不可用）。

### Windows 额外依赖

- Python 3（安装时勾选 `tcl/tk` 和 `Add Python to PATH`）
- `install.ps1` 会用 `pip install --user` 安装 `sounddevice`（录音）、`pillow`（图标抗锯齿渲染）和 `uiautomation`（相对输入框按钮定位）
- 无需安装 node：会优先用 Mira 自带的 `Mira.exe`（以 `ELECTRON_RUN_AS_NODE=1` 方式）运行转录脚本，找不到时再找 PATH 里的 node

## 安装

### Linux

```sh
git clone https://github.com/FlyingDriver/mira-voice-input.git
cd mira-voice-input
sh install.sh
```

安装脚本会复制到 `~/.local/share/mira-voice-input`，注册 systemd 用户级 path/service 单元（`~/.config/systemd/user/mira-voice-input.{path,service}`），无需登录自启动项。

卸载：

```sh
sh install.sh --uninstall
```

### Windows

```powershell
git clone https://github.com/FlyingDriver/mira-voice-input.git
cd mira-voice-input
powershell -ExecutionPolicy Bypass -File install.ps1
```

也可以直接双击 `install.bat`。脚本会复制到 `%LOCALAPPDATA%\Programs\Mira\mira-voice-input`，在「启动」文件夹创建轻量监视脚本 `mira-voice-input-watch.vbs`（只在 Mira 运行时拉起按钮，Mira 退出后按钮自动结束）。

卸载：

```powershell
powershell -ExecutionPolicy Bypass -File install.ps1 -Uninstall
```

## 使用

| 操作 | 效果 |
|---|---|
| 左键点一下 | 开始录音（红色圆 + 白色方块） |
| 再点一下 | 结束录音并显示旋转弧线开始识别 |
| 识别完成 | 文字自动粘贴进当前输入框 |
| 按住拖动 | 移动按钮位置（保存到 `~/.config/mira-voice-mic.json`） |
| 右键 | 弹出「退出语音输入」（结束当前按钮进程） |

Windows 上按钮会通过 UI Automation 实时找到输入框那一排的「展开」按钮，贴在它左侧 4px、垂直居中（输入框变高、切换 Bot 页/会话页都会跟着对齐）；按住拖动保存的是相对这个位置的偏移。找不到按钮时回退到 Mira 窗口右下角向内 `right=262, bottom=78`（像素）。Linux 上会实时检测 Mira 窗口底部的输入框边框来定位输入框右下角的「展开」按钮，同样贴在它左侧 4px、垂直居中（分栏、输入框变高都会跟着对齐）；检测不到时回退到固定偏移 `right=155, bottom=40`（相对 Mira 窗口内容区右下角向内，像素）。拖动后位置会被记住。

## 生命周期

按钮的生命周期跟随 Mira 进程，不需要登录自启动，也不需要手动关闭：

- Mira 启动后会在 `~/.mirasim/run/` 写入 `local-<端口>.token`（Mira 的本地服务运行标志），退出时删除该文件
- Linux：安装时注册 systemd 用户级 path 单元 `mira-voice-input.path` 监听这个文件，文件出现时自动启动 `mira-voice-input.service`；按钮进程发现 Mira 窗口消失且标志文件被删后 5 秒内自动退出
- Windows：安装时在「启动」文件夹放一个很小的 VBS 监视器，轮询同一个标志文件，在 Mira 运行时启动按钮、Mira 退出后按钮自行结束；监视器本身不显示窗口
- Mira 最小化时按钮自动隐藏，恢复窗口时重新出现；Windows 上 Mira 被其他窗口遮挡或切到其他应用时按钮也会隐藏，回到前台时重新出现
- 右键「退出语音输入」会结束当前按钮进程，下次 Mira 重启时自动再来
- 卸载：Linux 执行 `sh install.sh --uninstall`，Windows 执行 `install.ps1 -Uninstall`，会同时移除 systemd 单元/监视脚本

## 日志

运行日志写在程序目录下的 `voice-mic.log`（Linux `~/.local/share/mira-voice-input/voice-mic.log`，Windows `%LOCALAPPDATA%\Programs\Mira\mira-voice-input\voice-mic.log`），记录每次录音大小和识别结果，排查问题时看它。

## 目录结构

```
voice_mic.py        入口，按系统分发
overlay_linux.py    Linux GTK3 + Xlib 悬浮按钮、arecord 录音、XTest 粘贴
overlay_windows.py  Windows tkinter 悬浮按钮、Pillow 抗锯齿绘制、UI Automation 相对定位、sounddevice 录音、SendInput 粘贴
common.py           配置读写、调用 transcribe.mjs（自动找 node / Mira 程序）
transcribe.mjs      用 Mira 本地 sherpa-onnx 运行时和模型做离线语音识别
install.sh          Linux 安装/卸载
install.ps1         Windows 安装/卸载
install.bat         Windows 双击安装入口（包装 install.ps1）
```

## 常见问题

- **提示「Mira 本机语音运行时未安装」**：先在 Mira 中启用一次语音对话本地模型，让 Mira 下载好运行时和模型。
- **提示「找不到 node 或 Mira 程序」**：安装 Node.js，或确认 Mira 安装在默认位置（Windows `%LOCALAPPDATA%\Programs\Mira\Mira.exe`，Linux `/opt/Mira/mirasim-desktop.bin`）。
- **没有识别到语音**：检查系统默认麦克风是否正常、录音时是否说话足够清楚；按钮右下角/左下角会弹出通知。
- **想换模型**：Mira 的 `~/.mirasim/chat/talk-settings.json` 里选择本地模型，本工具会跟随 Mira 的设置。

## English

A tiny floating microphone button for the Mira desktop app on Linux (X11) and Windows. Click to start recording, click again to stop; the local Mira speech runtime transcribes it offline and pastes the text into the focused input. See install commands above.

## License

MIT
