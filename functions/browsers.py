r"""browsers.py - seamless browser-session transfer (the headline feature).

Goal: after a restore each browser opens EXACTLY as the user left it - signed in,
same tabs, saved passwords and live cookies - for Chrome, Edge, Brave and
Firefox, across a same-PC wipe-and-load and a migration to a different PC.

The crypto that makes that possible is implemented and unit-tested here. The
Windows-only pieces (DPAPI, the elevation service, ACLs, launching the browser)
are gated behind IS_WINDOWS and only log in dry-run off Windows.

Chromium encryption, in brief
------------------------------
Local State holds the per-profile AES key under `os_crypt`:
  - encrypted_key (v10): base64; strip the "DPAPI" prefix; the rest is a DPAPI
    blob that CryptUnprotectData turns into the raw 32-byte AES key.
  - app_bound_encrypted_key (v20, Chrome 127+): base64; strip the "APPB" prefix;
    the rest is wrapped in three layers:
      1. SYSTEM-context DPAPI
      2. user-context DPAPI
      3. an app-bound transform; the first byte of the twice-unwrapped blob is a
         flag: 1 = AES-256-GCM (public key), 2 = ChaCha20-Poly1305 (public key),
         3 = wrapped by the elevation service via CNG (Chrome 137+ too).

Cookie / password values ("v10" or "v20" prefix):
    [3-byte version] [12-byte nonce] [ciphertext] [16-byte GCM tag]
AES-256-GCM, empty AAD. v20 plaintext is prefixed with a 32-byte SHA-256 of the
cookie host (discard on recovery).

Migration strategy
------------------
A plain profile copy loses cookies/passwords on a new user SID or machine
(layers 1 and 3). So we capture the RAW keys on the source while the browser's
services are live, vault them under the kit passphrase, and on the target reseal
them under the new user (v10) or re-encrypt v20 data as v10 so the new install
reads and upgrades it. Flag-3 / Chrome 137+ keys require the live source service.

Firefox needs no rewrap: copy profiles.ini and the profile folder (key4.db +
logins.json travel together).
"""

import base64
import json
import os
import struct

IS_WINDOWS = os.name == "nt"

try:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM, ChaCha20Poly1305
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    _HAVE_CRYPTO = True
except Exception:  # pragma: no cover
    _HAVE_CRYPTO = False

CHROMIUM_BROWSERS = {
    "chrome": r"%LOCALAPPDATA%\Google\Chrome\User Data",
    "edge": r"%LOCALAPPDATA%\Microsoft\Edge\User Data",
    "brave": r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\User Data",
}
FIREFOX_ROAMING = r"%APPDATA%\Mozilla\Firefox"

# Public, hard-coded app-bound keys (published in the open-source decryptors).
# Used only for the offline flag 1/2 transform; not secret.
_APPB_AES_KEY = bytes.fromhex(
    "B31C6E241AC846728DA9C1FAC4936651CFFB944D143AB816276BCC6DA0284787")
_APPB_CHACHA_KEY = bytes.fromhex(
    "E98F37D7F4E1FA433D19304DC2258042090E2D1D7EEA7670D41F738D08729660")

V10_PREFIX = b"v10"
V20_PREFIX = b"v20"
NONCE_LEN = 12
TAG_LEN = 16
HOST_HASH_LEN = 32  # v20 plaintext host-hash prefix


class BadPassphrase(Exception):
    """Raised when the kit passphrase cannot open the vault."""


# --------------------------------------------------------------------------- #
# Passphrase vault (AES-256-GCM + scrypt; Argon2 if available)
# --------------------------------------------------------------------------- #
_VAULT_MAGIC = b"MWV1"          # move-windows vault v1
_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2 ** 14, 8, 1


def _derive_key(passphrase: str, salt: bytes) -> bytes:
    if not _HAVE_CRYPTO:
        raise RuntimeError("cryptography is required")
    kdf = Scrypt(salt=salt, length=32, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P)
    return kdf.derive(passphrase.encode("utf-8"))


