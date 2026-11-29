r"""unattend.py - generate autounattend.xml for the hands-off install.

Target: Windows 11 Pro 26H2, from a user-supplied ISO, booted via Ventoy's
auto_install plugin (the ISO stays unmodified; ventoy.json maps it to the XML).

The answer file automates:
  windowsPE pass:
    - language / locale / keyboard
    - accept EULA; optional boot-critical storage DriverPaths from the media
    - ProductKey: the GENERIC Windows 11 Pro edition-SELECT key (does NOT
      activate). Same hardware re-activates from the digital license once online.
    - UEFI disk layout (EFI + MSR + Windows) with WillWipeDisk, and
      ImageInstall of Windows 11 Pro onto partition 3. WillShowUI=OnError so
      Setup only pauses if something is actually wrong.
  specialize pass:
    - computer name (hostname), skip telemetry nags
    - BypassNRO so 26H2 OOBE can still create a local account
  oobeSystem pass:
    - HideOnlineAccountScreens / HideWirelessSetupInOOBE / ProtectYourPC=3 so
      OOBE reaches LOCAL account creation (no Microsoft account).
    - a local admin account in the Administrators group.
    - AutoLogon (when a password is supplied) so FirstLogonCommands actually run.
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
IMAGE_PRO = "Windows 11 Pro"


# Default typable keyboard ID for en-US (avoids the OOBE region/keyboard pages).
INPUT_LOCALE_IDS = {
    "en-US": "0409:00000409",
    "en-GB": "0809:00000809",
}

# Autologon after the first desktop still works across a few setup reboots.
AUTOLOGON_COUNT = 5


def _esc(s: str) -> str:
    return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def sanitize_computer_name(name: str) -> str:
    """Return a NetBIOS-legal computer name (1-15 letters, digits, hyphens)."""
    import re
    s = re.sub(r"[^A-Za-z0-9-]", "-", (name or "PC").strip())
    s = re.sub(r"-+", "-", s).strip("-") or "PC"
    if s.isdigit():
        s = "PC-" + s
    return s[:15]


def input_locale_id(locale: str) -> str:
    """Keyboard ID for InputLocale; UI/system locales stay as BCP-47 tags."""
    return INPUT_LOCALE_IDS.get(locale or "en-US", locale or "en-US")


def _password_block(password_value: str, password_plaintext: bool, indent: int) -> str:
    if not password_value:
        return ""
    pad = " " * indent
    return (
        f"{pad}<Password>\n"
        f"{pad}  <Value>{_esc(password_value)}</Value>\n"
        f"{pad}  <PlainText>{str(password_plaintext).lower()}</PlainText>\n"
        f"{pad}</Password>"
    )


def build_autounattend(user: str, host: str, password_value: str = "",
                       password_plaintext: bool = False,
                       locale: str = "en-US",
                       restore_cmd: str = None,
                       driver_paths=None,
                       product_key: str = GENERIC_PRO_KEY,
                       image_name: str = IMAGE_PRO,
                       autologon: bool = True,
                       bypass_nro: bool = True,
                       efi_mb: int = 260) -> str:
    """Return the autounattend.xml text.

    user / host parametrize the local account and computer name.
    password_value is a placeholder or pre-encoded value; plaintext is NEVER
    persisted by the kit - pass password_plaintext=False for an encoded value,
    or leave password_value empty for a no-password local account.
    restore_cmd defaults to launching the kit in Restore mode via the shortcut.
    driver_paths is an optional list of DriverPath strings for windowsPE.
    image_name selects the edition on a multi-edition ISO (default Windows 11 Pro).
    The disk layout is UEFI (EFI + MSR + Windows). WillWipeDisk is intentional:
    this answer file is only written after the wizard's typed ERASE confirmation.
    """
    from . import DRY_RUN, dry
    host = sanitize_computer_name(host)
    input_loc = input_locale_id(locale)
    if DRY_RUN:
        dry(f"unattend.build_autounattend user={user!r} host={host!r} "
            f"locale={locale!r} image={image_name!r} "
            f"(local admin, skip OOBE, generic Pro key, UEFI wipe, "
            f"BitLocker off, FirstLogonCommands->Restore shortcut)")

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
        local_pw = _password_block(password_value, password_plaintext, 16)
        # AdministratorPassword takes Value/PlainText directly, not a Password wrapper.
        admin_pw_block = (
            "        <AdministratorPassword>\n"
            f"          <Value>{_esc(password_value)}</Value>\n"
            f"          <PlainText>{str(password_plaintext).lower()}</PlainText>\n"
            "        </AdministratorPassword>\n"
        )
    else:
        local_pw = ""
        admin_pw_block = ""

    autologon_xml = ""
    if autologon and password_value:
        auto_pw = _password_block(password_value, password_plaintext, 10)
        autologon_xml = f'''      <AutoLogon>
        <Enabled>true</Enabled>
        <LogonCount>{AUTOLOGON_COUNT}</LogonCount>
        <Username>{_esc(user)}</Username>
        <Domain>{_esc(host)}</Domain>
{auto_pw}
      </AutoLogon>
'''

    rs_cmds = []
    order = 1
    if bypass_nro:
        rs_cmds.append(
            "        <RunSynchronousCommand wcm:action=\"add\">\n"
            "          <Order>%d</Order>\n"
            "          <Description>BypassNRO</Description>\n"
            "          <Path>reg add \"HKLM\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\OOBE\" /v BypassNRO /t REG_DWORD /d 1 /f</Path>\n"
            "        </RunSynchronousCommand>" % order)
        order += 1
    rs_cmds.append(
        "        <RunSynchronousCommand wcm:action=\"add\">\n"
        "          <Order>%d</Order>\n"
        "          <Description>PreventDeviceEncryption</Description>\n"
        "          <Path>reg add \"HKLM\\SYSTEM\\CurrentControlSet\\Control\\BitLocker\" /v PreventDeviceEncryption /t REG_DWORD /d 1 /f</Path>\n"
        "        </RunSynchronousCommand>" % order)
    order += 1
    rs_cmds.append(
        "        <RunSynchronousCommand wcm:action=\"add\">\n"
        "          <Order>%d</Order>\n"
        "          <Description>SetComputerName</Description>\n"
        "          <Path>powershell -NoProfile -Command \"Rename-Computer -NewName '%s' -Force\"</Path>\n"
        "        </RunSynchronousCommand>" % (order, _esc(host)))
    bypass_xml = (
        "    <component name=\"Microsoft-Windows-Deployment\" processorArchitecture=\"amd64\" "
        "publicKeyToken=\"31bf3856ad364e35\" language=\"neutral\" versionScope=\"nonSxS\" "
        "xmlns:wcm=\"%s\">\n"
        "      <RunSynchronous>\n"
        "%s\n"
        "      </RunSynchronous>\n"
        "    </component>\n"
    ) % (WPS, "\n".join(rs_cmds))

    xml = f'''<?xml version="1.0" encoding="utf-8"?>
<unattend xmlns="{NS}" xmlns:wcm="{WPS}">

  <settings pass="offlineServicing">
    <component name="Microsoft-Windows-SecureStartup-FilterDriver" processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS">
      <PreventDeviceEncryption>true</PreventDeviceEncryption>
    </component>
  </settings>

  <settings pass="windowsPE">
    <component name="Microsoft-Windows-International-Core-WinPE" processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS">
      <SetupUILanguage>
        <UILanguage>{locale}</UILanguage>
      </SetupUILanguage>
      <InputLocale>{input_loc}</InputLocale>
      <SystemLocale>{locale}</SystemLocale>
      <UILanguage>{locale}</UILanguage>
      <UserLocale>{locale}</UserLocale>
    </component>
    <component name="Microsoft-Windows-Setup" processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS" xmlns:wcm="{WPS}">
      <DiskConfiguration>
        <WillShowUI>OnError</WillShowUI>
        <Disk wcm:action="add">
          <DiskID>0</DiskID>
          <WillWipeDisk>true</WillWipeDisk>
          <CreatePartitions>
            <CreatePartition wcm:action="add">
              <Order>1</Order>
              <Type>EFI</Type>
              <Size>{int(efi_mb)}</Size>
            </CreatePartition>
            <CreatePartition wcm:action="add">
              <Order>2</Order>
              <Type>MSR</Type>
              <Size>16</Size>
            </CreatePartition>
            <CreatePartition wcm:action="add">
              <Order>3</Order>
              <Type>Primary</Type>
              <Extend>true</Extend>
            </CreatePartition>
          </CreatePartitions>
          <ModifyPartitions>
            <ModifyPartition wcm:action="add">
              <Order>1</Order>
              <PartitionID>1</PartitionID>
              <Label>System</Label>
              <Format>FAT32</Format>
            </ModifyPartition>
            <ModifyPartition wcm:action="add">
              <Order>2</Order>
              <PartitionID>2</PartitionID>
            </ModifyPartition>
            <ModifyPartition wcm:action="add">
              <Order>3</Order>
              <PartitionID>3</PartitionID>
              <Label>Windows</Label>
              <Letter>C</Letter>
              <Format>NTFS</Format>
            </ModifyPartition>
          </ModifyPartitions>
        </Disk>
      </DiskConfiguration>
      <ImageInstall>
        <OSImage>
          <InstallFrom>
            <MetaData wcm:action="add">
              <Key>/IMAGE/NAME</Key>
              <Value>{_esc(image_name)}</Value>
            </MetaData>
          </InstallFrom>
          <InstallTo>
            <DiskID>0</DiskID>
            <PartitionID>3</PartitionID>
          </InstallTo>
          <InstallToAvailablePartition>false</InstallToAvailablePartition>
          <WillShowUI>OnError</WillShowUI>
        </OSImage>
      </ImageInstall>
      <UserData>
        <AcceptEula>true</AcceptEula>
        <ProductKey>
          <Key>{product_key}</Key>
          <WillShowUI>OnError</WillShowUI>
        </ProductKey>
      </UserData>
    </component>{driver_xml}
  </settings>

  <settings pass="specialize">
{bypass_xml}    <component name="Microsoft-Windows-Shell-Setup" processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS">
      <ComputerName>{_esc(host)}</ComputerName>
    </component>
  </settings>

  <settings pass="oobeSystem">
    <component name="Microsoft-Windows-International-Core" processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS">
      <InputLocale>{input_loc}</InputLocale>
      <SystemLocale>{locale}</SystemLocale>
      <UILanguage>{locale}</UILanguage>
      <UserLocale>{locale}</UserLocale>
    </component>
    <component name="Microsoft-Windows-Shell-Setup" processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS" xmlns:wcm="{WPS}">
      <OOBE>
        <HideEULAPage>true</HideEULAPage>
        <HideOEMRegistrationScreen>true</HideOEMRegistrationScreen>
        <HideOnlineAccountScreens>true</HideOnlineAccountScreens>
        <HideWirelessSetupInOOBE>true</HideWirelessSetupInOOBE>
        <ProtectYourPC>3</ProtectYourPC>
      </OOBE>
      <ComputerName>{_esc(host)}</ComputerName>
{autologon_xml}      <UserAccounts>
{admin_pw_block}        <LocalAccounts>
          <LocalAccount wcm:action="add">
            <Name>{_esc(user)}</Name>
            <DisplayName>{_esc(user)}</DisplayName>
            <Group>Administrators</Group>
{local_pw}
          </LocalAccount>
        </LocalAccounts>
      </UserAccounts>
      <FirstLogonCommands>
        <SynchronousCommand wcm:action="add">
          <Order>1</Order>
          <Description>SetComputerName</Description>
          <CommandLine>powershell -NoProfile -Command "Rename-Computer -NewName '{_esc(host)}' -Force"</CommandLine>
        </SynchronousCommand>
        <SynchronousCommand wcm:action="add">
          <Order>2</Order>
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


def write_restore_shortcut(desktop_dir: str) -> str:
    """Create a 'Restore my files.cmd' launcher on the desktop. Returns the path.

    A .cmd works without WScript/COM. Off Windows / DRY_RUN it still writes the
    file so tests can inspect it.
    """
    from . import DRY_RUN, dry
    os.makedirs(desktop_dir, exist_ok=True)
    out = os.path.join(desktop_dir, "Restore my files.cmd")
    with open(out, "w", encoding="utf-8") as f:
        f.write(
            "@echo off\r\n"
            "title Restore my files\r\n"
            "call \"%SystemDrive%\\move-windows\\move-windows.cmd\" --restore\r\n"
        )
    if DRY_RUN:
        dry(f"unattend.write_restore_shortcut -> {out!r}")
    return out
