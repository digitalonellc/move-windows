r"""unattend.py - generate autounattend.xml for the hands-off install.

Target: Windows 11 Pro 26H2, from a user-supplied ISO, booted via Ventoy's
auto_install plugin (the ISO stays unmodified; ventoy.json maps it to the XML).

The answer file automates:
  windowsPE pass:
    - language / locale / keyboard
    - accept EULA; optional boot-critical storage DriverPaths from the media
    - ProductKey: the GENERIC Windows 11 Pro edition-SELECT key (does NOT
      activate). Same hardware re-activates from the digital license once online.
  specialize pass:
    - computer name (hostname), skip telemetry nags
  oobeSystem pass:
    - HideOnlineAccountScreens / HideWirelessSetupInOOBE / ProtectYourPC=3 so
      OOBE reaches LOCAL account creation (no Microsoft account).
    - a local admin account in the Administrators group.
    - FirstLogonCommands -> drop a "Restore my files" shortcut and launch the
      kit in Restore mode.

Passwords: we never store plaintext. The caller passes a placeholder or an
already-encoded value; build_autounattend writes it into the AdministratorPassword
/ LocalAccount Password Value and sets PlainText appropriately. The default is a
placeholder the user replaces, or an empty (no-password) local account.

This module runs anywhere; it is pure XML/JSON generation.
"""

import json
import os
import xml.etree.ElementTree as ET

# Generic Windows 11 Pro edition-SELECT key (NOT an activation key).
GENERIC_PRO_KEY = "VK7JG-NPHTM-C97JM-9MPGT-3V66T"
NS = "urn:schemas-microsoft-com:unattend"
WPS = "http://schemas.microsoft.com/WMIConfig/2002/State"


def _esc(s: str) -> str:
    return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def build_autounattend(user: str, host: str, password_value: str = "",
                       password_plaintext: bool = False,
                       locale: str = "en-US",
                       restore_cmd: str = None,
                       driver_paths=None,
                       product_key: str = GENERIC_PRO_KEY) -> str:
    """Return the autounattend.xml text.

    user / host parametrize the local account and computer name.
    password_value is a placeholder or pre-encoded value; plaintext is NEVER
    persisted by the kit - pass password_plaintext=False for an encoded value,
    or leave password_value empty for a no-password local account.
    restore_cmd defaults to launching the kit in Restore mode via the shortcut.
    driver_paths is an optional list of DriverPath strings for windowsPE.
    """
    from . import DRY_RUN, dry
    if DRY_RUN:
        dry(f"unattend.build_autounattend user={user!r} host={host!r} "
            f"locale={locale!r} (local admin, skip OOBE, generic Pro key, "
            f"FirstLogonCommands->Restore shortcut)")

    restore_cmd = restore_cmd or (
        r'cmd /c "%SystemDrive%\move-windows\move-windows.cmd" --restore')
    driver_paths = driver_paths or []

    # ---- windowsPE: driver paths ----
    driver_xml = ""
    if driver_paths:
        paths = "\n".join(
            f'''          <PathAndCredentials wcm:action="add" wcm:keyValue="{i+1}">
            <Path>{_esc(p)}</Path>
          </PathAndCredentials>'''
            for i, p in enumerate(driver_paths))
        driver_xml = f'''
      <component name="Microsoft-Windows-PnpCustomizationsWinPE" processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS" xmlns:wcm="{WPS}">
        <DriverPaths>
{paths}
        </DriverPaths>
      </component>'''

    # ---- oobeSystem: local account + password ----
    if password_value:
        pw_block = f'''              <Password>
                <Value>{_esc(password_value)}</Value>
                <PlainText>{str(password_plaintext).lower()}</PlainText>
              </Password>'''
    else:
        # no-password local account (user sets one later)
        pw_block = ""

    xml = f'''<?xml version="1.0" encoding="utf-8"?>
<unattend xmlns="{NS}" xmlns:wcm="{WPS}">

  <settings pass="windowsPE">
    <component name="Microsoft-Windows-International-Core-WinPE" processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS">
      <SetupUILanguage>
        <UILanguage>{locale}</UILanguage>
      </SetupUILanguage>
      <InputLocale>{locale}</InputLocale>
      <SystemLocale>{locale}</SystemLocale>
      <UILanguage>{locale}</UILanguage>
      <UserLocale>{locale}</UserLocale>
    </component>
    <component name="Microsoft-Windows-Setup" processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS">
      <UserData>
        <AcceptEula>true</AcceptEula>
        <ProductKey>
          <Key>{product_key}</Key>
        </ProductKey>
      </UserData>
    </component>{driver_xml}
  </settings>

  <settings pass="specialize">
    <component name="Microsoft-Windows-Shell-Setup" processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS">
      <ComputerName>{_esc(host)}</ComputerName>
    </component>
  </settings>

  <settings pass="oobeSystem">
    <component name="Microsoft-Windows-Shell-Setup" processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS">
      <OOBE>
        <HideEULAPage>true</HideEULAPage>
        <HideOEMRegistrationScreen>true</HideOEMRegistrationScreen>
        <HideOnlineAccountScreens>true</HideOnlineAccountScreens>
        <HideWirelessSetupInOOBE>true</HideWirelessSetupInOOBE>
        <ProtectYourPC>3</ProtectYourPC>
      </OOBE>
      <UserAccounts>
        <LocalAccounts>
          <LocalAccount wcm:action="add">
            <Name>{_esc(user)}</Name>
            <DisplayName>{_esc(user)}</DisplayName>
            <Group>Administrators</Group>
{pw_block}
          </LocalAccount>
        </LocalAccounts>
      </UserAccounts>
      <FirstLogonCommands>
        <SynchronousCommand wcm:action="add">
          <Order>1</Order>
          <Description>move-windows restore</Description>
          <CommandLine>{_esc(restore_cmd)}</CommandLine>
        </SynchronousCommand>
      </FirstLogonCommands>
    </component>
  </settings>

</unattend>
'''
    return xml


