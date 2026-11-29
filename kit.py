#!/usr/bin/env python3
"""move-windows: a step-through Tk wizard to back up, reinstall, and restore a
Windows PC, including seamless browser-session transfer.

This is the 0.1.0 scaffold. The window and page flow are stubbed so the UX shape
matches move-linux (instant-open Tk, Welcome -> questions -> Summary -> Run, with
selectable single steps). The real work lives in the functions/ package, which is
stubbed for now.

Design mirrors move-linux/kit.py:
  - Pages are plain dicts: title, intro, fields, a validate() and a steps()
    builder, and a summary() line.
  - A Wizard walks Welcome -> per-step question pages -> Summary -> Run.
  - Probes (drives, backups, ISOs) run in the background so the window opens
    instantly.

Nothing here mounts, writes, or installs anything yet.
"""

from __future__ import annotations

import os
import sys

VERSION = (os.path.join(os.path.dirname(os.path.abspath(__file__)), "VERSION"))
try:
    with open(VERSION) as _f:
        VERSION = _f.read().strip()
except OSError:
    VERSION = "0.1.0"

APP_NAME = "move-windows"

# Default backup layout: <drive>/move-windows-backups/<hostname>  (loose files).
BACKUP_DIR = "move-windows-backups"


def hostname() -> str:
    """Best-effort computer name, used for the backup subfolder."""
    return os.environ.get("COMPUTERNAME") or os.uname().nodename if hasattr(os, "uname") else "PC"


# --------------------------------------------------------------------------- #
# Pages
# --------------------------------------------------------------------------- #
def pages():
    """Return the ordered page registry.

    Each entry is a dict shaped like move-linux's pages(): title, intro, fields,
    validate, steps, summary. Steps are stubs for 0.1.0 and run nothing.
    """
    P = {}

    P["welcome"] = dict(
        title="Welcome",
        intro=(
            "This wizard backs up this PC, makes a hands-off Windows 11 Pro "
            "installer USB, reinstalls, and restores your files, settings, apps "
            "and browser sessions.\n\n"
            "Pick Reinstall this computer, Restore after a reinstall, or tick "
            "single steps."
        ),
        fields=[
            dict(key="mode", label="What do you want to do?", type="choice",
                 source=lambda: [
                     ("reinstall", "Reinstall this computer"),
                     ("restore", "Restore after a reinstall"),
                     ("backup", "Back up only"),
                     ("steps", "Pick single steps"),
                 ]),
        ],
        summary=lambda v, W: f"Mode: {v.get('mode', 'reinstall')}",
    )

    # ---- Backup -----------------------------------------------------------
    P["backup"] = dict(
        title="Back up",
        intro=(
            "Back up user folders, selected app data, an app inventory, Wi-Fi "
            "profiles, printers, mapped drives, drivers, and your browser "
            "sessions to a drive that is not being wiped."
        ),
        fields=[
            dict(key="dest", label="Back up to", type="choice", browse=True,
                 source=lambda: []),  # TODO: functions.backup.list_destinations()
            dict(key="appdata", label="App data to include", default="browsers,common"),
            dict(key="passphrase", label="Kit passphrase (protects browser keys)",
                 type="secret"),
        ],
        validate=lambda v, W: ([] if v.get("dest") else ["Pick a backup drive."], []),
        steps=lambda v, W: [],  # TODO: functions.backup.run(...)
        summary=lambda v, W: f"Back up to {os.path.join(v.get('dest', ''), BACKUP_DIR, hostname())}",
    )

    # ---- Restore ----------------------------------------------------------
    P["restore"] = dict(
        title="Restore",
        intro=(
            "Bring your files, settings, apps, app data and browser sessions "
            "back from a backup. After this, each browser opens exactly as you "
            "left it."
        ),
        fields=[
            dict(key="src", label="Restore from", type="choice", browse=True,
                 source=lambda: []),  # TODO: functions.restore.list_sources()
            dict(key="only", label="Only these categories", default=""),
            dict(key="skip", label="Skip these categories", default=""),
            dict(key="passphrase", label="Kit passphrase (unlocks browser keys)",
                 type="secret"),
        ],
        validate=lambda v, W: ([] if v.get("src") else ["Pick a backup to restore from."], []),
        steps=lambda v, W: [],  # TODO: functions.restore.run(...)
        summary=lambda v, W: f"Restore from {v.get('src', '')}",
    )

    # ---- Reinstall --------------------------------------------------------
    P["reinstall"] = dict(
        title="Reinstall",
        intro=(
            "Back up, write a Ventoy installer USB with your Windows 11 26H2 Pro "
            "ISO and an unattended answer file (local account, OOBE skipped, "
            "drivers), then reboot into a hands-off install. The first start "
            "restores everything and drops a 'Restore my files' icon."
        ),
        fields=[
            dict(key="iso", label="Windows 11 26H2 Pro ISO", type="file", browse=True),
            dict(key="usb", label="Installer USB", type="choice", source=lambda: []),
            dict(key="user", label="Local account name", default=""),
            dict(key="host", label="Computer name", default=hostname()),
            dict(key="password", label="Account password", type="secret"),
            dict(key="dest", label="Back up to (not the wiped disk)", type="choice",
                 browse=True, source=lambda: []),
        ],
        validate=lambda v, W: (
            [m for m in (
                None if v.get("iso") else "Pick a Windows 11 26H2 Pro ISO.",
                None if v.get("usb") else "Pick an installer USB.",
            ) if m],
            [],
        ),
        steps=lambda v, W: [],  # TODO: backup -> unattend -> ventoy USB -> reboot
        summary=lambda v, W: "Back up, make the USB, reboot and reinstall.",
    )

    return P


