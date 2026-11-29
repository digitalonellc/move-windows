#!/usr/bin/env python3
"""Box tests for move-windows maintenance helpers."""
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from functions import maintenance as maint  # noqa: E402


class ArchiveOldRevisions(unittest.TestCase):
    def test_moves_previous_and_keeps_current(self):
        with tempfile.TemporaryDirectory() as td:
            docs = os.path.join(td, "Documents")
            desk = os.path.join(td, "Desktop")
            live = os.path.join(td, "data", "move-windows")
            os.makedirs(os.path.join(docs, "move-windows-v0.6.0", "functions"))
            os.makedirs(os.path.join(docs, "move-windows-v0.6.1", "functions"))
            os.makedirs(live)
            open(os.path.join(docs, "move-windows-v0.5.0.zip"), "w").write("z")
            moved = maint.archive_old_revisions(
                "0.6.1", docs, desk, live_roots=[live])
            names = {os.path.basename(d) for _, d in moved}
            self.assertIn("move-windows-v0.6.0", names)
            self.assertIn("move-windows-v0.5.0.zip", names)
            self.assertTrue(os.path.isdir(os.path.join(docs, "move-windows-v0.6.1")))
            self.assertTrue(os.path.isdir(os.path.join(desk, "Old revisions", "move-windows-v0.6.0")))
            self.assertTrue(os.path.isdir(live))


class CleanupTemp(unittest.TestCase):
    def test_removes_junk_keeps_backup(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = os.path.join(td, "tmp")
            cache = os.path.join(td, "cache")
            os.makedirs(tmp)
            os.makedirs(cache)
            open(os.path.join(tmp, "foo.tmp"), "w").write("t")
            stag = os.path.join(tmp, "staging")
            os.makedirs(stag)
            open(os.path.join(stag, "x"), "w").write("y")
            open(os.path.join(cache, "last-run.log"), "w").write("log")
            bak = os.path.join(tmp, "move-windows-backups", "HOSTX")
            os.makedirs(os.path.join(bak, "user"))
            open(os.path.join(bak, "BACKUP-DATE"), "w").write("2026-11-28")
            open(os.path.join(bak, "user", "keep.txt"), "w").write("important")
            open(os.path.join(bak, "x.tmp"), "w").write("safe")
            result = maint.cleanup_temp(extra_roots=[tmp], cache_dir=cache)
            self.assertFalse(os.path.exists(os.path.join(tmp, "foo.tmp")))
            self.assertFalse(os.path.exists(stag))
            self.assertTrue(os.path.isfile(os.path.join(cache, "last-run.log")))
            self.assertTrue(os.path.isfile(os.path.join(bak, "user", "keep.txt")))
            self.assertTrue(os.path.isfile(os.path.join(bak, "x.tmp")))
            self.assertIn("did not delete any backup", result["summary"])


class BackupsManager(unittest.TestCase):
    def test_list_rename_delete(self):
        with tempfile.TemporaryDirectory() as td:
            b = os.path.join(td, "move-windows-backups", "HOSTX")
            os.makedirs(os.path.join(b, "user"))
            open(os.path.join(b, "BACKUP-DATE"), "w").write("2026-11-28")
            open(os.path.join(b, "user", "a.txt"), "w").write("hello")
            recs = maint.list_backup_records([b])
            self.assertEqual(recs[0]["host"], "HOSTX")
            renamed = maint.rename_backup(b, "HOSTY")
            self.assertTrue(os.path.isdir(renamed))
            maint.delete_backup(renamed)
            self.assertFalse(os.path.exists(renamed))


if __name__ == "__main__":
    unittest.main(verbosity=2)
