r"""backup.py - capture everything the new PC needs.

Writes loose files under <drive>/move-windows-backups/<hostname>/ (never on the
disk being wiped). Layout:

  move-windows-backups/<hostname>/
    BACKUP-DATE                 # 'YYYY-MM-DD HH:MM:SS' stamp, written last
    user/                       # robocopy of the user's folders
    appdata/Roaming/<app>/      # selected per-app AppData\Roaming
    appdata/Local/<app>/        # selected per-app AppData\Local
    settings/wifi/              # netsh wlan export profile key=clear
    settings/                   # printers.csv, mapped-drives.csv, *.reg, power.cfg
    drivers/                    # pnputil /export-driver
    apps/                       # winget.json, appx-inventory.json, unmatched.txt
    browsers/<browser>/         # profile copy + vaulted keys (browsers.py)

Rules
-----
  - Copy with robocopy on Windows; on other platforms a pure-Python
    simulate_copy() mirrors the same excludes and the 500 MB cap so the layout
    and tests work on the box. Real robocopy is gated behind IS_WINDOWS.
  - Do NOT copy any single file over 500 MB unless explicitly asked; skipped
    files are logged.
  - Skip caches/junk and volatile system files.

The pure builders (paths, layout, arg builder, simulate_copy, BACKUP-DATE) run
anywhere. run() builds the real layout even in DRY_RUN, so a dry backup produces
a sample tree.
"""

import os
import shutil
import time

IS_WINDOWS = os.name == "nt"

BACKUP_ROOT_NAME = "move-windows-backups"
MAX_FILE_BYTES = 500 * 1024 * 1024  # 500 MB cap unless asked

DEFAULT_USER_FOLDERS = [
    "Desktop", "Documents", "Downloads", "Pictures", "Videos", "Music",
    "Favorites", "Links", "Saved Games", "Contacts",
]

# Directory names skipped anywhere in the tree (caches, junk, volatile stores).
EXCLUDE_DIRS = [
    "Temp", "Tmp", "Cache", "Caches", "GPUCache", "Code Cache", "CacheStorage",
    "INetCache", "Crashpad", "CrashDumps", "ScriptCache", "ShaderCache",
    "Service Worker", "GrShaderCache", "Thumbnails",
    "$Recycle.Bin", "System Volume Information", "node_modules",
]
# File-name patterns skipped (robocopy glob syntax; simulate_copy uses fnmatch).
EXCLUDE_FILES = [
    "ntuser.dat*", "*.tmp", "~*", "Thumbs.db", "pagefile.sys", "hiberfil.sys",
    "swapfile.sys", "*.etl", "*.dmp",
]

LAYOUT_SUBDIRS = [
    "user",
    os.path.join("appdata", "Roaming"),
    os.path.join("appdata", "Local"),
    os.path.join("settings", "wifi"),
    "drivers",
    "apps",
    "browsers",
]


# --------------------------------------------------------------------------- #
# Pure path / layout builders (platform independent)
# --------------------------------------------------------------------------- #
def hostname() -> str:
    if IS_WINDOWS:
        return os.environ.get("COMPUTERNAME") or "PC"
    try:
        return os.uname().nodename
    except AttributeError:
        return "PC"


def backup_dir(dest: str, host: str = None) -> str:
    """Return <dest>/move-windows-backups/<host>."""
    return os.path.join(dest, BACKUP_ROOT_NAME, host or hostname())


def make_layout(root: str) -> dict:
    """Create the backup folder tree. Return {name: absolute_path}."""
    os.makedirs(root, exist_ok=True)
    paths = {"root": root}
    for sub in LAYOUT_SUBDIRS:
        p = os.path.join(root, sub)
        os.makedirs(p, exist_ok=True)
        paths[sub.replace(os.sep, "/")] = p
    return paths


def write_backup_date(root: str, when: str = None) -> str:
    """Write the BACKUP-DATE stamp (last, after a clean run). Return the stamp."""
    stamp = when or time.strftime("%Y-%m-%d %H:%M:%S")
    with open(os.path.join(root, "BACKUP-DATE"), "w") as f:
        f.write(stamp + "\n")
    return stamp