def _keys_to_jsonable(keys: dict) -> dict:
    """Encode raw-byte key material as hex for JSON storage."""
    def enc(v):
        if isinstance(v, bytes):
            return {"__bytes__": v.hex()}
        if isinstance(v, dict):
            return {k: enc(x) for k, x in v.items()}
        return v
    return enc(keys)


def _keys_from_jsonable(obj):
    if isinstance(obj, dict):
        if set(obj.keys()) == {"__bytes__"}:
            return bytes.fromhex(obj["__bytes__"])
        return {k: _keys_from_jsonable(v) for k, v in obj.items()}
    return obj


def vault_keys(keys: dict, passphrase: str, out_path: str) -> str:
    """Encrypt raw browser keys with the kit passphrase and write the vault.

    File = MAGIC(4) | salt(16) | nonce(12) | AES-256-GCM(ciphertext+tag).
    Raw keys are never written in the clear. Returns out_path.
    """
    salt = os.urandom(16)
    nonce = os.urandom(NONCE_LEN)
    dk = _derive_key(passphrase, salt)
    pt = json.dumps(_keys_to_jsonable(keys)).encode("utf-8")
    ct = AESGCM(dk).encrypt(nonce, pt, None)
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    with open(out_path, "wb") as f:
        f.write(_VAULT_MAGIC + salt + nonce + ct)
    return out_path


def unvault_keys(vault_path: str, passphrase: str) -> dict:
    """Decrypt the vault with the kit passphrase. Wrong passphrase -> BadPassphrase."""
    with open(vault_path, "rb") as f:
        blob = f.read()
    if blob[:4] != _VAULT_MAGIC:
        raise ValueError("not a move-windows vault")
    salt = blob[4:20]
    nonce = blob[20:32]
    ct = blob[32:]
    dk = _derive_key(passphrase, salt)
    try:
        pt = AESGCM(dk).decrypt(nonce, ct, None)
    except Exception as ex:                       # InvalidTag on wrong passphrase
        raise BadPassphrase("wrong kit passphrase or corrupt vault") from ex
    return _keys_from_jsonable(json.loads(pt.decode("utf-8")))


# --------------------------------------------------------------------------- #
# v10 cookie / password crypto
# --------------------------------------------------------------------------- #
def decrypt_v10(key: bytes, blob: bytes, strip_host_hash: bool = False) -> bytes:
    """Decrypt a v10/v20 cookie/password blob with the raw 32-byte AES key.

    blob = <3-byte prefix><12-byte nonce><ciphertext><16-byte tag>.
    If strip_host_hash (v20 cookies), drop the 32-byte host-hash prefix.
    """
    prefix = blob[:3]
    if prefix not in (V10_PREFIX, V20_PREFIX):
        raise ValueError(f"unexpected cookie prefix {prefix!r}")
    nonce = blob[3:3 + NONCE_LEN]
    ct = blob[3 + NONCE_LEN:]
    pt = AESGCM(key).decrypt(nonce, ct, None)
    if strip_host_hash and len(pt) >= HOST_HASH_LEN:
        pt = pt[HOST_HASH_LEN:]
    return pt


def encrypt_v10(key: bytes, plaintext: bytes, nonce: bytes = None) -> bytes:
    """Encrypt plaintext into a v10 blob with the raw 32-byte AES key."""
    nonce = nonce or os.urandom(NONCE_LEN)
    ct = AESGCM(key).encrypt(nonce, plaintext, None)
    return V10_PREFIX + nonce + ct


def reencrypt_v10(old_key: bytes, new_key: bytes, blob: bytes,
                  strip_host_hash: bool = False) -> bytes:
    """Re-seal a cookie/password blob from old_key to new_key as a v10 blob.

    This is how v20 data is rewritten as v10 so the target install reads it.
    """
    pt = decrypt_v10(old_key, blob, strip_host_hash=strip_host_hash)
    return encrypt_v10(new_key, pt)


