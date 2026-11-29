#!/usr/bin/env python3
"""Box tests for the move-windows desktop shortcut / elevation helpers."""
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from functions import launcher  # noqa: E402


class LnkRunAs(unittest.TestCase):
    def test_set_runas_bit_on_minimal_lnk(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "move-windows.lnk")
            launcher.write_minimal_lnk(path)
            self.assertGreaterEqual(os.path.getsize(path), launcher.LNK_HEADER_SIZE)
            self.assertFalse(launcher.lnk_has_runas(path))
            launcher.set_lnk_runas(path)
            self.assertTrue(launcher.lnk_has_runas(path))
            # idempotent
            launcher.set_lnk_runas(path)
            self.assertTrue(launcher.lnk_has_runas(path))

    @unittest.skipIf(launcher.IS_WINDOWS,
                     "this case is the off-Windows no-op; Windows is covered "
                     "by test_install_to_temp_desktop_sets_runas")
    def test_install_is_noop_off_windows_without_desktop(self):
        self.assertFalse(launcher.IS_WINDOWS)
        real = launcher.desktop_dir()
        before = os.listdir(real) if os.path.isdir(real) else None
        self.assertIsNone(launcher.install_desktop_shortcut(ROOT, desktop=None))
        after = os.listdir(real) if os.path.isdir(real) else None
        self.assertEqual(before, after)

    def test_install_to_temp_desktop_sets_runas(self):
        with tempfile.TemporaryDirectory() as td:
            lnk = launcher.install_desktop_shortcut(ROOT, desktop=td)
            self.assertIsNotNone(lnk)
            self.assertTrue(os.path.isfile(lnk))
            self.assertTrue(lnk.endswith("move-windows.lnk"))
            self.assertTrue(launcher.lnk_has_runas(lnk))

    def test_is_admin_and_relaunch_are_gated(self):
        self.assertFalse(launcher.is_admin())
        self.assertEqual(launcher.relaunch_as_admin(ROOT, argv=["--self-test"]), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
