"""The backfill (2026-12-09): a window opened to October 5 must be searched and fact-checked whole.

Two things a wide window needs that a daily one does not, pinned with no network, no model, no spend:

  1. the reserved searches name each MONTH the window covers (naming only the last three days would
     leave the rest of two months to chance); a short window still names its days
  2. a fact check handed more candidates than one call can ground runs in batches, and the batches
     add up to exactly what one call would have returned
"""
import unittest
from datetime import datetime
from unittest import mock

from scout import config, monitor

NOW = datetime(2026, 12, 9, 10)
META = {"competitor": "OpenAI", "my_company": "Anthropic", "focus": "enterprise coding/developers"}
GENERAL = {"competitor": "Slack", "my_company": "Microsoft Teams", "focus": "General"}


class LongWindow(unittest.TestCase):
    def test_a_short_window_has_no_months(self):
        for since in ("2026-12-08", "2026-12-01", "2026-11-29", None, "soon"):
            self.assertEqual(monitor._window_months(since, NOW), [], since)
        self.assertEqual(monitor._window_phrase("2026-12-08", NOW), "December 8 9 2026")

    def test_a_long_window_names_its_months(self):
        self.assertEqual(monitor._window_months("2026-10-05", NOW), ["October 2026", "November 2026", "December 2026"])
        self.assertEqual(monitor._window_phrase("2026-10-05", NOW), "October November December 2026")
        self.assertEqual(monitor._window_months("2026-11-20", NOW), ["November 2026", "December 2026"])

    def test_at_most_the_latest_three_months(self):
        self.assertEqual(monitor._window_months("2026-06-01", NOW), ["October 2026", "November 2026", "December 2026"])

    def test_a_year_boundary_is_spelled_out(self):
        jan = datetime(2027, 1, 15, 10)
        self.assertEqual(monitor._window_months("2026-11-20", jan), ["November 2026", "December 2026", "January 2027"])
        self.assertEqual(monitor._window_phrase("2026-11-20", jan), "November December 2026 January 2027")

    def test_one_search_per_company_per_month(self):
        self.assertEqual(monitor._day_queries(META, "2026-10-05", "2026-10-05", NOW),
                         ["OpenAI news October 2026", "OpenAI news November 2026", "OpenAI news December 2026",
                          "Anthropic news October 2026", "Anthropic news November 2026", "Anthropic news December 2026"])
        self.assertEqual(monitor._day_queries(GENERAL, "2026-12-08", None, NOW),
                         ["Slack news December 8 9 2026", "Microsoft Teams news December 8 9 2026"])

    def test_the_reserved_focus_searches_name_the_months_too(self):
        qs = monitor._focus_queries(META, NOW, "2026-10-05")
        self.assertEqual(qs[0], "OpenAI enterprise coding developers October November December 2026")
        self.assertTrue(all(q.endswith("October November December 2026") for q in qs))
        self.assertTrue(monitor._focus_queries(META, NOW, "2026-12-08")[0].endswith("December 8 9 2026"))

    def test_the_month_searches_fit_inside_the_wide_window_budget(self):
        searches, turns, _budget, _focus = monitor._triage_budget("2026-10-05", NOW.isoformat(), focused=True)
        reserved = len(monitor._day_queries(META, "2026-10-05", "2026-10-05", NOW)) + len(monitor._focus_queries(META, NOW, "2026-10-05"))
        self.assertLessEqual(reserved, searches)
        self.assertGreater(turns, searches)


class ProductSearchForAGeneralCard(unittest.TestCase):
    """12/9: the backfill landed nothing new on Google for Perplexity vs Google. Its searches were
    "Google news October 2026" and the like, too broad for a card about AI search, and a general
    card has no focus searches to aim them. A general card now also names the competitor's product."""
    PPLX = {"competitor": "Google", "my_company": "Perplexity", "focus": None}

    def test_a_daily_window_adds_one_search_for_the_product(self):
        self.assertEqual(monitor._day_queries(self.PPLX, "2026-12-08", "2026-12-08", NOW),
                         ["Google news December 8 9 2026", "Perplexity news December 8 9 2026", "Gemini news December 8 9 2026"])

    def test_a_long_window_adds_one_per_month(self):
        qs = monitor._day_queries(self.PPLX, "2026-10-05", "2026-10-05", NOW)
        self.assertEqual(qs[-3:], ["Gemini news October 2026", "Gemini news November 2026", "Gemini news December 2026"])
        self.assertEqual(len(qs), 9)
        searches, _turns, _budget, _focus = monitor._triage_budget("2026-10-05", NOW.isoformat(), focused=False)
        self.assertLessEqual(len(qs), searches)

    def test_the_daily_reserved_searches_still_leave_the_model_its_own(self):
        self.assertLess(len(monitor._day_queries(self.PPLX, "2026-12-08", "2026-12-08", NOW)), config.TRIAGE_MAX_SEARCHES)

    def test_a_general_card_with_no_known_product_is_unchanged(self):
        self.assertEqual(monitor._day_queries(GENERAL, "2026-12-08", None, NOW),
                         ["Slack news December 8 9 2026", "Microsoft Teams news December 8 9 2026"])
        self.assertEqual(len(monitor._day_queries({"competitor": "Superman", "my_company": "Batman"}, "2026-12-08", None, NOW)), 2)

    def test_a_focused_card_is_unchanged(self):
        self.assertEqual(monitor._day_queries(META, "2026-12-08", "2026-12-08", NOW),
                         ["OpenAI news December 8 9 2026", "Anthropic news December 8 9 2026"])


