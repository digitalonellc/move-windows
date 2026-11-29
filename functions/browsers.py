r"""browsers.py - seamless browser-session transfer.

Headline requirement: after a restore, each browser opens EXACTLY as the user
left it on the old PC - signed in, same open tabs, saved passwords and live
cookies. This must hold for Chrome, Edge, Brave and Firefox, and across both a
same-PC wipe-and-load and a migration to a different PC.

Why this is hard
----------------
Chromium (Chrome/Edge/Brave) encrypts the per-profile AES key in
`<profile>/Local State` under `os_crypt`:
  - `encrypted_key`   (v10): a DPAPI blob sealed to the SOURCE user's SID +
                      machine master key. Cookies/passwords use AES-256-GCM with
                      the "v10" prefix.
  - `app_bound_encrypted_key` (v20, Chrome 127+): base64, strips to an "APPB"
                      blob wrapped in THREE layers:
                        1. SYSTEM-context DPAPI (needs SYSTEM / lsass impersonation)
                        2. user-context DPAPI (the user's master key)
                        3. an app-bound transform; a flag byte selects it:
                             flag 1 -> AES-256-GCM, public hard-coded key (offline)
                             flag 2 -> ChaCha20-Poly1305, public key (offline)
                             flag 3 -> wrapped by the elevation service via CNG;
                                       needs the LIVE service on the source PC.
                      Chrome 137+ stores an AES-256-GCM key after the \\x03 flag,
                      unwrapped with a CNG KSP key - again only on the live source.
Cookie values: "v10"/"v20" prefix, 12-byte nonce, ciphertext, 16-byte GCM tag.
v20 plaintext is prefixed with a 32-byte SHA-256 of the host (discard on recovery).

Because of layers 1 and 3, a naive profile copy loses cookies and passwords on a
new user SID or a new machine. So we capture the KEYS on the source while the
browser and its services are live, vault them, and REWRAP on the target.

Planned flow
------------
Source (backup), running as the user, elevating only where noted:
  1. Close the browser and its helper/elevation processes (so DB files and the
     elevation service state are consistent).
  2. decrypt_v10_key(local_state): CryptUnprotectData on `encrypted_key`
     (user DPAPI) -> raw 32-byte AES key.
  3. unwrap_v20_key(local_state): strip "APPB"; peel SYSTEM DPAPI (elevate /
     impersonate SYSTEM), then user DPAPI; read the flag byte; for flag 1/2 use
     the public key; for flag 3 / Chrome 137+ call the live elevation service
     (IElevator / CNG KSP) to get the raw key. Never guess; skip + warn if a key
     truly cannot be recovered (e.g. flag 3 with the service unavailable).
  4. vault_keys(keys, passphrase): store the raw v10 + v20 keys, per browser and
     profile, encrypted with the kit passphrase (AES-256-GCM, scrypt/Argon2 KDF)
     in the backup. Raw keys are NEVER written in the clear.
  5. Copy the profile folder via backup.py (Cookies, Login Data, Web Data,
     Bookmarks, History, Preferences, Local State, Network/, extensions, etc.).

Target (restore), running as the NEW user:
  1. launch_once(browser): start the browser so it creates a fresh profile and
     its own DPAPI-sealed Local State, then close it fully.
  2. overwrite_profile(): replace the fresh profile with the copied one.
  3. rewrap(): unvault the raw keys with the passphrase, then:
       - reseal the v10 key with the NEW user's DPAPI (CryptProtectData) and
         write it back to `encrypted_key`; OR
       - re-encrypt cookies/passwords from the raw key and let Chrome re-seal,
         writing v20 data back as v10 so the new install can read and upgrade it,
         or re-establish app-bound on the new machine via its elevation service.
  4. fix_acls(): set ownership/ACLs to the new user SID (icacls / takeown) so the
     profile is readable and the DPAPI seal matches the running user.

Firefox is simpler (no DPAPI dependence): copy `profiles.ini` and the profile
folder, including `key4.db` and `logins.json`; cookies.sqlite travels as-is.
A primary password, if set, is still required on the target.

Tools
-----
  - v10:  PowerShell/C# System.Security.Cryptography.ProtectedData
          (CryptProtectData / CryptUnprotectData).
  - v20:  a small FIRST-PARTY, ideally code-signed helper bundled with the kit
          that performs the SYSTEM+user DPAPI peel and the elevation-service call
          on the source PC. We do NOT ship third-party injectors (Defender flags
          them); the documented Chrome App-Bound Encryption chain is implemented
          in-kit.
  - ACLs: icacls, takeown.

Everything here is a stub; nothing runs yet.
"""

CHROMIUM_BROWSERS = {
    "chrome": r"%LOCALAPPDATA%\Google\Chrome\User Data",
    "edge": r"%LOCALAPPDATA%\Microsoft\Edge\User Data",
    "brave": r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\User Data",
}
FIREFOX_ROAMING = r"%APPDATA%\Mozilla\Firefox"


def close_browser(browser: str) -> None:
    """Stop the browser and its helper/elevation processes. STUB."""
    raise NotImplementedError


def decrypt_v10_key(local_state_path: str) -> bytes:
    """Return the raw v10 AES key via user DPAPI (CryptUnprotectData). STUB."""
    raise NotImplementedError


def unwrap_v20_key(local_state_path: str) -> bytes:
    """Unwrap the v20 APPB key (SYSTEM DPAPI -> user DPAPI -> app-bound). STUB."""
    raise NotImplementedError


def vault_keys(keys: dict, passphrase: str, out_path: str) -> None:
    """Encrypt raw browser keys with the kit passphrase and write them. STUB."""
    raise NotImplementedError


def unvault_keys(vault_path: str, passphrase: str) -> dict:
    """Decrypt the vaulted browser keys with the kit passphrase. STUB."""
    raise NotImplementedError


def backup_browser(browser: str, out_dir: str, passphrase: str) -> None:
    """Source side: close, capture+vault keys, copy the profile. STUB."""
    from . import DRY_RUN, dry
    if DRY_RUN:
        return dry(f"browsers.backup_browser {browser!r} -> {out_dir!r} (close, capture+vault v10/v20 keys, copy profile)")
    raise NotImplementedError


def launch_once(browser: str) -> None:
    """Target side: create then close a fresh profile so DPAPI state exists. STUB."""
    raise NotImplementedError


def overwrite_profile(browser: str, src_profile: str) -> None:
    """Target side: replace the fresh profile with the copied one. STUB."""
    raise NotImplementedError


def rewrap(browser: str, keys: dict) -> None:
    """Target side: reseal v10 / re-establish v20 under the new user. STUB."""
    raise NotImplementedError


def fix_acls(path: str, user: str) -> None:
    """Set ownership/ACLs to the new user SID (icacls / takeown). STUB."""
    raise NotImplementedError


def restore_firefox(src_firefox_dir: str) -> None:
    """Copy profiles.ini + profile folder (key4.db, logins.json). STUB."""
    raise NotImplementedError


def restore_browser(browser: str, src_dir: str, passphrase: str, user: str) -> None:
    """Target side end-to-end: launch_once -> overwrite -> rewrap -> fix_acls. STUB."""
    from . import DRY_RUN, dry
    if DRY_RUN:
        return dry(f"browsers.restore_browser {browser!r} from {src_dir!r} user={user!r} (launch_once->overwrite->rewrap->fix_acls)")
    raise NotImplementedError
