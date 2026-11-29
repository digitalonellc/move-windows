r"""drivers.py - export and reinject device drivers.

Source (backup):
  - pnputil /export-driver * <dest>/drivers/  (exports all third-party .inf
    driver packages; inbox drivers come with Windows).
  - Optionally record a PnP device manifest for a post-install gap report.

Target (restore):
  - pnputil /add-driver <dir>\\*.inf /subdirs /install for any device the fresh
    install is missing (e.g. Wi-Fi, chipset, GPU on an offline first boot).
  - Boot-critical storage drivers for the installer itself are handled separately
    by unattend.py (windowsPE DriverPaths), not here.

Everything here is a stub; nothing runs yet.
"""


def export_drivers(dest_dir: str) -> None:
    """pnputil /export-driver * <dest_dir>. STUB."""
    from . import DRY_RUN, dry
    if DRY_RUN:
        return dry(f"drivers.export_drivers -> {dest_dir!r} (pnputil /export-driver *)")
    raise NotImplementedError


def install_drivers(src_dir: str) -> None:
    """pnputil /add-driver *.inf /subdirs /install for missing drivers. STUB."""
    from . import DRY_RUN, dry
    if DRY_RUN:
        return dry(f"drivers.install_drivers {src_dir!r} (pnputil /add-driver *.inf /subdirs /install)")
    raise NotImplementedError
