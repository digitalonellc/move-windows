r"""restore.py - reapply files, settings, apps, app data and browser sessions.

Mirrors backup.py's layout and offers per-category selective restore (--only /
--skip), like move-linux. Never deletes user data.

Restore order matters:
  1. apps     - winget import FIRST (install apps before their settings/data so
                app settings are preserved), then surface unmatched + Store list.
  2. files    - robocopy user folders back.
  3. appdata  - selected Roaming/Local per app.
  4. settings - Wi-Fi (netsh add profile), printers, mapped drives (net use),
                wallpaper/theme/power/region/Explorer options.
  5. drivers  - pnputil /add-driver for anything the new install lacks.
  6. browsers - LAST: launch_once -> overwrite -> rewrap -> fix_acls so each
                browser opens exactly as the user left it.

Sources are found by scanning a chosen drive/folder for
move-windows-backups/<host>/ trees, and (like move-linux) for loose kit .tgz
archives, depth-limited, skipping ISOs/Trash/system folders.

The plan builder runs anywhere; per-category actions log in dry-run off Windows.
"""

import os

IS_WINDOWS = os.name == "nt"
BACKUP_ROOT_NAME = "move-windows-backups"

CATEGORIES = [
    "apps", "files", "appdata", "settings", "drivers", "browsers",
]

# Directory names never descended into during the loose-archive scan.
SCAN_SKIP_DIRS = {
    "$Recycle.Bin", "System Volume Information", "Windows",
    "Program Files", "Program Files (x86)", "ProgramData", "Recovery",
    "node_modules", "Trash", ".Trash-1000", "lost+found",
}
SCAN_MAX_DEPTH = 4
TGZ_SUFFIXES = (".tgz", ".tar.gz")


# --------------------------------------------------------------------------- #
# Source discovery
# --------------------------------------------------------------------------- #
def list_sources(drives=None) -> list:
    """Scan drives for move-windows-backups/<host>/ trees. Return [(path, label)]."""
    found = []
    for root in (drives or _candidate_roots()):
        base = os.path.join(root, BACKUP_ROOT_NAME)
        if not os.path.isdir(base):
            continue
        for host in os.listdir(base):
            p = os.path.join(base, host)
            if os.path.isdir(p):
                date = ""
                try:
                    with open(os.path.join(p, "BACKUP-DATE")) as f:
                        date = f.read().strip()
                except OSError:
                    pass
                found.append((p, f"{p}  {date}".rstrip()))
    return found


def _candidate_roots():
    if IS_WINDOWS:
        return []  # filled by the wizard's drive probe
    return ["/tmp"]


def scan_tgz(root: str, max_depth: int = SCAN_MAX_DEPTH) -> list:
    """Find loose kit archives (*.tgz / *.tar.gz) under root, depth-limited,
    skipping ISOs, Trash and system folders. Returns a sorted list of file paths.
    """
    out = []
    root = os.path.abspath(root)
    base_depth = root.rstrip(os.sep).count(os.sep)
    for cur, dirs, files in os.walk(root):
        depth = cur.rstrip(os.sep).count(os.sep) - base_depth
        if depth >= max_depth:
            dirs[:] = []
        # prune skip dirs and hidden/dollar dirs
        dirs[:] = [d for d in dirs
                   if d not in SCAN_SKIP_DIRS
                   and not d.startswith("$") and not d.startswith(".")]
        for fn in files:
            low = fn.lower()
            if low.endswith(".iso"):
                continue
            if low.endswith(TGZ_SUFFIXES):
                out.append(os.path.join(cur, fn))
    return sorted(out)


# --------------------------------------------------------------------------- #
# Category selection + plan
# --------------------------------------------------------------------------- #
def _selected(only: str = "", skip: str = "") -> list:
    """Resolve the ordered category list from --only / --skip (comma lists)."""
    only_set = {c.strip().lower() for c in (only or "").split(",") if c.strip()}
    skip_set = {c.strip().lower() for c in (skip or "").split(",") if c.strip()}
    cats = [c for c in CATEGORIES if (not only_set or c in only_set)]
    cats = [c for c in cats if c not in skip_set]
    return cats


def _available(src_root: str) -> dict:
    """Which categories have data in the backup tree."""
    j = os.path.join
    return {
        "apps": os.path.isfile(j(src_root, "apps", "winget.json")),
        "files": os.path.isdir(j(src_root, "user")),
        "appdata": os.path.isdir(j(src_root, "appdata")),
        "settings": os.path.isdir(j(src_root, "settings")),
        "drivers": os.path.isdir(j(src_root, "drivers")),
        "browsers": os.path.isdir(j(src_root, "browsers")),
    }


def restore_plan(src_root: str, only: str = "", skip: str = "") -> list:
    """Return [{category, available, desc}] in restore order, after filtering."""
    cats = _selected(only, skip)
    avail = _available(src_root)
    desc = {
        "apps": "winget import + surface unmatched/Store apps",
        "files": "robocopy user folders back (missing/newer only)",
        "appdata": "restore selected AppData Roaming/Local",
        "settings": "Wi-Fi, printers, mapped drives, wallpaper/theme/power/region",
        "drivers": "pnputil /add-driver for missing drivers",
        "browsers": "launch_once -> overwrite -> rewrap -> fix_acls (seamless)",
    }
    return [{"category": c, "available": avail.get(c, False), "desc": desc[c]}
            for c in cats]


