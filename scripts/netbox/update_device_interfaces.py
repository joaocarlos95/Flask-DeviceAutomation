"""Update NetBox interfaces from live device data collected with Netmiko."""

import argparse
import csv
import os
import re
import sys
from collections.abc import Iterable
from pathlib import Path

from dotenv import load_dotenv

CSV = True
NETBOX_SITE = "LIS DC"

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))

from classes.netbox import Netbox
from classes.network_handler import NetworkHandler
from services.settings_service import normalize_path, resolve_env_value


def as_list(value):
    if value in (None, "", "None", "none", "-"):
        return []
    if isinstance(value, (list, tuple, set)):
        return list(value)
    return [item.strip() for item in str(value).split(",") if item.strip()]


def as_bool(value):
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() not in {"", "false", "down", "disabled", "no", "0"}


def vlan_ids(value):
    result = []
    for item in as_list(value):
        try:
            vlan_id = int(str(item).strip())
        except (TypeError, ValueError):
            continue
        if vlan_id not in result:
            result.append(vlan_id)
    return result


def stack_member_device_name(device_name, interface_name):
    match = re.match(r"^(\d+):", str(interface_name).strip())
    if not match:
        return device_name

    member = match.group(1)
    base_name = re.sub(r":\d+$", "", str(device_name).strip())
    return f"{base_name}:{member}"


def interface_type(value):
    value = str(value or "").lower()
    if "utp" in value or "copper" in value or "gigabit" in value:
        return "1000base-t"
    if "fiber" in value or "sfp" in value or "optical" in value:
        return "1000base-x-sfp"
    return "other"


def normalize_interface(record):
    name = (
        record.get("interface")
        or record.get("INTERFACE")
        or record.get("PORT_ID")
        or record.get("name")
    )
    if not name:
        return None

    tagged = record.get("tagged_vlan", record.get("tagged_vlans"))
    if tagged is None:
        tagged = record.get("vlan_id", record.get("VLAN_ID"))

    untagged = record.get("untagged_vlan", record.get("untagged_vlans"))
    untagged_ids = vlan_ids(untagged)
    tagged_ids = vlan_ids(tagged)
    if untagged_ids:
        tagged_ids = [vlan for vlan in tagged_ids if vlan not in untagged_ids]

    mode = record.get("mode")
    if not mode:
        mode = "tagged" if tagged_ids else "access"

    return {
        "name": str(name).strip(),
        "enabled": as_bool(
            record.get(
                "admin_state",
                record.get(
                    "ADMIN_STATE",
                    record.get("link_status", record.get("LINK_STATUS", record.get("PORT_STATE", True))),
                ),
            )
        ),
        "description": record.get(
            "description",
            record.get("DESCRIPTION", record.get("PORT_DESCRIPTION")),
        ),
        "type": interface_type(
            record.get(
                "type",
                record.get("TYPE", record.get("hardware_type", record.get("HARDWARE_TYPE"))),
            )
        ),
        "mode": mode,
        "tagged_vlans": tagged_ids,
        "untagged_vlan": untagged_ids[0] if untagged_ids else None,
        "device": record.get("device_hostname"),
    }


def iter_interfaces(parsed_data):
    for command_results in parsed_data.values():
        if not isinstance(command_results, dict):
            continue
        for records in command_results.values():
            if not isinstance(records, Iterable) or isinstance(records, (str, bytes, dict)):
                continue
            for record in records:
                normalized = normalize_interface(record)
                if normalized:
                    yield normalized


def resolve_vlan_ids(netbox, interface, site):
    tagged_vlans = []
    for vlan_id in interface["tagged_vlans"]:
        tagged_vlans.append(netbox.get_vlan_by_vid(vlan_id, site=site)["id"])

    untagged_vlan = interface["untagged_vlan"]
    if untagged_vlan is not None:
        untagged_vlan = netbox.get_vlan_by_vid(untagged_vlan, site=site)["id"]
    return tagged_vlans, untagged_vlan


