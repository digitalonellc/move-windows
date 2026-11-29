#!/usr/bin/env python3
"""Box tests for dry() prefix, disk image layout, BitLocker status parse,
and Chromium secret-DB rewrap (no Windows, no DPAPI).
"""
import os
import sqlite3
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import functions  # noqa: E402
from functions import backup as backup_mod  # noqa: E402
from functions import browsers as B  # noqa: E402
from functions import diskimg  # noqa: E402


class DryPrefix(unittest.TestCase):
    def test_prefix_only_when_dry_run(self):
        logs = []
        functions.set_log(logs.append)
        functions.DRY_RUN = False
        functions.dry("live message")
        functions.DRY_RUN = True
        functions.dry("planned message")
        self.assertEqual(logs[0], "live message")
        self.assertEqual(logs[1], "[dry-run] planned message")
        self.assertFalse(logs[0].startswith("[dry-run]"))


class DiskImageLayout(unittest.TestCase):
    def test_gpt_and_superfloppy(self):
        with tempfile.TemporaryDirectory() as td:
            gpt = os.path.join(td, "gpt.img")
            with open(gpt, "wb") as f:
                mbr = bytearray(512)
                mbr[510:512] = b"\x55\xAA"
                mbr[0x1C2] = 0xEE  # protective MBR
                f.write(mbr)
                hdr = bytearray(512)
                hdr[:8] = b"EFI PART"
                f.write(hdr)
            self.assertEqual(diskimg.image_layout(gpt), "gpt")

            floppy = os.path.join(td, "fat.img")
            with open(floppy, "wb") as f:
                sec = bytearray(512)
                sec[0] = 0xEB
                sec[1] = 0x58
                sec[2] = 0x90
                sec[3:11] = b"mkfs.fat"
                sec[0x52:0x5A] = b"FAT32   "
                sec[510:512] = b"\x55\xAA"
                f.write(sec)
            self.assertEqual(diskimg.image_layout(floppy), "superfloppy")
            with self.assertRaises(ValueError):
                diskimg.require_partitioned(floppy)


class BitLockerParse(unittest.TestCase):
    def test_encrypted_and_off(self):
        on = (
            "BitLocker Drive Encryption: Configuration Tool\n"
            "    Protection Status:     Protection On\n"
            "    Conversion Status:     Fully Encrypted\n"
        )
        off = (
            "    Protection Status:     Protection Off\n"
            "    Conversion Status:     Fully Decrypted\n"
        )
        self.assertTrue(backup_mod.parse_manage_bde_status(on)["encrypted"])
        self.assertFalse(backup_mod.parse_manage_bde_status(off)["encrypted"])


class ChromiumRewrap(unittest.TestCase):
    def test_rewrap_secret_db_v10_and_v20(self):
        old10, old20, new = os.urandom(32), os.urandom(32), os.urandom(32)
        secret = b"hunter2-cookie"
        v10_blob = B.encrypt_v10(old10, secret)
        # v20 plaintext = 32-byte host hash + value
        host = os.urandom(32)
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        nonce = os.urandom(12)
        ct = AESGCM(old20).encrypt(nonce, host + secret, None)
        v20_blob = b"v20" + nonce + ct
        with tempfile.TemporaryDirectory() as td:
            db = os.path.join(td, "Cookies")
            conn = sqlite3.connect(db)
            conn.execute("CREATE TABLE cookies (encrypted_value BLOB)")
            conn.execute("INSERT INTO cookies VALUES (?)", (v10_blob,))
            conn.execute("INSERT INTO cookies VALUES (?)", (v20_blob,))
            conn.commit()
            conn.close()
            n = B.rewrap_secret_db(db, {"v10": old10, "v20": old20}, new)
            self.assertEqual(n, 2)
            conn = sqlite3.connect(db)
            blobs = [r[0] for r in conn.execute("SELECT encrypted_value FROM cookies")]
            conn.close()
            for blob in blobs:
                self.assertTrue(blob.startswith(b"v10"))
                self.assertEqual(B.decrypt_v10(new, blob), secret)

    def test_write_local_state_drops_v20_slot(self):
        import json, base64
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "Local State")
            with open(path, "w") as f:
                json.dump({"os_crypt": {
                    "encrypted_key": "old",
                    "app_bound_encrypted_key": "v20old",
                }}, f)
            wrapped = b"\x11" * 40
            B.write_local_state_v10_key(path, wrapped)
            data = json.load(open(path))
            self.assertNotIn("app_bound_encrypted_key", data["os_crypt"])
            raw = base64.b64decode(data["os_crypt"]["encrypted_key"])
            self.assertTrue(raw.startswith(b"DPAPI"))
            self.assertEqual(raw[5:], wrapped)


if __name__ == "__main__":
    unittest.main(verbosity=2)
