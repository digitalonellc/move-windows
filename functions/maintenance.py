"""Old-revision archival, temp cleanup, and backup-set listing/rename/delete.

Cleanup never deletes a real backup: anything under move-windows-backups/<host>,
sync-linux-backups/<host>, personal-data, popos-profile, or a completed set
(BACKUP-DATE). It only removes kit-created junk: staging dirs, partial
archives, .tmp files, and kit caches.
"""
from __future__ import annotations

import os
import re
import shutil
import time

OLD_REV_NAME = "Old revisions"
VERSION_DIR_RE = re.compile(r"^move-windows-v\d+\.\d+[\w.-]*$")
VERSION_ZIP_RE = re.compile(r"^move-windows-v\d+\.\d+[\w.-]*\.(zip|tar\.gz|tgz)$", re.I)
PROTECTED_DIR_NAMES = {
    "move-windows-backups", "sync-linux-backups", "linux-backup",
    "personal-data", "popos-profile",
}
LIVE_DEFAULTS = ("/data/move-windows", "/data/sync-linux-v4")

JUNK_FILE_RE = re.compile(
    r"^.+\.(tmp|partial|tar\.partial|tgz\.partial|tar\.gz\.partial)$",
    re.I,
)
JUNK_DIR_RE = re.compile(r"^(staging|\.staging|\.tmp|move-windows-staging.*)$", re.I)


def human_size(n: int) -> str:
    n = int(n or 0)
    for u in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or u == "TB":
            return f"{n:.1f} {u}" if u != "B" else f"{n} B"
        n /= 1024
    return f"{n:.1f} TB"


def dir_size(path: str) -> int:
    total = 0
    try:
        if os.path.isfile(path):
            return os.path.getsize(path)
        for root, dirs, files in os.walk(path, followlinks=False):
            dirs[:] = [d for d in dirs if d not in (".git",)]
            for fn in files:
                fp = os.path.join(root, fn)
                try:
                    if not os.path.islink(fp):
                        total += os.path.getsize(fp)
                except OSError:
                    pass
    except OSError:
        return 0
    return total


def read_backup_date(path: str) -> str:
    try:
        with open(os.path.join(path, "BACKUP-DATE")) as f:
            return f.read().strip()
    except OSError:
        try:
            return time.strftime("%Y-%m-%d %H:%M", time.localtime(os.path.getmtime(path)))
        except OSError:
            return ""


def is_completed_backup(path: str) -> bool:
    if not path or not os.path.isdir(path):
        return False
    if os.path.isfile(os.path.join(path, "BACKUP-DATE")):
        return True
    parent = os.path.basename(os.path.dirname(path))
    if parent == "move-windows-backups" and (
        os.path.isdir(os.path.join(path, "user")) or os.path.isdir(os.path.join(path, "apps"))
    ):
        return True
    return False


def is_protected_path(path: str) -> bool:
    path = os.path.abspath(path or "")
    if not path:
        return False
    parts = path.replace("\\", "/").split("/")
    if any(p in PROTECTED_DIR_NAMES for p in parts):
        return True
    cur = path if os.path.isdir(path) else os.path.dirname(path)
    for _ in range(12):
        if not cur or cur == os.path.dirname(cur):
            break
        if is_completed_backup(cur):
            return True
        cur = os.path.dirname(cur)
    return False


def _unique_dest(dest: str) -> str:
    if not os.path.exists(dest):
        return dest
    stamp = time.strftime("%Y%m%d-%H%M%S")
    base, ext = os.path.splitext(dest)
    if dest.endswith(".tar.gz"):
        base, ext = dest[:-7], ".tar.gz"
    cand = f"{base}-{stamp}{ext}"
    n = 1
    while os.path.exists(cand):
        cand = f"{base}-{stamp}-{n}{ext}"
        n += 1
    return cand


def old_revisions_dir(desktop: str) -> str:
    d = os.path.join(desktop, OLD_REV_NAME)
    os.makedirs(d, exist_ok=True)
    return d


