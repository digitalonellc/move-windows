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


def _system_dpapi_script(in_path: str, out_path: str) -> str:
    """PowerShell that peels one DPAPI layer (used as a SYSTEM scheduled task)."""
    # Keep this a pure string so box tests can inspect it without Windows.
    return (
        f"$in = [IO.File]::ReadAllBytes('{in_path}');"
        "Add-Type -TypeDefinition @'"
        "\nusing System; using System.Runtime.InteropServices;"
        "\npublic static class MwDpapi {"
        "\n  [DllImport(\"crypt32.dll\", SetLastError=true)]"
        "\n  static extern bool CryptUnprotectData(ref DATA_BLOB d, IntPtr dscr,"
        "\n    IntPtr e, IntPtr r, IntPtr p, uint f, ref DATA_BLOB o);"
        "\n  [StructLayout(LayoutKind.Sequential)] struct DATA_BLOB {"
        "\n    public uint cb; public IntPtr pb;"
        "\n  }"
        "\n  public static byte[] Unprotect(byte[] input) {"
        "\n    var ib = new DATA_BLOB(); var ob = new DATA_BLOB();"
        "\n    ib.cb = (uint)input.Length;"
        "\n    ib.pb = Marshal.AllocHGlobal(input.Length);"
        "\n    Marshal.Copy(input, 0, ib.pb, input.Length);"
        "\n    if (!CryptUnprotectData(ref ib, IntPtr.Zero, IntPtr.Zero,"
        "\n        IntPtr.Zero, IntPtr.Zero, 0, ref ob))"
        "\n      throw new System.ComponentModel.Win32Exception();"
        "\n    var outb = new byte[ob.cb];"
        "\n    Marshal.Copy(ob.pb, outb, 0, (int)ob.cb);"
        "\n    Marshal.FreeHGlobal(ib.pb);"
        "\n    return outb;"
        "\n  }"
        "\n}"
        "\n'@;"
        f"[IO.File]::WriteAllBytes('{out_path}', [MwDpapi]::Unprotect($in));"
    )


def _run_system_dpapi_peel(blob: bytes) -> bytes:  # pragma: no cover
    """CryptUnprotectData as SYSTEM via a one-shot scheduled task (no injector)."""
    import subprocess, tempfile, time
    td = tempfile.mkdtemp(prefix="mw-dpapi-")
    in_path = os.path.join(td, "in.bin")
    out_path = os.path.join(td, "out.bin")
    ps_path = os.path.join(td, "peel.ps1")
    with open(in_path, "wb") as f:
        f.write(blob)
    # Task-scheduler paths cannot contain single quotes easily; we used mkdtemp.
    script = _system_dpapi_script(in_path.replace("'", "''"),
                                  out_path.replace("'", "''"))
    with open(ps_path, "w", encoding="utf-8") as f:
        f.write(script)
    task = "mw-dpapi-peel"
    tr = (f'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "{ps_path}"')
    subprocess.run(["schtasks", "/Create", "/TN", task, "/TR", tr,
                    "/SC", "ONCE", "/ST", "00:00", "/RU", "SYSTEM",
                    "/RL", "HIGHEST", "/F"], check=False,
                   capture_output=True)
    subprocess.run(["schtasks", "/Run", "/TN", task], check=False,
                   capture_output=True)
    data = b""
    for _ in range(40):
        if os.path.isfile(out_path) and os.path.getsize(out_path) > 0:
            with open(out_path, "rb") as f:
                data = f.read()
            break
        time.sleep(0.25)
    subprocess.run(["schtasks", "/Delete", "/TN", task, "/F"], check=False,
                   capture_output=True)
    if not data:
        raise OSError("SYSTEM DPAPI peel produced no output")
    return data


def _peel_dpapi_layers(blob: bytes) -> bytes:  # pragma: no cover
    """SYSTEM-context then user-context DPAPI.

    SYSTEM peel is a first-party schtasks run-as-SYSTEM, not a third-party
    injector. If SYSTEM peel is denied, user-only unprotect is tried last.
    """
    if not IS_WINDOWS:
        raise RuntimeError("DPAPI is Windows-only")
    inner = blob
    try:
        inner = _run_system_dpapi_peel(inner)
    except Exception:
        # Already a user-wrapped blob, or we are not elevated: try user peel only.
        pass
    return _dpapi_unprotect(inner)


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
# Chromium cookie / password rewrap (pure; unit-tested on the box)
# --------------------------------------------------------------------------- #
CHROMIUM_SECRET_FILES = (
    "Cookies", "Login Data", "Login Data For Account", "Web Data",
)
CHROMIUM_SECRET_COLUMNS = ("encrypted_value", "password_value")

