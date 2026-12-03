import importlib.util
import unittest
from pathlib import Path


SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts/netbox/get_interfaces_by_vlan.py"
SPEC = importlib.util.spec_from_file_location("get_interfaces_by_vlan", SCRIPT_PATH)
get_interfaces_by_vlan = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(get_interfaces_by_vlan)


class FakeNetbox:
    def __init__(self):
        self.requests = []

    def get_request(self, endpoint, params=None):
        self.requests.append((endpoint, params))
        if endpoint == "/ipam/vlans/381/":
            return {"id": 381, "tenant": {"name": "ANA"}}
        if endpoint == "/dcim/interfaces/":
            return {"results": [{"id": 1, "name": "Ethernet1", "device": {"name": "switch-1"}}]}
        raise AssertionError(f"Unexpected request: {endpoint}")


class GetInterfacesByVlanTests(unittest.TestCase):
    def test_get_vlan_validates_tenant(self):
        netbox = FakeNetbox()
        vlan = get_interfaces_by_vlan.get_vlan(netbox, 381, "ANA")

        self.assertEqual(vlan["id"], 381)
        self.assertIn(("/ipam/vlans/381/", None), netbox.requests)

    def test_get_interfaces_queries_tagged_and_untagged_vlan_filters(self):
        netbox = FakeNetbox()
        rows = get_interfaces_by_vlan.result_rows(get_interfaces_by_vlan.get_interfaces(netbox, 381))

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["interface"], "Ethernet1")
        self.assertEqual(rows[0]["membership"], "tagged,untagged")
        self.assertIn(("/dcim/interfaces/", {"tagged_vlan_id": 381, "limit": 1000}), netbox.requests)
        self.assertIn(("/dcim/interfaces/", {"untagged_vlan_id": 381, "limit": 1000}), netbox.requests)


if __name__ == "__main__":
    unittest.main()
