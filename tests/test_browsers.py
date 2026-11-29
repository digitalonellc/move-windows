#!/usr/bin/env python3
"""move-windows browser-crypto tests (box-safe, no Windows, no DPAPI).

Covers the passphrase vault, v10 decrypt/re-encrypt, v20 APPB parse + flag 1/2
unwrap, and the Firefox copy-plan builder. Run:

    python3 tests/test_browsers.py
    # or: pytest tests/
"""

import base64
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import functions  # noqa: E402
from functions import browsers as B  # noqa: E402


class Vault(unittest.TestCase):
    def test_roundtrip(self):
        keys = {"chrome": {"Default": {"v10": os.urandom(32),
                                       "v20": os.urandom(32)}},
                "edge": {"Default": {"v10": os.urandom(32)}}}
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "browser-keys.vault")
            B.vault_keys(keys, "correct horse battery staple", path)
            # vault must not contain raw key bytes in the clear
            with open(path, "rb") as _f:
                blob = _f.read()
            self.assertEqual(blob[:4], b"MWV1")
            for prof in keys.values():
                for k in prof.values():
                    for raw in k.values():
                        self.assertNotIn(raw, blob)
            out = B.unvault_keys(path, "correct horse battery staple")
            self.assertEqual(out["chrome"]["Default"]["v10"],
                             keys["chrome"]["Default"]["v10"])
            self.assertEqual(out["edge"]["Default"]["v10"],
                             keys["edge"]["Default"]["v10"])

    def test_wrong_passphrase_fails_cleanly(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "v.vault")
            B.vault_keys({"x": {"p": {"v10": os.urandom(32)}}}, "right", path)
            with self.assertRaises(B.BadPassphrase):
                B.unvault_keys(path, "wrong")

    def test_not_a_vault(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "x")
            with open(path, "wb") as _f:
                _f.write(b"NOTAVAULT" + os.urandom(40))
            with self.assertRaises(ValueError):
                B.unvault_keys(path, "whatever")


class V10Crypto(unittest.TestCase):
    def test_encrypt_decrypt_roundtrip(self):
        key = os.urandom(32)
        secret = b"session-cookie-value-12345"
        blob = B.encrypt_v10(key, secret)
        self.assertTrue(blob.startswith(b"v10"))
        self.assertEqual(B.decrypt_v10(key, blob), secret)

    def test_reencrypt_to_new_key(self):
        old, new = os.urandom(32), os.urandom(32)
        secret = b"password-hunter2"
        blob = B.encrypt_v10(old, secret)
        rewrapped = B.reencrypt_v10(old, new, blob)
        self.assertTrue(rewrapped.startswith(b"v10"))
        # new key reads it; old key no longer does
        self.assertEqual(B.decrypt_v10(new, rewrapped), secret)
        with self.assertRaises(Exception):
            B.decrypt_v10(old, rewrapped)

    def test_v20_host_hash_strip(self):
        key = os.urandom(32)
        host_hash = os.urandom(32)
        value = b"real-cookie"
        # emulate a v20 plaintext (host hash + value), prefix tag v20
        nonce = os.urandom(12)
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        ct = AESGCM(key).encrypt(nonce, host_hash + value, None)
        blob = b"v20" + nonce + ct
        self.assertEqual(B.decrypt_v10(key, blob, strip_host_hash=True), value)


class V20AppBound(unittest.TestCase):
    def test_parse_appb_strips_tag(self):
        inner = os.urandom(50)
        b64 = base64.b64encode(b"APPB" + inner).decode()
        self.assertEqual(B.parse_appb(b64), inner)

    def test_flag1_unwrap(self):
        final = os.urandom(32)
        inner = B.make_appb_inner(final, flag=1)
        self.assertEqual(inner[0], 1)
        self.assertEqual(B.unwrap_v20_inner(inner), final)

    def test_flag2_unwrap(self):
        final = os.urandom(32)
        inner = B.make_appb_inner(final, flag=2)
        self.assertEqual(inner[0], 2)
        self.assertEqual(B.unwrap_v20_inner(inner), final)

    def test_flag3_is_windows_live_only(self):
        inner = bytes([3]) + os.urandom(60)
        with self.assertRaises(NotImplementedError):
            B.unwrap_v20_inner(inner)

    def test_read_local_state_keys(self):
        ls = {"os_crypt": {
            "encrypted_key": base64.b64encode(b"DPAPI" + b"\x01" * 100).decode(),
            "app_bound_encrypted_key": base64.b64encode(b"APPB" + b"\x02" * 120).decode(),
        }}
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "Local State")
            with open(p, "w") as _f:
                json.dump(ls, _f)
            out = B.read_local_state_keys(p)
            self.assertEqual(out["v10_encrypted"], b"\x01" * 100)
            self.assertEqual(out["v20_encrypted"], b"\x02" * 120)


class Firefox(unittest.TestCase):
    def _make_profile(self, root):
        os.makedirs(root, exist_ok=True)
        prof = "abcd1234.default-release"
        pdir = os.path.join(root, prof)
        os.makedirs(pdir)
        for fn in ("key4.db", "logins.json", "cookies.sqlite", "prefs.js"):
            with open(os.path.join(pdir, fn), "w") as _f:
                _f.write("x")
        with open(os.path.join(root, "profiles.ini"), "w") as f:
            f.write("[Profile0]\nName=default-release\nIsRelative=1\n"
                    f"Path={prof}\nDefault=1\n\n[General]\nStartWithLastProfile=1\n")
        return prof

    def test_parse_profiles_ini(self):
        with tempfile.TemporaryDirectory() as td:
            prof = self._make_profile(td)
            profs = B.parse_profiles_ini(os.path.join(td, "profiles.ini"))
            self.assertEqual(len(profs), 1)
            self.assertEqual(profs[0]["path"], prof)
            self.assertTrue(profs[0]["is_relative"])

    def test_copy_plan_includes_key_files(self):
        with tempfile.TemporaryDirectory() as src, tempfile.TemporaryDirectory() as dstp:
            prof = self._make_profile(src)
            dst = os.path.join(dstp, "Firefox")
            plan = B.firefox_copy_plan(src, dst)
            srcs = [s for s, _ in plan]
            self.assertIn(os.path.join(src, "profiles.ini"), srcs)
            self.assertIn(os.path.join(src, prof), srcs)
            # the profile dir carries key4.db + logins.json
            self.assertTrue(os.path.isfile(os.path.join(src, prof, "key4.db")))
            self.assertTrue(os.path.isfile(os.path.join(src, prof, "logins.json")))


class DryRunTargetFlow(unittest.TestCase):
    def test_target_functions_log_off_windows(self):
        functions.DRY_RUN = True
        logs = []
        functions.set_log(logs.append)
        B.launch_once("chrome")
        B.overwrite_profile("chrome", "C:\\src\\Default")
        B.rewrap("chrome", {})
        B.fix_acls("C:\\path", "user")
        B.restore_browser("chrome", "C:\\bk", "pass", "user")
        self.assertTrue(any("launch_once" in l for l in logs))
        self.assertTrue(any("rewrap" in l for l in logs))
        self.assertEqual(len(logs), 5)


if __name__ == "__main__":
    unittest.main(verbosity=2)
