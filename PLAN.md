# move-windows build plan

Status: **0.1.0 scaffold.** Tk Welcome + stub pages (Backup / Restore /
Reinstall) and a `functions/` package of documented stubs. Nothing mounts,
writes, installs, or touches a USB/VM/Windows partition yet.

## Target & locked decisions
- Target OS: **Windows 11 Pro 26H2** (ISO supplied by the user).
- Local account only; MSA optional later.
- Supports **same-PC wipe-and-load** and **migrate to a different PC**.
- Backups: **loose files** at `<drive>/move-windows-backups/<hostname>`.
- BitLocker **off** on the new install.
- Browser sessions **must transfer seamlessly** (DPAPI v10 + Chrome 127+ v20
  app-bound rewrap; Firefox profile copy).
- No personal names / branding / identifying paths in the public kit.

## Reference environment (read-only, already captured)
- x02 `nvme1n1p3`: Windows 11 Pro **24H2** (build 26100.9711), NTFS, not
  BitLocker-locked. Browsers present for user `Admin`: Chrome, Edge, Brave
  (no Firefox). UEFI, TPM 2.0 present, Secure Boot off. Do not touch it.

## Build order (next turns)
1. **Wizard core** — port move-linux's field widgets, background probes,
   Summary with typed ERASE, progress + live log, `--self-test`. (cheap, 1 slice)
2. **backup.py** — robocopy user folders + selectable AppData (500 MB cap),
   BACKUP-DATE, destination probe. Test with synthetic dirs on the box.
3. **apps.py** — winget export + Appx inventory + unmatched.txt. Parsing/JSON
   is testable on the box; winget calls are Windows-only.
4. **browsers.py (backup side)** — v10 CryptUnprotectData, v20 APPB unwrap,
   passphrase vault. Unit-test the crypto with synthetic fixtures on the box;
   DPAPI/elevation calls run only on Windows.
5. **unattend.py** — generate autounattend.xml + ventoy.json; validate XML
   against the 26H2 schema. Testable on the box.
6. **drivers.py** — pnputil export/install wrappers (Windows-only runtime).
7. **restore.py** — selective order: apps -> files -> appdata -> settings ->
   drivers -> browsers; `--only`/`--skip`.
8. **browsers.py (restore side)** — launch_once -> overwrite -> rewrap ->
   fix_acls; the headline seamless open.
9. **Ventoy USB writer** — write ISO + kit + answers; one-time boot. (Windows)
10. **VM test loop** — KVM/QEMU + OVMF + swtpm on x02 Linux, Win11 26H2 eval
    ISO. Seed VM A (files/apps/signed-in browsers) -> backup -> VM B unattend
    install -> first-boot restore -> confirm browsers open as left. Iterate in
    VMs only; never the real partition.
11. **Packaging** — PyInstaller folder build + `move-windows.cmd`; README polish;
    first-boot "Restore my files" shortcut.

## Notes / open items
- v20 flag-3 / Chrome 137+ keys need the LIVE elevation service on the source;
  capture during backup while the browser was just closed. Ship a first-party
  (ideally signed) helper, not a third-party injector.
- Keep commits clean and cheap; MIT; bump VERSION per slice.
