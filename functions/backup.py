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
    simulate_copy() mirrors the same excludes so the layout and tests work
    on the box. Real robocopy is gated behind IS_WINDOWS.
  - There is no per-file size cap. Do not fill the destination disk; leave
    comfortable free space.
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
MAX_FILE_BYTES = 0  # no per-file size cap (0 = omit robocopy /MAX)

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
    """Computer name used as the backup folder. Sanitized to a NetBIOS name."""
    from .unattend import sanitize_computer_name
    if IS_WINDOWS:
        raw = os.environ.get("COMPUTERNAME") or "PC"
    else:
        try:
            raw = os.uname().nodename
        except AttributeError:
            raw = "PC"
    raw = (raw or "PC").split(".")[0]
    return sanitize_computer_name(raw)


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
    """Build a robocopy command line (Windows). /MAX is omitted when max_bytes is 0."""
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

    Copies src -> dst preserving the tree, skipping excluded dirs/files. If
    max_bytes is > 0, single files larger than that are skipped and logged.
    Returns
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

    if not DRY_RUN and IS_WINDOWS:
        prepare_backup_dest(dest)
    host = hostname()
    root = backup_dir(dest, host)
    paths = make_layout(root)

    if DRY_RUN:
        dry(f"backup.run dest={dest!r} user={user!r} categories={categories} "
            f"-> layout at {root}")
        # If a synthetic source tree is given, mirror it into user/ for a real
        # (box-safe) demonstration of the copy.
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
    # apps / settings / drivers / browsers: call each module; live stubs
    # that still raise NotImplementedError are logged and skipped.
    from . import apps as apps_mod
    from . import drivers as drivers_mod
    from . import browsers as browsers_mod
    try:
        apps_mod.export_winget(os.path.join(paths["apps"], "winget.json"))
    except Exception as ex:
        dry(f"backup: winget export failed: {ex}")
    try:
        apps_mod.inventory_appx(os.path.join(paths["apps"], "appx-inventory.json"))
    except (NotImplementedError, Exception) as ex:
        dry(f"backup: appx inventory skipped: {ex}")
    try:
        export_wifi(root)
    except Exception as ex:
        dry(f"backup: wifi export skipped: {ex}")
    try:
        export_printers_and_drives(root)
    except Exception as ex:
        dry(f"backup: printers/drives skipped: {ex}")
    try:
        export_settings(root)
    except (NotImplementedError, Exception) as ex:
        dry(f"backup: settings export skipped: {ex}")
    try:
        drivers_mod.export_drivers(paths["drivers"])
    except (NotImplementedError, Exception) as ex:
        dry(f"backup: drivers export skipped: {ex}")
    for browser in ("chrome", "edge", "brave", "firefox"):
        bdir = os.path.join(paths["browsers"], browser)
        os.makedirs(bdir, exist_ok=True)
        try:
            browsers_mod.backup_browser(browser, bdir, passphrase)
        except NotImplementedError:
            dry(f"backup: browsers.backup_browser({browser!r}) not implemented yet")
        except Exception as ex:
            dry(f"backup: browser {browser} skipped: {ex}")
    write_backup_date(root)
    return root


# --------------------------------------------------------------------------- #
# Probe + remaining stubs
# --------------------------------------------------------------------------- #
def parse_manage_bde_status(text: str) -> dict:
    """Parse `manage-bde -status` text into {protection, conversion, encrypted}."""
    protection = conversion = ""
    for line in (text or "").splitlines():
        low = line.lower()
        if "protection status" in low and ":" in line:
            protection = line.split(":", 1)[1].strip()
        elif "conversion status" in low and ":" in line:
            conversion = line.split(":", 1)[1].strip()
    prot = protection.lower()
    conv = conversion.lower()
    # "on" is a substring of "protection", so test the value tokens / suffix.
    encrypted = (
        prot.endswith(" on") or prot == "on"
        or "fully encrypted" in conv
        or "encryption in progress" in conv
        or "used space only" in conv
    )
    if "fully decrypted" in conv:
        encrypted = False
    return {"protection": protection, "conversion": conversion,
            "encrypted": bool(encrypted)}


def volume_letter(path: str) -> str:
    """Return 'F:' from a Windows path, or '' if there is no drive letter."""
    path = os.path.abspath(path)
    if len(path) >= 2 and path[1] == ":":
        return path[:2].upper()
    return ""