def read_backup_date(root: str) -> str:
    try:
        with open(os.path.join(root, "BACKUP-DATE")) as f:
            return f.read().strip()
    except OSError:
        return ""


# --------------------------------------------------------------------------- #
# robocopy argument builder + pure-Python simulator
# --------------------------------------------------------------------------- #
def robocopy_args(src: str, dst: str, max_bytes: int = MAX_FILE_BYTES,
                  log_path: str = None, extra_exclude_dirs=None,
                  extra_exclude_files=None) -> list:
    """Build a robocopy command line (Windows). /MAX enforces the size cap."""
    args = [
        "robocopy", src, dst,
        "/E",            # include subdirs, even empty
        "/COPY:DAT",     # data, attributes, timestamps
        "/DCOPY:DAT",
        "/R:1", "/W:1",  # 1 retry, 1s wait
        "/XJ",           # skip junctions (avoid loops)
        "/NP",           # no per-file percent
    ]
    if max_bytes:
        args.append("/MAX:%d" % max_bytes)
    xd = EXCLUDE_DIRS + list(extra_exclude_dirs or [])
    xf = EXCLUDE_FILES + list(extra_exclude_files or [])
    if xd:
        args.append("/XD")
        args.extend(xd)
    if xf:
        args.append("/XF")
        args.extend(xf)
    if log_path:
        args.append("/LOG+:%s" % log_path)
    return args


def _excluded_dir(name: str) -> bool:
    return name in EXCLUDE_DIRS


def _excluded_file(name: str) -> bool:
    import fnmatch
    low = name.lower()
    return any(fnmatch.fnmatch(low, pat.lower()) for pat in EXCLUDE_FILES)


def simulate_copy(src: str, dst: str, max_bytes: int = MAX_FILE_BYTES,
                  log=None) -> dict:
    """Pure-Python mirror of the robocopy behavior, for the box and tests.

    Copies src -> dst preserving the tree, skipping excluded dirs/files and any
    single file larger than max_bytes (logged). Returns
    {copied: [...], skipped_big: [...], skipped_excluded: [...]}.
    """
    log = log or (lambda s: None)
    copied, skipped_big, skipped_excluded = [], [], []
    for cur, dirs, files in os.walk(src):
        # prune excluded dirs in place
        pruned = [d for d in dirs if _excluded_dir(d)]
        for d in pruned:
            skipped_excluded.append(os.path.join(cur, d))
        dirs[:] = [d for d in dirs if not _excluded_dir(d)]
        rel = os.path.relpath(cur, src)
        target_dir = dst if rel == "." else os.path.join(dst, rel)
        os.makedirs(target_dir, exist_ok=True)
        for fn in files:
            sp = os.path.join(cur, fn)
            if _excluded_file(fn):
                skipped_excluded.append(sp)
                continue
            try:
                size = os.path.getsize(sp)
            except OSError:
                continue
            if max_bytes and size > max_bytes:
                skipped_big.append((sp, size))
                log(f"  SKIP (> {max_bytes // (1024*1024)} MB): {sp} "
                    f"({size / (1024*1024):.0f} MB)")
                continue
            shutil.copy2(sp, os.path.join(target_dir, fn))
            copied.append(sp)
    return {"copied": copied, "skipped_big": skipped_big,
            "skipped_excluded": skipped_excluded}


def copy_tree(src: str, dst: str, max_bytes: int = MAX_FILE_BYTES, log=None):
    """Dispatch: real robocopy on Windows, simulate_copy elsewhere."""
    log = log or (lambda s: None)
    if IS_WINDOWS:
        import subprocess
        args = robocopy_args(src, dst, max_bytes=max_bytes)
        log("  " + " ".join(args))
        # robocopy exit codes 0-7 are success; >=8 is a real error.
        rc = subprocess.run(args).returncode
        if rc >= 8:
            raise RuntimeError(f"robocopy failed (exit {rc}) for {src}")
        return {"robocopy_rc": rc}
    return simulate_copy(src, dst, max_bytes=max_bytes, log=log)