def update_interfaces(netbox, interfaces, site, dry_run=False):
    updated = 0
    failed = 0
    count = 0
    for interface in interfaces:
        try:
            tagged_vlans, untagged_vlan = resolve_vlan_ids(netbox, interface, site)
            device_name = stack_member_device_name(interface["device"], interface["name"])
            data = {
                "device": device_name,
                "name": interface["name"],
                "enabled": interface["enabled"],
                "mode": interface["mode"],
                "tagged_vlan": tagged_vlans,
                "untagged_vlan": untagged_vlan,
            }
            if dry_run:
                print(f"[dry-run] {data}")
            else:
                netbox.update_interface(**data)
                print(f"Updated {device_name} {interface['name']}")
            updated += 1
        except Exception as exception:
            failed += 1
            print(f"Could not update {interface['device']} {interface['name']}: {exception}")
    return updated, failed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", help="NetBox device name; defaults to all devices")
    parser.add_argument("--dry-run", action="store_true", help="Collect and display changes without updating NetBox")
    args = parser.parse_args()

    load_dotenv()
    netbox_url = resolve_env_value("netbox_url", "NETBOX_URL", "").rstrip("/")
    netbox_token = resolve_env_value("netbox_token", "NETBOX_TOKEN", "")
    if not netbox_url or not netbox_token:
        parser.error("netbox_url and netbox_token must be configured in .env")

    root_directory = normalize_path(
        resolve_env_value("root_directory", "ROOT_DIRECTORY", PROJECT_ROOT)
    )
    inventory_directory = normalize_path(
        resolve_env_value(
            "inventory_directory",
            "INVENTORY_DIRECTORY",
            Path(root_directory) / "inputfiles" / "inventory",
        )
    )
    network_handler = NetworkHandler(
        host_file=str(Path(inventory_directory) / "hosts.yaml"),
        group_file=str(Path(inventory_directory) / "groups.yaml"),
        defaults_file=str(Path(inventory_directory) / "defaults.yaml"),
    )
    network_handler.dir = root_directory
    username = resolve_env_value("device_username", "DEVICE_USERNAME", "")
    password = resolve_env_value("device_password", "DEVICE_PASSWORD", "")
    if username:
        network_handler.nornir.inventory.defaults.username = username
    if password:
        network_handler.nornir.inventory.defaults.password = password

    nornir_filtered = network_handler.get_device_filtered(name=args.device)
    network_handler.nornir_get_configs(["interface_information"], nornir_filtered)
    script_data = network_handler.nornir_generate_data_dict()
    parsed_data = network_handler.nornir_build_config_parsed(script_data)

    interfaces = list(iter_interfaces(parsed_data))
    netbox = Netbox(netbox_url, netbox_token)
    updated, failed = update_interfaces(
        netbox, interfaces, site=NETBOX_SITE, dry_run=args.dry_run
    )
    print(f"Processed {len(interfaces)} interfaces: {updated} successful, {failed} failed")
    return 1 if failed else 0

def update_netbox_interfaces():
    csv_path = PROJECT_ROOT / "inputfiles" / "interfaces.csv"
    interfaces_by_device = {}
    with csv_path.open("r", newline="", encoding="utf-8-sig") as csv_file:
        csv_data = csv.DictReader(csv_file, delimiter=";")

        for row in csv_data:
            device_ip = row["device_ip_address"].strip()
            untagged_vlans = vlan_ids(row.get("untagged_vlan"))
            interface = {
                "interface": row["interface"].strip(),
                "enabled": as_bool(row.get("enabled")),
                "untagged_vlan": untagged_vlans[0] if untagged_vlans else None,
                "tagged_vlans": vlan_ids(row.get("tagged_vlans")),
            }
            interfaces_by_device.setdefault(device_ip, []).append(interface)

    load_dotenv()
    netbox_url = resolve_env_value("netbox_url", "NETBOX_URL", "").rstrip("/")
    netbox_token = resolve_env_value("netbox_token", "NETBOX_TOKEN", "")
    if not netbox_url or not netbox_token:
        raise ValueError("NETBOX_URL and NETBOX_TOKEN must be configured in .env")

    netbox = Netbox(netbox_url, netbox_token)
    interfaces = []
    for device_ip, device_interfaces in interfaces_by_device.items():
        device_name = netbox.get_device_by_ip(device_ip)["name"]
        if not device_name.startswith("DC_X870_Bottom"):
            continue
        for interface in device_interfaces:
            if not interface["interface"].startswith("2:97"):
                continue
            interfaces.append(
                {
                    "device": device_name,
                    "name": interface["interface"],
                    "enabled": interface["enabled"],
                    "mode": "tagged" if interface["tagged_vlans"] else "access",
                    "tagged_vlans": interface["tagged_vlans"],
                    "untagged_vlan": interface["untagged_vlan"],
                }
            )

    return update_interfaces(netbox, interfaces, site=NETBOX_SITE)

            
if __name__ == "__main__":

    if CSV:
        print(update_netbox_interfaces())

    #raise SystemExit(main())