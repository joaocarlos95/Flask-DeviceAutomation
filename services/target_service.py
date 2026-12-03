import os
import time
from collections import defaultdict

import yaml

from services.runtime_service import get_netbox, get_network_handler, init_netbox
from services.settings_service import get_netbox_token, get_netbox_url, resolve_inventory_files


TARGET_SOURCE_INVENTORY = "inventory"
TARGET_SOURCE_NETBOX = "netbox"
VALID_TARGET_SOURCES = {TARGET_SOURCE_INVENTORY, TARGET_SOURCE_NETBOX}
NETBOX_METADATA_CACHE_SECONDS = 300


def normalize_target_source(source: str | None) -> str:
    """Normalize target source to supported values, defaulting to inventory."""
    if source in VALID_TARGET_SOURCES:
        return source
    return TARGET_SOURCE_INVENTORY


def empty_target_options(source: str, error_message: str = "") -> dict:
    """Standard empty payload for target-source responses with optional error."""
    return {
        "source": source,
        "inventory_hosts": [],
        "group_devices": {},
        "tenants": [],
        "sites": [],
        "selected_tenant": "",
        "selected_site": "",
        "error": error_message,
    }


def normalize_netbox_ip(address: str) -> str:
    """Strip CIDR suffix from NetBox IP address values."""
    return address.split("/")[0] if address else ""


def sorted_hosts(hosts: list[dict]) -> list[dict]:
    """Sort hosts by name for deterministic UI ordering."""
    return sorted(hosts, key=lambda host: host["name"])


def sort_group_devices(group_devices: defaultdict | dict) -> dict[str, list[str]]:
    """Sort groups and host names within each group."""
    return {group_name: sorted(devices) for group_name, devices in sorted(group_devices.items())}


def get_inventory_hosts_for_template(app) -> dict:
    """Build inventory host/group payload for templates."""
    inventory_files = resolve_inventory_files(app)
    hosts_file = inventory_files["hosts"]
    groups_file = inventory_files["groups"]
    inventory_hosts = []
    group_devices = defaultdict(list)
    network_handler = get_network_handler(app)

    if network_handler and network_handler.nornir.inventory.hosts:
        for host_name, host in network_handler.nornir.inventory.hosts.items():
            host_groups = [group.name for group in host.groups]
            inventory_hosts.append({"name": host_name, "hostname": host.hostname or "", "groups": host_groups})
            for group_name in host_groups:
                group_devices[group_name].append(host_name)

        inventory_hosts = sorted_hosts(inventory_hosts)
        group_devices = sort_group_devices(group_devices)
        if not group_devices:
            group_devices = {group_name: [] for group_name in network_handler.nornir.inventory.groups.keys()}
        return {
            "source": TARGET_SOURCE_INVENTORY,
            "inventory_hosts": inventory_hosts,
            "group_devices": group_devices,
        }

    groups_from_file = {}
    if os.path.exists(groups_file):
        with open(groups_file, "r", encoding="utf-8") as groups_data:
            groups_from_file = yaml.safe_load(groups_data) or {}

    if not os.path.exists(hosts_file):
        group_devices = {group_name: [] for group_name in groups_from_file.keys()}
        return {"source": TARGET_SOURCE_INVENTORY, "inventory_hosts": inventory_hosts, "group_devices": group_devices}

    with open(hosts_file, "r", encoding="utf-8") as hosts_data:
        hosts = yaml.safe_load(hosts_data) or {}

    for host_name, host_data in hosts.items():
        host_data = host_data or {}
        host_groups = host_data.get("groups") or []
        inventory_hosts.append({"name": host_name, "hostname": host_data.get("hostname", ""), "groups": host_groups})
        for group_name in host_groups:
            group_devices[group_name].append(host_name)

    inventory_hosts = sorted_hosts(inventory_hosts)
    group_devices = sort_group_devices(group_devices)
    if not group_devices:
        group_devices = {group_name: [] for group_name in groups_from_file.keys()}

    return {
        "source": TARGET_SOURCE_INVENTORY,
        "inventory_hosts": inventory_hosts,
        "group_devices": group_devices,
    }


def normalize_netbox_filter_id(value) -> str:
    """Return a safe numeric NetBox object ID or an empty string."""
    value = str(value or "").strip()
    return value if value.isdigit() else ""


def get_all_netbox_results(netbox, endpoint: str, params=None) -> dict:
    """Load every NetBox result page, even when MAX_PAGE_SIZE caps responses."""
    request_params = dict(params or {})
    page_size = 1000
    offset = 0
    results = []
    total_count = None

    while True:
        page_params = {**request_params, "limit": page_size, "offset": offset}
        page = netbox.get_request(endpoint, params=page_params)
        if not isinstance(page, dict):
            raise RuntimeError(f"NetBox returned an invalid response for {endpoint}")

        page_results = page.get("results") or []
        results.extend(page_results)
        if total_count is None:
            total_count = page.get("count")

        has_more_by_count = total_count is not None and len(results) < total_count
        if not page_results or (not page.get("next") and not has_more_by_count):
            break

        offset += len(page_results)

    return {"count": total_count if total_count is not None else len(results), "results": results}