def _fact(i):
    return {"id": f"c_{i}", "subject_key": f"k | {i}"}, {"severity": "act"}


class FactCheckBatches(unittest.TestCase):
    def _arm(self, calls, dup_every=None):
        def _one(slug, meta, since, group, claims, result, sig_block=""):
            calls.append([c["n"] for c in group])
            result["cost"]["materiality"] = 0.5
            result["materiality_emitted"] = len(group)
            result["materiality_schema_rejected"] = [f"bad {group[0]['n']}"]
            result.setdefault("search", {})["materiality"] = {"mode": "extended", "total": 2, "asked": 2, "rewritten": 0, "other": 0}
            pairs = [_fact(c["n"]) for c in group]
            if dup_every is not None:
                pairs.append(_fact(dup_every))
            return pairs, {"kept": [p[0] for p in pairs], "cut": [], "results": [{"n": len(group)}]}, [{"signal": f"no {group[0]['n']}"}]
        return _one

    def test_an_ordinary_morning_is_one_call_exactly_as_before(self):
        calls, result = [], {"cost": {}}
        with mock.patch.object(monitor, "_competitor_arm_one", self._arm(calls)):
            pairs, grounded, imm = monitor._competitor_arm("s", {}, "2026-12-08", [{"n": i} for i in range(6)], [], result)
        self.assertEqual(calls, [[0, 1, 2, 3, 4, 5]])
        self.assertEqual(len(pairs), 6)
        self.assertEqual(result["cost"]["materiality"], 0.5)

    def test_a_wide_haul_runs_in_batches_that_add_up(self):
        calls, result = [], {"cost": {}}
        with mock.patch.object(monitor, "_competitor_arm_one", self._arm(calls, dup_every=0)):
            pairs, grounded, imm = monitor._competitor_arm("s", {}, "2026-10-05", [{"n": i} for i in range(14)], [], result)
        self.assertEqual([len(c) for c in calls], [6, 6, 2])
        self.assertEqual([p[0]["id"] for p in pairs], [f"c_{i}" for i in range(14)], "every fact once, in order")
        self.assertEqual(result["cost"]["materiality"], 1.5)
        self.assertEqual(result["materiality_emitted"], 14)
        self.assertEqual(len(result["materiality_schema_rejected"]), 3)
        self.assertEqual(len(grounded["results"]), 3)
        self.assertEqual(len(imm), 3)
        self.assertEqual(result["search"]["materiality"]["total"], 6)

    def test_a_batch_that_dies_raises_with_the_spend_so_far_kept(self):
        n = {"calls": 0}

        def _one(slug, meta, since, group, claims, result, sig_block=""):
            n["calls"] += 1
            if n["calls"] == 2:
                raise RuntimeError("budget")
            result["cost"]["materiality"] = 0.5
            return [_fact(group[0]["n"])], {"kept": [], "cut": [], "results": []}, []
        result = {"cost": {}}
        with mock.patch.object(monitor, "_competitor_arm_one", _one), self.assertRaises(RuntimeError):
            monitor._competitor_arm("s", {}, "2026-10-05", [{"n": i} for i in range(14)], [], result)
        self.assertEqual(result["cost"]["materiality"], 0.5)

    def test_the_own_company_check_batches_the_same_way(self):
        calls = []

        def _one(slug, meta, since, group, claims):
            calls.append(len(group))
            return {"grounded": [_fact(c["n"]) for c in group], "cost": 0.3, "emitted": len(group), "search": None,
                    "schema_rejected": [], "ungrounded": 1, "grounding": {"kept": [1], "failed": [], "cut": [], "results": []}}
        with mock.patch.object(monitor, "_my_company_facts_one", _one):
            out = monitor._my_company_facts("s", {}, "2026-10-05", [{"n": i} for i in range(9)], [])
            small = monitor._my_company_facts("s", {}, "2026-12-08", [{"n": i} for i in range(3)], [])
        self.assertEqual(calls, [6, 3, 3])
        self.assertEqual((len(out["grounded"]), out["cost"], out["emitted"], out["ungrounded"]), (9, 0.6, 9, 2))
        self.assertEqual(len(out["grounding"]["kept"]), 2)
        self.assertEqual(len(small["grounded"]), 3)

    def test_an_own_company_batch_that_dies_carries_the_spend(self):
        n = {"calls": 0}

        def _one(slug, meta, since, group, claims):
            n["calls"] += 1
            if n["calls"] == 2:
                e = RuntimeError("budget"); e.scout_cost_usd = 0.2
                raise e
            return {"grounded": [], "cost": 0.3, "emitted": 0, "search": None, "schema_rejected": [], "ungrounded": 0, "grounding": {}}
        with mock.patch.object(monitor, "_my_company_facts_one", _one):
            with self.assertRaises(RuntimeError) as cm:
                monitor._my_company_facts("s", {}, "2026-10-05", [{"n": i} for i in range(9)], [])
        self.assertEqual(cm.exception.scout_cost_usd, 0.5)

    def test_the_batch_size_is_a_setting_and_zero_means_one_call(self):
        with mock.patch.object(config, "MATERIALITY_BATCH", 0):
            self.assertEqual(len(monitor._batches(list(range(40)))), 1)
        self.assertEqual([len(b) for b in monitor._batches(list(range(13)))], [6, 6, 1])


if __name__ == "__main__":
    unittest.main()