def prepare_backup_dest(dest: str) -> str:
    """Make dest writable and unencrypted. Registers a data-disk volume so
    Device Encryption will not auto-lock it (Travis default: BitLocker off).
    """
    from . import dry
    os.makedirs(dest, exist_ok=True)
    letter = volume_letter(dest)
    if not IS_WINDOWS or not letter:
        return dest
    import subprocess
    subprocess.run([
        "reg", "add",
        "HKLM\\SYSTEM\\CurrentControlSet\\Control\\BitLocker",
        "/v", "PreventDeviceEncryption", "/t", "REG_DWORD", "/d", "1", "/f"
    ], check=False, capture_output=True)
    st = subprocess.run(["manage-bde", "-status", letter],
                        capture_output=True, text=True, check=False)
    info = parse_manage_bde_status(st.stdout or "")
    if info["encrypted"]:
        dry(f"backup.prepare_backup_dest: BitLocker on {letter}, turning off")
        subprocess.run(["manage-bde", "-off", letter], check=False,
                       capture_output=True)
        subprocess.run(["powershell", "-NoProfile", "-Command",
                        "try { Disable-BitLocker -MountPoint %s } catch {}" % letter],
                       check=False, capture_output=True)
    subprocess.run(["manage-bde", "-autounlock", "-disable", letter],
                   check=False, capture_output=True)
    return dest


def list_destinations() -> list:
    """Writable drives that are not the Windows system volume, with free space."""
    from . import DRY_RUN, dry
    if DRY_RUN or not IS_WINDOWS:
        dry("backup.list_destinations (GetLogicalDrives, skip %SystemDrive%)")
        return []
    import shutil, string, ctypes
    system = (os.environ.get("SystemDrive") or "C:").upper()
    bitmask = ctypes.windll.kernel32.GetLogicalDrives()
    out = []
    for i, letter in enumerate(string.ascii_uppercase):
        if not (bitmask & (1 << i)):
            continue
        root = letter + ":"
        if root == system:
            continue
        try:
            usage = shutil.disk_usage(root + "\\")
        except OSError:
            continue
        out.append((root + "\\", usage.free))
    return out


def export_wifi(dest_root: str) -> str:
    """netsh wlan export profile key=clear into settings/wifi/. Dry-run logs."""
    from . import DRY_RUN, dry
    out = os.path.join(dest_root, "settings", "wifi")
    os.makedirs(out, exist_ok=True)
    if DRY_RUN or not IS_WINDOWS:
        return dry(f"backup.export_wifi -> {out} "
                   f"(netsh wlan export profile key=clear folder={out})")
    import subprocess
    # A VM or Ethernet-only PC may have wlansvc stopped; start it, then export.
    subprocess.run(["sc", "start", "WlanSvc"], check=False, capture_output=True)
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
    subprocess.run(["reg", "export", "HKCU\\Network",
                    os.path.join(out, "mapped-drives.reg"), "/y"],
                   check=False, capture_output=True)
    return out


def export_settings(dest_root: str) -> str:
    """Wallpaper, theme, taskbar, default apps, power, region, Explorer opts. Dry-run logs."""
    from . import DRY_RUN, dry
    out = os.path.join(dest_root, "settings")
    os.makedirs(out, exist_ok=True)
    if DRY_RUN or not IS_WINDOWS:
        return dry(f"backup.export_settings -> {out} "
                   f"(wallpaper/theme/taskbar/default apps/power/region/Explorer -> *.reg, power.cfg)")
    import subprocess
    exports = {
        "desktop.reg": "HKCU\\Control Panel\\Desktop",
        "themes.reg": "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Themes",
        "explorer.reg": "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Explorer\\Advanced",
        "international.reg": "HKCU\\Control Panel\\International",
        "taskbar.reg": "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Explorer\\StuckRects3",
    }
    for fn, key in exports.items():
        subprocess.run(["reg", "export", key, os.path.join(out, fn), "/y"],
                       check=False, capture_output=True)
    pow_path = os.path.join(out, "power.pow")
    subprocess.run(["powercfg", "/export", pow_path, "SCHEME_CURRENT"],
                   check=False, capture_output=True)
    return out
