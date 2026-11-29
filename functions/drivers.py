r"""drivers.py - export and reinject device drivers.

Source (backup):
  - pnputil /export-driver * <dest>/drivers/  (all third-party .inf packages;
    inbox drivers ship with Windows).

Target (restore):
  - pnputil /add-driver <dir>\*.inf /subdirs /install for anything the fresh
    install is missing (Wi-Fi, chipset, GPU on an offline first boot).

Boot-critical storage drivers for the installer itself are handled by
unattend.py (windowsPE DriverPaths), not here.

Real pnputil runs only on Windows; off Windows the entrypoints log in dry-run.
"""

import os

IS_WINDOWS = os.name == "nt"


def export_drivers(dest_dir: str) -> str:
    """pnputil /export-driver * <dest_dir>. Dry-run logs; real run Windows-only."""
    from . import DRY_RUN, dry
    os.makedirs(dest_dir, exist_ok=True)
    if DRY_RUN or not IS_WINDOWS:
        return dry(f"drivers.export_drivers -> {dest_dir!r} "
                   f"(pnputil /export-driver * {dest_dir})")
    import subprocess
    subprocess.run(["pnputil", "/export-driver", "*", dest_dir], check=False)
    return dest_dir


def install_drivers(src_dir: str) -> str:
    """pnputil /add-driver *.inf /subdirs /install. Dry-run logs; Windows-only."""
    from . import DRY_RUN, dry
    if DRY_RUN or not IS_WINDOWS:
        return dry(f"drivers.install_drivers {src_dir!r} "
                   f"(pnputil /add-driver {os.path.join(src_dir, '*.inf')} "
                   f"/subdirs /install)")
    import subprocess
    subprocess.run(["pnputil", "/add-driver",
                    os.path.join(src_dir, "*.inf"), "/subdirs", "/install"],
                   check=False)
    return src_dir
