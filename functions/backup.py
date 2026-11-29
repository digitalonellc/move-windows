r"""backup.py - capture everything the new PC needs.

Writes loose files under <drive>/move-windows-backups/<hostname>/ (never on the
disk being wiped). Layout:

  move-windows-backups/<hostname>/
    BACKUP-DATE                 # 'YYYY-MM-DD HH:MM:SS' stamp
    user/<username>/            # robocopy of user folders (Desktop, Documents,
                                #   Pictures, Downloads, Videos, Music, etc.)
    appdata/<username>/
      Roaming/<app>/           # selected per-app AppData\Roaming
      Local/<app>/             # selected per-app AppData\Local
    apps/
      winget.json              # winget export (see apps.py)
      appx-inventory.json      # Store/Appx inventory (see apps.py)
      unmatched.txt            # apps winget could not match
    settings/
      wifi/*.xml               # netsh wlan export profile key=clear
      printers.csv             # Get-Printer
      mapped-drives.csv        # HKCU\Network
      desktop.reg / power.cfg  # wallpaper, theme, power, region, Explorer opts
    drivers/                   # pnputil /export-driver (see drivers.py)
    browsers/<browser>/        # profile copy + vaulted keys (see browsers.py)

Rules
-----
  - Copy user files and AppData with robocopy (/E /COPY:DAT /R:1 /W:1 /XJ),
    logging to the run log; only new/changed files on a re-run.
  - Do NOT copy any single file over 500 MB unless explicitly asked
    (robocopy /MAX:524288000), matching move-linux.
  - Skip caches/junk (Temp, INetCache, GPUCache, Code Cache, Crashpad, etc.).
  - AppData selection is by category: 'browsers' (handled by browsers.py),
    'common' (a curated allowlist of well-behaved apps), or an explicit list.
  - Verify free space on the destination before starting.

Everything here is a stub; nothing runs yet.
"""

DEFAULT_USER_FOLDERS = [
    "Desktop", "Documents", "Downloads", "Pictures", "Videos", "Music",
    "Favorites", "Links", "Saved Games", "Contacts",
]
MAX_FILE_BYTES = 500 * 1024 * 1024  # 500 MB cap unless asked


def list_destinations() -> list:
    """Probe writable drives (fixed + removable) that are not the system/wiped
    disk, with free space, for the backup picker. STUB."""
    raise NotImplementedError


def backup_dir(dest: str, hostname: str) -> str:
    """Return <dest>/move-windows-backups/<hostname>. STUB."""
    raise NotImplementedError


def copy_user_folders(dest_root: str, user: str) -> None:
    """robocopy the user's folders, honoring the 500 MB cap. STUB."""
    raise NotImplementedError


def copy_appdata(dest_root: str, user: str, categories: list) -> None:
    """robocopy selected AppData\\Roaming and \\Local per category. STUB."""
    raise NotImplementedError


def export_apps(dest_root: str) -> None:
    """winget export + Appx inventory + unmatched list (delegates to apps.py). STUB."""
    raise NotImplementedError


def export_wifi(dest_root: str) -> None:
    """netsh wlan export profile key=clear into settings/wifi/. STUB."""
    raise NotImplementedError


def export_printers_and_drives(dest_root: str) -> None:
    """Get-Printer -> printers.csv; HKCU\\Network -> mapped-drives.csv. STUB."""
    raise NotImplementedError


def export_settings(dest_root: str) -> None:
    """Wallpaper, theme, taskbar, default apps, power, region, mouse/keyboard,
    Explorer options to settings/. STUB."""
    raise NotImplementedError


def export_drivers(dest_root: str) -> None:
    """pnputil /export-driver (delegates to drivers.py). STUB."""
    raise NotImplementedError


def backup_browsers(dest_root: str, user: str, passphrase: str) -> None:
    """Capture+vault browser sessions (delegates to browsers.py). STUB."""
    raise NotImplementedError


def write_backup_date(dest_root: str) -> None:
    """Write the BACKUP-DATE stamp last, after a clean run. STUB."""
    raise NotImplementedError


def run(dest: str, user: str, categories: list, passphrase: str) -> None:
    """Full backup: folders -> appdata -> apps -> settings -> drivers ->
    browsers -> BACKUP-DATE. STUB."""
    from . import DRY_RUN, dry
    if DRY_RUN:
        return dry(f"backup.run dest={dest!r} user={user!r} categories={categories} (robocopy folders+appdata, winget export, wifi/printers/drives, drivers, browsers, BACKUP-DATE)")
    raise NotImplementedError
