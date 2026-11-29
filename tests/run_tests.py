#!/usr/bin/env python3
"""move-windows box tests. Run on the Linux box (no Windows needed):

    python3 tests/run_tests.py
    # or: pytest tests/

Covers the backup layout + BACKUP-DATE, the robocopy arg builder, excludes,
copy of large files (no per-file size cap), winget/Appx parsing and unmatched detection. Nothing touches a
real Windows partition or USB.
"""

import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FIX = os.path.join(HERE, "fixtures")
sys.path.insert(0, ROOT)

import functions  # noqa: E402
from functions import backup, apps  # noqa: E402


class BackupLayout(unittest.TestCase):
    def test_backup_dir(self):
        p = backup.backup_dir("D:\\drive", "HOSTX")
        self.assertTrue(p.endswith(os.path.join("move-windows-backups", "HOSTX")))
        self.assertIn("drive", p)

    def test_make_layout_creates_all_subdirs(self):
        with tempfile.TemporaryDirectory() as td:
            root = backup.backup_dir(td, "HOSTX")
            paths = backup.make_layout(root)
            for sub in backup.LAYOUT_SUBDIRS:
                self.assertTrue(os.path.isdir(os.path.join(root, sub)),
                                f"missing {sub}")
            self.assertIn("browsers", paths)
            self.assertIn("appdata/Roaming", paths)

    def test_backup_date_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            stamp = backup.write_backup_date(td, "2026-11-28 19:00:00")
            self.assertEqual(backup.read_backup_date(td), "2026-11-28 19:00:00")
            self.assertEqual(stamp, "2026-11-28 19:00:00")


class RobocopyArgs(unittest.TestCase):
    def test_arg_builder(self):
        args = backup.robocopy_args("C:\\src", "D:\\dst", log_path="x.log")
        self.assertEqual(args[0], "robocopy")
        self.assertIn("/E", args)
        self.assertIn("/XJ", args)
        self.assertFalse(any(str(a).startswith("/MAX:") for a in args))
        self.assertIn("/XD", args)
        self.assertIn("/XF", args)
        self.assertTrue(any(a.startswith("/LOG+:") for a in args))
        # excluded dirs/files are passed through
        self.assertIn("Temp", args)
        self.assertIn("pagefile.sys", args)

    def test_max_bytes_default_is_off(self):
        self.assertEqual(backup.MAX_FILE_BYTES, 0)
        args = backup.robocopy_args("C:\\src", "D:\\dst")
        self.assertFalse(any(str(a).startswith("/MAX:") for a in args))
        # An explicit cap is still honoured when requested.
        args = backup.robocopy_args("C:\\src", "D:\\dst", max_bytes=500 * 1024 * 1024)
        self.assertIn("/MAX:%d" % (500 * 1024 * 1024), args)


class SimulateCopy(unittest.TestCase):
    def _tree(self, base):
        os.makedirs(os.path.join(base, "Documents", "sub"))
        os.makedirs(os.path.join(base, "Temp"))  # excluded dir
        with open(os.path.join(base, "Documents", "a.txt"), "w") as f:
            f.write("hello")
        with open(os.path.join(base, "Documents", "sub", "b.txt"), "w") as f:
            f.write("world")
        with open(os.path.join(base, "Documents", "Thumbs.db"), "w") as f:
            f.write("junk")          # excluded file
        with open(os.path.join(base, "Temp", "junk.txt"), "w") as f:
            f.write("junk")          # inside excluded dir
        # a >500 MB file, sparse (no real disk use); must be copied
        big = os.path.join(base, "Documents", "huge.bin")
        with open(big, "wb") as f:
            f.truncate(600 * 1024 * 1024)
        return big

    def test_copy_excludes_and_large_file_copied(self):
        with tempfile.TemporaryDirectory() as src, tempfile.TemporaryDirectory() as dst:
            big = self._tree(src)
            logs = []
            res = backup.simulate_copy(src, dst, log=logs.append)
            # small files copied
            self.assertTrue(os.path.isfile(os.path.join(dst, "Documents", "a.txt")))
            self.assertTrue(os.path.isfile(os.path.join(dst, "Documents", "sub", "b.txt")))
            # excluded file + dir skipped
            self.assertFalse(os.path.isfile(os.path.join(dst, "Documents", "Thumbs.db")))
            self.assertFalse(os.path.isdir(os.path.join(dst, "Temp")))
            # >500 MB file is copied; there is no per-file size cap
            self.assertTrue(os.path.isfile(os.path.join(dst, "Documents", "huge.bin")))
            self.assertEqual(os.path.getsize(os.path.join(dst, "Documents", "huge.bin")), 600 * 1024 * 1024)
            self.assertEqual(res["skipped_big"], [])
            self.assertFalse(any("SKIP" in l and "huge.bin" in l for l in logs))
            self.assertGreaterEqual(len(res["copied"]), 3)


