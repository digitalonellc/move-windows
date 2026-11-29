# move-windows

A step-through wizard that backs up a Windows computer, makes a hands-off
**Windows 11 Pro (26H2)** installer USB with Ventoy, reinstalls, and restores
your files, settings, apps and browser sessions on the first start.

It is the Windows counterpart to `move-linux`. The two are separate kits; this
one targets Windows only.

> **Warning:** the reinstall step **erases a disk**. Back up first and read
> every confirmation.

## What it does

- **Back up** the old PC: user folders, selected app data (AppData Roaming and
  Local), an app inventory (winget + Store), Wi-Fi profiles, printers, mapped
  drives, exported drivers, and your browser sessions.
- **Hands-off install** of Windows 11 Pro 26H2 from an ISO you supply, via a
  Ventoy USB with an `autounattend.xml` (local account, OOBE skipped, drivers).
- **Reapply settings** from the old desktop: wallpaper, theme, taskbar, default
  apps, power, region, mouse/keyboard, Explorer options, Wi-Fi, printers, mapped
  drives.
- **Copy all user data** back.
- **Carry browser sessions over** so the browser opens exactly as you left it:
  logged in, tabs, passwords and cookies (Chrome, Edge, Brave, Firefox).
- **Reinstall apps** from the previous machine with `winget import`, plus a list
  of anything winget could not match and the Store apps.
- **Selective restore** per category, like move-linux.

## Scope

- Supports **same-PC wipe-and-load** and **migration to a different PC**.
- Backups are **loose files** at `<drive>/move-windows-backups/<hostname>`.
- BitLocker is **off** on the new install by default.

## Requirements

- Windows 10/11 on the source PC; Windows 11 Pro 26H2 target.
- Python 3 with Tk (bundled in the packaged build; `py -3` with `tkinter` for a
  source run).
- A USB stick of 16 GB or more for the installer, and a backup drive that is
  **not** being wiped.
- An official Windows 11 26H2 Pro ISO (you provide it).

## Usage

```cmd
move-windows.cmd            :: puts a Desktop shortcut in place, then starts as Administrator
py -3 kit.py --help         :: command-line options
```

1. **Welcome:** pick *Reinstall this computer*, *Restore after a reinstall*, or
   tick single steps.
2. **Questions:** one page per chosen step (user name, host name, password,
   kit passphrase for the browser-key vault, backup/restore folder, ISO).
3. **Summary:** the whole plan, with typed confirmation for anything that erases.
4. **Run:** every step runs hands-off with progress and a live log.

## Honest limits

- **Licensed apps** (Office, Adobe, Steam, etc.) still need their own sign-in;
  the kit inventories them and copies installer caches when present.
- **Activation:** same hardware with matching Pro edition should re-activate from
  the existing digital license once online. A different PC needs its own key or
  an MSA-linked license.
- **Store apps:** `winget` only reliably reinstalls Store apps it originally
  installed; the rest are listed for manual install.
- **BitLocker / Secure Boot:** the hands-off install does not enable BitLocker.
  If Secure Boot is on, use Ventoy's Secure Boot path and enroll its key.
- **Disk choice and ERASE** are confirmed by hand, by design.

## Versions, backups and cleanup

- New releases are copied to `~/Documents/move-windows-vX.Y`. Previous copies and zips are moved to `Desktop\\Old revisions` (never deleted).
- Backup and restore have no per-file size cap; cache/junk excludes still apply, and the destination is not filled to the brim.
- The welcome page has **Manage backups** (list, rename, delete with name and size confirmation) and **Cleanup**.
- On exit the kit asks *Clean up temporary files now?* and notes *This will not delete any backup.* Cleanup only removes kit staging, partial archives, `.tmp` files and kit caches.

## License

MIT, see `LICENSE`.
