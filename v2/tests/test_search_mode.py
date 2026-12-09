"""The search mode (2026-12-09): the cards must move when the market moves.

On 2026-10-07 the bundled search tool grew two modes, a quick one and a thorough one. Left to choose,
the model sent 49 searches in 50 out in the quick mode, and the quick mode returns year-old pages for
a query that names today's date. The search step went from 9 to 12 candidates a day to 0 to 5, and
the cards stood still for two months while every run reported success.

The mode is now code's to set. Pinned here, with no network, no model and no spend:

  1. a hook rewrites every WebSearch call of a morning-run role to config.SEARCH_MODE
  2. the three searching roles (search step, fact check, own-company fact check) all carry it
  3. the step table says how many searches ran in the mode, and says so when one did not
  4. the first thorough check of a card looks back once to the days the quick searches missed
  5. the rollback lever (no mode set) restores the old call exactly
"""
import asyncio
import json
import unittest
from unittest import mock

from scout import config, monitor

META = {"competitor": "OpenAI", "my_company": "Anthropic", "focus": "enterprise coding/developers"}


def _pre(tool, tool_input):
    return {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": tool_input, "tool_use_id": "t1"}


def _fire(hooks, hook_input, tid="t1"):
    cb = hooks["PreToolUse"][0].hooks[0]
    return asyncio.run(cb(hook_input, tid, {"signal": None}))


class TheHook(unittest.TestCase):
    def test_a_quick_search_is_rewritten_to_the_thorough_mode(self):
        rewrites = []
        hooks = monitor._search_mode_hooks(rewrites)
        self.assertEqual(hooks["PreToolUse"][0].matcher, "WebSearch")
        out = _fire(hooks, _pre("WebSearch", {"query": "OpenAI news December 9 2026", "mode": "standard"}))
        spec = out["hookSpecificOutput"]
        self.assertEqual(spec["hookEventName"], "PreToolUse")
        self.assertEqual(spec["permissionDecision"], "allow")
        self.assertEqual(spec["updatedInput"], {"query": "OpenAI news December 9 2026", "mode": "extended"})
        self.assertEqual(rewrites, ["t1"])

    def test_a_search_with_no_mode_gets_one(self):
        rewrites = []
        out = _fire(monitor._search_mode_hooks(rewrites), _pre("WebSearch", {"query": "Slack news"}))
        self.assertEqual(out["hookSpecificOutput"]["updatedInput"]["mode"], "extended")

    def test_the_other_arguments_of_the_search_survive(self):
        out = _fire(monitor._search_mode_hooks([]),
                    _pre("WebSearch", {"query": "q", "mode": "standard", "allowed_domains": ["sec.gov"]}))
        self.assertEqual(out["hookSpecificOutput"]["updatedInput"]["allowed_domains"], ["sec.gov"])

    def test_a_thorough_search_is_left_alone(self):
        rewrites = []
        out = _fire(monitor._search_mode_hooks(rewrites), _pre("WebSearch", {"query": "q", "mode": "extended"}))
        self.assertEqual(out, {})
        self.assertEqual(rewrites, [])

    def test_another_tool_is_never_touched(self):
        rewrites = []
        out = _fire(monitor._search_mode_hooks(rewrites), _pre("mcp__scoutfetch__fetch_page", {"url": "https://x", "mode": "standard"}))
        self.assertEqual(out, {})
        self.assertEqual(rewrites, [])

    def test_an_unexpected_input_changes_nothing(self):
        hooks = monitor._search_mode_hooks([])
        for bad in (None, {}, {"tool_name": "WebSearch", "tool_input": "not a dict"}, {"tool_name": "WebSearch", "tool_input": None}):
            out = _fire(hooks, bad)
            if out:                                  # an input with no arguments still gets the mode
                self.assertEqual(out["hookSpecificOutput"]["updatedInput"], {"mode": "extended"})

    def test_no_mode_set_means_no_hook_and_no_note(self):
        with mock.patch.object(config, "SEARCH_MODE", ""):
            self.assertIsNone(monitor._search_mode_hooks([]))
            self.assertEqual(monitor._search_mode_note(), "")


class _Drive:
    """A fake at the model boundary that plays the bundled tool's part: it calls the options' hook for
    each search the 'model' asks for, the way the real run does before a search goes out."""

    def __init__(self, searches):
        self.searches = searches
        self.calls = []

    async def __call__(self, user, options, role):
        self.calls.append({"user": user, "options": options, "role": role})
        ran = []
        for i, tin in enumerate(self.searches):
            hooks = getattr(options, "hooks", None)
            sent = dict(tin)
            if hooks:
                out = await hooks["PreToolUse"][0].hooks[0](_pre("WebSearch", dict(tin)), f"t{i}", {"signal": None})
                sent = (out.get("hookSpecificOutput") or {}).get("updatedInput", sent)
            ran.append(sent)
        self.ran = ran
        return {"text": json.dumps({"has_candidates": False, "candidates": []}), "cost_usd": 0.2,
                "tool_uses": [{"name": "WebSearch", "input": dict(t)} for t in self.searches]}


class TheThreeRoles(unittest.TestCase):
    SEARCHES = [{"query": "OpenAI news December 9 2026", "mode": "standard"},
                {"query": "Anthropic news December 9 2026", "mode": "extended"},
                {"query": "OpenAI Codex release", "mode": "standard"}]

    def _run(self, coro_fn):
        drive = _Drive(self.SEARCHES)
        with mock.patch.object(monitor, "_drive", drive):
            out = asyncio.run(coro_fn())
        return drive, out

    def test_the_search_step_sends_every_search_thorough_and_reports_it(self):
        drive, out = self._run(lambda: monitor._run_triage(META, "2026-12-08", [], my_since="2026-12-08"))
        call = drive.calls[0]
        self.assertEqual(call["role"], "triage")
        self.assertTrue(all(s["mode"] == "extended" for s in drive.ran), drive.ran)
        self.assertIn('pass mode "extended" on every WebSearch call', call["user"])
        self.assertEqual(out["search"], {"mode": "extended", "total": 3, "asked": 1, "rewritten": 2, "other": 0})
        self.assertEqual(monitor._search_line(out["search"]), "3 searches, all in thorough mode (2 set by code)")

    def test_the_search_step_cap_gets_headroom_for_the_dearer_mode(self):
        drive, _ = self._run(lambda: monitor._run_triage(META, "2026-12-08", []))
        self.assertEqual(drive.calls[0]["options"].max_budget_usd, config.TRIAGE_MAX_BUDGET_USD * 2)
        drive, _ = self._run(lambda: monitor._run_triage(META, "2026-12-08", [], budget=0.75))
        self.assertEqual(drive.calls[0]["options"].max_budget_usd, 1.5)

    def test_the_fact_check_carries_the_rule(self):
        drive, out = self._run(lambda: monitor._run_materiality(META, "2026-12-08", [{"signal": "x"}], []))
        self.assertEqual(drive.calls[0]["role"], "materiality")
        self.assertTrue(all(s["mode"] == "extended" for s in drive.ran))
        self.assertIn('pass mode "extended"', drive.calls[0]["user"])
        self.assertEqual(out["search"]["other"], 0)
        self.assertEqual(drive.calls[0]["options"].max_budget_usd, config.MAX_BUDGET_USD)

    def test_the_own_company_fact_check_carries_the_rule(self):
        drive, out = self._run(lambda: monitor._run_my_facts(META, "2026-12-08", [{"signal": "x"}], []))
        self.assertEqual(drive.calls[0]["role"], "my_facts")
        self.assertTrue(all(s["mode"] == "extended" for s in drive.ran))
        self.assertEqual(out["search"]["rewritten"], 2)

    def test_the_rollback_lever_restores_the_old_call(self):
        with mock.patch.object(config, "SEARCH_MODE", ""):
            drive, out = self._run(lambda: monitor._run_triage(META, "2026-12-08", []))
        call = drive.calls[0]
        self.assertIsNone(call["options"].hooks)
        self.assertNotIn("SEARCH MODE", call["user"])
        self.assertEqual(call["options"].max_budget_usd, config.TRIAGE_MAX_BUDGET_USD)
        self.assertEqual([s["mode"] for s in drive.ran], ["standard", "extended", "standard"])
        self.assertNotIn("search", out)


class TheReport(unittest.TestCase):
    def test_a_search_that_missed_the_rule_is_said(self):
        call = {"tool_uses": [{"name": "WebSearch", "input": {"query": "a", "mode": "standard"}},
                              {"name": "WebSearch", "input": {"query": "b", "mode": "extended"}},
                              {"name": "mcp__scoutfetch__fetch_page", "input": {"url": "https://x"}}]}
        rep = monitor._search_report(call, [])                    # the hook never fired
        self.assertEqual(rep, {"mode": "extended", "total": 2, "asked": 1, "rewritten": 0, "other": 1})
        self.assertEqual(monitor._search_line(rep), "2 searches, 1 in thorough mode and 1 NOT (the mode rule did not hold)")

    def test_a_stalled_attempt_cannot_overcount(self):
        call = {"tool_uses": [{"name": "WebSearch", "input": {"query": "a", "mode": "standard"}}]}
        rep = monitor._search_report(call, ["t0", "t1", "t2"])     # the retried call's hook fired too
        self.assertEqual((rep["rewritten"], rep["other"]), (1, 0))

    def test_no_searches_or_no_mode_says_nothing(self):
        self.assertEqual(monitor._search_line(None), "")
        self.assertEqual(monitor._search_line({"mode": "extended", "total": 0}), "")
        self.assertEqual(monitor._search_line({"mode": "", "total": 3}), "")

    def test_two_passes_read_as_one(self):
        a = {"mode": "extended", "total": 5, "asked": 1, "rewritten": 4, "other": 0}
        b = {"mode": "extended", "total": 2, "asked": 0, "rewritten": 2, "other": 0}
        self.assertEqual(monitor._search_merge(a, b), {"mode": "extended", "total": 7, "asked": 1, "rewritten": 6, "other": 0})
        self.assertEqual(monitor._search_merge(a, None), a)
        self.assertIsNone(monitor._search_merge(None, None))


class TheLookBack(unittest.TestCase):
    def test_the_first_thorough_check_looks_back_to_the_floor(self):
        with mock.patch.object(config, "SEARCH_LOOKBACK_FLOOR", "2026-12-08"):
            self.assertEqual(monitor._search_lookback({}, "2026-12-10"), "2026-12-08")
            self.assertEqual(monitor._search_lookback({"search_mode": "standard"}, "2026-12-10"), "2026-12-08")

    def test_a_card_already_checked_in_the_thorough_mode_does_not(self):
        with mock.patch.object(config, "SEARCH_LOOKBACK_FLOOR", "2026-12-08"):
            self.assertIsNone(monitor._search_lookback({"search_mode": "extended"}, "2026-12-10"))

    def test_no_look_back_without_the_mode_or_a_usable_floor(self):
        with mock.patch.object(config, "SEARCH_LOOKBACK_FLOOR", "2026-12-08"), mock.patch.object(config, "SEARCH_MODE", ""):
            self.assertIsNone(monitor._search_lookback({}, "2026-12-10"))
        for floor in ("", "soon", "2027-01-01"):
            with mock.patch.object(config, "SEARCH_LOOKBACK_FLOOR", floor):
                self.assertIsNone(monitor._search_lookback({}, "2026-12-10"), floor)


class TheWorkflow(unittest.TestCase):
    def test_the_morning_run_sets_the_mode_with_a_repo_variable_lever(self):
        import os
        path = os.path.join(config.APP_ROOT, "..", ".github", "workflows", "monitor.yml")
        with open(path) as f:
            text = f.read()
        self.assertIn("SCOUT_SEARCH_MODE: ${{ vars.SCOUT_SEARCH_MODE || 'extended' }}", text)

    def test_the_default_is_the_thorough_mode(self):
        self.assertEqual(config.SEARCH_MODE, "extended")


if __name__ == "__main__":
    unittest.main()
