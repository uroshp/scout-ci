"""One address cannot flood the site or the visitor count (2026-12-08: 469 page loads in 76
seconds from one address, and analytics counted each one it was served as a new visitor)."""
import os
import unittest
from unittest import mock

import server
from scout import config, ratelimit

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/150.0.0.0 Safari/537.36")


class PageCeiling(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(server, "_PAGE_LIMITER", ratelimit.Limiter(per_minute=3))
        p.start()
        self.addCleanup(p.stop)

    def _get(self, ip, path="/"):
        headers = {"X-Forwarded-For": ip} if ip else {}
        return server.app.test_client().get(path, headers=headers)

    def test_an_address_past_the_ceiling_is_refused_and_told_when_to_return(self):
        for _ in range(3):
            self.assertEqual(self._get("198.51.100.7").status_code, 200)
        r = self._get("198.51.100.7", "/briefs")
        self.assertEqual(r.status_code, 429)
        self.assertEqual(r.headers.get("Retry-After"), "60")
        self.assertEqual(r.get_data(), b"")

    def test_another_address_is_still_served(self):
        for _ in range(4):
            self._get("198.51.100.7")
        self.assertEqual(self._get("198.51.100.8").status_code, 200)

    def test_only_page_loads_count(self):
        for _ in range(6):
            self.assertEqual(self._get("198.51.100.7", "/healthcheck").status_code, 200)
            self.assertNotEqual(self._get("198.51.100.7", "/robots.txt").status_code, 429)
            self.assertNotEqual(self._get("198.51.100.7", "/api/status/none").status_code, 429)
        self.assertEqual(self._get("198.51.100.7").status_code, 200)

    def test_a_local_run_has_no_ceiling(self):
        for _ in range(6):
            self.assertEqual(self._get(None).status_code, 200)

    def test_zero_turns_it_off(self):
        with mock.patch.object(config, "PAGE_IP_PER_MIN", 0):
            for _ in range(6):
                self.assertEqual(self._get("198.51.100.7").status_code, 200)

    def test_the_shipped_ceiling_is_far_above_a_person(self):
        # per process; a page every four seconds for a full minute, all on one process, to reach it
        self.assertGreaterEqual(config.PAGE_IP_PER_MIN, 15)


class OneVisitorPerAddress(unittest.TestCase):
    def setUp(self):
        p = mock.patch.dict(server._NEW_VISITOR_SEEN, {}, clear=True)
        p.start()
        self.addCleanup(p.stop)

    def test_the_first_cookie_less_load_counts_and_the_rest_wait_out_the_window(self):
        with mock.patch.object(config, "NEW_VISITOR_WINDOW_S", 1800):
            self.assertTrue(server._first_new_visitor("198.51.100.7", now=1000))
            self.assertFalse(server._first_new_visitor("198.51.100.7", now=1001))
            self.assertFalse(server._first_new_visitor("198.51.100.7", now=2799))
            self.assertTrue(server._first_new_visitor("198.51.100.8", now=1001))
            self.assertTrue(server._first_new_visitor("198.51.100.7", now=2800))

    def test_zero_turns_it_off(self):
        with mock.patch.object(config, "NEW_VISITOR_WINDOW_S", 0):
            self.assertTrue(server._first_new_visitor("198.51.100.7", now=1000))
            self.assertTrue(server._first_new_visitor("198.51.100.7", now=1001))

    def _events(self, requests):
        """Run page loads as production would and count the visit events handed to the sender."""
        calls = []
        with mock.patch.dict(os.environ, {"K_SERVICE": "agent-scout"}), \
             mock.patch.object(server.config, "ANALYTICS_ENABLED", True), \
             mock.patch.object(server, "_PAGE_LIMITER", ratelimit.Limiter(per_minute=1000)), \
             mock.patch.object(server.threading, "Thread",
                               side_effect=lambda **kw: mock.Mock(start=lambda: calls.append(1))):
            for ip, cookie in requests:
                c = server.app.test_client()
                if cookie:
                    c.set_cookie("scout_cid", cookie)
                c.get("/", headers={"User-Agent": UA, "X-Forwarded-For": ip})
        return len(calls)

    def test_a_burst_from_one_address_is_one_visit_event(self):
        self.assertEqual(self._events([("198.51.100.7", None)] * 40), 1)

    def test_other_addresses_and_returning_browsers_still_count(self):
        n = self._events([("198.51.100.7", None), ("198.51.100.8", None),
                          ("198.51.100.7", None),                       # same address again: held
                          ("198.51.100.7", "a" * 32)])                  # a returning browser: counted
        self.assertEqual(n, 3)


if __name__ == "__main__":
    unittest.main()
