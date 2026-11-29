# move-windows build plan

Status: **0.6.0** — wizard core + backup.py/apps.py builders with passing box
tests. Nothing mounts, writes, installs, or touches a USB/VM/Windows partition.

## Target & locked decisions
- Target OS: **Windows 11 Pro 26H2** (ISO supplied by the user).
- Local account only; MSA optional later.
- Supports **same-PC wipe-and-load** and **migrate to a different PC**.
- Backups: **loose files** at `<drive>/move-windows-backups/<hostname>`.
- BitLocker **off** on the new install.
- Browser sessions **must transfer seamlessly** (DPAPI v10 + Chrome 127+ v20
  app-bound rewrap; Firefox profile copy).
- No personal names / branding / identifying paths in the public kit.

## Done
- 0.1.0 scaffold: Tk skeleton + functions stubs.
- 0.2.0 wizard core: Welcome -> questions -> Summary (typed ERASE) -> Run
  (live log + progress) -> Done; background probes; threaded dry-run Job.
- 0.3.0 backup.py + apps.py:
  - Path/layout builders, BACKUP-DATE, robocopy arg builder, no per-file size cap (cache/junk excludes only)
    skip, pure-Python simulate_copy (box) with real robocopy gated behind
    IS_WINDOWS.
  - winget export + Appx/ARP inventory parsing; unmatched-apps detection.
  - Dry-run backup.run builds a real sample tree under `_dry-run-out`.
  - tests/ (14 tests) pass on the Linux box.
- 0.4.0 browsers.py (seamless sessions, the headline crypto):
  - Passphrase vault: AES-256-GCM + scrypt; store/load round-trip; wrong
    passphrase -> BadPassphrase; raw keys never in the clear.
  - v10: encrypt/decrypt (v10/v20 blob format), reencrypt to a new key, v20
    host-hash strip; Local State key parsing (DPAPI/APPB prefix strip).
  - v20 APPB: parse tag + flag; flag 1 (AES-GCM) and flag 2 (ChaCha20) unwrap
    against the public keys; flag 3 / Chrome 137+ CNG documented Windows-live-only.
  - Firefox: profiles.ini parse + copy-plan builder (key4.db/logins.json travel).
  - Target flow (launch_once/overwrite/rewrap/fix_acls) + DPAPI helpers gated
    behind IS_WINDOWS; dry-run logs off Windows.
  - tests/test_browsers.py (14 tests) pass on the box; 28 tests total.
- 0.5.0 unattend.py:
  - build_autounattend: real Win11 26H2 Pro answer file (windowsPE/specialize/
    oobeSystem), local admin in Administrators, HideOnlineAccountScreens/
    HideWirelessSetupInOOBE/ProtectYourPC=3, generic Pro edition key, DriverPaths,
    FirstLogonCommands -> Restore shortcut; no-MSA; no plaintext password stored.
  - ventoy_config / write_ventoy_json (auto_install ISO->template mapping).
  - tests/test_unattend.py (13 tests) pass; 41 tests total.
  - VM-TEST.md written (design only; KVM/QEMU+OVMF+swtpm; VM-A seed / VM-B
    restore; guard rails against touching the real partition).
- 0.6.0 restore.py + drivers.py + settings:
  - restore.py: selective order apps->files->appdata->settings->drivers->browsers;
    --only/--skip; plan builder with per-category availability; loose kit .tgz
    scan (depth-limited, skips ISOs/Trash/system folders).
  - drivers.py: pnputil export/install (Windows-gated; dry-run logs).
  - backup.py settings exports: Wi-Fi (netsh), printers, mapped drives, settings.
  - tests/test_restore.py (12 tests) pass; 53 tests total.

## Build order (next turns)
1. **unattend.py** — generate autounattend.xml with fixture asserts (local admin,
   HideOnlineAccountScreens, generic Pro key, FirstLogonCommands) + ventoy.json.
3. **drivers.py** — pnputil export/install wrappers (Windows runtime).
4. **restore.py** — selective order apps->files->appdata->settings->drivers->
   browsers; `--only`/`--skip`; dry-run tree reader.
5. **settings capture** — Wi-Fi/printers/mapped drives/registry exports.
6. **Ventoy USB writer** (Windows).
7. **VM test loop** — KVM/QEMU + OVMF + swtpm on x02 Linux, Win11 26H2 eval ISO.
8. **Packaging** — PyInstaller folder build + launcher; first-boot shortcut.

## Notes
- v20 flag-3 / Chrome 137+ keys need the LIVE elevation service on the source;
  capture during backup. Ship a first-party (ideally signed) helper, not a
  third-party injector.
- Real execution stays gated behind DRY_RUN + IS_WINDOWS until the VM loop.