def get_cached_netbox_metadata(app, netbox, endpoint: str, params=None) -> dict:
    """Cache tenant/site lists briefly to avoid repeated NetBox round trips."""
    extensions = getattr(app, "extensions", None)
    if extensions is None:
        return get_all_netbox_results(netbox, endpoint, params=params)

    cache = extensions.setdefault("netbox_target_metadata_cache", {})
    cache_key = (id(netbox), endpoint, tuple(sorted((params or {}).items())))
    cached = cache.get(cache_key)
    now = time.monotonic()
    if cached and now - cached["created_at"] < NETBOX_METADATA_CACHE_SECONDS:
        return cached["value"]

    value = get_all_netbox_results(netbox, endpoint, params=params)
    cache[cache_key] = {"created_at": now, "value": value}
    return value


def get_netbox_targets_for_template(app, tenant_id=None, site_id=None) -> dict:
    """Build inventory-like payload from NetBox devices."""
    tenant_id = normalize_netbox_filter_id(tenant_id)
    site_id = normalize_netbox_filter_id(site_id)
    netbox_url = get_netbox_url(app)
    netbox_token = get_netbox_token(app)
    if not netbox_url or not netbox_token:
        return empty_target_options(TARGET_SOURCE_NETBOX, "NetBox URL/token are not configured.")

    netbox = get_netbox(app)
    if netbox is None:
        init_netbox(app)
        netbox = get_netbox(app)

    try:
        tenants_response = get_cached_netbox_metadata(app, netbox, "/tenancy/tenants/")
        sites_params = {}
        if tenant_id:
            sites_params["tenant_id"] = tenant_id
        sites_response = (
            get_cached_netbox_metadata(app, netbox, "/dcim/sites/", params=sites_params)
            if tenant_id
            else {"count": 0, "results": []}
        )

        valid_site_ids = {str(site.get("id")) for site in sites_response.get("results", [])}
        if site_id not in valid_site_ids:
            site_id = ""

        device_params = {}
        if tenant_id:
            device_params["tenant_id"] = tenant_id
        if site_id:
            device_params["site_id"] = site_id
        response = (
            get_all_netbox_results(netbox, "/dcim/devices/", params=device_params)
            if tenant_id and site_id
            else {"count": 0, "results": []}
        )
    except Exception as exception:
        return empty_target_options(TARGET_SOURCE_NETBOX, f"Could not load NetBox devices: {exception}")

    if not tenants_response or not response or not sites_response:
        return empty_target_options(TARGET_SOURCE_NETBOX, "NetBox did not return device data.")

    tenants = sorted(
        [
            {"id": str(tenant["id"]), "name": tenant.get("name") or tenant.get("display") or str(tenant["id"])}
            for tenant in tenants_response.get("results", [])
            if tenant.get("id") is not None
        ],
        key=lambda tenant: tenant["name"].lower(),
    )
    sites = sorted(
        [
            {"id": str(site["id"]), "name": site.get("name") or site.get("display") or str(site["id"])}
            for site in sites_response.get("results", [])
            if site.get("id") is not None
        ],
        key=lambda site: site["name"].lower(),
    )

    inventory_hosts = []
    group_devices = defaultdict(list)
    for device in response.get("results", []):
        device_name = device.get("name") or device.get("display") or ""
        if not device_name:
            continue

        site = device.get("site") or {}
        role = device.get("role") or {}
        platform = device.get("platform") or {}
        primary_ip = device.get("primary_ip4") or device.get("primary_ip") or {}
        hostname = normalize_netbox_ip(primary_ip.get("address", ""))
        if not hostname:
            continue
        host_groups = []

        for group_name in [site.get("name"), role.get("name"), platform.get("name")]:
            if group_name and group_name not in host_groups:
                host_groups.append(group_name)
        if not host_groups:
            host_groups.append("NetBox devices")

        inventory_hosts.append(
            {
                "name": device_name,
                "hostname": hostname,
                "platform": platform.get("slug") or platform.get("name") or "",
                "groups": host_groups,
            }
        )
        for group_name in host_groups:
            group_devices[group_name].append(device_name)

    inventory_hosts = sorted_hosts(inventory_hosts)
    extensions = getattr(app, "extensions", None)
    if extensions is not None:
        netbox_host_cache = extensions.setdefault("netbox_target_hosts", {})
        netbox_host_cache.update({host["name"]: host for host in inventory_hosts})
    group_devices = sort_group_devices(group_devices)
    if not group_devices and tenant_id and site_id:
        group_devices = {"NetBox devices": []}
    return {
        "source": TARGET_SOURCE_NETBOX,
        "inventory_hosts": inventory_hosts,
        "group_devices": group_devices,
        "tenants": tenants,
        "sites": sites,
        "selected_tenant": tenant_id,
        "selected_site": site_id,
        "error": "",
    }


def get_target_options(app, source: str, tenant_id=None, site_id=None) -> dict:
    """Dispatch target source loading to inventory or NetBox."""
    if source == TARGET_SOURCE_NETBOX:
        return get_netbox_targets_for_template(app, tenant_id=tenant_id, site_id=site_id)
    return get_inventory_hosts_for_template(app)


def get_netbox_status(app) -> dict:
    """Check whether the current NetBox settings are configured and reachable."""
    netbox_url = get_netbox_url(app)
    netbox_token = get_netbox_token(app)
    if not netbox_url or not netbox_token:
        return {"connected": False, "message": "Not configured"}

    netbox = get_netbox(app)
    if netbox is None:
        init_netbox(app)
        netbox = get_netbox(app)

    try:
        netbox.get_request("/dcim/devices/", params={"limit": 1})
        return {"connected": True, "message": "Connected"}
    except Exception:
        return {"connected": False, "message": "Not connected"}
