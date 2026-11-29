# move-windows build plan

Status: **0.3.0** — wizard core + backup.py/apps.py builders with passing box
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
  - Path/layout builders, BACKUP-DATE, robocopy arg builder, 500 MB single-file
    skip, pure-Python simulate_copy (box) with real robocopy gated behind
    IS_WINDOWS.
  - winget export + Appx/ARP inventory parsing; unmatched-apps detection.
  - Dry-run backup.run builds a real sample tree under `_dry-run-out`.
  - tests/ (14 tests) pass on the Linux box.

## Build order (next turns)
1. **browsers.py** — key vault + rewrap, with unit tests:
   - v10: CryptUnprotectData wrapper (Windows) + synthetic AES-GCM fixtures to
     test the cookie/password decrypt+re-encrypt math cross-platform.
   - v20 APPB: parse `app_bound_encrypted_key` (APPB tag, 3 layers, flag byte);
     test flag 1/2 unwrap with synthetic public-key fixtures; flag 3 path needs
     the live source service (Windows-only, documented).
   - passphrase vault: AES-256-GCM + scrypt/Argon2; round-trip test on the box.
   - target rewrap: launch_once/overwrite/rewrap/fix_acls (Windows-gated).
2. **unattend.py** — generate autounattend.xml with fixture asserts (local admin,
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
