r"""apps.py - application inventory and reinstall.

winget is the primary engine; its export is a best-effort reinstall LIST, not a
backup. We also take a full inventory (Appx/Store + desktop) so we can report
what winget cannot reinstall.

Parsers (run anywhere; the subject of the box tests)
----------------------------------------------------
  - parse_winget_export(obj): winget export JSON -> list of package identifiers.
  - parse_appx_inventory(obj): Get-AppxPackage JSON -> list of {name, family,
    publisher, full_name}.
  - find_unmatched(winget_ids, inventory, arp=None): entries in the inventory
    (and optional Add/Remove-Programs list) that winget export does NOT cover,
    i.e. apps that must be reinstalled by hand (most Store apps, inbox apps,
    anything winget never installed).

export_winget / import_winget: dry-run logging off Windows; real winget calls
only on Windows.
"""

import json
import os

IS_WINDOWS = os.name == "nt"


# --------------------------------------------------------------------------- #
# Parsers
# --------------------------------------------------------------------------- #
def _load(obj):
    """Accept a dict/list, a JSON string, or a path to a JSON file."""
    if isinstance(obj, (dict, list)):
        return obj
    if isinstance(obj, str) and os.path.isfile(obj):
        with open(obj) as f:
            return json.load(f)
    return json.loads(obj)


def parse_winget_export(obj) -> list:
    """Return the list of PackageIdentifier strings from a winget export JSON."""
    data = _load(obj)
    ids = []
    for source in data.get("Sources", []) or []:
        for pkg in source.get("Packages", []) or []:
            pid = pkg.get("PackageIdentifier")
            if pid:
                ids.append(pid)
    return ids


def parse_appx_inventory(obj) -> list:
    """Return [{name, family, publisher, full_name}] from a Get-AppxPackage dump.

    Accepts a single object or a list (PowerShell ConvertTo-Json emits either).
    """
    data = _load(obj)
    if isinstance(data, dict):
        data = [data]
    out = []
    for item in data:
        name = item.get("Name") or ""
        if not name:
            continue
        out.append({
            "name": name,
            "family": item.get("PackageFamilyName", ""),
            "publisher": item.get("Publisher", ""),
            "full_name": item.get("PackageFullName", ""),
        })
    return out


def parse_arp_inventory(obj) -> list:
    """Return [{name, publisher}] from a Get-Package / Add-Remove-Programs dump."""
    data = _load(obj)
    if isinstance(data, dict):
        data = [data]
    out = []
    for item in data:
        name = item.get("Name") or item.get("DisplayName") or ""
        if not name:
            continue
        out.append({"name": name,
                    "publisher": item.get("Publisher") or item.get("ProviderName", "")})
    return out


def _short(identifier: str) -> str:
    """Last dotted segment, lowercased (e.g. Google.Chrome -> chrome)."""
    return identifier.rsplit(".", 1)[-1].strip().lower()


def _norm(s: str) -> str:
    """Alphanumeric-only, lowercased (collapses spaces, dots, punctuation)."""
    import re as _re
    return _re.sub(r"[^a-z0-9]", "", s.lower())


def _matches(app_name: str, winget_ids: list) -> bool:
    """True if an app name is covered by any winget identifier.

    Handles Store ids (Google.Chrome), ARP names with spaces (Google Chrome)
    and decorated names (7-Zip 24.08 (x64)) by comparing normalized leaf tokens.
    """
    low = app_name.strip().lower()
    app_norm = _norm(app_name)
    app_leaf = _norm(_short(app_name))
    for wid in winget_ids:
        if low == wid.lower():            # exact id match
            return True
        wid_leaf = _norm(_short(wid))
        if not wid_leaf:
            continue
        if wid_leaf == app_leaf:           # same leaf
            return True
        if wid_leaf in app_norm:           # winget leaf appears in the app name
            return True
        if app_leaf and app_leaf in _norm(wid):  # app leaf appears in the id
            return True
    return False


def find_unmatched(winget_ids: list, inventory: list, arp: list = None) -> list:
    """Return inventory/ARP app names NOT covered by the winget export.

    These need manual reinstall. De-duplicated, order preserved.
    """
    unmatched, seen = [], set()
    for app in list(inventory or []) + list(arp or []):
        name = app["name"] if isinstance(app, dict) else str(app)
        key = name.lower()
        if key in seen:
            continue
        seen.add(key)
        if not _matches(name, winget_ids):
            unmatched.append(name)
    return unmatched


