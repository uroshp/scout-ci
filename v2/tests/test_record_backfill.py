"""The record backfill (2026-12-09): the sorted record's top-priority items reach the fact check once.

From 10/7 to 12/9 the search step was blind; the shadow sensors kept the only record of what it
missed. The record was sorted on 12/9 and its top-priority kept items go to the same fact check and
card writing as any candidate. Pinned here with no network, no model and no spend:

  1. which items are taken: kept, top priority, not sent before, a bounded number per run
  2. the candidate shape, and which fact check each item goes to
  3. on the real write path: no sensors screen and no search, the window reaches back to the oldest
     item, the items are marked sent, and the run after takes none of them again
  4. outside a backfill run nothing here does anything
"""
import json
import os
import unittest
from unittest import mock

from scout import config, monitor, selfserve
from tests.test_monitor_live_wiring import _Live, SLUG, _load

DAY = "2026-12-09"


def _item(i, day, signal, v="keep", p=1, sk="NEW", why="a rep would use it"):
    verdict = {"v": v}
    if v == "keep":
        verdict.update(p=p, why=why)
    return {"id": i, "day": day, "sk": sk, "signal": signal, "verdict": verdict}


DOC = {"slug": SLUG, "items": [
    _item(1, "2026-10-13", "Citi puts Devin in front of 14,000 engineers and credits it with a 30% vendor-spend cut (October 13, 2026)"),
    _item(2, "2026-11-30", "Cursor is renamed Grok Build after the SpaceX deal (November 30, 2026)"),
    _item(3, "2026-12-03", "Cognition raises more than $3B at a $78B valuation (December 3, 2026)", sk="cognition | valuation | current"),
    _item(4, "2026-11-02", "Cognition opens a London office (November 2, 2026)", p=2),
    _item(5, "2026-11-05", "Devin gets a new logo", v="not_material"),
    _item(6, "2026-11-06", "An older report of the same round", v="duplicate"),
]}


def _store(doc=DOC, calls=None):
    def _read(path, *a, **k):
        if calls is not None:
            calls.append(path)
        return json.dumps(doc) if path == f"sensors/_backfill/{DAY}/{SLUG}.json" else None
    return _read


class WhichItems(unittest.TestCase):
    def test_outside_a_backfill_run_nothing_is_read(self):
        calls = []
        with mock.patch.object(config, "BACKFILL_RECORD", ""), mock.patch.object(selfserve, "read_data", _store(calls=calls)):
            self.assertEqual(monitor._backfill_items(SLUG, {}), ([], 0))
        self.assertEqual(calls, [])

    def test_only_kept_items_of_top_priority_are_taken(self):
        with mock.patch.object(config, "BACKFILL_RECORD", DAY), mock.patch.object(selfserve, "read_data", _store()):
            items, left = monitor._backfill_items(SLUG, {})
        self.assertEqual([r["id"] for r in items], [1, 2, 3])
        self.assertEqual(left, 0)

    def test_an_item_is_sent_once(self):
        with mock.patch.object(config, "BACKFILL_RECORD", DAY), mock.patch.object(selfserve, "read_data", _store()):
            items, left = monitor._backfill_items(SLUG, {"backfill_done": {DAY: [1, 3]}})
            self.assertEqual([r["id"] for r in items], [2])
            self.assertEqual(monitor._backfill_items(SLUG, {"backfill_done": {DAY: [1, 2, 3]}}), ([], 0))
            # another day's record does not count as sent
            self.assertEqual(len(monitor._backfill_items(SLUG, {"backfill_done": {"2026-11-01": [1, 2, 3]}})[0]), 3)

    def test_a_bounded_number_per_run_and_the_rest_is_counted(self):
        with mock.patch.object(config, "BACKFILL_RECORD", DAY), mock.patch.object(selfserve, "read_data", _store()), \
             mock.patch.object(config, "BACKFILL_MAX_PER_RUN", 2):
            items, left = monitor._backfill_items(SLUG, {})
            self.assertEqual(([r["id"] for r in items], left), ([1, 2], 1))
            self.assertEqual(monitor._backfill_items(SLUG, {}, room=0), ([], 3))
            self.assertEqual(len(monitor._backfill_items(SLUG, {}, room=9)[0]), 2)

    def test_the_priority_bar_is_a_setting(self):
        with mock.patch.object(config, "BACKFILL_RECORD", DAY), mock.patch.object(selfserve, "read_data", _store()), \
             mock.patch.object(config, "BACKFILL_MAX_PRIORITY", 2):
            self.assertEqual([r["id"] for r in monitor._backfill_items(SLUG, {})[0]], [1, 2, 3, 4])

    def test_a_missing_or_broken_record_takes_nothing_and_never_raises(self):
        def boom(*a, **k):
            raise RuntimeError("store down")
        with mock.patch.object(config, "BACKFILL_RECORD", DAY):
            for read in (lambda *a, **k: None, lambda *a, **k: "not json", lambda *a, **k: json.dumps({"items": "x"}),
                         lambda *a, **k: json.dumps([1, 2]), boom):
                with mock.patch.object(selfserve, "read_data", read):
                    self.assertEqual(monitor._backfill_items(SLUG, {}), ([], 0))
            odd = {"items": [{"id": 1, "signal": "x", "verdict": {"v": "keep", "p": "high"}}, {"id": 2, "verdict": {"v": "keep", "p": 1}}, "junk"]}
            with mock.patch.object(selfserve, "read_data", lambda *a, **k: json.dumps(odd)):
                self.assertEqual(monitor._backfill_items(SLUG, {}), ([], 0))


