# move-windows VM test plan (DESIGN ONLY — do not run yet)

Goal: prove the full cycle — backup → unattended install → first-boot restore,
with browsers opening exactly as left — entirely inside VMs on x02's **Linux**
side. **Never** mount, write, or boot the real Windows partition
(`/dev/nvme1n1p3`) or any USB. All disks are virtual files under a scratch dir.

## Host prerequisites (x02 Linux, install when the run is approved)
- `qemu-system-x86`, `qemu-utils`, `ovmf` (UEFI firmware), `swtpm` (TPM 2.0),
  `virt-manager`/`libvirt` optional for a GUI.
- Why: Windows 11 requires UEFI + Secure Boot-capable firmware + TPM 2.0. OVMF
  supplies UEFI; swtpm supplies an emulated TPM 2.0. KVM gives acceptable speed.
- A Windows 11 **26H2 Pro evaluation ISO** (user-supplied or MS eval); no
  activation needed for a test.

## Scratch layout (all under /workspace or /data scratch, never the real disk)
```
~/mw-vmtest/              (or /data/mw-vmtest)
  iso/Win11_26H2_Pro_eval.iso
  ovmf/OVMF_VARS_A.fd, OVMF_VARS_B.fd      # per-VM copies of the vars template
  tpm/vm-a/, tpm/vm-b/                      # swtpm state dirs
  disks/vm-a.qcow2 (64G), vm-b.qcow2 (64G)
  backup.qcow2 (32G)                        # the "backup drive" shared/attached
  usb/                                      # virtual Ventoy USB image (img)
```

## Guard rails
- Launch QEMU with ONLY the virtual disks above; never pass `/dev/nvme*` or a
  physical `-drive file=/dev/...`. Grep the command for `/dev/nvme` before run.
- Snapshot each qcow2 before a destructive step (`qemu-img snapshot -c`).
- Keep `DRY_RUN=False` only INSIDE the guest; the host box stays dry.

## VM-A: seed the "old PC"
1. Boot VM-A from the eval ISO (manual or a seed autounattend), install Win11 Pro.
2. Seed state: create user files in Desktop/Documents, install a couple of winget
   apps, sign into Chrome/Edge/Brave (open tabs, save a password, accept a
   cookie), set up a Firefox profile with a saved login.
3. Attach `backup.qcow2` as a second disk (the backup drive).
4. Run the kit in the guest: `move-windows.cmd` → Back up only → dest = the
   backup drive. Confirm `move-windows-backups/<host>/` with BACKUP-DATE,
   user/, appdata/, apps/winget.json + unmatched.txt, settings/, drivers/,
   browsers/<b>/ (profile copy + vaulted keys).
5. Power off VM-A.

## Build the installer USB image
- Generate `autounattend.xml` (build_autounattend) for 26H2 Pro, local admin,
  FirstLogonCommands → Restore.
- Build a Ventoy USB *image* (not a physical stick): format an img with Ventoy,
  drop the eval ISO + `/ventoy/ventoy.json` (write_ventoy_json) + the kit +
  autounattend. Attach the img to VM-B as a USB/second disk.

## VM-B: the "new PC" (wipe-and-load)
1. Fresh `vm-b.qcow2`. Boot from the Ventoy USB image; auto_install picks the
   ISO + template; unattended install runs to a local account, no MSA.
2. First logon runs FirstLogonCommands → kit launches in Restore mode.
3. Attach `backup.qcow2`; restore: apps (winget import) → files → appdata →
   settings → drivers → browsers (launch_once → overwrite → rewrap → fix_acls).
4. Verify:
   - user files present; winget apps installed; unmatched list shown.
   - **browsers open signed-in with the same tabs; saved password present; the
     seeded cookie still valid** (the headline requirement). Test v10 and, if the
     eval Chrome writes v20, the app-bound rewrap path.
   - Firefox opens with the saved login (profile copy).

## Migrate-to-different-PC variant
- Repeat VM-B as a *different* virtual machine identity (new disk, so a new
  machine/user SID). Confirm the vault + rewrap still yields signed-in browsers.
  Expect activation to NOT carry (different hardware) — out of scope for the test.

## Pass criteria
- Unattended install reaches a local admin desktop with no MSA prompt.
- Restore completes; files/apps/settings present.
- All four browsers open "as left" (tabs, cookies, passwords) on wipe-and-load;
  at minimum v10 fully, with the v20 flag-1/2 path exercised where present.
- Nothing on the host's real Windows partition changed (verify mtime/size).

## Out of scope for the VM test
- Activation on different hardware; flag-3/Chrome 137+ v20 keys that need the
  live source elevation service (covered on real hardware later, read-only-safe).
