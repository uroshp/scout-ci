"""The site refuses a listed address and nobody else (2026-12-06: a monitor loading the home
page every five minutes)."""
import unittest
from unittest import mock

import server
from scout import config


class DenyAddresses(unittest.TestCase):
    def _get(self, ip, path="/"):
        return server.app.test_client().get(path, headers={"X-Forwarded-For": ip})

    def test_a_listed_address_is_refused_and_others_are_served(self):
        with mock.patch.object(config, "DENY_ADDRESSES", ("198.51.100.7",)):
            self.assertEqual(self._get("198.51.100.7").status_code, 403)
            self.assertEqual(self._get("198.51.100.8").status_code, 200)

    def test_a_range_covers_every_address_inside_it(self):
        with mock.patch.object(config, "DENY_ADDRESSES", ("198.51.100.0/24", "2001:db8:5::/48")):
            self.assertEqual(self._get("198.51.100.200").status_code, 403)
            self.assertEqual(self._get("2001:db8:5:1::9").status_code, 403)
            self.assertEqual(self._get("2001:db8:6::1").status_code, 200)

    def test_only_the_connecting_address_counts(self):
        # the last forwarded entry is the one the client could not choose
        with mock.patch.object(config, "DENY_ADDRESSES", ("198.51.100.7",)):
            r = server.app.test_client().get("/", headers={"X-Forwarded-For": "198.51.100.7, 203.0.113.9"})
            self.assertEqual(r.status_code, 200)

    def test_a_bad_entry_or_an_empty_list_refuses_nobody(self):
        with mock.patch.object(config, "DENY_ADDRESSES", ("not-an-address",)):
            self.assertEqual(self._get("198.51.100.7").status_code, 200)
        with mock.patch.object(config, "DENY_ADDRESSES", ()):
            self.assertEqual(self._get("193.29.182.15").status_code, 200)

    def test_the_default_list_names_the_five_minute_monitor(self):
        self.assertIn("193.29.182.15", config.DENY_ADDRESSES)
        self.assertEqual(self._get("193.29.182.15").status_code, 403)


if __name__ == "__main__":
    unittest.main()