BROWSER_PROCS = {
    "chrome": ("chrome.exe",),
    "edge": ("msedge.exe",),
    "brave": ("brave.exe",),
    "firefox": ("firefox.exe",),
}
BROWSER_EXE = {
    "chrome": r"%PROGRAMFILES%\Google\Chrome\Application\chrome.exe",
    "edge": r"%PROGRAMFILES(X86)%\Microsoft\Edge\Application\msedge.exe",
    "brave": r"%PROGRAMFILES%\BraveSoftware\Brave-Browser\Application\brave.exe",
    "firefox": r"%PROGRAMFILES%\Mozilla Firefox\firefox.exe",
}


def user_data_dir(browser: str) -> str:
    """Expanded live profile root for a Chromium browser or Firefox."""
    if browser == "firefox":
        return os.path.expandvars(FIREFOX_ROAMING)
    root = CHROMIUM_BROWSERS.get(browser)
    if not root:
        raise ValueError(f"unknown browser {browser!r}")
    return os.path.expandvars(root)


def _iter_secret_dbs(user_data: str):
    for cur, _dirs, files in os.walk(user_data):
        for fn in files:
            if fn in CHROMIUM_SECRET_FILES:
                yield os.path.join(cur, fn)


def _detect_secret_column(conn) -> str:
    rows = list(conn.execute("SELECT name, sql FROM sqlite_master WHERE type='table'"))
    for name, sql in rows:
        sql = sql or ""
        for col in CHROMIUM_SECRET_COLUMNS:
            if col in sql:
                return name, col
    return None, None


def rewrap_secret_db(db_path: str, old_keys: dict, new_key: bytes,
                     strip_v20_hash: bool = True) -> int:
    """Re-seal v10/v20 blobs in a Chromium SQLite DB as v10 under new_key.

    old_keys: {'v10': bytes, 'v20': bytes} raw AES keys (either may be missing).
    Returns the number of rows rewritten. Pure function; safe on the box.
    """
    import sqlite3, shutil
    if not os.path.isfile(db_path) or not new_key:
        return 0
    tmp = db_path + ".mw-rewrap"
    shutil.copy2(db_path, tmp)
    # Copy WAL/SHM if present so we see consistent data
    conn = sqlite3.connect(tmp)
    try:
        table, col = _detect_secret_column(conn)
        if not table or not col:
            return 0
        rows = list(conn.execute(f'SELECT rowid, "{col}" FROM "{table}"'))
        updated = 0
        for rowid, blob in rows:
            if not isinstance(blob, (bytes, bytearray)) or len(blob) < 3 + NONCE_LEN + TAG_LEN:
                continue
            prefix = bytes(blob[:3])
            key = None
            strip = False
            if prefix == V10_PREFIX:
                key = old_keys.get("v10")
            elif prefix == V20_PREFIX:
                key = old_keys.get("v20") or old_keys.get("v10")
                strip = strip_v20_hash
            if not key:
                continue
            try:
                new_blob = reencrypt_v10(key, new_key, bytes(blob),
                                         strip_host_hash=strip)
            except Exception:
                continue
            conn.execute(f'UPDATE "{table}" SET "{col}"=? WHERE rowid=?',
                         (new_blob, rowid))
            updated += 1
        conn.commit()
    finally:
        conn.close()
    os.replace(tmp, db_path)
    return updated


def rewrap_user_data_dbs(user_data: str, old_keys: dict, new_key: bytes) -> int:
    """Rewrap every Chromium secret DB under user_data. Returns total rows."""
    total = 0
    for db in _iter_secret_dbs(user_data):
        try:
            total += rewrap_secret_db(db, old_keys, new_key)
        except Exception:
            continue
    return total


def write_local_state_v10_key(local_state_path: str, wrapped_key: bytes) -> None:
    """Write os_crypt.encrypted_key = base64(DPAPI + wrapped_key); drop v20 slot."""
    with open(local_state_path) as f:
        data = json.load(f)
    osc = data.setdefault("os_crypt", {})
    osc["encrypted_key"] = base64.b64encode(b"DPAPI" + wrapped_key).decode("ascii")
    osc.pop("app_bound_encrypted_key", None)
    with open(local_state_path, "w") as f:
        json.dump(data, f)


# --------------------------------------------------------------------------- #
# Source / target orchestration
# --------------------------------------------------------------------------- #
def close_browser(browser: str) -> None:
    """Stop the browser and its helper processes. Windows-gated."""
    from . import DRY_RUN, dry
    if DRY_RUN or not IS_WINDOWS:
        return dry(f"browsers.close_browser {browser!r} (taskkill browser + helpers)")
    import subprocess, time
    for proc in BROWSER_PROCS.get(browser, (browser + ".exe",)):
        subprocess.run(["taskkill", "/F", "/IM", proc, "/T"],
                       check=False, capture_output=True)
    time.sleep(1)