def write_autounattend(out_path: str, **kwargs) -> str:
    """Write autounattend.xml to out_path. Returns out_path."""
    xml = build_autounattend(**kwargs)
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(xml)
    return out_path


def ventoy_config(iso_path: str, template_path: str) -> dict:
    """Return the Ventoy auto_install mapping for one ISO -> one template."""
    return {
        "auto_install": [
            {"image": iso_path, "template": template_path, "autosel": 1}
        ]
    }


def write_ventoy_json(usb_root: str, iso_rel_path: str, xml_rel_path: str) -> str:
    """Write <usb_root>/ventoy/ventoy.json mapping the ISO to the answer file.

    DRY_RUN / off a real USB: still writes a valid JSON so it can be inspected
    and tested. The caller is responsible for only pointing usb_root at a safe
    location (never a real USB during tests).
    """
    from . import DRY_RUN, dry
    cfg = ventoy_config(iso_rel_path, xml_rel_path)
    ventoy_dir = os.path.join(usb_root, "ventoy")
    os.makedirs(ventoy_dir, exist_ok=True)
    out = os.path.join(ventoy_dir, "ventoy.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
    if DRY_RUN:
        dry(f"unattend.write_ventoy_json usb={usb_root!r} iso={iso_rel_path!r} "
            f"xml={xml_rel_path!r} -> {out}")
    return out


def write_restore_shortcut(desktop_dir: str) -> None:
    """Create the 'Restore my files' shortcut that opens the wizard on Restore.

    Windows-only (uses a .lnk via WScript.Shell or a .cmd fallback). STUB.
    """
    from . import DRY_RUN, dry
    if DRY_RUN or os.name != "nt":
        return dry(f"unattend.write_restore_shortcut -> {desktop_dir!r} "
                   f"('Restore my files' -> move-windows.cmd --restore)")
    raise NotImplementedError
