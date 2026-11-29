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
        self.assertEqual(passes, {"offlineServicing", "windowsPE", "specialize", "oobeSystem"})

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

    def test_uefi_disk_wipe_and_install_to(self):
        dc = self.root.find(".//u:DiskConfiguration", NS)
        self.assertIsNotNone(dc)
        self.assertEqual(dc.find("u:WillShowUI", NS).text, "OnError")
        disk = dc.find("u:Disk", NS)
        self.assertEqual(disk.find("u:DiskID", NS).text, "0")
        self.assertEqual(disk.find("u:WillWipeDisk", NS).text, "true")
        types = [t.text for t in disk.findall("u:CreatePartitions/u:CreatePartition/u:Type", NS)]
        self.assertEqual(types, ["EFI", "MSR", "Primary"])
        inst = self.root.find(".//u:ImageInstall/u:OSImage/u:InstallTo", NS)
        self.assertEqual(inst.find("u:DiskID", NS).text, "0")
        self.assertEqual(inst.find("u:PartitionID", NS).text, "3")
        name = self.root.find(".//u:ImageInstall/u:OSImage/u:InstallFrom/u:MetaData/u:Value", NS)
        self.assertEqual(name.text, "Windows 11 Pro")

    def test_bypass_nro_and_autologon(self):
        path = self.root.find(".//u:RunSynchronousCommand/u:Path", NS)
        self.assertIsNotNone(path)
        self.assertIn("BypassNRO", path.text)
        auto = self.root.find(".//u:AutoLogon", NS)
        self.assertIsNotNone(auto)
        self.assertEqual(auto.find("u:Enabled", NS).text, "true")
        self.assertEqual(auto.find("u:Username", NS).text, "localadmin")

    def test_oobe_international_core(self):
        # Region/keyboard OOBE is skipped when these are set in oobeSystem.
        vals = []
        for el in self.root.iter():
            if el.tag.endswith("settings") and el.get("pass") == "oobeSystem":
                for child in el:
                    if child.get("name") == "Microsoft-Windows-International-Core":
                        vals = [c.text for c in child]
        self.assertTrue(vals)
        self.assertIn("en-US", vals)

    def test_administrator_password_schema(self):

        ap = self.root.find(".//u:AdministratorPassword", NS)
        self.assertIsNotNone(ap)
        self.assertEqual(ap.find("u:PlainText", NS).text, "false")
        self.assertIsNotNone(ap.find("u:Value", NS))
        # AdministratorPassword must NOT wrap Value in a Password child
        self.assertIsNone(ap.find("u:Password", NS))

    def test_no_autologon_without_password(self):
        xml = U.build_autounattend(user="u", host="H")
        root = ET.fromstring(xml)
        self.assertIsNone(root.find(".//u:AutoLogon", NS))
        self.assertIsNone(root.find(".//u:Password", NS))
        # disk wipe is still present (reinstall answer file)
        self.assertEqual(root.find(".//u:WillWipeDisk", NS).text, "true")


    def test_bitlocker_off_and_forced_computername(self):
        prev = self.root.find(".//u:PreventDeviceEncryption", NS)
        self.assertIsNotNone(prev)
        self.assertEqual(prev.text, "true")
        names = [e.text for e in self.root.iter("{%s}ComputerName" % U.NS)]
        self.assertGreaterEqual(len(names), 2)
        self.assertTrue(all(n == "MOVE-PC" for n in names))
        rs = " ".join(p.text or "" for p in self.root.iter("{%s}Path" % U.NS))
        self.assertIn("PreventDeviceEncryption", rs)
        self.assertIn("Rename-Computer -NewName 'MOVE-PC'", rs)

    def test_input_locale_keyboard_id(self):
        locales = [e.text for e in self.root.iter("{%s}InputLocale" % U.NS)]
        self.assertTrue(locales)
        self.assertTrue(all(v == "0409:00000409" for v in locales))

    def test_autologon_count(self):
        auto = self.root.find(".//u:AutoLogon", NS)
        self.assertEqual(auto.find("u:LogonCount", NS).text, str(U.AUTOLOGON_COUNT))
        self.assertGreaterEqual(U.AUTOLOGON_COUNT, 3)

    def test_sanitize_computer_name(self):
        self.assertEqual(U.sanitize_computer_name("MW-VMA"), "MW-VMA")
        self.assertEqual(U.sanitize_computer_name("bad name!!"), "bad-name")
        self.assertEqual(U.sanitize_computer_name("123"), "PC-123")
        self.assertEqual(len(U.sanitize_computer_name("A" * 40)), 15)

    def test_write_restore_shortcut(self):
        with tempfile.TemporaryDirectory() as td:
            out = U.write_restore_shortcut(td)
            self.assertTrue(os.path.isfile(out))
            body = open(out, encoding="utf-8").read()
            self.assertIn("move-windows.cmd", body)
            self.assertIn("--restore", body)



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
