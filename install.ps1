param([switch]$Uninstall)

$ErrorActionPreference = 'Stop'
$Dest = Join-Path $env:LOCALAPPDATA 'MiraVoiceInput'
$Startup = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Startup\mira-voice-mic.vbs'

if ($Uninstall) {
  Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*voice_mic.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
  Remove-Item $Startup -Force -ErrorAction SilentlyContinue
  Remove-Item $Dest -Recurse -Force -ErrorAction SilentlyContinue
  Remove-Item (Join-Path $env:USERPROFILE '.config\mira-voice-mic.json') -Force -ErrorAction SilentlyContinue
  Write-Host '已卸载 Mira 语音输入'
  exit 0
}

$py = $null
$cmd = Get-Command pythonw.exe -ErrorAction SilentlyContinue
if ($cmd) { $py = $cmd.Source }
if (-not $py) {
  $cmd = Get-Command python.exe -ErrorAction SilentlyContinue
  if ($cmd) { $py = Join-Path (Split-Path $cmd.Source) 'pythonw.exe' }
}
if (-not $py) {
  try {
    $cand = (& py -3 -c "import sys, os; print(os.path.join(os.path.dirname(sys.executable), 'pythonw.exe'))" 2>$null)
    if ($cand -and (Test-Path $cand)) { $py = $cand }
  } catch { }
}
if (-not $py -or -not (Test-Path $py)) {
  Write-Host '没有找到 Python 3 (pythonw.exe)。请先安装 Python 3（安装时勾选 tcl/tk 与 Add to PATH）后重试。'
  exit 1
}
$pyExe = Join-Path (Split-Path $py) 'python.exe'

New-Item -ItemType Directory -Force -Path $Dest | Out-Null
$files = 'voice_mic.py', 'overlay_linux.py', 'overlay_windows.py', 'common.py', 'transcribe.mjs'
foreach ($f in $files) {
  Copy-Item (Join-Path $PSScriptRoot $f) $Dest -Force
}

& $pyExe -m pip install --user --upgrade sounddevice | Out-Host

$vbs = @"
Set s = CreateObject("WScript.Shell")
s.Run """$py"" ""$Dest\voice_mic.py""", 0, False
"@
New-Item -ItemType Directory -Force -Path (Split-Path $Startup) | Out-Null
Set-Content -Path $Startup -Value $vbs -Encoding Unicode

Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*voice_mic.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Start-Sleep -Milliseconds 500
Start-Process -FilePath $py -ArgumentList "`"$Dest\voice_mic.py`"" -WindowStyle Hidden
Write-Host '已安装并启动。'
Write-Host '用法：左键点按开始/结束录音，按住拖动调位置，右键退出。'
Write-Host '卸载： powershell -ExecutionPolicy Bypass -File install.ps1 -Uninstall'