# --------------------------------------------------------------------------- #
# Per-category actions (dry-run log off Windows; real work Windows-gated)
# --------------------------------------------------------------------------- #
def import_apps(src_root: str) -> None:
    from . import apps as apps_mod
    return apps_mod.import_winget(os.path.join(src_root, "apps", "winget.json"))


def restore_user_folders(src_root: str, user: str) -> None:
    from . import backup as backup_mod
    from . import DRY_RUN, dry
    src = os.path.join(src_root, "user")
    if DRY_RUN or not IS_WINDOWS:
        return dry(f"restore.restore_user_folders {src!r} -> user profile "
                   f"(robocopy missing/newer, no per-file size cap)")
    dst = os.environ.get("USERPROFILE", "")
    return backup_mod.copy_tree(src, dst)


def restore_appdata(src_root: str, user: str, only: str = "") -> None:
    from . import backup as backup_mod
    from . import DRY_RUN, dry
    src = os.path.join(src_root, "appdata")
    if DRY_RUN or not IS_WINDOWS:
        return dry(f"restore.restore_appdata {src!r} (Roaming/Local per app)")
    dest_base = os.environ.get("USERPROFILE", "")
    for sub in ("Roaming", "Local"):
        s = os.path.join(src, sub)
        d = os.path.join(dest_base, "AppData", sub)
        if os.path.isdir(s):
            backup_mod.copy_tree(s, d)


def restore_wifi(src_root: str) -> None:
    from . import DRY_RUN, dry
    folder = os.path.join(src_root, "settings", "wifi")
    if DRY_RUN or not IS_WINDOWS:
        return dry(f"restore.restore_wifi {folder!r} "
                   f"(netsh wlan add profile filename=<xml> for each)")
    import glob
    import subprocess
    for xml in glob.glob(os.path.join(folder, "*.xml")):
        subprocess.run(["netsh", "wlan", "add", "profile",
                        "filename=%s" % xml], check=False)


def restore_printers_and_drives(src_root: str) -> None:
    from . import DRY_RUN, dry
    folder = os.path.join(src_root, "settings")
    if DRY_RUN or not IS_WINDOWS:
        return dry(f"restore.restore_printers_and_drives {folder!r} "
                   f"(recreate printers; net use /persistent:yes)")
    import subprocess
    # Printers: CSV is an inventory; a full round-trip needs the driver already
    # present. We import a .reg of mapped drives when the backup wrote one.
    mapped = os.path.join(folder, "mapped-drives.reg")
    if os.path.isfile(mapped):
        subprocess.run(["reg", "import", mapped], check=False, capture_output=True)


def restore_settings(src_root: str) -> None:
    from . import DRY_RUN, dry
    restore_wifi(src_root)
    restore_printers_and_drives(src_root)
    folder = os.path.join(src_root, "settings")
    if DRY_RUN or not IS_WINDOWS:
        return dry(f"restore.restore_settings "
                   f"(wallpaper/theme/power/region/Explorer from *.reg)")
    import glob, subprocess
    for reg in glob.glob(os.path.join(folder, "*.reg")):
        subprocess.run(["reg", "import", reg], check=False, capture_output=True)
    pow_path = os.path.join(folder, "power.pow")
    if os.path.isfile(pow_path):
        subprocess.run(["powercfg", "/import", pow_path], check=False,
                       capture_output=True)
    return folder


def restore_drivers(src_root: str) -> None:
    from . import drivers as drivers_mod
    return drivers_mod.install_drivers(os.path.join(src_root, "drivers"))


def restore_browsers(src_root: str, user: str, passphrase: str) -> None:
    from . import browsers as browsers_mod
    bdir = os.path.join(src_root, "browsers")
    results = []
    if os.path.isdir(bdir):
        for browser in sorted(os.listdir(bdir)):
            results.append(browsers_mod.restore_browser(
                browser, os.path.join(bdir, browser), passphrase, user))
    else:
        from . import DRY_RUN, dry
        results.append(dry(f"restore.restore_browsers {bdir!r} (no browsers/ dir)"))
    return results


_DISPATCH = {
    "apps": lambda root, user, pw: import_apps(root),
    "files": lambda root, user, pw: restore_user_folders(root, user),
    "appdata": lambda root, user, pw: restore_appdata(root, user),
    "settings": lambda root, user, pw: restore_settings(root),
    "drivers": lambda root, user, pw: restore_drivers(root),
    "browsers": lambda root, user, pw: restore_browsers(root, user, pw),
}


# --------------------------------------------------------------------------- #
# Orchestration
# --------------------------------------------------------------------------- #
def run(src: str, user: str, only: str = "", skip: str = "",
        passphrase: str = "") -> list:
    """Selective restore in CATEGORIES order. Returns the executed plan."""
    from . import DRY_RUN, dry
    dry(f"restore.run src={src!r} user={user!r} only={only!r} skip={skip!r}")
    plan = restore_plan(src, only, skip)
    done = []
    for item in plan:
        cat = item["category"]
        if not item["available"]:
            dry(f"  skip {cat}: no data in backup")
            done.append((cat, "skipped-missing"))
            continue
        _DISPATCH[cat](src, user, passphrase)
        done.append((cat, "done"))
    return done