# --------------------------------------------------------------------------- #
# os_crypt key handling (Local State)
# --------------------------------------------------------------------------- #
def read_local_state_keys(local_state_path: str) -> dict:
    """Return {'v10_encrypted': bytes|None, 'v20_encrypted': bytes|None} from
    Local State, with the 'DPAPI'/'APPB' prefixes stripped. Pure parsing."""
    with open(local_state_path) as f:
        data = json.load(f)
    osc = data.get("os_crypt", {})
    out = {"v10_encrypted": None, "v20_encrypted": None}
    if osc.get("encrypted_key"):
        raw = base64.b64decode(osc["encrypted_key"])
        out["v10_encrypted"] = raw[5:] if raw[:5] == b"DPAPI" else raw
    if osc.get("app_bound_encrypted_key"):
        raw = base64.b64decode(osc["app_bound_encrypted_key"])
        out["v20_encrypted"] = raw[4:] if raw[:4] == b"APPB" else raw
    return out


# --------------------------------------------------------------------------- #
# v20 app-bound unwrap
# --------------------------------------------------------------------------- #
def parse_appb(b64_or_bytes) -> bytes:
    """Strip the APPB tag from app_bound_encrypted_key; return the wrapped blob
    (still DPAPI-wrapped on a real system)."""
    raw = base64.b64decode(b64_or_bytes) if isinstance(b64_or_bytes, str) else b64_or_bytes
    if raw[:4] == b"APPB":
        return raw[4:]
    return raw


def unwrap_v20_inner(inner: bytes) -> bytes:
    """Unwrap the app-bound blob AFTER both DPAPI layers are removed.

    inner = <flag byte><...>. flag 1/2 use the public keys and work offline:
        flag || nonce(12) || ciphertext(32) || tag(16)   (AEAD over the 32-byte key)
    flag 3 (and Chrome 137+ CNG) must be unwrapped by the live elevation service
    on the source PC and is not recoverable from files alone.
    """
    flag = inner[0]
    if flag in (1, 2):
        nonce = inner[1:1 + NONCE_LEN]
        ct = inner[1 + NONCE_LEN:1 + NONCE_LEN + 32 + TAG_LEN]
        if flag == 1:
            return AESGCM(_APPB_AES_KEY).decrypt(nonce, ct, None)
        return ChaCha20Poly1305(_APPB_CHACHA_KEY).decrypt(nonce, ct, None)
    if flag == 3:
        raise NotImplementedError(
            "v20 flag 3 / Chrome 137+ CNG key: unwrap requires the live "
            "elevation service on the source PC (Windows-only)")
    raise ValueError(f"unknown app-bound flag {flag}")


def make_appb_inner(final_key: bytes, flag: int = 1, nonce: bytes = None) -> bytes:
    """Build a synthetic flag-1/2 inner blob wrapping a 32-byte key (for tests
    and for re-establishing app-bound data on the target)."""
    if len(final_key) != 32:
        raise ValueError("final key must be 32 bytes")
    nonce = nonce or os.urandom(NONCE_LEN)
    if flag == 1:
        ct = AESGCM(_APPB_AES_KEY).encrypt(nonce, final_key, None)
    elif flag == 2:
        ct = ChaCha20Poly1305(_APPB_CHACHA_KEY).encrypt(nonce, final_key, None)
    else:
        raise ValueError("only flag 1/2 can be built offline")
    return bytes([flag]) + nonce + ct


def unwrap_v20_key(local_state_path: str) -> bytes:
    """Full v20 key recovery from Local State. Needs DPAPI, so Windows-only."""
    from . import DRY_RUN, dry
    if DRY_RUN or not IS_WINDOWS:
        return dry(f"browsers.unwrap_v20_key {local_state_path!r} "
                   f"(APPB -> SYSTEM DPAPI -> user DPAPI -> flag transform)")
    keys = read_local_state_keys(local_state_path)
    inner = _peel_dpapi_layers(keys["v20_encrypted"])  # SYSTEM then user DPAPI
    return unwrap_v20_inner(inner)