class WingetParsing(unittest.TestCase):
    def test_parse_winget_export(self):
        ids = apps.parse_winget_export(os.path.join(FIX, "winget.json"))
        self.assertIn("Google.Chrome", ids)
        self.assertIn("Valve.Steam", ids)
        self.assertEqual(len(ids), 5)

    def test_parse_appx_inventory(self):
        inv = apps.parse_appx_inventory(os.path.join(FIX, "appx-inventory.json"))
        names = [a["name"] for a in inv]
        self.assertIn("Microsoft.WindowsStore", names)
        self.assertIn("SpotifyAB.SpotifyMusic", names)
        self.assertEqual(len(inv), 4)
        self.assertTrue(inv[0]["family"])


class UnmatchedDetection(unittest.TestCase):
    def setUp(self):
        self.winget = apps.parse_winget_export(os.path.join(FIX, "winget.json"))
        self.appx = apps.parse_appx_inventory(os.path.join(FIX, "appx-inventory.json"))
        self.arp = apps.parse_arp_inventory(os.path.join(FIX, "arp-inventory.json"))

    def test_appx_unmatched(self):
        um = apps.find_unmatched(self.winget, self.appx)
        # PowerToys matches winget; Store/Paint/Spotify do not
        self.assertEqual(set(um),
                         {"Microsoft.WindowsStore", "Microsoft.Paint",
                          "SpotifyAB.SpotifyMusic"})
        self.assertNotIn("Microsoft.PowerToys", um)

    def test_appx_plus_arp_unmatched(self):
        um = apps.find_unmatched(self.winget, self.appx, self.arp)
        # ARP: Google Chrome + 7-Zip match winget; Adobe does not
        self.assertIn("Adobe Acrobat Reader", um)
        self.assertNotIn("Google Chrome", um)
        self.assertNotIn("7-Zip 24.08 (x64)", um)
        self.assertEqual(len(um), 4)

    def test_write_unmatched(self):
        with tempfile.TemporaryDirectory() as td:
            out = os.path.join(td, "unmatched.txt")
            apps.write_unmatched(out, ["App A", "App B"])
            with open(out) as f:
                body = f.read()
            self.assertIn("App A", body)
            self.assertIn("App B", body)


class DryRunEntrypoints(unittest.TestCase):
    def test_export_winget_writes_sample(self):
        functions.DRY_RUN = True
        logs = []
        functions.set_log(logs.append)
        with tempfile.TemporaryDirectory() as td:
            out = os.path.join(td, "winget.json")
            self.assertEqual(apps.export_winget(out), [])
            with open(out) as f:
                data = json.load(f)
            self.assertTrue(apps.parse_winget_export(data))
            self.assertTrue(any("export_winget" in l for l in logs))

    def test_backup_run_builds_tree(self):
        functions.DRY_RUN = True
        with tempfile.TemporaryDirectory() as td:
            root = backup.run(td, "user", ["browsers", "common"], "pass")
            self.assertTrue(os.path.isdir(root))
            self.assertTrue(os.path.isfile(os.path.join(root, "BACKUP-DATE")))
            self.assertTrue(os.path.isdir(os.path.join(root, "browsers")))
            self.assertTrue(os.path.isfile(os.path.join(root, "apps", "winget.json")))

    def test_backup_run_copies_synthetic_source(self):
        functions.DRY_RUN = True
        with tempfile.TemporaryDirectory() as src, tempfile.TemporaryDirectory() as dest:
            os.makedirs(os.path.join(src, "Documents"))
            with open(os.path.join(src, "Documents", "note.txt"), "w") as f:
                f.write("x")
            root = backup.run(dest, "user", ["common"], "pass", source_root=src)
            self.assertTrue(os.path.isfile(
                os.path.join(root, "user", "Documents", "note.txt")))


if __name__ == "__main__":
    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    suite.addTests(loader.loadTestsFromModule(sys.modules[__name__]))
    suite.addTests(loader.discover(HERE, pattern="test_*.py"))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