# --------------------------------------------------------------------------- #
# Wizard (Tk)
# --------------------------------------------------------------------------- #
class Wizard:
    """Walks pages in order: Welcome -> questions -> Summary -> Run.

    0.1.0 scaffold: renders a Welcome page and stub question pages so the flow is
    visible. Field widgets, background probes, progress and the live log are
    TODO and will follow the move-linux implementation.
    """

    def __init__(self, P):
        self.P = P
        self.values = {}

    def order(self, mode):
        """Pages to show for a chosen mode."""
        if mode == "backup":
            return ["backup"]
        if mode == "restore":
            return ["restore"]
        if mode == "reinstall":
            return ["reinstall"]
        return ["backup", "restore", "reinstall"]  # "steps": offer all


def run_tk(P):
    """Open the Tk window. Stub: shows Welcome and a placeholder next page."""
    import tkinter as tk
    from tkinter import ttk

    root = tk.Tk()
    root.title(f"{APP_NAME} v{VERSION}")
    root.geometry("760x520")

    header = ttk.Label(root, text=f"{APP_NAME}", font=("TkDefaultFont", 16, "bold"))
    header.pack(anchor="w", padx=16, pady=(14, 0))

    body = ttk.Frame(root, padding=16)
    body.pack(fill="both", expand=True)

    w = P["welcome"]
    ttk.Label(body, text=w["title"], font=("TkDefaultFont", 13, "bold")).pack(anchor="w")
    ttk.Label(body, text=w["intro"], wraplength=680, justify="left").pack(anchor="w", pady=10)

    ttk.Label(body, text="(0.1.0 scaffold — pages and steps are stubs.)",
              foreground="#888").pack(anchor="w", pady=20)

    nav = ttk.Frame(root, padding=10)
    nav.pack(fill="x")
    ttk.Button(nav, text="Quit", command=root.destroy).pack(side="right")
    ttk.Button(nav, text="Next", command=root.destroy).pack(side="right", padx=6)

    root.mainloop()


def headless(argv):
    """Text summary without a window (for a self-test or no-display run)."""
    P = pages()
    print(f"{APP_NAME} v{VERSION} — {len(P)} pages")
    for pid, p in P.items():
        print(f"  - {pid}: {p['title']}")
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if "--help" in argv or "-h" in argv:
        print(f"{APP_NAME} v{VERSION}")
        print("usage: kit.py [--headless] [--self-test] [--help]")
        return 0
    if "--self-test" in argv or "--headless" in argv:
        return headless(argv)
    try:
        run_tk(pages())
    except Exception as ex:  # pragma: no cover - display may be missing
        print(f"Tk not available ({ex}); run with --headless for a text summary.")
        return headless(argv)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
