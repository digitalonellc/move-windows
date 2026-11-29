#!/usr/bin/env python3
"""move-windows restore + drivers tests (box-safe, dry-run).

    python3 tests/test_restore.py   # or: pytest tests/
"""

import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import functions  # noqa: E402
from functions import restore as R, backup as backup_mod, drivers as D  # noqa: E402


def make_backup_tree(dest, host="HOSTX", browsers=("chrome", "firefox")):
    """Build a synthetic move-windows-backups/<host>/ tree with all categories."""
    functions.DRY_RUN = True
    root = backup_mod.backup_dir(dest, host)
    paths = backup_mod.make_layout(root)
    # apps
    with open(os.path.join(paths["apps"], "winget.json"), "w") as f:
        f.write('{"Sources":[]}')
    # files
    os.makedirs(os.path.join(paths["user"], "Documents"), exist_ok=True)
    with open(os.path.join(paths["user"], "Documents", "a.txt"), "w") as f:
        f.write("x")
    # appdata / settings / drivers already exist as dirs
    with open(os.path.join(paths["settings/wifi"], "Home.xml"), "w") as f:
        f.write("<x/>")
    with open(os.path.join(paths["drivers"], "netwtw.inf"), "w") as f:
        f.write("; inf")
    # browsers
    for b in browsers:
        os.makedirs(os.path.join(paths["browsers"], b), exist_ok=True)
    backup_mod.write_backup_date(root)
    return root


class Selection(unittest.TestCase):
    def test_default_order(self):
        self.assertEqual(R._selected(), R.CATEGORIES)

    def test_only_filter(self):
        self.assertEqual(R._selected(only="browsers,apps"), ["apps", "browsers"])

    def test_skip_filter(self):
        cats = R._selected(skip="browsers,drivers")
        self.assertNotIn("browsers", cats)
        self.assertNotIn("drivers", cats)
        self.assertIn("files", cats)

    def test_only_and_skip(self):
        self.assertEqual(R._selected(only="apps,files,browsers", skip="files"),
                         ["apps", "browsers"])


class Plan(unittest.TestCase):
    def test_plan_lists_available(self):
        with tempfile.TemporaryDirectory() as td:
            root = make_backup_tree(td)
            plan = R.restore_plan(root)
            cats = [p["category"] for p in plan]
            self.assertEqual(cats, R.CATEGORIES)
            self.assertTrue(all(p["available"] for p in plan))

    def test_plan_marks_missing(self):
        with tempfile.TemporaryDirectory() as td:
            # minimal tree: only apps present
            root = backup_mod.backup_dir(td, "H")
            paths = backup_mod.make_layout(root)
            import shutil
            for c in ("browsers",):
                shutil.rmtree(paths[c])
            with open(os.path.join(paths["apps"], "winget.json"), "w") as f:
                f.write("{}")
            plan = {p["category"]: p["available"] for p in R.restore_plan(root)}
            self.assertTrue(plan["apps"])
            self.assertFalse(plan["browsers"])


class Run(unittest.TestCase):
    def test_run_executes_all_categories(self):
        functions.DRY_RUN = True
        logs = []
        functions.set_log(logs.append)
        with tempfile.TemporaryDirectory() as td:
            root = make_backup_tree(td)
            done = R.run(root, "user", passphrase="pass")
            statuses = dict(done)
            for c in R.CATEGORIES:
                self.assertEqual(statuses[c], "done", f"{c} not done")
            # order preserved: apps before browsers
            order = [c for c, _ in done]
            self.assertLess(order.index("apps"), order.index("browsers"))
            self.assertLess(order.index("files"), order.index("settings"))
            # dry-run logged the headline browser flow
            self.assertTrue(any("launch_once" in l for l in logs))
            self.assertTrue(any("netsh wlan add profile" in l for l in logs))
            self.assertTrue(any("pnputil /add-driver" in l for l in logs))

    def test_run_only_browsers(self):
        functions.DRY_RUN = True
        with tempfile.TemporaryDirectory() as td:
            root = make_backup_tree(td)
            done = dict(R.run(root, "user", only="browsers", passphrase="p"))
            self.assertEqual(list(done.keys()), ["browsers"])

    def test_run_skips_missing(self):
        functions.DRY_RUN = True
        with tempfile.TemporaryDirectory() as td:
            root = backup_mod.backup_dir(td, "H")
            paths = backup_mod.make_layout(root)
            import shutil
            shutil.rmtree(paths["browsers"])
            with open(os.path.join(paths["apps"], "winget.json"), "w") as f:
                f.write("{}")
            backup_mod.write_backup_date(root)
            done = dict(R.run(root, "user", passphrase="p"))
            self.assertEqual(done["browsers"], "skipped-missing")
            self.assertEqual(done["apps"], "done")


class TgzScan(unittest.TestCase):
    def test_finds_loose_archives_depth_limited(self):
        with tempfile.TemporaryDirectory() as td:
            # good archives at various depths
            open(os.path.join(td, "home-user.tgz"), "w").close()
            os.makedirs(os.path.join(td, "a", "b"))
            open(os.path.join(td, "a", "b", "profile.tar.gz"), "w").close()
            # too deep (> max_depth=4 from td)
            deep = os.path.join(td, "a", "b", "c", "d", "e")
            os.makedirs(deep)
            open(os.path.join(deep, "toodeep.tgz"), "w").close()
            # excluded dir
            os.makedirs(os.path.join(td, "Windows"))
            open(os.path.join(td, "Windows", "sys.tgz"), "w").close()
            # Trash excluded
            os.makedirs(os.path.join(td, "Trash"))
            open(os.path.join(td, "Trash", "old.tgz"), "w").close()
            # an ISO ignored
            open(os.path.join(td, "Win11.iso"), "w").close()
            found = R.scan_tgz(td, max_depth=4)
            names = [os.path.basename(f) for f in found]
            self.assertIn("home-user.tgz", names)
            self.assertIn("profile.tar.gz", names)
            self.assertNotIn("toodeep.tgz", names)
            self.assertNotIn("sys.tgz", names)       # Windows pruned
            self.assertNotIn("old.tgz", names)       # Trash pruned
            self.assertNotIn("Win11.iso", names)


class Drivers(unittest.TestCase):
    def test_export_install_dry_run(self):
        functions.DRY_RUN = True
        logs = []
        functions.set_log(logs.append)
        with tempfile.TemporaryDirectory() as td:
            D.export_drivers(os.path.join(td, "drivers"))
            D.install_drivers(os.path.join(td, "drivers"))
            self.assertTrue(any("export-driver" in l for l in logs))
            self.assertTrue(any("add-driver" in l for l in logs))
            self.assertTrue(os.path.isdir(os.path.join(td, "drivers")))


class SettingsExport(unittest.TestCase):
    def test_wifi_and_printers_export_dry_run(self):
        functions.DRY_RUN = True
        logs = []
        functions.set_log(logs.append)
        with tempfile.TemporaryDirectory() as td:
            root = backup_mod.backup_dir(td, "H")
            backup_mod.make_layout(root)
            backup_mod.export_wifi(root)
            backup_mod.export_printers_and_drives(root)
            backup_mod.export_settings(root)
            self.assertTrue(any("netsh wlan export" in l for l in logs))
            self.assertTrue(any("printers.csv" in l for l in logs))
            self.assertTrue(os.path.isdir(os.path.join(root, "settings", "wifi")))


if __name__ == "__main__":
    unittest.main(verbosity=2)