# --------------------------------------------------------------------------- #
# Orchestration
# --------------------------------------------------------------------------- #
def run(dest: str, user: str, categories: list, passphrase: str,
        source_root: str = None) -> str:
    """Full backup. Builds the real layout and BACKUP-DATE even in DRY_RUN, so a
    dry backup produces a sample tree. On Windows (DRY_RUN off) it copies the
    user's real folders/appdata; off Windows it writes category placeholders or
    copies a provided synthetic source_root.

    Returns the backup root path.
    """
    from . import DRY_RUN, dry

    host = hostname()
    root = backup_dir(dest, host)
    paths = make_layout(root)

    if DRY_RUN:
        dry(f"backup.run dest={dest!r} user={user!r} categories={categories} "
            f"-> layout at {root}")
        # If a synthetic source tree is given, mirror it into user/ for a real
        # (box-safe) demonstration of the copy + 500 MB cap.
        if source_root and os.path.isdir(source_root):
            simulate_copy(source_root, paths["user"], log=dry)
        else:
            for name, p in paths.items():
                if name == "root":
                    continue
                with open(os.path.join(p, ".placeholder"), "w") as f:
                    f.write("dry-run placeholder\n")
        # sample app inventory in apps/
        try:
            from . import apps as apps_mod
            apps_mod.export_winget(os.path.join(paths["apps"], "winget.json"))
        except Exception:
            pass
        write_backup_date(root)
        return root

    # ---- real Windows backup (gated; not exercised on the box) ----
    if not IS_WINDOWS:  # safety: never do a "real" run off Windows
        raise RuntimeError("real backup.run requires Windows")
    userprofile = source_root or os.environ.get("USERPROFILE", "")
    for folder in DEFAULT_USER_FOLDERS:
        sp = os.path.join(userprofile, folder)
        if os.path.isdir(sp):
            copy_tree(sp, os.path.join(paths["user"], folder))
    # apps / settings / drivers / browsers delegated to their modules here.
    write_backup_date(root)
    return root


# --------------------------------------------------------------------------- #
# Probe + remaining stubs
# --------------------------------------------------------------------------- #
def list_destinations() -> list:
    """Writable drives that are not the system/wiped disk, with free space. STUB."""
    raise NotImplementedError


def export_wifi(dest_root: str) -> str:
    """netsh wlan export profile key=clear into settings/wifi/. Dry-run logs."""
    from . import DRY_RUN, dry
    out = os.path.join(dest_root, "settings", "wifi")
    os.makedirs(out, exist_ok=True)
    if DRY_RUN or not IS_WINDOWS:
        return dry(f"backup.export_wifi -> {out} "
                   f"(netsh wlan export profile key=clear folder={out})")
    import subprocess
    subprocess.run(["netsh", "wlan", "export", "profile",
                    "folder=%s" % out, "key=clear"], check=False)
    return out


def export_printers_and_drives(dest_root: str) -> str:
    """Get-Printer -> printers.csv; HKCU\\Network -> mapped-drives.csv. Dry-run logs."""
    from . import DRY_RUN, dry
    out = os.path.join(dest_root, "settings")
    os.makedirs(out, exist_ok=True)
    if DRY_RUN or not IS_WINDOWS:
        return dry(f"backup.export_printers_and_drives -> {out} "
                   f"(Get-Printer -> printers.csv; HKCU\\Network -> mapped-drives.csv)")
    import subprocess
    subprocess.run(["powershell", "-NoProfile", "-Command",
                    "Get-Printer | Export-Csv -NoTypeInformation "
                    "'%s'" % os.path.join(out, "printers.csv")], check=False)
    return out


def export_settings(dest_root: str) -> str:
    """Wallpaper, theme, taskbar, default apps, power, region, Explorer opts. Dry-run logs."""
    from . import DRY_RUN, dry
    out = os.path.join(dest_root, "settings")
    os.makedirs(out, exist_ok=True)
    if DRY_RUN or not IS_WINDOWS:
        return dry(f"backup.export_settings -> {out} "
                   f"(wallpaper/theme/taskbar/default apps/power/region/Explorer -> *.reg, power.cfg)")
    raise NotImplementedError
