import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from services.settings_service import get_device_password, get_device_username


class DeviceCredentialSettingsTests(unittest.TestCase):
    def test_uppercase_environment_keys_are_supported(self):
        app = SimpleNamespace(config={})
        environment = {"DEVICE_USERNAME": "netops", "DEVICE_PASSWORD": "secret"}

        with patch.dict(os.environ, environment, clear=True):
            self.assertEqual(get_device_username(app), "netops")
            self.assertEqual(get_device_password(app), "secret")

    def test_lowercase_environment_keys_are_supported(self):
        app = SimpleNamespace(config={})
        environment = {"device_username": "netops-lower", "device_password": "secret-lower"}

        with patch.dict(os.environ, environment, clear=True):
            self.assertEqual(get_device_username(app), "netops-lower")
            self.assertEqual(get_device_password(app), "secret-lower")

    def test_empty_environment_values_do_not_create_an_override(self):
        app = SimpleNamespace(config={})

        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(get_device_username(app), "")
            self.assertEqual(get_device_password(app), "")


if __name__ == "__main__":
    unittest.main()