def archive_old_revisions(current_version: str, documents: str, desktop: str,
                          extra_roots=None, live_roots=None, kit_prefixes=None):
    current_version = (current_version or "").strip()
    prefixes = tuple(kit_prefixes or ("move-windows",))
    live = {os.path.abspath(p) for p in (live_roots if live_roots is not None else LIVE_DEFAULTS) if p}
    dest_root = old_revisions_dir(desktop)
    live.add(os.path.abspath(dest_root))
    current_names = set()
    for pre in prefixes:
        current_names.add(f"{pre}-v{current_version}")
        current_names.add(f"{pre}-v{current_version}.zip")
        current_names.add(f"{pre}-v{current_version}.tar.gz")
        current_names.add(f"{pre}-v{current_version}.tgz")

    dir_re = re.compile(r"^(" + "|".join(re.escape(p) for p in prefixes) + r")-v\d+\.\d+[\w.-]*$")
    zip_re = re.compile(r"^(" + "|".join(re.escape(p) for p in prefixes) + r")-v\d+\.\d+[\w.-]*\.(zip|tar\.gz|tgz)$", re.I)

    moved = []
    for root in [documents, desktop, *(extra_roots or [])]:
        if not root or not os.path.isdir(root):
            continue
        if os.path.abspath(root) == os.path.abspath(dest_root):
            continue
        try:
            names = os.listdir(root)
        except OSError:
            continue
        for name in names:
            if name == OLD_REV_NAME:
                continue
            src = os.path.join(root, name)
            try:
                abspath = os.path.abspath(src)
            except OSError:
                continue
            if abspath in live or any(abspath == p or abspath.startswith(p + os.sep) for p in live):
                continue
            if is_protected_path(src):
                continue
            if name in current_names:
                continue
            ok = (os.path.isdir(src) and dir_re.match(name)) or (os.path.isfile(src) and zip_re.match(name))
            if not ok:
                continue
            dest = _unique_dest(os.path.join(dest_root, name))
            shutil.move(src, dest)
            moved.append((src, dest))
    return moved


def _is_junk_name(name: str, is_dir: bool) -> bool:
    if is_dir:
        return bool(JUNK_DIR_RE.match(name))
    return bool(JUNK_FILE_RE.match(name))


def cleanup_temp(extra_roots=None, cache_dir=None, dry_run=False):
    removed, skipped, errors = [], [], []
    freed = 0
    if cache_dir is None:
        if os.name == "nt":
            cache_dir = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "move-windows-kit")
        else:
            cache_dir = os.path.join(os.path.expanduser("~"), ".cache", "move-windows-kit")
    tmp = os.environ.get("TEMP") or os.environ.get("TMP") or os.environ.get("TMPDIR") or "/tmp"
    roots = []
    for d in (tmp, cache_dir, *(extra_roots or [])):
        if d and d not in roots:
            roots.append(d)

    def consider(path, force=False):
        nonlocal freed
        if is_protected_path(path):
            skipped.append(path)
            return
        name = os.path.basename(path)
        if name in ("last-run.log", "answers.json"):
            skipped.append(path)
            return
        is_dir = os.path.isdir(path) and not os.path.islink(path)
        if not force and not _is_junk_name(name, is_dir):
            # Also pick up kit-prefixed temp folders under TEMP.
            if not (is_dir and name.lower().startswith("move-windows-") and "backup" not in name.lower()):
                return
        sz = dir_size(path)
        if dry_run:
            removed.append(path)
            freed += sz
            return
        try:
            if os.path.islink(path) or os.path.isfile(path):
                os.remove(path)
            else:
                shutil.rmtree(path)
            removed.append(path)
            freed += sz
        except OSError as ex:
            errors.append(f"{path}: {ex}")

    for root in roots:
        if not os.path.exists(root):
            continue
        if is_protected_path(root):
            skipped.append(root)
            continue
        try:
            for name in os.listdir(root):
                consider(os.path.join(root, name))
        except OSError as ex:
            errors.append(f"{root}: {ex}")
    return {"removed": removed, "skipped": skipped, "bytes": freed, "errors": errors,
            "summary": f"Removed {len(removed)} item(s), {human_size(freed)}. This did not delete any backup."}


def list_backup_records(paths):
    out, have = [], set()
    for path in paths or []:
        path = os.path.abspath(path)
        if path in have or not os.path.isdir(path):
            continue
        have.add(path)
        host = os.path.basename(path.rstrip("\\/")) or path
        size = dir_size(path)
        out.append({
            "path": path,
            "host": host,
            "date": read_backup_date(path) or "no date",
            "size": size,
            "size_label": human_size(size),
        })
    out.sort(key=lambda r: r["date"], reverse=True)
    return out


def rename_backup(path: str, new_name: str) -> str:
    path = os.path.abspath(path)
    if not is_completed_backup(path) and not is_protected_path(path):
        raise ValueError(f"Not a recognized backup: {path}")
    new_name = (new_name or "").strip()
    if not new_name or new_name in (".", "..") or "/" in new_name or "\\" in new_name:
        raise ValueError("New name must be a single folder name.")
    dest = os.path.join(os.path.dirname(path), new_name)
    if os.path.exists(dest):
        raise ValueError(f"Already exists: {dest}")
    shutil.move(path, dest)
    return dest


def delete_backup(path: str) -> None:
    path = os.path.abspath(path)
    parent = os.path.basename(os.path.dirname(path))
    if not is_completed_backup(path) and parent not in PROTECTED_DIR_NAMES:
        raise ValueError(f"Not a recognized backup: {path}")
    shutil.rmtree(path)
