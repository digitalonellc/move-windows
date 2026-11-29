r"""unattend.py - generate autounattend.xml for the hands-off install.

Target: Windows 11 Pro 26H2, from a user-supplied ISO, booted via Ventoy's
auto_install plugin (the ISO stays unmodified; ventoy.json maps it to this XML).

The answer file automates:
  windowsPE pass:
    - language/locale/keyboard
    - accept EULA; disk config is NOT auto-wiped here by default (the user picks
      and types ERASE on the kit side, matching move-linux); provide a documented
      template for a full-disk layout when the user opts in
    - ProductKey: the GENERIC Windows 11 Pro key (edition-select only; it does
      NOT activate). Same hardware re-activates from the digital license online.
    - inject boot-critical storage drivers from the Ventoy drive if needed
  specialize pass:
    - computer name (hostname)
    - skip telemetry prompts
  oobeSystem pass:
    - HideOnlineAccountScreens=true, HideWirelessSetupInOOBE=true,
      ProtectYourPC=3 -> reach LOCAL account creation (no Microsoft account).
      (oobe\\bypassnro is unreliable on current builds; do not rely on it.)
    - UserAccounts/LocalAccounts: create the local admin account.
    - FirstLogonCommands: drop the "Restore my files" shortcut and launch the
      kit's restore flow on first login.

Also writes the Ventoy mapping:
  /ventoy/ventoy.json -> {"auto_install":[{"image":"<iso>","template":
      "/ventoy/scripts/autounattend.xml","autosel":1}]}
and sets VTOY_WIN11_BYPASS_CHECK when TPM/Secure Boot bypass is requested.

Generic Windows 11 Pro edition-select key (NOT an activation key):
  VK7JG-NPHTM-C97JM-9MPGT-3V66T

Everything here is a stub; nothing runs yet.
"""

GENERIC_PRO_KEY = "VK7JG-NPHTM-C97JM-9MPGT-3V66T"


def build_autounattend(user: str, host: str, password_hash: str,
                       locale: str = "en-US", restore_cmd: str = "") -> str:
    """Return the autounattend.xml text (local admin, skip OOBE, drivers,
    FirstLogonCommands -> Restore shortcut). STUB."""
    from . import DRY_RUN, dry
    if DRY_RUN:
        return dry(f"unattend.build_autounattend user={user!r} host={host!r} locale={locale!r} (local admin, skip OOBE, generic Pro key, FirstLogonCommands->Restore shortcut)")
    raise NotImplementedError


def write_ventoy_json(usb_root: str, iso_rel_path: str, xml_rel_path: str) -> None:
    """Write /ventoy/ventoy.json mapping the ISO to the answer file. STUB."""
    from . import DRY_RUN, dry
    if DRY_RUN:
        return dry(f"unattend.write_ventoy_json usb={usb_root!r} iso={iso_rel_path!r} xml={xml_rel_path!r}")
    raise NotImplementedError


def write_restore_shortcut(desktop_dir: str) -> None:
    """Create the 'Restore my files' shortcut that opens the wizard on Restore. STUB."""
    raise NotImplementedError
