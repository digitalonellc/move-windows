"""Desktop shortcut + Administrator elevation for move-windows.

Windows paths and COM/PowerShell work are gated behind IS_WINDOWS. The RunAs
flag helper and a minimal .lnk writer are usable on any platform so box tests
can check the shortcut bit without Windows.
"""
from __future__ import annotations

import os
import sys

IS_WINDOWS = os.name == "nt"
LNK_HEADER_SIZE = 0x4C
LNK_RUNAS_OFFSET = 0x15
LNK_RUNAS_BIT = 0x20
# Shell Link CLSID: 00021401-0000-0000-C000-000000000046
_LNK_CLSID = bytes([
    0x01, 0x14, 0x02, 0x00, 0x00, 0x00, 0x00, 0x00,
    0xC0, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x46,
])


def is_admin() -> bool:
    if not IS_WINDOWS:
        return False
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def desktop_dir() -> str:
    if IS_WINDOWS:
        return os.path.join(os.environ.get("USERPROFILE") or os.path.expanduser("~"), "Desktop")
    return os.path.join(os.path.expanduser("~"), "Desktop")


def set_lnk_runas(path: str) -> int:
    """Set the unofficial 'Run as administrator' bit (byte 0x15 |= 0x20)."""
    with open(path, "r+b") as f:
        f.seek(LNK_RUNAS_OFFSET)
        cur = f.read(1)
        if len(cur) != 1:
            raise ValueError(f"shortcut too short: {path}")
        new = cur[0] | LNK_RUNAS_BIT
        f.seek(LNK_RUNAS_OFFSET)
        f.write(bytes([new]))
        return new


def lnk_has_runas(path: str) -> bool:
    with open(path, "rb") as f:
        f.seek(LNK_RUNAS_OFFSET)
        cur = f.read(1)
    return bool(cur and (cur[0] & LNK_RUNAS_BIT))


def write_minimal_lnk(path: str) -> str:
    """Write a 76-byte Shell Link header (enough to hold the RunAs flag)."""
    header = bytearray(LNK_HEADER_SIZE)
    header[0:4] = (LNK_HEADER_SIZE).to_bytes(4, "little")
    header[4:20] = _LNK_CLSID
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "wb") as f:
        f.write(header)
    return path


def _create_lnk_windows(lnk_path: str, target: str, workdir: str, args: str = "",
                        description: str = "move-windows kit") -> None:
    import subprocess
    # Environment variables keep quoting simple for PowerShell.
    env = os.environ.copy()
    env["MW_LNK"] = lnk_path
    env["MW_TARGET"] = target
    env["MW_WD"] = workdir
    env["MW_ARGS"] = args
    env["MW_DESC"] = description
    ps = (
        "$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:MW_LNK); "
        "$s.TargetPath = $env:MW_TARGET; "
        "$s.WorkingDirectory = $env:MW_WD; "
        "$s.Arguments = $env:MW_ARGS; "
        "$s.Description = $env:MW_DESC; "
        "$s.Save()"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
        check=True, env=env, capture_output=True, text=True,
    )


def install_desktop_shortcut(kit_dir: str, desktop=None, lnk_name="move-windows.lnk"):
    """Create a Desktop shortcut that launches the kit as Administrator.

    Off Windows this is a no-op unless `desktop` is supplied (for tests), in
    which case a minimal .lnk is written and the RunAs bit is set. Never
    touches the real Desktop on a non-Windows box when desktop is omitted.
    """
    if not IS_WINDOWS and desktop is None:
        return None
    desk = desktop or desktop_dir()
    os.makedirs(desk, exist_ok=True)
    lnk = os.path.join(desk, lnk_name)
    target = os.path.join(kit_dir, "move-windows.cmd")
    if IS_WINDOWS:
        exe = os.path.join(kit_dir, "move-windows.exe")
        if os.path.isfile(exe):
            target = exe
        _create_lnk_windows(lnk, target, kit_dir)
    else:
        write_minimal_lnk(lnk)
    set_lnk_runas(lnk)
    return lnk


def relaunch_as_admin(kit_dir: str, argv=None) -> int:
    """Re-exec this kit as Administrator. No-op off Windows. Returns 0 on handoff."""
    if not IS_WINDOWS:
        return 0
    import ctypes
    import subprocess
    args = list(sys.argv[1:] if argv is None else argv)
    if getattr(sys, "frozen", False):
        exe = sys.executable
        params = subprocess.list2cmdline(args)
    else:
        exe = sys.executable
        script = os.path.join(kit_dir, "kit.py")
        params = subprocess.list2cmdline([script, *args])
    rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, kit_dir, 1)
    return 0 if rc > 32 else 1
