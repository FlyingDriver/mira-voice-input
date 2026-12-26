param([switch]$Uninstall)

$ErrorActionPreference = 'Stop'
$Dest = Join-Path $env:LOCALAPPDATA 'Programs\Mira\mira-voice-input'
$Watch = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Startup\mira-voice-input-watch.vbs'
$LegacyWatch = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Startup\mira-voice-mic.vbs'

function Stop-Overlay {
  Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*voice_mic.py*' -or $_.CommandLine -like '*mira-voice-input-watch.vbs*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}

if ($Uninstall) {
  Stop-Overlay
  Remove-Item $Watch -Force -ErrorAction SilentlyContinue
  Remove-Item $LegacyWatch -Force -ErrorAction SilentlyContinue
  Remove-Item $Dest -Recurse -Force -ErrorAction SilentlyContinue
  Remove-Item (Join-Path $env:USERPROFILE '.config\mira-voice-mic.json') -Force -ErrorAction SilentlyContinue
  Remove-Item (Join-Path $env:USERPROFILE '.config\mira-voice-mic.lock') -Force -ErrorAction SilentlyContinue
  Write-Host '已卸载 Mira 语音输入'
  exit 0
}

$py = $null
$cmd = Get-Command pythonw.exe -ErrorAction SilentlyContinue
if ($cmd) { $py = $cmd.Source }
if (-not $py) {
  $cmd = Get-Command python.exe -ErrorAction SilentlyContinue
  if ($cmd) {
    $cand = (& $cmd.Source -c "import sys, os; print(os.path.join(os.path.dirname(sys.executable), 'pythonw.exe'))" 2>$null)
    if ($cand -and (Test-Path $cand)) { $py = $cand }
  }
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
  $src = Join-Path $PSScriptRoot $f
  $dst = Join-Path $Dest $f
  if ([System.IO.Path]::GetFullPath($src) -ne [System.IO.Path]::GetFullPath($dst)) {
    Copy-Item $src $dst -Force
  }
}

$pipEap = $ErrorActionPreference
$ErrorActionPreference = 'Continue'
& $pyExe -m pip install --user --upgrade sounddevice pillow uiautomation 2>&1 | Out-Null
if ($LASTEXITCODE -ne 0) {
  & $pyExe -m pip install --user --break-system-packages --upgrade sounddevice pillow uiautomation 2>&1 | Out-Null
}
$ErrorActionPreference = $pipEap

Stop-Overlay
Remove-Item $LegacyWatch -Force -ErrorAction SilentlyContinue

$vbs = @"
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
Set wmi = GetObject("winmgmts:\\.\root\cimv2")
runDir = sh.ExpandEnvironmentStrings("%USERPROFILE%") & "\.mirasim\run"
py = "$py"
script = "$Dest\voice_mic.py"
wasRunning = False
dismissed = False

Function HasToken()
  HasToken = False
  If fso.FolderExists(runDir) Then
    For Each f In fso.GetFolder(runDir).Files
      n = LCase(f.Name)
      If Left(n, 6) = "local-" And Right(n, 6) = ".token" Then HasToken = True
    Next
  End If
End Function

Function OverlayRunning()
  OverlayRunning = False
  Set procs = wmi.ExecQuery("SELECT CommandLine FROM Win32_Process WHERE Name='pythonw.exe' OR Name='python.exe'")
  For Each p In procs
    If Not IsNull(p.CommandLine) Then
      If InStr(1, LCase(p.CommandLine), "voice_mic.py", 1) > 0 Then OverlayRunning = True
    End If
  Next
End Function

Do
  If HasToken() Then
    If OverlayRunning() Then
      wasRunning = True
      dismissed = False
    ElseIf wasRunning Then
      dismissed = True
      wasRunning = False
    ElseIf Not dismissed Then
      sh.Run """" & py & """ """ & script & """", 0, False
      wasRunning = True
    End If
  Else
    wasRunning = False
    dismissed = False
  End If
  WScript.Sleep 3000
Loop
"@
New-Item -ItemType Directory -Force -Path (Split-Path $Watch) | Out-Null
Set-Content -Path $Watch -Value $vbs -Encoding Unicode

Start-Process -FilePath 'wscript.exe' -ArgumentList "`"$Watch`"" -WindowStyle Hidden
Write-Host '已安装。后台监视器只在 Mira 运行时启动麦克风按钮，Mira 退出后按钮自动结束。'
Write-Host '用法：左键点按开始/结束录音，按住拖动调位置。'
Write-Host '卸载： powershell -ExecutionPolicy Bypass -File install.ps1 -Uninstall'