class TheCandidates(unittest.TestCase):
    META = {"competitor": "Cognition", "my_company": "Cursor"}

    def test_the_shape_the_fact_checks_take(self):
        c = monitor._backfill_candidates(DOC["items"][:3], self.META)
        self.assertEqual([x["about"] for x in c], ["competitor", "my_company", "competitor"])
        self.assertTrue(all(x["substantial"] is True for x in c))
        self.assertEqual(c[2]["subject_key"], "cognition | valuation | current")
        self.assertEqual(c[0]["subject_key"], "NEW")
        self.assertEqual([x["backfill_id"] for x in c], [1, 2, 3])
        self.assertIn("14,000 engineers", c[0]["signal"])
        self.assertTrue(monitor._is_mine(c[1], "Cursor"))
        self.assertFalse(monitor._is_mine(c[0], "Cursor"))

    def test_an_item_naming_both_sides_goes_to_the_competitor_check(self):
        both = [_item(9, "2026-10-19", "Replit makes Cognition's Devin its default over Cursor")]
        self.assertEqual(monitor._backfill_candidates(both, self.META)[0]["about"], "competitor")

    def test_a_product_name_counts_as_the_company_and_only_as_a_whole_word(self):
        self.assertTrue(monitor._mentions("Claude Code used in a threat campaign", "Anthropic"))
        self.assertTrue(monitor._mentions("Devin Red Teaming goes GA", "Cognition"))
        self.assertFalse(monitor._mentions("Claudette opens a bakery", "Anthropic"))
        self.assertFalse(monitor._mentions("anything", None))

    def test_a_two_word_company_is_also_named_by_its_first_word(self):
        meta = {"competitor": "Slack", "my_company": "Microsoft Teams"}
        items = [_item(1, "2026-12-07", "ReLeak: three zero-click security chains disclosed in Microsoft 365 Copilot"),
                 _item(2, "2026-10-09", "Slack agent posted a user's bank details to a company channel"),
                 _item(3, "2026-12-07", "Salesforce's top 10 AI agent deals hit a $1.6 billion run-rate")]
        self.assertEqual([c["about"] for c in monitor._backfill_candidates(items, meta)], ["my_company", "competitor", "competitor"])
        self.assertFalse(monitor._mentions("AWS cuts prices", "AWS"[:0] or None))


