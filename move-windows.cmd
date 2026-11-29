@echo off
REM move-windows launcher. Puts a Desktop shortcut in place that runs this kit
REM as Administrator, then starts the wizard elevated.
setlocal
set HERE=%~dp0

REM 0) Desktop shortcut for the current user (Run as administrator flag).
powershell -NoProfile -ExecutionPolicy Bypass -Command " $d = [Environment]::GetFolderPath('Desktop'); $p = Join-Path $d 'move-windows.lnk'; $s = (New-Object -ComObject WScript.Shell).CreateShortcut($p); $s.TargetPath = '%~f0'; $s.WorkingDirectory = '%HERE%'; $s.Description = 'move-windows kit'; $s.Save(); $b = [System.IO.File]::ReadAllBytes($p); $b[0x15] = $b[0x15] -bor 0x20; [System.IO.File]::WriteAllBytes($p, $b) " >nul 2>&1

REM 1) Self-elevate if not already Administrator.
net session >nul 2>&1
if errorlevel 1 (
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs -WorkingDirectory '%HERE%' -ArgumentList '%*'"
    goto :eof
)

REM 2) Packaged build: a bundled interpreter or frozen exe sits next to this file.
if exist "%HERE%move-windows.exe" (
    start "" "%HERE%move-windows.exe" %*
    goto :eof
)
if exist "%HERE%python\python.exe" (
    "%HERE%python\python.exe" "%HERE%kit.py" %*
    goto :eof
)

REM 3) Source run: use the Windows py launcher, then python on PATH.
where py >nul 2>&1 && (
    py -3 "%HERE%kit.py" %*
    goto :eof
)
where python >nul 2>&1 && (
    python "%HERE%kit.py" %*
    goto :eof
)

echo Could not find Python. Install Python 3 (with tkinter) or use the packaged build.
pause
endlocal
