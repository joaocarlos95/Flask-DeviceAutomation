"""Export the interfaces assigned to one NetBox VLAN.

Set TENANT and VLAN_ID below, then run this script. VLAN_ID is the NetBox VLAN
database ID from its URL: ``/ipam/vlans/381/interfaces/`` means
``VLAN_ID = 381``. The script only reads from NetBox.
"""

import csv
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
OUTPUT_DIRECTORY = PROJECT_ROOT / "outputfiles" / "Scripts"
sys.path.insert(0, str(PROJECT_ROOT))

from classes.netbox import Netbox
from services.settings_service import resolve_env_value


# Update these values before running the script.
TENANT = "ANA LIS"
VLAN_ID = 155


def object_name(value):
    if isinstance(value, dict):
        return value.get("name") or value.get("display") or value.get("label") or value.get("value") or ""
    return str(value or "")


def get_vlan(netbox, vlan_id, tenant):
    """Load the VLAN and make sure it belongs to the configured tenant."""
    vlan = netbox.get_request(f"/ipam/vlans/{vlan_id}/")
    if not isinstance(vlan, dict) or not vlan.get("id"):
        raise ValueError(f"NetBox VLAN {vlan_id} does not exist")

    actual_tenant = object_name(vlan.get("tenant"))
    if actual_tenant.casefold() != tenant.casefold():
        raise ValueError(f"VLAN {vlan_id} belongs to {actual_tenant or 'no tenant'}, not {tenant}")
    return vlan


def get_interfaces(netbox, vlan_id):
    """Fetch interfaces with this VLAN as tagged or untagged."""
    interfaces = {}
    for membership, filter_name in (("tagged", "tagged_vlan_id"), ("untagged", "untagged_vlan_id")):
        response = netbox.get_request(
            "/dcim/interfaces/", params={filter_name: vlan_id, "limit": 1000}
        )
        if not isinstance(response, dict):
            raise RuntimeError("NetBox returned an invalid interfaces response")
        for interface in response.get("results") or []:
            entry = interfaces.setdefault(interface["id"], {"interface": interface, "memberships": []})
            entry["memberships"].append(membership)
    return interfaces.values()


def result_rows(interface_matches):
    rows = []
    for entry in interface_matches:
        interface = entry["interface"]
        rows.append(
            {
                "device": object_name(interface.get("device")),
                "interface": interface.get("name") or "",
                "type": object_name(interface.get("type")),
                "enabled": interface.get("enabled"),
                "mode": object_name(interface.get("mode")),
                "membership": ",".join(sorted(entry["memberships"])),
            }
        )
    return sorted(rows, key=lambda row: (row["device"].lower(), row["interface"].lower()))


def write_results(rows, now=None):
    now = now or datetime.now(ZoneInfo("Europe/Lisbon"))
    OUTPUT_DIRECTORY.mkdir(parents=True, exist_ok=True)
    output_path = OUTPUT_DIRECTORY / f"[{now:%Y%m%d%H%M%S}] {Path(__file__).stem}.csv"
    with output_path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(
            file, fieldnames=["device", "interface", "type", "enabled", "mode", "membership"]
        )
        writer.writeheader()
        writer.writerows(rows)
    return output_path


def main():
    if not TENANT.strip() or not isinstance(VLAN_ID, int) or VLAN_ID < 1:
        print("Set TENANT and a positive NetBox VLAN_ID at the top of this script.", file=sys.stderr)
        return 2

    load_dotenv(PROJECT_ROOT / ".env")
    netbox_url = resolve_env_value("netbox_url", "NETBOX_URL", "").rstrip("/")
    netbox_token = resolve_env_value("netbox_token", "NETBOX_TOKEN", "")
    if not netbox_url or not netbox_token:
        print("netbox_url and netbox_token must be configured in .env", file=sys.stderr)
        return 2

    try:
        print(netbox_url, netbox_token)
        netbox = Netbox(netbox_url, netbox_token)
        interface_list = netbox.get_interface_by_vlan_id(VLAN_ID)

        print(interface_list)
        return


        get_vlan(netbox, VLAN_ID, TENANT)
        rows = result_rows(get_interfaces(netbox, VLAN_ID))
        output_path = write_results(rows)
    except (KeyError, ValueError, RuntimeError) as exception:
        print(f"Error: {exception}", file=sys.stderr)
        return 1

    print(f"Found {len(rows)} interface(s). Results saved to {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