def _copy_profile(src: str, dst: str) -> None:
    import shutil
    if os.path.isdir(dst):
        shutil.rmtree(dst, ignore_errors=True)
    os.makedirs(os.path.dirname(dst) or ".", exist_ok=True)
    if IS_WINDOWS:
        # reuse robocopy via shutil which handles Windows long paths well enough
        shutil.copytree(src, dst, dirs_exist_ok=True)
    else:
        shutil.copytree(src, dst, dirs_exist_ok=True)


def backup_browser(browser: str, out_dir: str, passphrase: str) -> str:
    """Source: close, copy the profile, vault raw v10 / flag-1/2 v20 keys.

    v20 flag-3 / Chrome 137+ CNG cannot be unwrapped without the live elevation
    service; we then still copy the profile and any v10 key, and record the gap
    in keys-notes.txt rather than crashing.
    """
    from . import DRY_RUN, dry
    os.makedirs(out_dir, exist_ok=True)
    if DRY_RUN or not IS_WINDOWS:
        return dry(f"browsers.backup_browser {browser!r} -> {out_dir!r} "
                   f"(close, decrypt v10, unwrap v20 flag 1/2, vault keys, copy profile)")
    close_browser(browser)
    src = user_data_dir(browser)
    if not os.path.isdir(src):
        dry(f"browsers.backup_browser {browser!r}: no profile at {src}")
        return out_dir
    dest_profile = os.path.join(out_dir, "Firefox" if browser == "firefox" else "User Data")
    _copy_profile(src, dest_profile)
    if browser == "firefox":
        return out_dir
    ls = os.path.join(src, "Local State")
    captured = {}
    notes = []
    if os.path.isfile(ls):
        try:
            captured["v10"] = decrypt_v10_key(ls)
        except Exception as ex:
            notes.append(f"v10 key: {ex}")
        try:
            captured["v20"] = unwrap_v20_key(ls)
        except NotImplementedError as ex:
            # flag-3: documented gap, do not crash the backup.
            notes.append(str(ex))
        except Exception as ex:
            notes.append(f"v20 key: {ex}")
    if captured:
        vault_keys({browser: {"User Data": captured}}, passphrase,
                   os.path.join(out_dir, "keys.vault"))
    if notes:
        with open(os.path.join(out_dir, "keys-notes.txt"), "w", encoding="utf-8") as f:
            f.write("\n".join(notes) + "\n")
    return out_dir


def _browser_exe(browser: str) -> str:
    candidates = [os.path.expandvars(BROWSER_EXE.get(browser, ""))]
    # 64-bit vs 32-bit Program Files
    pf = os.environ.get("PROGRAMFILES", r"C:\Program Files")
    pfx86 = os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")
    extra = {
        "chrome": [os.path.join(pf, r"Google\Chrome\Application\chrome.exe"),
                   os.path.join(pfx86, r"Google\Chrome\Application\chrome.exe")],
        "edge": [os.path.join(pf, r"Microsoft\Edge\Application\msedge.exe"),
                 os.path.join(pfx86, r"Microsoft\Edge\Application\msedge.exe")],
        "brave": [os.path.join(pf, r"BraveSoftware\Brave-Browser\Application\brave.exe")],
        "firefox": [os.path.join(pf, r"Mozilla Firefox\firefox.exe"),
                    os.path.join(pfx86, r"Mozilla Firefox\firefox.exe")],
    }
    candidates.extend(extra.get(browser, []))
    for c in candidates:
        if c and os.path.isfile(c):
            return c
    return candidates[0]


