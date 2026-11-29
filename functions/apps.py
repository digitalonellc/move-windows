r"""apps.py - application inventory and reinstall.

winget is the primary engine; it is a best-effort reinstall LIST, not a backup.

Capture (source)
----------------
  - winget export -o winget.json --accept-source-agreements. winget warns about
    apps it cannot match to a source; record those.
  - Also run `winget list` and Get-Package / Get-AppxPackage to build a FULL
    inventory (appx-inventory.json), because winget export omits:
      * most Microsoft Store apps (only ones winget itself installed are tracked)
      * inbox/provisioned Windows apps
      * shared runtimes (.NET, VC++ redists)
  - Write unmatched.txt: everything installed that winget cannot reinstall, for
    manual handling, with source hints where known (Store link, vendor URL).

Restore (target)
----------------
  - winget import -i winget.json --accept-package-agreements
    --accept-source-agreements. Installs serially; already-installed/unavailable
    are skipped with a notice.
  - Try the msstore source for Store apps where an ID is known.
  - Present unmatched.txt so the user installs the rest by hand.
  - Install apps BEFORE restoring their AppData/settings (see restore.py order).

Everything here is a stub; nothing runs yet.
"""


def export_winget(out_path: str) -> list:
    """winget export; return the list of unmatched app names. STUB."""
    from . import DRY_RUN, dry
    if DRY_RUN:
        dry(f"apps.export_winget -> {out_path!r} (winget export + record unmatched)")
        return []
    raise NotImplementedError


def inventory_appx(out_path: str) -> None:
    """Get-AppxPackage / Get-Package full inventory for the gaps winget misses. STUB."""
    raise NotImplementedError


def write_unmatched(out_path: str, unmatched: list) -> None:
    """Write unmatched.txt with source hints. STUB."""
    raise NotImplementedError


def import_winget(json_path: str) -> None:
    """winget import, accepting agreements; skip already-installed. STUB."""
    from . import DRY_RUN, dry
    if DRY_RUN:
        return dry(f"apps.import_winget {json_path!r} (winget import, skip installed)")
    raise NotImplementedError
