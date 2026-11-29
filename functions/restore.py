r"""restore.py - reapply files, settings, apps, app data and browser sessions.

Mirrors backup.py's layout and offers per-category selective restore (--only /
--skip), like move-linux. Never deletes user data; copies missing or newer files.

Restore order matters:
  1. apps: winget import first (install apps BEFORE their settings/data land, so
     app settings are preserved), then show the unmatched + Store list.
  2. user files: robocopy back into the new profile.
  3. appdata: selected Roaming/Local per app.
  4. settings: Wi-Fi (netsh add profile), printers, mapped drives (net use),
     wallpaper/theme/power/region/Explorer options.
  5. drivers: pnputil /add-driver /install for anything the new install lacks.
  6. browsers LAST: launch_once -> overwrite -> rewrap -> fix_acls so each
     browser opens exactly as the user left it (delegates to browsers.py).

Categories: files, appdata, apps, wifi, printers, drives, settings, drivers,
browsers. 'browsers' is the headline and is on by default.

Also finds backups made by this kit by scanning chosen drives for
move-windows-backups/<hostname>/ folders (and legacy layouts).

Everything here is a stub; nothing runs yet.
"""

CATEGORIES = [
    "apps", "files", "appdata", "wifi", "printers", "drives",
    "settings", "drivers", "browsers",
]


def list_sources() -> list:
    """Scan drives for move-windows-backups/<host>/ (+ legacy) with dates. STUB."""
    raise NotImplementedError


def _selected(only: str, skip: str) -> list:
    """Resolve the category list from --only / --skip. STUB."""
    raise NotImplementedError


def import_apps(src_root: str) -> None:
    """winget import; surface unmatched + Store apps (apps.py). STUB."""
    raise NotImplementedError


def restore_user_folders(src_root: str, user: str) -> None:
    """robocopy user folders back (missing/newer only). STUB."""
    raise NotImplementedError


def restore_appdata(src_root: str, user: str, categories: list) -> None:
    """Restore selected AppData\\Roaming and \\Local. STUB."""
    raise NotImplementedError


def restore_wifi(src_root: str) -> None:
    """netsh wlan add profile for each exported XML. STUB."""
    raise NotImplementedError


def restore_printers_and_drives(src_root: str) -> None:
    """Recreate printers and mapped drives (net use /persistent:yes). STUB."""
    raise NotImplementedError


def restore_settings(src_root: str) -> None:
    """Reapply wallpaper/theme/power/region/Explorer options. STUB."""
    raise NotImplementedError


def restore_drivers(src_root: str) -> None:
    """pnputil /add-driver /install for missing drivers (drivers.py). STUB."""
    raise NotImplementedError


def restore_browsers(src_root: str, user: str, passphrase: str) -> None:
    """Seamless browser-session restore (browsers.py). STUB."""
    raise NotImplementedError


def run(src: str, user: str, only: str, skip: str, passphrase: str) -> None:
    """Selective restore in the order above. STUB."""
    from . import DRY_RUN, dry
    if DRY_RUN:
        return dry(f"restore.run src={src!r} user={user!r} only={only!r} skip={skip!r} (apps->files->appdata->settings->drivers->browsers)")
    raise NotImplementedError