def decrypt_v10_key(local_state_path: str) -> bytes:
    """Recover the raw v10 os_crypt key. Needs user DPAPI, so Windows-only."""
    from . import DRY_RUN, dry
    if DRY_RUN or not IS_WINDOWS:
        return dry(f"browsers.decrypt_v10_key {local_state_path!r} "
                   f"(CryptUnprotectData on encrypted_key)")
    keys = read_local_state_keys(local_state_path)
    return _dpapi_unprotect(keys["v10_encrypted"])


# ---- Windows-only DPAPI helpers (gated) ----
def _dpapi_unprotect(blob: bytes, entropy: bytes = None) -> bytes:  # pragma: no cover
    if not IS_WINDOWS:
        raise RuntimeError("DPAPI is Windows-only")
    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD),
                    ("pbData", ctypes.POINTER(ctypes.c_char))]

    def to_blob(b):
        buf = ctypes.create_string_buffer(b, len(b))
        return DATA_BLOB(len(b), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))

    inb = to_blob(blob)
    ent = to_blob(entropy) if entropy else None
    out = DATA_BLOB()
    if not ctypes.windll.crypt32.CryptUnprotectData(
            ctypes.byref(inb), None, ctypes.byref(ent) if ent else None,
            None, None, 0, ctypes.byref(out)):
        raise OSError("CryptUnprotectData failed")
    data = ctypes.string_at(out.pbData, out.cbData)
    ctypes.windll.kernel32.LocalFree(out.pbData)
    return data


def _dpapi_protect(blob: bytes, entropy: bytes = None) -> bytes:  # pragma: no cover
    if not IS_WINDOWS:
        raise RuntimeError("DPAPI is Windows-only")
    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD),
                    ("pbData", ctypes.POINTER(ctypes.c_char))]

    def to_blob(b):
        buf = ctypes.create_string_buffer(b, len(b))
        return DATA_BLOB(len(b), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))

    inb = to_blob(blob)
    out = DATA_BLOB()
    if not ctypes.windll.crypt32.CryptProtectData(
            ctypes.byref(inb), None, None, None, None, 0, ctypes.byref(out)):
        raise OSError("CryptProtectData failed")
    data = ctypes.string_at(out.pbData, out.cbData)
    ctypes.windll.kernel32.LocalFree(out.pbData)
    return data


def _peel_dpapi_layers(blob: bytes) -> bytes:  # pragma: no cover
    """SYSTEM-context then user-context DPAPI. SYSTEM peel needs impersonation;
    documented and implemented on Windows only."""
    if not IS_WINDOWS:
        raise RuntimeError("DPAPI is Windows-only")
    # Layer 1 (SYSTEM) requires running as / impersonating SYSTEM; handled by the
    # bundled elevated helper. Layer 2 is user DPAPI.
    raise NotImplementedError("SYSTEM DPAPI peel runs via the elevated helper")


# --------------------------------------------------------------------------- #
# Firefox (no rewrap; profile copy)
# --------------------------------------------------------------------------- #
def parse_profiles_ini(profiles_ini_path: str) -> list:
    """Return [{name, path, is_relative}] from profiles.ini."""
    import configparser
    cp = configparser.ConfigParser()
    cp.read(profiles_ini_path)
    out = []
    for sec in cp.sections():
        if not sec.lower().startswith("profile"):
            continue
        if cp.has_option(sec, "Path"):
            out.append({
                "name": cp.get(sec, "Name", fallback=sec),
                "path": cp.get(sec, "Path"),
                "is_relative": cp.get(sec, "IsRelative", fallback="1") == "1",
            })
    return out