def write_unmatched(out_path: str, unmatched: list) -> None:
    """Write unmatched.txt (one app per line) for manual reinstall."""
    with open(out_path, "w") as f:
        f.write("# Apps winget could not reinstall - install these by hand.\n")
        for name in unmatched:
            f.write(name + "\n")


_SAMPLE_WINGET = {
    "$schema": "https://aka.ms/winget-packages.schema.2.0.json",
    "CreationDate": "2026-11-28",
    "Sources": [{
        "Packages": [
            {"PackageIdentifier": "Google.Chrome"},
            {"PackageIdentifier": "Mozilla.Firefox"},
            {"PackageIdentifier": "Microsoft.PowerToys"},
            {"PackageIdentifier": "7zip.7zip"},
        ],
        "SourceDetails": {"Name": "winget",
                          "Argument": "https://cdn.winget.microsoft.com/cache"},
    }],
}


# --------------------------------------------------------------------------- #
# Entrypoints (dry-run off Windows; real winget only on Windows)
# --------------------------------------------------------------------------- #
def export_winget(out_path: str) -> list:
    """winget export; return the list of unmatched app names.

    DRY_RUN / off Windows: write a small valid sample export and return [].
    """
    from . import DRY_RUN, dry
    if DRY_RUN or not IS_WINDOWS:
        os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
        with open(out_path, "w") as f:
            json.dump(_SAMPLE_WINGET, f, indent=2)
        dry(f"apps.export_winget -> {out_path!r} (sample; real run calls "
            f"`winget export`)")
        return []
    import subprocess
    subprocess.run(["winget", "export", "-o", out_path,
                    "--accept-source-agreements"], check=False)
    return []


def inventory_appx(out_path: str) -> list:
    """Write Get-AppxPackage (+ Get-Package ARP) JSON inventory. Return the list.

    DRY_RUN / off Windows: write a small valid sample. On Windows, run
    PowerShell and persist whatever came back (empty list is still success).
    """
    from . import DRY_RUN, dry
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    if DRY_RUN or not IS_WINDOWS:
        sample = [{
            "Name": "Microsoft.WindowsCalculator",
            "PackageFamilyName": "Microsoft.WindowsCalculator_8wekyb3d8bbwe",
            "Publisher": "CN=Microsoft Corporation",
            "PackageFullName": "Microsoft.WindowsCalculator_11.0.0.0_x64__8wekyb3d8bbwe",
        }]
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(sample, f, indent=2)
        dry(f"apps.inventory_appx -> {out_path!r} (sample; real run uses Get-AppxPackage)")
        return sample
    import subprocess
    ps = (
        "Get-AppxPackage | Select-Object Name,PackageFamilyName,Publisher,"
        "PackageFullName | ConvertTo-Json -Depth 3"
    )
    r = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                       capture_output=True, text=True, check=False)
    raw = (r.stdout or "").strip() or "[]"
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        data = []
    if isinstance(data, dict):
        data = [data]
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    # ARP / Get-Package alongside, best-effort
    arp_path = os.path.join(os.path.dirname(out_path) or ".", "arp-inventory.json")
    ps2 = "Get-Package | Select-Object Name,ProviderName,Publisher | ConvertTo-Json -Depth 3"
    r2 = subprocess.run(["powershell", "-NoProfile", "-Command", ps2],
                        capture_output=True, text=True, check=False)
    try:
        arp = json.loads((r2.stdout or "").strip() or "[]")
    except json.JSONDecodeError:
        arp = []
    if isinstance(arp, dict):
        arp = [arp]
    with open(arp_path, "w", encoding="utf-8") as f:
        json.dump(arp, f, indent=2)
    # unmatched vs a neighbouring winget.json when present
    winget = os.path.join(os.path.dirname(out_path) or ".", "winget.json")
    if os.path.isfile(winget):
        try:
            ids = parse_winget_export(winget)
            unmatched = find_unmatched(ids, parse_appx_inventory(data),
                                       parse_arp_inventory(arp))
            write_unmatched(os.path.join(os.path.dirname(out_path), "unmatched.txt"),
                            unmatched)
        except Exception:
            pass
    return data


def import_winget(json_path: str) -> None:
    """winget import, accepting agreements; skip already-installed."""
    from . import DRY_RUN, dry
    if DRY_RUN or not IS_WINDOWS:
        return dry(f"apps.import_winget {json_path!r} "
                   f"(winget import, skip installed)")
    import subprocess
    subprocess.run(["winget", "import", "-i", json_path,
                    "--accept-package-agreements",
                    "--accept-source-agreements"], check=False)
