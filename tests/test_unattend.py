#!/usr/bin/env python3
"""move-windows unattend.xml + ventoy.json tests (box-safe).

    python3 tests/test_unattend.py   # or: pytest tests/
"""

import json
import os
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import functions  # noqa: E402
from functions import unattend as U  # noqa: E402

NS = {"u": U.NS, "wcm": U.WPS}


class Autounattend(unittest.TestCase):
    def setUp(self):
        functions.DRY_RUN = True
        self.xml = U.build_autounattend(
            user="localadmin", host="MOVE-PC",
            password_value="BASE64ENCODED==", password_plaintext=False,
            driver_paths=[r"X:\drivers"])
        self.root = ET.fromstring(self.xml)

    def test_parses_and_root(self):
        self.assertTrue(self.root.tag.endswith("unattend"))

    def test_three_passes_present(self):
        passes = {s.get("pass") for s in self.root.findall("u:settings", NS)}
        self.assertEqual(passes, {"windowsPE", "specialize", "oobeSystem"})

    def test_edition_select_key(self):
        keys = [e.text for e in self.root.iter("{%s}Key" % U.NS)]
        self.assertIn(U.GENERIC_PRO_KEY, keys)

    def test_computername(self):
        cn = self.root.find(".//u:ComputerName", NS)
        self.assertIsNotNone(cn)
        self.assertEqual(cn.text, "MOVE-PC")

    def test_oobe_local_account_flags(self):
        for tag in ("HideOnlineAccountScreens", "HideWirelessSetupInOOBE",
                    "ProtectYourPC"):
            el = self.root.find(".//u:%s" % tag, NS)
            self.assertIsNotNone(el, f"missing {tag}")
        self.assertEqual(self.root.find(".//u:ProtectYourPC", NS).text, "3")

    def test_local_admin_account_not_msa(self):
        la = self.root.find(".//u:LocalAccounts/u:LocalAccount", NS)
        self.assertIsNotNone(la, "no LocalAccount -> would be MSA")
        self.assertEqual(la.find("u:Name", NS).text, "localadmin")
        self.assertEqual(la.find("u:Group", NS).text, "Administrators")
        # must NOT contain any Microsoft-account join elements
        self.assertNotIn("MicrosoftAccount", self.xml)
        self.assertNotIn("<Owner>", self.xml)

    def test_password_not_plaintext_and_no_plaintext_leak(self):
        pt = self.root.find(".//u:Password/u:PlainText", NS)
        self.assertEqual(pt.text, "false")
        # the plaintext password string is never embedded
        self.assertNotIn("hunter2", self.xml)

    def test_firstlogon_restore_command(self):
        cmds = self.root.findall(
            ".//u:FirstLogonCommands/u:SynchronousCommand/u:CommandLine", NS)
        self.assertTrue(cmds)
        self.assertTrue(any("--restore" in c.text for c in cmds))
        self.assertTrue(any("move-windows" in c.text for c in cmds))

    def test_driver_paths(self):
        paths = [p.text for p in self.root.iter("{%s}Path" % U.NS)]
        self.assertIn(r"X:\drivers", paths)

    def test_no_password_account_variant(self):
        xml = U.build_autounattend(user="u", host="H")  # empty password
        root = ET.fromstring(xml)
        self.assertIsNone(root.find(".//u:Password", NS))
        # still a valid local admin
        self.assertIsNotNone(root.find(".//u:LocalAccount", NS))

    def test_write_autounattend(self):
        with tempfile.TemporaryDirectory() as td:
            out = os.path.join(td, "autounattend.xml")
            U.write_autounattend(out, user="u", host="H")
            ET.parse(out)  # parses from disk


class Ventoy(unittest.TestCase):
    def test_config_mapping(self):
        cfg = U.ventoy_config("/ISO/Win11_26H2_Pro.iso",
                              "/ventoy/scripts/autounattend.xml")
        self.assertEqual(len(cfg["auto_install"]), 1)
        entry = cfg["auto_install"][0]
        self.assertEqual(entry["image"], "/ISO/Win11_26H2_Pro.iso")
        self.assertEqual(entry["template"], "/ventoy/scripts/autounattend.xml")
        self.assertEqual(entry["autosel"], 1)

    def test_write_ventoy_json(self):
        functions.DRY_RUN = True
        with tempfile.TemporaryDirectory() as td:
            out = U.write_ventoy_json(td, "/ISO/Win11_26H2_Pro.iso",
                                      "/ventoy/scripts/autounattend.xml")
            self.assertTrue(out.endswith(os.path.join("ventoy", "ventoy.json")))
            with open(out) as f:
                cfg = json.load(f)
            self.assertEqual(cfg["auto_install"][0]["image"],
                             "/ISO/Win11_26H2_Pro.iso")


if __name__ == "__main__":
    unittest.main(verbosity=2)