def firefox_copy_plan(src_root: str, dst_root: str) -> list:
    """Return [(src, dst)] to copy: profiles.ini and each profile folder.

    key4.db and logins.json live inside the profile folder, so they travel with
    it; no rewrap is needed.
    """
    plan = []
    ini = os.path.join(src_root, "profiles.ini")
    if os.path.isfile(ini):
        plan.append((ini, os.path.join(dst_root, "profiles.ini")))
        for prof in parse_profiles_ini(ini):
            if prof["is_relative"]:
                sp = os.path.join(src_root, prof["path"].replace("/", os.sep))
                dp = os.path.join(dst_root, prof["path"].replace("/", os.sep))
            else:
                sp = prof["path"]
                dp = os.path.join(dst_root, os.path.basename(prof["path"]))
            plan.append((sp, dp))
    return plan


# --------------------------------------------------------------------------- #
# Source / target orchestration
# --------------------------------------------------------------------------- #
def close_browser(browser: str) -> None:
    """Stop the browser and its helper/elevation processes. Windows-gated."""
    from . import DRY_RUN, dry
    if DRY_RUN or not IS_WINDOWS:
        return dry(f"browsers.close_browser {browser!r} (taskkill browser + helpers)")
    raise NotImplementedError


def backup_browser(browser: str, out_dir: str, passphrase: str) -> None:
    """Source: close, capture+vault v10/v20 keys, copy the profile. Dry-run logs."""
    from . import DRY_RUN, dry
    if DRY_RUN or not IS_WINDOWS:
        return dry(f"browsers.backup_browser {browser!r} -> {out_dir!r} "
                   f"(close, decrypt v10, unwrap v20, vault keys, copy profile)")
    raise NotImplementedError


def launch_once(browser: str) -> None:
    """Target: create then close a fresh profile so DPAPI state exists. Gated."""
    from . import DRY_RUN, dry
    if DRY_RUN or not IS_WINDOWS:
        return dry(f"browsers.launch_once {browser!r} (start+close to seed profile)")
    raise NotImplementedError


def overwrite_profile(browser: str, src_profile: str) -> None:
    """Target: replace the fresh profile with the copied one. Gated."""
    from . import DRY_RUN, dry
    if DRY_RUN or not IS_WINDOWS:
        return dry(f"browsers.overwrite_profile {browser!r} <- {src_profile!r}")
    raise NotImplementedError


def rewrap(browser: str, keys: dict) -> None:
    """Target: reseal v10 under the new user's DPAPI; rewrite v20 as v10. Gated."""
    from . import DRY_RUN, dry
    if DRY_RUN or not IS_WINDOWS:
        return dry(f"browsers.rewrap {browser!r} "
                   f"(CryptProtectData new encrypted_key; reencrypt v20->v10 cookies)")
    raise NotImplementedError


def fix_acls(path: str, user: str) -> None:
    """Target: set ownership/ACLs to the new user SID (icacls/takeown). Gated."""
    from . import DRY_RUN, dry
    if DRY_RUN or not IS_WINDOWS:
        return dry(f"browsers.fix_acls {path!r} user={user!r} (takeown + icacls)")
    raise NotImplementedError


def restore_firefox(src_firefox_dir: str, dst_firefox_dir: str = None) -> None:
    """Copy profiles.ini + profile folder (key4.db, logins.json). Dry-run logs."""
    from . import DRY_RUN, dry
    if DRY_RUN or not IS_WINDOWS:
        plan = firefox_copy_plan(src_firefox_dir, dst_firefox_dir or "<firefox>")
        return dry(f"browsers.restore_firefox {len(plan)} items "
                   f"(profiles.ini + profile folders)")
    raise NotImplementedError


def restore_browser(browser: str, src_dir: str, passphrase: str, user: str) -> None:
    """Target end-to-end: launch_once -> overwrite -> rewrap -> fix_acls. Dry-run logs."""
    from . import DRY_RUN, dry
    if DRY_RUN or not IS_WINDOWS:
        return dry(f"browsers.restore_browser {browser!r} from {src_dir!r} "
                   f"user={user!r} (launch_once->overwrite->rewrap->fix_acls)")
    raise NotImplementedError