class OnTheWritePath(_Live):
    def setUp(self):
        super().setUp()
        meta = dict(self.meta0)
        for k in ("unresolved_since", "unresolved_retries", "pending_candidates"):
            meta.pop(k, None)
        meta["last_checked"] = "2026-12-09T12:00:00"          # checked today: the ordinary window would start today
        with open(os.path.join(self.card, "meta.json"), "w") as f:
            json.dump(meta, f)

    def test_a_backfill_check_sends_the_items_once_with_no_screen_and_no_search(self):
        seen = {}

        def comp_arm(slug, meta, since, substantial, claims, result, sig_block=""):
            seen["comp"] = [c["backfill_id"] for c in substantial]
            seen["since"] = since
            result["cost"]["materiality"] = 0.4
            return [], {"kept": [], "cut": [], "results": []}, []

        def own_arm(slug, meta, since, my_substantial, claims):
            seen["own"] = [c["backfill_id"] for c in my_substantial]
            seen["my_since"] = since
            return {"grounded": [], "cost": 0.1, "emitted": 0, "schema_rejected": [], "ungrounded": 0,
                    "grounding": {"kept": [], "failed": [], "cut": [], "results": []}}

        with mock.patch.object(config, "BACKFILL_RECORD", DAY), mock.patch.object(selfserve, "read_data", _store()), \
             mock.patch.object(monitor, "_sensor_screen", side_effect=AssertionError("no sensors screen on a backfill check")), \
             mock.patch.object(monitor, "_run_triage", side_effect=AssertionError("no search on a backfill check")), \
             mock.patch.object(monitor, "_competitor_arm", comp_arm), mock.patch.object(monitor, "_my_company_facts", own_arm), \
             mock.patch.object(monitor, "propagate", side_effect=AssertionError("nothing grounded, nothing to write")), \
             mock.patch("scout.audience.refresh", self.audience_fake([])):
            res = monitor.check(SLUG, write=True)
            meta = _load(os.path.join(self.card, "meta.json"))
            again = monitor._backfill_items(SLUG, meta)
        self.assert_no_failed(res)
        rows = self.rows(res)
        self.assertEqual(rows["sensors"]["status"], "skipped")
        self.assertEqual(rows["triage"]["status"], "skipped")
        self.assertIn(f"3 top-priority item(s) from the {DAY} record stand in, 1 own-side; no search; 0 left", rows["triage"]["detail"])
        self.assertEqual((seen["comp"], seen["own"]), ([1, 3], [2]))
        self.assertEqual(seen["since"], "2026-10-13", "the window reaches back to the oldest item")
        self.assertLessEqual(seen["my_since"], "2026-10-13")
        self.assertEqual(res["backfill"], {"record": DAY, "sent": 3, "left": 0})
        self.assertEqual(meta["backfill_done"], {DAY: [1, 2, 3]})
        self.assertEqual(again, ([], 0), "the next run takes none of them again")
        # the own-side item that did not ground gets the card's ordinary second attempt, not a re-send
        self.assertEqual([c["backfill_id"] for c in meta["pending_candidates"]["my_company"]], [2])

    def test_an_ordinary_check_is_untouched(self):
        calls = []
        with mock.patch.object(config, "BACKFILL_RECORD", ""), mock.patch.object(selfserve, "read_data", _store(calls=calls)), \
             mock.patch.object(monitor, "_run_triage", lambda *a, **k: _quiet()), \
             mock.patch.object(monitor, "_competitor_arm", side_effect=AssertionError("must not run")), \
             mock.patch.object(monitor, "_my_company_facts", side_effect=AssertionError("must not run")), \
             mock.patch.object(monitor, "propagate", side_effect=AssertionError("must not run")), \
             mock.patch("scout.audience.refresh", self.audience_fake([])):
            res = monitor.check(SLUG, write=True)
        self.assertIsNone(res["backfill"])
        self.assertNotIn("backfill_done", _load(os.path.join(self.card, "meta.json")))
        self.assertFalse([p for p in calls if "_backfill" in p])


async def _quiet():
    return {"text": json.dumps({"has_candidates": False, "candidates": []}), "cost_usd": 0.1}


class TheWorkflow(unittest.TestCase):
    def test_the_run_takes_the_record_from_a_dispatch_input_and_is_empty_by_default(self):
        with open(os.path.join(config.APP_ROOT, "..", ".github", "workflows", "monitor.yml")) as f:
            text = f.read()
        self.assertIn("SCOUT_MONITOR_BACKFILL: ${{ inputs.backfill }}", text)
        self.assertEqual(config.BACKFILL_RECORD, "")

    def test_the_inputs_stay_under_the_dispatch_limit(self):
        import re
        with open(os.path.join(config.APP_ROOT, "..", ".github", "workflows", "monitor.yml")) as f:
            text = f.read()
        block = text.split("workflow_dispatch:", 1)[1].split("\njobs:", 1)[0].split("\npermissions:", 1)[0].split("\nconcurrency:", 1)[0]
        names = re.findall(r"^      ([a-z_]+):\s*$", block, re.M)
        self.assertIn("backfill", names)
        self.assertLessEqual(len(names), 25, names)


if __name__ == "__main__":
    unittest.main()
