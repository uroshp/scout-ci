"""The site refuses a listed address and nobody else (2026-12-06: a monitor loading the home
page every five minutes; 2026-12-08: a crawl of every page from 68 rotating addresses). The
shipped list (scout/denylist.py) must never reach the networks the site depends on."""
import ipaddress
import os
import subprocess
import sys
import unittest
from unittest import mock

import server
from scout import config, denylist

# Networks the list must never touch: certificate renewal and search, the link check and the
# deploy check, link previews, shared exits people browse through, local addresses.
PROTECTED = (
    "192.178.0.0/15", "66.249.64.0/19", "2001:4860::/32", "142.250.0.0/15", "172.217.0.0/16",
    "74.125.0.0/16", "9.0.0.0/8", "20.0.0.0/8", "4.0.0.0/8", "40.64.0.0/10", "13.64.0.0/10",
    "108.174.0.0/20", "103.20.92.0/22", "104.16.0.0/12", "172.64.0.0/13", "162.158.0.0/15",
    "2606:4700::/32", "2a09:bac0::/29", "17.0.0.0/8", "74.7.0.0/16",
    "127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "::1/128",
)
# One real address per service that has to keep working.
MUST_STAY_OPEN = (
    "192.178.13.193", "2001:4860:4801:4146::f",          # certificate renewal
    "66.249.73.72", "40.77.167.219", "74.7.244.39",      # search and assistant crawlers
    "108.174.8.21", "103.20.95.25", "9.169.121.184",     # link preview and link check
    "4.246.118.224", "104.28.196.56", "127.0.0.1",       # deploy check, Apple relay, local
)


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

    def test_the_health_check_stays_open_to_a_listed_address(self):
        with mock.patch.object(config, "DENY_ADDRESSES", ("198.51.100.7",)):
            self.assertNotEqual(self._get("198.51.100.7", "/healthcheck").status_code, 403)

    def test_a_changed_list_takes_effect(self):
        # the parsed copy follows the list, it does not outlive it
        with mock.patch.object(config, "DENY_ADDRESSES", ("198.51.100.7",)):
            self.assertTrue(server._denied("198.51.100.7"))
        with mock.patch.object(config, "DENY_ADDRESSES", ("198.51.100.9",)):
            self.assertFalse(server._denied("198.51.100.7"))
            self.assertTrue(server._denied("198.51.100.9"))


class ShippedList(unittest.TestCase):
    def test_the_shipped_list_is_the_default(self):
        if "SCOUT_DENY_ADDRESSES" not in os.environ:
            self.assertEqual(tuple(config.DENY_ADDRESSES), tuple(denylist.ADDRESSES))

    def test_it_refuses_the_machines_it_was_written_for(self):
        with mock.patch.object(config, "DENY_ADDRESSES", denylist.ADDRESSES):
            for ip in ("193.29.182.15",                  # the five-minute monitor
                       "141.94.94.40", "2001:41d0:304:200::3a0d", "51.91.157.237",   # the crawl
                       "45.138.12.89", "5.181.158.5", "195.178.110.132"):
                self.assertTrue(server._denied(ip), ip)
            r = server.app.test_client().get("/", headers={"X-Forwarded-For": "141.94.94.40"})
            self.assertEqual(r.status_code, 403)

    def test_every_entry_is_a_real_address_or_range_and_none_is_huge(self):
        for entry in denylist.ADDRESSES:
            net = ipaddress.ip_network(entry, strict=True)   # raises on a typo or host bits
            floor = 16 if net.version == 4 else 32
            self.assertGreaterEqual(net.prefixlen, floor, entry)
        self.assertEqual(len(set(denylist.ADDRESSES)), len(denylist.ADDRESSES))

    def test_it_never_reaches_a_network_the_site_depends_on(self):
        protected = [ipaddress.ip_network(n) for n in PROTECTED]
        for entry in denylist.ADDRESSES:
            net = ipaddress.ip_network(entry)
            for keep in protected:
                if keep.version == net.version:
                    self.assertFalse(net.overlaps(keep), f"{entry} reaches {keep}")
        with mock.patch.object(config, "DENY_ADDRESSES", denylist.ADDRESSES):
            for ip in MUST_STAY_OPEN:
                self.assertFalse(server._denied(ip), ip)

    def test_the_environment_replaces_the_list_and_empty_turns_it_off(self):
        v2 = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        code = "from scout import config; print(','.join(config.DENY_ADDRESSES))"
        for value, expected in (("", ""), ("198.51.100.7, 198.51.100.0/24", "198.51.100.7,198.51.100.0/24")):
            out = subprocess.run([sys.executable, "-c", code], cwd=v2, capture_output=True, text=True,
                                 env={**os.environ, "SCOUT_DENY_ADDRESSES": value}, timeout=60)
            self.assertEqual(out.returncode, 0, out.stderr[-400:])
            self.assertEqual(out.stdout.strip(), expected)


if __name__ == "__main__":
    unittest.main()
