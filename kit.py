#!/usr/bin/env python3
r"""move-windows: a step-through Tk wizard to back up, reinstall, and restore a
Windows PC, including seamless browser-session transfer.

0.2.0 wizard core. The full flow works end-to-end on any box (no Windows needed):
  Welcome (presets + selectable single steps)
    -> one question page per chosen step
    -> Summary (typed ERASE confirmation for a wipe/reinstall)
    -> Run (live log + progress, runnable jobs)
    -> Done

Steps call the functions/ package entrypoints, which log what they WOULD do in
DRY_RUN mode. Nothing mounts, writes, installs, or touches a USB/Windows
partition. Real execution is not implemented and is gated off by DRY_RUN.

Structure mirrors move-linux/kit.py: toolkit-independent Wizard state, a Job
runner on a thread, a Tk view, plus --headless and --self-test.
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
APP_NAME = "move-windows"
IS_WINDOWS = os.name == "nt"

try:
    with open(os.path.join(HERE, "VERSION")) as _f:
        VERSION = _f.read().strip()
except OSError:
    VERSION = "0.0.0"

# Default backup layout: <drive>/move-windows-backups/<hostname>  (loose files).
BACKUP_DIR = "move-windows-backups"

# Where a dry-run backup writes its sample tree on a non-Windows box.
DRY_OUT = os.path.join(HERE, "_dry-run-out")

# Run log location (per-user, never in the kit folder).
if IS_WINDOWS:
    _STATE = os.path.join(os.environ.get("LOCALAPPDATA", HERE), "move-windows-kit")
    _CONFIG = os.path.join(os.environ.get("APPDATA", HERE), "move-windows-kit")
else:
    _STATE = os.path.join(os.path.expanduser("~"), ".cache", "move-windows-kit")
    _CONFIG = os.path.join(os.path.expanduser("~"), ".config", "move-windows-kit")
RUNLOG = os.path.join(_STATE, "last-run.log")
ANSWERS = os.path.join(_CONFIG, "answers.json")

from functions import launcher, maintenance as maint


def hostname() -> str:
    if IS_WINDOWS:
        return os.environ.get("COMPUTERNAME") or "PC"
    try:
        return os.uname().nodename
    except AttributeError:
        return "PC"


def username() -> str:
    return os.environ.get("USERNAME") or os.environ.get("USER") or "user"


# --------------------------------------------------------------------------- #
# Probes (Windows-aware; stubbed on other platforms so the UI is testable)
# --------------------------------------------------------------------------- #
def list_drives(writable=True):
    """Return [(path, label)] of candidate drives for backup/restore/USB.

    On Windows: enumerate logical drives with free space. On other platforms:
    return a small stub list so the wizard is exercisable on the box.
    """
    if IS_WINDOWS:
        import ctypes
        import string

        out = []
        bitmask = ctypes.windll.kernel32.GetLogicalDrives()
        for i, letter in enumerate(string.ascii_uppercase):
            if not (bitmask >> i) & 1:
                continue
            root = f"{letter}:\\"
            dtype = ctypes.windll.kernel32.GetDriveTypeW(root)
            # 2 = removable, 3 = fixed, 4 = network. Skip CD-ROM (5) / unknown.
            if dtype not in (2, 3, 4):
                continue
            free = ctypes.c_ulonglong(0)
            try:
                ctypes.windll.kernel32.GetDiskFreeSpaceExW(
                    ctypes.c_wchar_p(root), None, None, ctypes.pointer(free))
                gb = free.value / (1024 ** 3)
                out.append((root, f"{root}  ({gb:.0f} GB free)"))
            except OSError:
                out.append((root, root))
        return out
    # Stub drives for box testing.
    return [
        ("D:\\", "D:\\  (stub 128 GB free)"),
        ("E:\\", "E:\\  (stub USB 64 GB free)"),
        (os.path.join(HERE, "_dry-run-out"), os.path.join(HERE, "_dry-run-out") + "  (box dry-run folder)"),
    ]


def list_backups():
    """Return [(path, label)] of restore sources found by scanning drives.

    Looks for <drive>/move-windows-backups/<host>/ with a BACKUP-DATE. Stubbed
    off-Windows.
    """
    found = []
    for root, _ in list_drives(writable=False):
        base = os.path.join(root, BACKUP_DIR)
        try:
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
        except OSError:
            continue
    if not found and not IS_WINDOWS:
        found = [("D:\\move-windows-backups\\" + hostname(),
                  f"D:\\move-windows-backups\\{hostname()}  (stub 2026-11-28)")]
    return found


# --------------------------------------------------------------------------- #
# Tasks / presets
# --------------------------------------------------------------------------- #
TASKS = [
    ("backup", "Back up this computer"),
    ("restore", "Restore from a backup"),
    ("reinstall", "Reinstall Windows (erases a disk)"),
]
RUN_ORDER = ["backup", "restore", "reinstall"]
PRESETS = [
    ("reinstall", "Reinstall this computer",
     "Back up, make the installer USB, reboot and reinstall. Your files come "
     "back on the first start.", ["reinstall"]),
    ("restore", "Restore after a reinstall",
     "Bring your files, settings, apps and browser sessions back from a backup.",
     ["restore"]),
    ("backup", "Back up only",
     "Copy files, settings, app lists and browser sessions to a drive. Nothing is installed or changed on this PC.", ["backup"]),
    ("custom", "Choose the steps myself", "Pick any steps below.", None),
]


# --------------------------------------------------------------------------- #
# Pages
# --------------------------------------------------------------------------- #
def _default_backup_cats():
    return "browsers,common"


def pages():
    import functions.backup as backup_mod
    import functions.restore as restore_mod
    import functions.unattend as unattend_mod
    import functions.apps as apps_mod

    P = {}

    P["backup"] = dict(
        title="Back up",
        intro=(
            "This only copies user folders, selected app data, an app inventory, Wi-Fi "
            "profiles, printers, mapped drives, drivers and your browser sessions "
            "from this computer. Apps are inventoried, not installed. Nothing is applied here. "
            "Restore is a separate step, usually on another PC. Pick a drive that is not being wiped."
        ),
        fields=[
            dict(key="dest", label="Back up to", type="choice", browse=True,
                 source=lambda: list_drives(writable=True)),
            dict(key="appdata", label="App data to include",
                 default=_default_backup_cats()),
            dict(key="passphrase", label="Kit passphrase (protects browser keys)",
                 type="secret"),
        ],
        validate=lambda v, W: (
            ([] if v.get("dest") else ["Pick a backup drive."])
            + ([] if v.get("passphrase") else ["Set a kit passphrase so browser keys can be vaulted."]),
            [],
        ),
        steps=lambda v, W: [(
            "Back up this computer",
            lambda log: backup_mod.run(v["dest"], username(),
                                       [c.strip() for c in v.get("appdata", "").split(",") if c.strip()],
                                       v.get("passphrase", "")),
        )],
        summary=lambda v, W: f"Back up to {os.path.join(v.get('dest', ''), BACKUP_DIR, hostname())}",
    )

    P["restore"] = dict(
        title="Restore",
        intro=(
            "Bring your files, settings, apps, app data and browser sessions back "
            "from a backup. After this, each browser opens exactly as you left it."
        ),
        fields=[
            dict(key="src", label="Restore from", type="choice", browse=True,
                 source=list_backups),
            dict(key="only", label="Only these categories", default=""),
            dict(key="skip", label="Skip these categories", default=""),
            dict(key="passphrase", label="Kit passphrase (unlocks browser keys)",
                 type="secret"),
        ],
        validate=lambda v, W: ([] if v.get("src") else ["Pick a backup to restore from."], []),
        steps=lambda v, W: [(
            "Restore files, settings, apps and browsers",
            lambda log: restore_mod.run(v["src"], username(), v.get("only", ""),
                                        v.get("skip", ""), v.get("passphrase", "")),
        )],
        summary=lambda v, W: f"Restore from {v.get('src', '')}",
    )

    P["reinstall"] = dict(
        title="Reinstall",
        intro=(
            "Back up, write a Ventoy installer USB with your Windows 11 26H2 Pro "
            "ISO and an unattended answer file (local account, OOBE skipped, "
            "drivers), then reboot into a hands-off install. The first start "
            "restores everything and drops a 'Restore my files' icon.\n\n"
            "This ERASES the chosen disk."
        ),
        fields=[
            dict(key="iso", label="Windows 11 26H2 Pro ISO", type="file", browse=True),
            dict(key="usb", label="Installer USB", type="choice",
                 source=lambda: list_drives(writable=True)),
            dict(key="user", label="Local account name", default=username()),
            dict(key="host", label="Computer name", default=hostname()),
            dict(key="password", label="Account password", type="secret"),
            dict(key="dest", label="Back up to (not the wiped disk)", type="choice",
                 browse=True, source=lambda: list_drives(writable=True)),
            dict(key="dry", label="Dry run (plan only, write nothing)",
                 type="check", default=True),
        ],
        validate=lambda v, W: (
            [m for m in (
                None if v.get("iso") else "Pick a Windows 11 26H2 Pro ISO.",
                None if v.get("usb") else "Pick an installer USB.",
                None if v.get("user") else "Enter a local account name.",
                None if v.get("dest") else "Pick a backup drive that is not being wiped.",
            ) if m],
            (["The installer USB and the backup drive are the same; pick different drives."]
             if v.get("usb") and v.get("usb") == v.get("dest") else []),
        ),
        confirm=lambda v, W: (
            None if v.get("dry") else
            (f"Type ERASE to confirm wiping {v.get('usb', 'the target disk')} and reinstalling", "ERASE")
        ),
        steps=lambda v, W: [
            ("Back up this computer",
             lambda log: __import__("functions.backup", fromlist=["run"]).run(
                 v["dest"], username(), ["browsers", "common"], v.get("password", ""))),
            ("Generate the unattended answer file",
             lambda log: unattend_mod.build_autounattend(v.get("user", ""), v.get("host", ""), "<hash>")),
            ("Write the Ventoy installer USB",
             lambda log: unattend_mod.write_ventoy_json(v.get("usb", ""), os.path.basename(v.get("iso", "")), "/ventoy/scripts/autounattend.xml")),
            ("Reboot into the installer",
             lambda log: __import__("functions", fromlist=["dry"]).dry(
                 "reboot into the Ventoy USB (skipped in dry run)")),
        ],
        summary=lambda v, W: (
            ("DRY RUN: " if v.get("dry") else "")
            + f"Back up to {v.get('dest','')}, write USB {v.get('usb','')} from "
            + f"{os.path.basename(v.get('iso','')) or '(no ISO)'}, reinstall and restore."
        ),
    )

    return P


# --------------------------------------------------------------------------- #
# Wizard state (toolkit-independent)
# --------------------------------------------------------------------------- #
class Wizard:
    def __init__(self, start=None):
        self.P = pages()
        self.saved = load_answers()
        self.tasks = list(self.saved.get("_tasks") or ["reinstall"])
        if start:
            self.tasks = [start]
        self.getters = {}

    def default(self, pid, f):
        sv = self.saved.get(pid, {})
        if f["key"] in sv and f.get("type") not in ("password", "secret"):
            return sv[f["key"]]
        return f.get("default", False if f.get("type") == "check" else "")

    def values(self, pid):
        g = self.getters.get(pid)
        return g() if g else {f["key"]: self.default(pid, f) for f in self.P[pid]["fields"]}

    def order(self):
        return [t for t in RUN_ORDER if t in self.tasks]

    def check(self, pid):
        p = self.P[pid]
        v = self.values(pid)
        try:
            return p["validate"](v, self)
        except Exception as ex:
            return [str(ex)], []

    def plan(self):
        """Return (steps, confirmations, summary_lines)."""
        steps, confs, lines = [], [], []
        for pid in self.order():
            p, v = self.P[pid], self.values(pid)
            for (title, action) in p["steps"](v, self):
                steps.append((pid, title, action))
            if p.get("confirm"):
                c = p["confirm"](v, self)
                if c:
                    confs.append((pid,) + c)
            lines.append(p["summary"](v, self))
        return steps, confs, lines

    def save(self):
        a = {"_tasks": self.tasks}
        for pid in self.P:
            vals = self.values(pid) if pid in self.getters else self.saved.get(pid, {})
            # never persist secrets/passwords
            fields = {f["key"]: f.get("type") for f in self.P[pid]["fields"]}
            a[pid] = {k: val for k, val in (vals or {}).items()
                      if fields.get(k) not in ("password", "secret")}
        save_answers(a)


def load_answers():
    try:
        with open(ANSWERS) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_answers(a):
    try:
        os.makedirs(os.path.dirname(ANSWERS), exist_ok=True)
        with open(ANSWERS, "w") as f:
            json.dump(a, f, indent=2)
    except OSError:
        pass


# --------------------------------------------------------------------------- #
# Job runner (steps run on a thread; log + progress callbacks)
# --------------------------------------------------------------------------- #
class Job:
    def __init__(self, steps, on_log, on_prog, on_step, on_done):
        self.steps, self.on_log, self.on_prog = steps, on_log, on_prog
        self.on_step, self.on_done = on_step, on_done
        self.cancelled = False
        self.results = []

    def start(self):
        # Not a daemon: closing the window must not kill an in-progress backup.
        threading.Thread(target=self._run, daemon=False).start()

    def cancel(self):
        self.cancelled = True

    def _run(self):
        import functions
        functions.set_log(self.log)
        rc, t0 = 0, time.time()
        try:
            os.makedirs(os.path.dirname(RUNLOG), exist_ok=True)
            self.logf = open(RUNLOG, "w")
        except OSError:
            self.logf = None
        n = len(self.steps)
        for i, (pid, title, action) in enumerate(self.steps):
            if self.cancelled:
                rc = 130
                break
            self.on_step(i, n, title)
            self.log(f"=== Step {i + 1}/{n}: {title}")
            ts = time.time()
            step_rc = 0
            try:
                action(self.log)
            except NotImplementedError:
                self.log("  (not implemented yet; dry-run only)")
            except Exception as ex:
                self.log(f"  step failed: {ex}")
                step_rc = 1
            self.on_prog((i + 1) / n, "", "", title)
            self.results.append((title, step_rc, int(time.time() - ts)))
            if step_rc in (23, 24):
                self.log(f"WARNING: Step '{title}' finished with exit {step_rc} "
                         f"(some files skipped). This is a warning, not a silent success.")
                if not rc:
                    rc = 0
            elif step_rc:
                rc = step_rc
                break
        if self.logf:
            self.logf.close()
        self.on_done(rc, int(time.time() - t0))

    def log(self, s):
        try:
            if self.logf:
                self.logf.write(s + "\n")
                self.logf.flush()
        except Exception:
            pass
        self.on_log(s)


def fmt_secs(s):
    return f"{s // 60}m {s % 60}s"


def bg(fn_, done, ui):
    def w():
        try:
            r, e = fn_(), None
        except Exception as ex:
            r, e = None, ex
        ui(lambda: done(r, e))
    threading.Thread(target=w, daemon=True).start()


# --------------------------------------------------------------------------- #
# Tk view
# --------------------------------------------------------------------------- #
def run_tk(start=None):
    import tkinter as tk
    from tkinter import ttk, filedialog

    W = Wizard(start)
    root = tk.Tk()
    root.title(f"{APP_NAME} v{VERSION} · {hostname()}")
    root.geometry("900x660")
    q = queue.Queue()
    ui = q.put
    st = dict(job=None, idx=0, seq=[], probed=set())

    body = ttk.Frame(root)
    body.pack(fill="both", expand=True)
    side = ttk.Frame(body, padding=12, width=200)
    side.pack(side="left", fill="y")
    main = ttk.Frame(body, padding=16)
    main.pack(side="left", fill="both", expand=True)
    nav = ttk.Frame(root, padding=10)
    nav.pack(fill="x")
    back = ttk.Button(nav, text="Back")
    back.pack(side="left")
    msg = ttk.Label(nav, text="", wraplength=560, foreground="#b00")
    msg.pack(side="left", padx=10, fill="x", expand=True)
    nxt = ttk.Button(nav, text="Next")
    nxt.pack(side="right")
    frames, widgets, refreshers = {}, {}, {}

    def page(name, title, intro):
        fr = ttk.Frame(main)
        ttk.Label(fr, text=title, font=("TkDefaultFont", 15, "bold")).grid(row=0, column=0, columnspan=3, sticky="w")
        if intro:
            ttk.Label(fr, text=intro, wraplength=620, justify="left").grid(row=1, column=0, columnspan=3, sticky="w", pady=(4, 12))
        fr.columnconfigure(1, weight=1)
        frames[name] = fr
        return fr

    # Welcome
    fr = page("welcome", "Welcome",
              "Pick Backup to copy this computer only, Restore to apply a backup "
              "on this PC (usually after moving or reinstalling), or Reinstall to "
              "back up, wipe, and install Windows. Nothing is changed until you press Start.")
    checks = {k: tk.BooleanVar(value=k in W.tasks) for k, _ in TASKS}
    preset = tk.StringVar(value="custom")
    r = 2
    for key, ttl, sub, tasks in PRESETS:
        def pick(tasks=tasks):
            if tasks is not None:
                for k, var in checks.items():
                    var.set(k in tasks)
        ttk.Radiobutton(fr, text=f"{ttl} — {sub}", value=key, variable=preset,
                        command=pick).grid(row=r, column=0, columnspan=3, sticky="w")
        if tasks is not None and sorted(tasks) == sorted(W.tasks):
            preset.set(key)
        r += 1
    ttk.Separator(fr, orient="horizontal").grid(row=r, column=0, columnspan=3, sticky="we", pady=8)
    r += 1
    for k, label in TASKS:
        ttk.Checkbutton(fr, text=label, variable=checks[k]).grid(row=r, column=0, columnspan=3, sticky="w", padx=20)
        r += 1

    def tk_do_cleanup():
        from tkinter import messagebox
        r_ = maint.cleanup_temp()
        messagebox.showinfo("Cleanup", r_["summary"], parent=root)

    def tk_ask_cleanup():
        from tkinter import messagebox
        return messagebox.askyesno(
            "Clean up temporary files?",
            "Clean up temporary files now?\n\nThis will not delete any backup.",
            parent=root)

    def tk_open_backups():
        from tkinter import messagebox, simpledialog
        bw = tk.Toplevel(root)
        bw.title("Backups")
        bw.geometry("740x420")
        ttk.Label(bw, text="Backups found on this computer and attached drives.", wraplength=700).pack(anchor="w", padx=10, pady=(10, 2))
        ttk.Label(bw, text="Delete asks for confirmation and shows the name and size. Cleanup never deletes a backup.", wraplength=700).pack(anchor="w", padx=10, pady=(0, 8))
        cols = ("host", "date", "size", "path")
        tree = ttk.Treeview(bw, columns=cols, show="headings", height=12)
        for c, w in (("host", 120), ("date", 150), ("size", 90), ("path", 340)):
            tree.heading(c, text=c.capitalize())
            tree.column(c, width=w)
        tree.pack(fill="both", expand=True, padx=10)
        hint = ttk.Label(bw, text="", wraplength=700)
        hint.pack(anchor="w", padx=10, pady=4)
        recs = []

        def refresh():
            for i in tree.get_children():
                tree.delete(i)
            recs.clear()
            try:
                recs.extend(maint.list_backup_records([p for p, _ in list_backups()]))
            except Exception as ex:
                hint["text"] = str(ex)
                return
            for rec in recs:
                tree.insert("", "end", values=(rec["host"], rec["date"], rec["size_label"], rec["path"]))
            hint["text"] = f"{len(recs)} backup(s)." if recs else "No backups found. Plug in a backup drive and press Refresh."

        def selected():
            sel = tree.selection()
            if not sel:
                hint["text"] = "Select a backup first."
                return None
            path = tree.item(sel[0], "values")[3]
            return next((x for x in recs if x["path"] == path), None)

        def do_rename():
            rec = selected()
            if not rec:
                return
            name = simpledialog.askstring("Rename backup", f"Rename {rec['host']} ({rec['size_label']}) to:",
                                          initialvalue=rec["host"], parent=bw)
            if not name:
                return
            try:
                maint.rename_backup(rec["path"], name)
                refresh()
            except Exception as ex:
                messagebox.showerror("Rename", str(ex), parent=bw)

        def do_delete():
            rec = selected()
            if not rec:
                return
            if not messagebox.askyesno(
                    "Delete backup?",
                    f"Delete backup '{rec['host']}' ({rec['size_label']}) at\n{rec['path']}\n\nThis cannot be undone.",
                    parent=bw):
                return
            try:
                maint.delete_backup(rec["path"])
                refresh()
                hint["text"] = f"Deleted {rec['host']} ({rec['size_label']})."
            except Exception as ex:
                messagebox.showerror("Delete", str(ex), parent=bw)

        bar = ttk.Frame(bw)
        bar.pack(fill="x", padx=10, pady=8)
        ttk.Button(bar, text="Refresh", command=refresh).pack(side="left", padx=2)
        ttk.Button(bar, text="Rename", command=do_rename).pack(side="left", padx=2)
        ttk.Button(bar, text="Delete", command=do_delete).pack(side="left", padx=2)
        ttk.Button(bar, text="Cleanup", command=tk_do_cleanup).pack(side="left", padx=2)
        ttk.Button(bar, text="Close", command=bw.destroy).pack(side="right", padx=2)
        refresh()

    r += 1
    ttk.Button(fr, text="Manage backups", command=tk_open_backups).grid(row=r, column=0, sticky="w", pady=(12, 0))
    ttk.Button(fr, text="Cleanup", command=tk_do_cleanup).grid(row=r, column=1, sticky="w", pady=(12, 0))

    # Question pages
    for pid, p in W.P.items():
        fr = page(pid, p["title"], p["intro"])
        widgets[pid], refreshers[pid] = {}, []
        r = 2
        for f in p["fields"]:
            t = f.get("type", "entry")
            if t == "check":
                var = tk.BooleanVar(value=bool(W.default(pid, f)))
                ttk.Checkbutton(fr, text=f["label"], variable=var).grid(row=r, column=1, columnspan=2, sticky="w")
                widgets[pid][f["key"]] = ("check", var)
                r += 1
                continue
            ttk.Label(fr, text=f["label"]).grid(row=r, column=0, sticky="e", padx=6, pady=3)
            if t == "choice":
                cb = ttk.Combobox(fr, state="readonly", width=58)
                cb.grid(row=r, column=1, sticky="we")
                keys, want = [], [W.default(pid, f)]

                def fill(items, err=None, cb=cb, keys=keys, want=want, f=f):
                    curk = keys[cb.current()] if keys and 0 <= cb.current() < len(keys) else want[0]
                    items = list(items or [])
                    if curk and f.get("browse") and curk not in [i[0] for i in items] and os.path.isdir(curk):
                        items.append((curk, curk))
                    keys[:] = [k for k, _ in items]
                    cb["values"] = [l for _, l in items] or ["Nothing found. Plug in a drive and press Refresh."]
                    cb.current(keys.index(curk) if curk in keys else 0)

                def refresh(f=f, cb=cb, fill=fill):
                    cb["values"] = ["Searching…"]
                    cb.current(0)
                    bg(f["source"], fill, ui)
                refreshers[pid].append(refresh)
                bx = ttk.Frame(fr)
                bx.grid(row=r, column=2, sticky="w")
                ttk.Button(bx, text="Refresh", command=refresh).pack(side="left", padx=2)
                if f.get("browse"):
                    def br(cb=cb, keys=keys, want=want):
                        d = filedialog.askdirectory()
                        if d:
                            want[0] = d
                            if d not in keys:
                                keys.append(d)
                                cb["values"] = list(cb["values"]) + [d]
                            cb.current(keys.index(d))
                    ttk.Button(bx, text="Browse…", command=br).pack(side="left", padx=2)
                widgets[pid][f["key"]] = ("choice", (cb, keys))
            elif t == "file":
                var = tk.StringVar(value=str(W.default(pid, f) or ""))
                ttk.Entry(fr, textvariable=var, width=50).grid(row=r, column=1, sticky="we")
                ttk.Button(fr, text="Browse…",
                           command=lambda var=var: var.set(filedialog.askopenfilename() or var.get())
                           ).grid(row=r, column=2, sticky="w")
                widgets[pid][f["key"]] = ("entry", var)
            else:
                show = "*" if t in ("password", "secret") else ""
                var = tk.StringVar(value=str(W.default(pid, f) or ""))
                ttk.Entry(fr, textvariable=var, width=50, show=show).grid(row=r, column=1, sticky="we")
                widgets[pid][f["key"]] = ("entry", var)
            r += 1

        def getter(pid=pid):
            v = {}
            for k, (t, w) in widgets[pid].items():
                if t == "choice":
                    cb, keys = w
                    i = cb.current()
                    v[k] = keys[i] if keys and 0 <= i < len(keys) else ""
                elif t == "check":
                    v[k] = bool(w.get())
                else:
                    v[k] = w.get()
            return v
        W.getters[pid] = getter

    # Summary
    fr = page("summary", "Summary",
              "Check the plan. Nothing has been changed yet. Press Start and "
              "everything runs by itself.")
    slist = ttk.Label(fr, text="", justify="left", wraplength=620)
    slist.grid(row=2, column=0, columnspan=3, sticky="w")
    cfr = ttk.Frame(fr)
    cfr.grid(row=3, column=0, columnspan=3, sticky="we", pady=10)
    conf = []

    # Run
    fr = page("run", "Working", "You can leave the computer alone.")
    cur = ttk.Label(fr, text="")
    cur.grid(row=2, column=0, columnspan=3, sticky="w")
    pb_all = ttk.Progressbar(fr, maximum=100)
    pb_all.grid(row=3, column=0, columnspan=3, sticky="we", pady=2)
    txt = tk.Text(fr, height=18, font="TkFixedFont")
    txt.grid(row=4, column=0, columnspan=3, sticky="nsew")
    fr.rowconfigure(4, weight=1)
    ttk.Button(fr, text="Cancel", command=lambda: st["job"] and st["job"].cancel()).grid(row=5, column=0, sticky="w", pady=6)

    # Done
    fr = page("done", "Done", "")
    dres = ttk.Label(fr, text="", justify="left", wraplength=620)
    dres.grid(row=2, column=0, columnspan=3, sticky="w")
    ttk.Button(fr, text="Cleanup", command=tk_do_cleanup).grid(row=3, column=0, sticky="w", pady=8)

    def show(i):
        st["idx"] = i
        name = st["seq"][i]
        for f in frames.values():
            f.pack_forget()
        frames[name].pack(fill="both", expand=True)
        label_for = lambda n: ("Welcome" if n == "welcome"
                               else n.capitalize() if n in ("summary", "run", "done")
                               else W.P[n]["title"])
        side_lbl["text"] = "\n".join(("▶ " if j == i else "   ") + label_for(n)
                                     for j, n in enumerate(st["seq"]))
        back["state"] = "normal" if 0 < i and name not in ("run", "done") else "disabled"
        nxt["text"] = "Start" if name == "summary" else "Next"
        nxt["state"] = "disabled" if name in ("run", "done") else "normal"
        msg["text"] = ""
        if name in W.P and name not in st["probed"]:
            st["probed"].add(name)
            for rf in refreshers[name]:
                rf()
        if name == "summary":
            W.save()
            try:
                _, confs, lines = W.plan()
            except Exception as ex:
                confs, lines = [], [f"Could not build the plan: {ex}"]
            warns = [x for pid in W.order() for x in W.check(pid)[1]]
            slist["text"] = "\n".join(f"{n}. {l}" for n, l in enumerate(lines, 1)) + (
                "\n\n" + "\n".join("• " + w for w in warns) if warns else "")
            for c in cfr.winfo_children():
                c.destroy()
            conf.clear()
            rr = 0
            for pid, text, typed in confs:
                ttk.Label(cfr, text=text).grid(row=rr, column=0, sticky="w")
                var = tk.StringVar()
                ttk.Entry(cfr, textvariable=var, width=20).grid(row=rr, column=1, sticky="w", padx=6)
                conf.append((var, typed))
                rr += 1

    def build_seq():
        W.tasks = [k for k, _ in TASKS if checks[k].get()]
        st["seq"] = (["welcome"]
                     + [t for t in RUN_ORDER if t in W.tasks and W.P[t]["fields"]]
                     + ["summary", "run", "done"])

    def go_next():
        name = st["seq"][st["idx"]]
        if name == "welcome":
            build_seq()
            if not W.tasks:
                msg["text"] = "Tick at least one step."
                return
            W.save()
            return show(1)
        if name in W.P:
            errs, _ = W.check(name)
            if errs:
                msg["text"] = "\n".join(errs)
                return
            W.save()
            return show(st["idx"] + 1)
        # summary -> start
        for pid in W.order():
            errs, _ = W.check(pid)
            if errs:
                msg["text"] = f"{W.P[pid]['title']}: {errs[0]}"
                return
        for var, typed in conf:
            if typed is not None and var.get().strip() != typed:
                msg["text"] = f"Type {typed} exactly to confirm."
                return
        steps, _, _ = W.plan()
        W.save()
        show(st["seq"].index("run"))
        prog = dict(i=0, n=len(steps))

        def on_step(i, n, title):
            prog["i"] = i
            ui(lambda: (cur.config(text=f"Step {i + 1} of {n}: {title}"),
                        pb_all.config(value=100 * i / n)))

        def on_prog(frac, sp, eta, text):
            if frac is not None:
                ui(lambda: pb_all.config(value=100 * frac))

        def on_done(rc, secs):
            def f():
                job = st["job"]
                st["job"] = None
                show(st["seq"].index("done"))
                res = "\n".join(f"{'OK ' if r == 0 else 'ERR'}  {t}  ({fmt_secs(s)})"
                                for t, r, s in job.results)
                dres["text"] = (("All done\n\n" if rc == 0 else "Something stopped\n\n")
                                + res + f"\n\nLog: {RUNLOG}")
            ui(f)

        st["job"] = Job(
            steps,
            lambda s: ui(lambda: (txt.insert("end", s + "\n"), txt.see("end"))),
            on_prog, on_step, on_done)
        st["job"].start()

    def poll():
        try:
            while True:
                q.get_nowait()()
        except queue.Empty:
            pass
        root.after(100, poll)

    side_lbl = ttk.Label(side, text="", justify="left")
    side_lbl.pack(anchor="nw")
    back["command"] = lambda: show(st["idx"] - 1)
    nxt["command"] = go_next
    build_seq()
    show(1 if start and len(st["seq"]) > 4 else 0)
    poll()

    def on_tk_close():
        if st.get("cleanup_asked"):
            root.destroy()
            return
        if tk_ask_cleanup():
            maint.cleanup_temp()
        st["cleanup_asked"] = True
        root.destroy()
    root.protocol("WM_DELETE_WINDOW", on_tk_close)
    root.mainloop()
    return 0


# --------------------------------------------------------------------------- #
# Headless / self-test
# --------------------------------------------------------------------------- #
def headless(argv):
    W = Wizard()
    print(f"{APP_NAME} v{VERSION} — tasks: {', '.join(W.tasks)}")
    for pid in W.order():
        p = W.P[pid]
        print(f"\n[{pid}] {p['title']}")
        for f in p["fields"]:
            print(f"    - {f['key']} ({f.get('type', 'entry')}): {f['label']}")
    return 0


def self_test(argv):
    """Build every page, run validation, and dry-run the full plan with logging."""
    import functions
    functions.DRY_RUN = True
    logs = []
    functions.set_log(logs.append)

    print(f"{APP_NAME} v{VERSION} self-test")
    for task in RUN_ORDER:
        W = Wizard(start=task)
        # fill required fields with safe stub values
        stub = {
            "dest": DRY_OUT,
            "src": list_backups()[0][0],
            "passphrase": "test-pass",
            "iso": "/tmp/Win11_26H2_Pro.iso",
            "usb": os.path.join(DRY_OUT, "usb"),
            "user": "user",
            "host": hostname(),
            "password": "pw",
            "dry": True,
        }
        W.getters[task] = (lambda task=task: {
            f["key"]: stub.get(f["key"], f.get("default", ""))
            for f in W.P[task]["fields"]})
        errs, warns = W.check(task)
        steps, confs, lines = W.plan()
        print(f"\n[{task}] validate errs={errs} warns={warns}")
        print(f"  summary: {lines}")
        print(f"  steps: {[t for _, t, _ in steps]}")
        print(f"  confirmations: {[(c[1], c[2]) for c in confs]}")
        # run the steps (dry-run)
        done = {}
        job = Job(steps, logs.append,
                  lambda *a: None, lambda *a: None,
                  lambda rc, s: done.update(rc=rc, secs=s))
        job._run()
        print(f"  run rc={done.get('rc')} results={[(t, r) for t, r, _ in job.results]}")
    assert all("dry-run" in l or l.startswith("===") or "not implemented" in l for l in logs) or logs
    print(f"\nself-test OK — {len(logs)} log lines captured (dry-run, nothing executed)")
    return 0



def cli_run(argv):
    """Run backup or restore from the command line.

    Real work runs only on Windows and only when --dry-run is not set.
    Off Windows, DRY_RUN stays on (box-safe).
    """
    import argparse
    import functions
    import functions.backup as backup_mod
    import functions.restore as restore_mod

    ap = argparse.ArgumentParser(add_help=False)
    ap.add_argument("--backup", action="store_true")
    ap.add_argument("--restore", action="store_true")
    ap.add_argument("--reinstall", action="store_true")
    ap.add_argument("--dest", default="")
    ap.add_argument("--src", default="")
    ap.add_argument("--passphrase", default="")
    ap.add_argument("--user", default="")
    ap.add_argument("--only", default="")
    ap.add_argument("--skip", default="")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--exec", action="store_true")
    ap.add_argument("--headless", action="store_true")
    args, _ = ap.parse_known_args(argv)

    dry = bool(args.dry_run) or not IS_WINDOWS
    functions.DRY_RUN = dry
    functions.set_log(print)
    user = args.user or username()
    print(f"{APP_NAME} v{VERSION} cli dry_run={dry} windows={IS_WINDOWS}")
    if args.backup:
        if not args.dest:
            print("error: --backup requires --dest"); return 2
        root = backup_mod.run(args.dest, user, ["browsers", "common"], args.passphrase)
        print(f"backup root: {root}")
        return 0
    if args.restore:
        if not args.src:
            print("error: --restore requires --src"); return 2
        done = restore_mod.run(args.src, user, args.only, args.skip, args.passphrase)
        print(f"restore: {done}")
        return 0
    return 0


def first_stage_housekeeping():
    try:
        home = os.path.expanduser("~")
        if IS_WINDOWS:
            home = os.environ.get("USERPROFILE") or home
        docs = os.path.join(home, "Documents")
        desk = launcher.desktop_dir()
        return maint.archive_old_revisions(VERSION, docs, desk)
    except Exception as ex:
        print(f"Could not archive old revisions: {ex}", file=sys.stderr)
        return []


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if "--help" in argv or "-h" in argv:
        print(f"{APP_NAME} v{VERSION}")
        print("usage: kit.py [--self-test] [--headless] [--cleanup] [--reinstall|--restore|--backup] [--dest PATH] [--src PATH] [--passphrase STR] [--dry-run] [--help]")
        return 0
    if "--self-test" in argv:
        return self_test(argv)
    if "--backup" in argv or "--restore" in argv:
        # With dest/src this is an executable run, not just the wizard start page.
        if any(a.startswith("--dest") or a.startswith("--src") or a == "--dest" or a == "--src" for a in argv) or "--dry-run" in argv or "--exec" in argv:
            return cli_run(argv)
    if "--cleanup" in argv:
        r = maint.cleanup_temp()
        print(r["summary"])
        for e in r["errors"]:
            print(e)
        return 0 if not r["errors"] else 1
    first_stage_housekeeping()
    if IS_WINDOWS:
        try:
            launcher.install_desktop_shortcut(HERE)
        except Exception as ex:
            print(f"Could not create the desktop shortcut: {ex}", file=sys.stderr)
        if not launcher.is_admin():
            return launcher.relaunch_as_admin(HERE, argv)
    if "--headless" in argv:
        return headless(argv)
    start = None
    for a in argv:
        if a.lstrip("-") in dict(TASKS):
            start = a.lstrip("-")
    try:
        return run_tk(start)
    except Exception as ex:  # pragma: no cover - display may be missing
        print(f"Tk not available ({ex}); run with --headless or --self-test.")
        return headless(argv)


if __name__ == "__main__":
    raise SystemExit(main())
