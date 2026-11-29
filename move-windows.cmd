@echo off
REM move-windows launcher stub.
REM Starts the Tk wizard. Prefers a bundled python, falls back to the py launcher.
setlocal
set HERE=%~dp0

REM 1) Packaged build: a bundled interpreter or frozen exe sits next to this file.
if exist "%HERE%move-windows.exe" (
    start "" "%HERE%move-windows.exe" %*
    goto :eof
)
if exist "%HERE%python\python.exe" (
    "%HERE%python\python.exe" "%HERE%kit.py" %*
    goto :eof
)

REM 2) Source run: use the Windows py launcher, then python on PATH.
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
