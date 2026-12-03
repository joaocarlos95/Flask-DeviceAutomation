import sys
import types
import unittest
from unittest.mock import patch

# Keep these focused service tests independent of optional network automation
# packages imported by the application's runtime service.
runtime_service_stub = types.ModuleType("services.runtime_service")
runtime_service_stub.get_netbox = lambda app: None
runtime_service_stub.get_network_handler = lambda app: None
runtime_service_stub.init_netbox = lambda app: None
sys.modules["services.runtime_service"] = runtime_service_stub

settings_service_stub = types.ModuleType("services.settings_service")
settings_service_stub.get_netbox_token = lambda app: ""
settings_service_stub.get_netbox_url = lambda app: ""
settings_service_stub.resolve_inventory_files = lambda app: {}
sys.modules["services.settings_service"] = settings_service_stub

from services import target_service


class FakeNetbox:
    def __init__(self):
        self.requests = []

    def get_request(self, endpoint, params=None):
        self.requests.append((endpoint, params))
        if endpoint == "/tenancy/tenants/":
            return {
                "results": [
                    {"id": 20, "name": "Tenant Z"},
                    {"id": 10, "name": "Tenant A"},
                ]
            }
        if endpoint == "/dcim/sites/":
            return {
                "results": [
                    {"id": 3, "name": "Site B"},
                    {"id": 2, "name": "Site A"},
                ]
            }
        if endpoint == "/dcim/devices/":
            return {
                "results": [
                    {
                        "name": "switch-1",
                        "site": {"name": "Site A"},
                        "role": {"name": "Access"},
                        "platform": {"name": "IOS"},
                        "primary_ip4": {"address": "192.0.2.1/24"},
                    }
                ]
            }
        raise AssertionError(f"Unexpected endpoint: {endpoint}")


class NetboxTargetFilterTests(unittest.TestCase):
    def setUp(self):
        self.netbox = FakeNetbox()
        self.patches = [
            patch.object(target_service, "get_netbox_url", return_value="https://netbox.example"),
            patch.object(target_service, "get_netbox_token", return_value="token"),
            patch.object(target_service, "get_netbox", return_value=self.netbox),
        ]
        for active_patch in self.patches:
            active_patch.start()

    def tearDown(self):
        for active_patch in reversed(self.patches):
            active_patch.stop()

    def test_tenant_limits_sites_and_tenant_and_site_limit_devices(self):
        app = types.SimpleNamespace(extensions={})
        result = target_service.get_netbox_targets_for_template(app, tenant_id="10", site_id="2")

        self.assertEqual(result["selected_tenant"], "10")
        self.assertEqual(result["selected_site"], "2")
        self.assertEqual([tenant["name"] for tenant in result["tenants"]], ["Tenant A", "Tenant Z"])
        self.assertEqual([site["name"] for site in result["sites"]], ["Site A", "Site B"])
        self.assertEqual(result["inventory_hosts"][0]["hostname"], "192.0.2.1")
        self.assertEqual(app.extensions["netbox_target_hosts"]["switch-1"]["platform"], "IOS")
        self.assertIn(
            ("/dcim/sites/", {"tenant_id": "10", "limit": 1000, "offset": 0}),
            self.netbox.requests,
        )
        self.assertIn(
            ("/dcim/devices/", {"tenant_id": "10", "site_id": "2", "limit": 1000, "offset": 0}),
            self.netbox.requests,
        )

    def test_sites_are_not_loaded_until_a_tenant_is_selected(self):
        result = target_service.get_netbox_targets_for_template(object())

        self.assertEqual(result["sites"], [])
        self.assertEqual(result["inventory_hosts"], [])
        self.assertFalse(any(endpoint == "/dcim/sites/" for endpoint, _ in self.netbox.requests))
        self.assertFalse(any(endpoint == "/dcim/devices/" for endpoint, _ in self.netbox.requests))

    def test_site_outside_selected_tenant_is_discarded(self):
        result = target_service.get_netbox_targets_for_template(object(), tenant_id="10", site_id="99")

        self.assertEqual(result["selected_site"], "")
        self.assertFalse(any(endpoint == "/dcim/devices/" for endpoint, _ in self.netbox.requests))

    def test_non_numeric_filter_ids_are_ignored(self):
        result = target_service.get_netbox_targets_for_template(object(), tenant_id="invalid", site_id="also-invalid")

        self.assertEqual(result["selected_tenant"], "")
        self.assertEqual(result["selected_site"], "")
        self.assertFalse(any(endpoint == "/dcim/devices/" for endpoint, _ in self.netbox.requests))

    def test_tenant_selection_loads_sites_without_loading_devices(self):
        result = target_service.get_netbox_targets_for_template(object(), tenant_id="10")

        self.assertEqual([site["name"] for site in result["sites"]], ["Site A", "Site B"])
        self.assertEqual(result["inventory_hosts"], [])
        self.assertFalse(any(endpoint == "/dcim/devices/" for endpoint, _ in self.netbox.requests))

    def test_devices_without_a_primary_ip_are_not_listed_or_grouped(self):
        original_get_request = self.netbox.get_request

        def get_request(endpoint, params=None):
            response = original_get_request(endpoint, params=params)
            if endpoint == "/dcim/devices/":
                response["results"].append(
                    {
                        "name": "switch-without-ip",
                        "site": {"name": "Site A"},
                        "role": {"name": "Access"},
                        "platform": {"name": "IOS"},
                        "primary_ip4": None,
                    }
                )
            return response

        self.netbox.get_request = get_request
        result = target_service.get_netbox_targets_for_template(object(), tenant_id="10", site_id="2")

        self.assertEqual([host["name"] for host in result["inventory_hosts"]], ["switch-1"])
        self.assertNotIn("switch-without-ip", result["group_devices"]["Access"])

    def test_all_netbox_pages_are_combined(self):
        class PaginatedNetbox:
            def __init__(self):
                self.offsets = []

            def get_request(self, endpoint, params=None):
                self.offsets.append(params["offset"])
                if params["offset"] == 0:
                    return {"count": 3, "next": "next-page", "results": [{"id": 1}, {"id": 2}]}
                return {"count": 3, "next": None, "results": [{"id": 3}]}

        paginated_netbox = PaginatedNetbox()
        result = target_service.get_all_netbox_results(paginated_netbox, "/dcim/devices/")

        self.assertEqual([item["id"] for item in result["results"]], [1, 2, 3])
        self.assertEqual(paginated_netbox.offsets, [0, 2])

    def test_netbox_metadata_is_reused_from_cache(self):
        app = types.SimpleNamespace(extensions={})

        first = target_service.get_cached_netbox_metadata(app, self.netbox, "/tenancy/tenants/")
        second = target_service.get_cached_netbox_metadata(app, self.netbox, "/tenancy/tenants/")

        tenant_requests = [request for request in self.netbox.requests if request[0] == "/tenancy/tenants/"]
        self.assertIs(first, second)
        self.assertEqual(len(tenant_requests), 1)


if __name__ == "__main__":
    unittest.main()
