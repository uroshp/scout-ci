"""Models and the Agent SDK move in lockstep (Uroš, 2026-10-03: "latest models and latest SDK,
updated in lockstep"). The first rehearsal caught every Opus call failing with "Claude Code 2.1.179
does not support this model; version 2.1.280 or newer is required": the model id had moved, the
SDK pin (which bundles the binary) had not. Three checks, no network, no spend."""
import os
import re
import unittest

from scout import config, models_pinned, sdkcheck

V2 = config.APP_ROOT


def _pin(fname):
    txt = open(os.path.join(V2, fname)).read()
    m = re.search(r"^claude-agent-sdk==([0-9.]+)", txt, re.M)
    return m.group(1) if m else None


class Lockstep(unittest.TestCase):
    def test_both_requirement_files_pin_the_same_sdk(self):
        a, b = _pin("requirements.txt"), _pin("requirements-engine.txt")
        self.assertTrue(a and b, (a, b))
        self.assertEqual(a, b, "the monitor's and the engine's SDK pins must move together")

    def test_installed_sdk_is_the_pinned_one(self):
        """The environment running the tests (the mini's venv, a runner) is the pinned SDK, so a
        stale `pip install` cannot hide behind a green suite."""
        try:
            from importlib.metadata import version
            installed = version("claude-agent-sdk")
        except Exception:
            self.skipTest("claude-agent-sdk not installed here")
        self.assertEqual(installed, _pin("requirements.txt"))

    def test_bundled_binary_supports_the_configured_models(self):
        v = sdkcheck.cli_version()
        if not v:
            self.skipTest("no bundled Claude Code binary in this environment")
        self.assertIsNone(sdkcheck.too_old(v), f"bundled Claude Code {v} < MODEL_MIN_CLI {config.MODEL_MIN_CLI}")

    def test_too_old_reason_and_preflight_hook(self):
        from scout import monitor
        self.assertIn("2.1.280 or newer", sdkcheck.too_old("2.1.179", "2.1.280"))
        self.assertIsNone(sdkcheck.too_old("2.1.286", "2.1.280"))
        self.assertIsNone(sdkcheck.too_old("3.0.0", "2.1.280"))
        self.assertIsNone(sdkcheck.too_old(None, "2.1.280"))            # no binary: the SDK reports that itself
        # preflight refuses on a runner with an old binary, and never shells out in a plain unit test
        from unittest import mock
        with mock.patch.object(sdkcheck, "cli_version", return_value="2.1.179"):
            self.assertIn("does not support the configured models", monitor.preflight({"GITHUB_REF_NAME": "main"}))
            self.assertIsNone(monitor.preflight({}))
        # 2026-12-20: the binary that was new enough for Opus 5.5 is too old for Haiku 5.5 (2.1.293 runs
        # it, 2.1.334 prices its long prompts), so a runner still on the 10/3 SDK is refused too.
        # 2026-12-24: Opus 5.6 and Sonnet 5.6 arrive in 2.1.354, so the 12/20 SDK (which bundled
        # 2.1.353) is refused as well, and the SDK pinned with the 5.6 move (2.1.358) passes.
        # 2026-12-26: the floor is models_pinned.MIN_CLI and the model watch raises it by itself, so
        # the 12/24 facts are asserted against the 12/24 floor and the live floor is read, not written.
        self.assertEqual(config.MODEL_MIN_CLI, models_pinned.MIN_CLI)
        with mock.patch.object(config, "MODEL_MIN_CLI", "2.1.354"):
            for old_binary in ("2.1.286", "2.1.353"):
                with mock.patch.object(sdkcheck, "cli_version", return_value=old_binary):
                    self.assertIn("2.1.354 or newer", monitor.preflight({"GITHUB_REF_NAME": "main"}))
            with mock.patch.object(sdkcheck, "cli_version", return_value="2.1.358"):
                self.assertIsNone(monitor.preflight({"GITHUB_REF_NAME": "main"}))
                self.assertIsNone(monitor.preflight({"GITHUB_REF_NAME": "main", "SCOUT_REHEARSAL": "1",
                                                     "SCOUT_SELFSERVE_DATA_PREFIX": "rehearsal", "SCOUT_STORE_ROOT": "/tmp/x"}))


if __name__ == "__main__":
    unittest.main()