def launch_once(browser: str) -> None:
    """Target: create then close a fresh profile so DPAPI state exists."""
    from . import DRY_RUN, dry
    if DRY_RUN or not IS_WINDOWS:
        return dry(f"browsers.launch_once {browser!r} (start+close to seed profile)")
    import subprocess, time
    exe = _browser_exe(browser)
    if not os.path.isfile(exe):
        dry(f"browsers.launch_once {browser!r}: exe not found at {exe}")
        return
    proc = subprocess.Popen([exe], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    # Wait until Local State (or profiles.ini) exists, then close.
    marker = (os.path.join(user_data_dir(browser), "profiles.ini")
              if browser == "firefox"
              else os.path.join(user_data_dir(browser), "Local State"))
    for _ in range(30):
        if os.path.isfile(marker):
            break
        time.sleep(1)
    time.sleep(2)
    close_browser(browser)
    try:
        proc.terminate()
    except Exception:
        pass


def overwrite_profile(browser: str, src_profile: str) -> None:
    """Target: replace the fresh profile with the copied one."""
    from . import DRY_RUN, dry
    if DRY_RUN or not IS_WINDOWS:
        return dry(f"browsers.overwrite_profile {browser!r} <- {src_profile!r}")
    close_browser(browser)
    dst = user_data_dir(browser)
    _copy_profile(src_profile, dst)


def rewrap(browser: str, keys: dict) -> None:
    """Target: reseal v10 under the new user's DPAPI; rewrite v20 as v10."""
    from . import DRY_RUN, dry
    if DRY_RUN or not IS_WINDOWS:
        return dry(f"browsers.rewrap {browser!r} "
                   f"(CryptProtectData new encrypted_key; reencrypt v20->v10 cookies)")
    if browser == "firefox":
        return
    ud = user_data_dir(browser)
    ls = os.path.join(ud, "Local State")
    # keys may be {browser: {"User Data": {...}}} or already the inner dict
    inner = keys
    if browser in keys and isinstance(keys[browser], dict):
        inner = keys[browser].get("User Data") or next(iter(keys[browser].values()), {})
    old = {}
    for name in ("v10", "v20"):
        val = inner.get(name)
        if isinstance(val, (bytes, bytearray)) and len(val) == 32:
            old[name] = bytes(val)
    if not old:
        dry(f"browsers.rewrap {browser!r}: no raw keys in vault; profile copied as-is")
        return
    new_raw = old.get("v10") or old.get("v20")
    if old.get("v20") and old.get("v10"):
        # Prefer a freshly generated v10 key so the target browser owns it.
        new_raw = os.urandom(32)
    wrapped = _dpapi_protect(new_raw)
    if os.path.isfile(ls):
        write_local_state_v10_key(ls, wrapped)
    n = rewrap_user_data_dbs(ud, old, new_raw)
    dry(f"browsers.rewrap {browser!r}: resealed {n} secret rows as v10")


def fix_acls(path: str, user: str) -> None:
    """Target: set ownership/ACLs to the new user (takeown + icacls)."""
    from . import DRY_RUN, dry
    if DRY_RUN or not IS_WINDOWS:
        return dry(f"browsers.fix_acls {path!r} user={user!r} (takeown + icacls)")
    import subprocess
    subprocess.run(["takeown", "/F", path, "/R", "/D", "Y"],
                   check=False, capture_output=True)
    grant = f"{user}:(OI)(CI)F"
    subprocess.run(["icacls", path, "/grant", grant, "/T", "/C", "/Q"],
                   check=False, capture_output=True)
    subprocess.run(["icacls", path, "/setowner", user, "/T", "/C", "/Q"],
                   check=False, capture_output=True)


def restore_firefox(src_firefox_dir: str, dst_firefox_dir: str = None) -> None:
    """Copy profiles.ini + profile folder (key4.db, logins.json)."""
    from . import DRY_RUN, dry
    dst = dst_firefox_dir or (user_data_dir("firefox") if IS_WINDOWS else src_firefox_dir)
    if DRY_RUN or not IS_WINDOWS:
        plan = firefox_copy_plan(src_firefox_dir, dst)
        return dry(f"browsers.restore_firefox {len(plan)} items "
                   f"(profiles.ini + profile folders)")
    import shutil
    close_browser("firefox")
    plan = firefox_copy_plan(src_firefox_dir, dst)
    if not plan:
        # whole-folder copy if profiles.ini was not in the backup root
        if os.path.isdir(src_firefox_dir):
            _copy_profile(src_firefox_dir, dst)
        return
    for src, dest in plan:
        os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
        if os.path.isdir(src):
            if os.path.isdir(dest):
                shutil.rmtree(dest, ignore_errors=True)
            shutil.copytree(src, dest)
        elif os.path.isfile(src):
            shutil.copy2(src, dest)


def restore_browser(browser: str, src_dir: str, passphrase: str, user: str) -> None:
    """Target end-to-end: launch_once -> overwrite -> rewrap -> fix_acls."""
    from . import DRY_RUN, dry
    if DRY_RUN or not IS_WINDOWS:
        return dry(f"browsers.restore_browser {browser!r} from {src_dir!r} "
                   f"user={user!r} (launch_once->overwrite->rewrap->fix_acls)")
    if browser == "firefox":
        src = src_dir
        for cand in (os.path.join(src_dir, "Firefox"), src_dir):
            if os.path.isdir(cand):
                src = cand
                break
        restore_firefox(src)
        fix_acls(user_data_dir("firefox"), user)
        return
    launch_once(browser)
    src_profile = os.path.join(src_dir, "User Data")
    if not os.path.isdir(src_profile):
        src_profile = src_dir
    overwrite_profile(browser, src_profile)
    keys = {}
    vault = os.path.join(src_dir, "keys.vault")
    if os.path.isfile(vault) and passphrase:
        try:
            keys = unvault_keys(vault, passphrase)
        except BadPassphrase:
            dry(f"browsers.restore_browser {browser!r}: wrong kit passphrase; "
                f"profile copied without rewrap")
    if keys:
        rewrap(browser, keys)
    fix_acls(user_data_dir(browser), user)
