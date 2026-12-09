"""Card freshness (2026-12-09). Uroš: "whats the point of all this if its not getting updated".

From 10/5 to 12/8 the morning run kept finding and verifying, and almost stopped rewriting what a
rep reads: the home card's angle, plays and objections stood still for 66 days. Five code changes,
each pinned here. No network, no model, no spend.

  1. the searches name the window's DAYS again (the reserved focus searches and one per company)
  2. a buyer's lead the judge keeps rejecting is parked, not redrafted every morning
  3. a card whose selling layer stands still gets a line in the FYI
  4. the grace window rides the fact check's request when the private pack carries its block
  5. the catch-up sends stored watch-graded facts to card writing once
"""
import asyncio
import json
import os
import unittest
from datetime import datetime
from unittest import mock

from scout import audience, config, lifecycle, monitor

META = {"competitor": "OpenAI", "my_company": "Anthropic", "focus": "enterprise coding/developers"}
GENERAL = {"competitor": "Slack", "my_company": "Microsoft Teams", "focus": "General"}


class DayPhrase(unittest.TestCase):
    def test_a_daily_window_names_yesterday_and_today(self):
        self.assertEqual(monitor._day_phrase("2026-12-08", datetime(2026, 12, 9, 4)), "December 8 9 2026")

    def test_month_and_year_boundaries_are_spelled_out(self):
        self.assertEqual(monitor._day_phrase("2026-11-30", datetime(2026, 12, 1, 4)), "November 30 December 1 2026")
        self.assertEqual(monitor._day_phrase("2026-12-31", datetime(2027, 1, 1, 4)), "December 31 2026 January 1 2027")

    def test_a_long_window_names_its_last_three_days(self):
        self.assertEqual(monitor._day_phrase("2026-11-01", datetime(2026, 12, 9, 4)), "December 7 8 9 2026")

    def test_no_usable_start_reads_as_yesterday_and_today(self):
        self.assertEqual(monitor._day_phrase(None, datetime(2026, 12, 9, 4)), "December 8 9 2026")
        self.assertEqual(monitor._day_phrase("2027-01-01", datetime(2026, 12, 9, 4)), "December 9 2026")


class DaySearches(unittest.TestCase):
    NOW = datetime(2026, 12, 9, 4)

    def test_one_search_per_company_names_the_days(self):
        self.assertEqual(monitor._day_queries(META, "2026-12-08", "2026-12-08", self.NOW),
                         ["OpenAI news December 8 9 2026", "Anthropic news December 8 9 2026"])

    def test_a_general_card_gets_them_too_and_they_grade_corporate(self):
        qs = monitor._day_queries(GENERAL, "2026-12-08", None, self.NOW)
        self.assertEqual(qs, ["Slack news December 8 9 2026", "Microsoft Teams news December 8 9 2026"])
        names = ["OpenAI", "Anthropic"]
        terms = lifecycle.focus_terms(META["focus"], names)
        for q in monitor._day_queries(META, "2026-12-08", None, self.NOW):
            self.assertEqual(lifecycle.search_scope(q, terms, names), "corporate", q)

    def test_the_own_side_uses_its_own_cutoff(self):
        qs = monitor._day_queries(META, "2026-11-20", "2026-12-08", self.NOW)      # a held competitor window
        # the competitor's held window is long, so it names its months; our side names its own days
        self.assertEqual(qs, ["OpenAI news November 2026", "OpenAI news December 2026", "Anthropic news December 8 9 2026"])

    def test_every_reserved_focus_search_names_the_days_and_still_grades_focus(self):
        qs = monitor._focus_queries(META, self.NOW, "2026-12-08")
        self.assertEqual(len(qs), 3)
        names = ["OpenAI", "Anthropic"]
        terms = lifecycle.focus_terms(META["focus"], names)
        for q in qs:
            self.assertTrue(q.endswith("December 8 9 2026"), q)
            self.assertEqual(lifecycle.search_scope(q, terms, names), "focus", q)

    def test_the_switch_turns_the_company_searches_off(self):
        with mock.patch.object(config, "TRIAGE_DAY_SEARCHES", False):
            self.assertEqual(monitor._day_queries(META, "2026-12-08"), [])

    def _request(self, meta, **kw):
        seen = {}

        async def fake_drive(prompt, options, role):
            seen["prompt"] = prompt
            return {"text": "{}", "cost_usd": 0.0, "tool_uses": []}
        with mock.patch.object(monitor, "_drive", fake_drive):
            asyncio.run(monitor._run_triage(meta, "2026-12-08", [], my_since="2026-12-08", **kw))
        return seen["prompt"]

    def test_the_request_lists_them_with_todays_date(self):
        for meta in (META, GENERAL):
            prompt = self._request(meta)
            self.assertIn("DAY SEARCHES", prompt)
            for i, q in enumerate(monitor._day_queries(meta, "2026-12-08", "2026-12-08"), 1):
                self.assertIn(f"{i}. {q}", prompt)
            self.assertIn(f"TODAY: {datetime.now().date().isoformat()}.", prompt)

    def test_the_forced_second_pass_and_the_switch_list_none(self):
        self.assertNotIn("DAY SEARCHES", self._request(META, focus_queries=[], day_queries=[]))
        with mock.patch.object(config, "TRIAGE_DAY_SEARCHES", False):
            prompt = self._request(META)
        self.assertNotIn("DAY SEARCHES", prompt)
        self.assertNotIn("TODAY:", prompt)

    def test_the_step_counts_the_ones_that_ran(self):
        qs = monitor._day_queries(META, "2026-12-08", None, self.NOW)
        call = {"tool_uses": [{"name": "WebSearch", "input": {"query": qs[0].upper()}},
                              {"name": "WebSearch", "input": {"query": "OpenAI funding"}}]}
        self.assertEqual(monitor._day_searches_ran(call, qs), 1)


def _claim(id_, section, sk, **kw):
    return {"id": id_, "section": section, "subject_key": sk, "claim": f"**{sk}** text.", "claim_type": "interpretation",
            "status": "active", "order": kw.pop("order", 0), **kw}


class AudienceAttempts(unittest.TestCase):
    """A lead the judge rejects AUDIENCE_MAX_ATTEMPTS times for the same brief lead and the same
    anchor fact is parked: three cards redrafted one for five weeks (40 rejections, $9.28)."""

    def setUp(self):
        self.fact = {"id": "f1", "section": "tracked_facts", "subject_key": "ramp | adoption", "claim": "A fact.",
                     "claim_type": "fact", "status": "active", "source_url": "https://example.com/a"}
        self.fact2 = dict(self.fact, id="f2", subject_key="ramp | adoption | q4")
        self.lead = _claim("L1", "executive_summary", "lead | general", derived_from="f1")
        self.plays = [_claim("p1", "battlecard", "play | one", zone="where_we_win", persona="economic_buyer", derived_from="f1", order=0),
                      _claim("p2", "battlecard", "play | two", zone="where_we_win", persona="economic_buyer", derived_from="f1", order=1)]
        self.claims = [self.fact, self.fact2, self.lead] + self.plays
        self.patches = [mock.patch.object(audience.judgment, "optional", lambda name, subs=None: "text"),
                        mock.patch.object(audience.judgment, "render", lambda t, subs=None: t),
                        mock.patch.object(config, "AUDIENCE_MIN_PLAYS", 2),
                        mock.patch.object(config, "AUDIENCE_MAX_ATTEMPTS", 2)]
        for p in self.patches:
            p.start()
        self.authored = 0

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()

    def _run(self, meta, verdict="reject", judged_by="judge", claims=None):
        def author(meta_, ops, facts, claims_, **k):
            self.authored += 1
            return {"ops": [dict(o, claim="**Lead.** Body.") for o in ops], "cost_usd": 0.1}

        def judge(meta_, facts, claims_, indexed, **k):
            return {"verdicts": {i: {"verdict": verdict, "reason": "the price claim has no source", "judged_by": judged_by}
                                 for i, _ in indexed}, "cost_usd": 0.1}
        return audience.refresh("slug", meta, claims or self.claims, "2026-12-09", write=True, author=author,
                                floor=lambda op, s, a: [], judge=judge,
                                apply=lambda claims_, ops, facts, slug, today: {"claims": claims_, "applied": [{"subject_key": o["subject_key"], "operation": "add"} for o in ops]},
                                log=lambda *a, **k: None)

    def test_two_rejections_park_the_lead_and_the_third_morning_drafts_nothing(self):
        meta = {}
        first = self._run(meta)
        self.assertEqual(first["parked_now"], [])
        second = self._run(meta)
        self.assertEqual([p["persona"] for p in second["parked_now"]], ["economic_buyer"])
        self.assertIn("price claim", second["parked_now"][0]["reason"])
        third = self._run(meta)
        self.assertEqual(self.authored, 2, "a parked lead is not drafted again")
        self.assertEqual(third["cost_usd"], 0.0)
        self.assertEqual(third["parked"], ["economic_buyer"])
        self.assertEqual(third["parked_now"], [], "said once, on the morning it parks")

    def test_a_new_strongest_play_is_a_new_draft(self):
        meta = {}
        self._run(meta); self._run(meta)
        moved = [self.fact, self.fact2, self.lead, dict(self.plays[0], derived_from="f2"), self.plays[1]]
        out = self._run(meta, claims=moved)
        self.assertEqual(self.authored, 3)
        self.assertEqual(out["parked"], [])

    def test_a_new_brief_lead_clears_the_old_counts(self):
        meta = {}
        self._run(meta); self._run(meta)
        new_lead = dict(self.lead, id="L2")
        self._run(meta, claims=[self.fact, self.fact2, new_lead] + self.plays)
        self.assertEqual(self.authored, 3)
        self.assertTrue(all("L2" in k for k in meta["audience_attempts"]), meta["audience_attempts"])

    def test_a_judge_outage_is_not_a_rejection(self):
        meta = {}
        self._run(meta, verdict="judge_unavailable")
        self._run(meta, verdict="confirm", judged_by="fallback:sonnet")
        self.assertNotIn("audience_attempts", meta)
        self.assertEqual(self.authored, 2)

    def test_a_confirmed_lead_clears_its_count(self):
        meta = {}
        self._run(meta)
        self.assertEqual(len(meta["audience_attempts"]), 1)
        out = self._run(meta, verdict="confirm")
        self.assertEqual(len(out["applied"]), 1)
        self.assertNotIn("audience_attempts", meta)

    def test_zero_never_parks(self):
        meta = {}
        with mock.patch.object(config, "AUDIENCE_MAX_ATTEMPTS", 0):
            for _ in range(4):
                out = self._run(meta)
        self.assertEqual(self.authored, 4)
        self.assertEqual(out["parked"], [])


class SellingLayer(unittest.TestCase):
    CLAIMS = [{"section": "battlecard", "status": "active", "updated_on": "2026-10-03"},
              {"section": "executive_summary", "status": "active", "updated_on": "2026-10-04T11:02:00"},
              {"section": "objection_handling", "status": "retired", "updated_on": "2026-12-01"},
              {"section": "recent_moves", "status": "active", "updated_on": "2026-12-08"},      # a fact section
              {"section": "tracked_facts", "status": "active"}]

    def test_the_age_reads_the_selling_sections_only(self):
        self.assertEqual(monitor.selling_layer_age(self.CLAIMS, "2026-12-09"), ("2026-10-04", 66))
        self.assertEqual(monitor.selling_layer_age([{"section": "snapshot", "updated_on": "2026-12-01"}], "2026-12-09"), (None, None))

    def test_the_line_is_said_at_the_limit_and_then_on_mondays(self):
        from datetime import date, timedelta
        claims = [{"section": "battlecard", "status": "active", "updated_on": "2026-11-01"}]      # a Sunday
        said = [d for d in range(1, 40)
                if monitor.selling_stale_note(claims, (date(2026, 11, 1) + timedelta(days=d)).isoformat())]
        self.assertEqual(said, [14, 15, 22, 29, 36])       # the day it reaches the limit, then each Monday
        note = monitor.selling_stale_note(self.CLAIMS[:2], "2026-10-18")
        self.assertEqual(note, "no change to the angle, plays or objections in 14 days (last on 2026-10-04)")
        self.assertIsNone(monitor.selling_stale_note(self.CLAIMS[:2], "2026-12-09"))       # a Wednesday, day 66
        self.assertIn("in 71 days", monitor.selling_stale_note(self.CLAIMS[:2], "2026-12-14"))   # the next Monday

    def test_off_and_untouched_cards_say_nothing(self):
        with mock.patch.object(config, "SELLING_STALE_DAYS", 0):
            self.assertIsNone(monitor.selling_stale_note(self.CLAIMS[:2], "2026-10-18"))
        self.assertIsNone(monitor.selling_stale_note([{"section": "battlecard", "status": "active"}], "2026-12-09"))


class GraceNote(unittest.TestCase):
    def test_absent_block_changes_nothing(self):
        with mock.patch.object(monitor.judgment, "optional", lambda name, subs=None: None):
            self.assertEqual(monitor._grace_note("2026-12-08"), "")

    def test_the_block_gets_the_window_start_and_rides_the_fact_checks_request(self):
        seen = {}

        def optional(name, subs=None):
            if name == "monitor._GRACE_NOTE":
                seen.update(subs or {})
                return f"GRACE {subs['grace_since']}"
            return None
        with mock.patch.object(monitor.judgment, "optional", optional):
            self.assertEqual(monitor._grace_note("2026-12-08"), "\n\nGRACE 2026-11-17")
            self.assertEqual(seen, {"grace_since": "2026-11-17", "since": "2026-12-08", "grace_days": "21"})
            with mock.patch.object(config, "MATERIALITY_GRACE_DAYS", 0):
                self.assertEqual(monitor._grace_note("2026-12-08"), "")
            got = {}

            async def fake_drive(prompt, options, role):
                got["prompt"] = prompt
                return {"text": json.dumps({"material": [], "immaterial": []}), "cost_usd": 0.0}
            with mock.patch.object(monitor, "_drive", fake_drive):
                try:
                    asyncio.run(monitor._run_materiality(GENERAL, "2026-12-08", [], []))
                except Exception:
                    pass
            self.assertIn("Changes SINCE 2026-12-08.\n\nGRACE 2026-11-17", got["prompt"])

    def test_the_shipped_window_is_21_days(self):
        self.assertEqual(config.MATERIALITY_GRACE_DAYS, 21)          # his number, 2026-12-09


class CatchUpPairs(unittest.TestCase):
    def setUp(self):
        self.claims = [
            {"id": "f1", "subject_key": "anthropic | barclays", "claim_type": "fact", "status": "active", "source_url": "https://a"},
            {"id": "f2", "subject_key": "openai | dots", "claim_type": "fact", "status": "active", "source_url": "https://b"},
            {"id": "f3", "subject_key": "openai | gone", "claim_type": "fact", "status": "retired", "source_url": "https://c"},
            {"id": "i1", "subject_key": "play | one", "claim_type": "interpretation", "status": "active"}]
        self.feed = [
            {"date": "2026-10-01", "subject_key": "anthropic | barclays", "severity": "watch", "so_what": "old", "fingerprint": "f_0", "headline": "before the window"},
            {"date": "2026-10-04", "subject_key": "anthropic | barclays", "severity": "watch", "so_what": "Use Barclays.", "fingerprint": "f_1", "headline": "Barclays commits"},
            {"date": "2026-10-06", "subject_key": "openai | dots", "severity": "watch", "so_what": "Ask who signs off.", "fingerprint": "f_2", "headline": "Dots v1"},
            {"date": "2026-10-20", "subject_key": "openai | dots", "severity": "watch", "so_what": "Ask again.", "fingerprint": "f_3", "headline": "Dots v2"},
            {"date": "2026-10-07", "subject_key": "openai | gone", "severity": "watch", "so_what": "x", "fingerprint": "f_4", "headline": "retired fact"},
            {"date": "2026-10-08", "subject_key": "audience-lead", "severity": "watch", "so_what": "x", "fingerprint": "f_5", "headline": "a lead"},
            {"date": "2026-10-09", "subject_key": "anthropic | barclays", "severity": "act", "so_what": "x", "fingerprint": "f_6", "headline": "already written"}]

    def _pairs(self, meta=None, since="2026-10-04", limit=12):
        with mock.patch.object(monitor, "_feed_rows", lambda slug: self.feed), \
             mock.patch.object(config, "CATCHUP_SINCE", since), mock.patch.object(config, "CATCHUP_MAX_FACTS", limit):
            return monitor._catchup_pairs("slug", meta or {}, self.claims)

    def test_an_ordinary_run_catches_up_nothing(self):
        self.assertEqual(self._pairs(since=""), [])

    def test_watch_facts_since_the_day_still_on_the_card_one_pair_per_fact_newest_row(self):
        pairs = self._pairs()
        self.assertEqual([(p["fact"]["id"], p["fingerprint"]) for p in pairs], [("f1", "f_1"), ("f2", "f_3")])
        self.assertTrue(all(p["alert"]["severity"] == "act" for p in pairs))
        self.assertEqual(self.feed[1]["severity"], "watch", "the stored row is not mutated")

    def test_a_fact_already_sent_is_not_sent_again(self):
        self.assertEqual([p["fact"]["id"] for p in self._pairs({"catchup_done": ["f_1", "f_3"]})], [])
        # the newest row sent settles the fact: an older row on the same subject does not come back
        self.assertEqual([p["fingerprint"] for p in self._pairs({"catchup_done": ["f_3"]})], ["f_1"])
        newer = self.feed + [{"date": "2026-12-01", "subject_key": "openai | dots", "severity": "watch", "so_what": "New.",
                              "fingerprint": "f_9", "headline": "Dots v3"}]
        with mock.patch.object(monitor, "_feed_rows", lambda slug: newer), mock.patch.object(config, "CATCHUP_SINCE", "2026-10-04"):
            self.assertEqual([p["fingerprint"] for p in monitor._catchup_pairs("s", {"catchup_done": ["f_1", "f_3"]}, self.claims)], ["f_9"])

    def test_the_cap_bounds_one_card_in_one_run(self):
        self.assertEqual(len(self._pairs(limit=1)), 1)

    def test_feed_rows_sit_under_the_facts_key_for_the_facts_that_changed_the_card(self):
        pairs = self._pairs()
        confirmed = [{"operation": "revise", "subject_key": "play | one", "derived_from": "f1"},
                     {"operation": "add", "subject_key": "play | two", "derived_from": "f2"}]
        rows = monitor._catchup_feed_alerts(pairs, confirmed, [{"subject_key": "play | one", "operation": "revise"}])
        self.assertEqual([(r["subject_key"], r["severity"], r["headline"]) for r in rows],
                         [("anthropic | barclays", "act", "Barclays commits")])
        self.assertEqual(set(rows[0]), {"date", "detected_at", "subject_key", "old_value", "new_value", "headline",
                                        "so_what", "severity", "source_url", "fingerprint"})
        self.assertEqual(monitor._catchup_feed_alerts(pairs, confirmed, []), [], "nothing applied, nothing said")


if __name__ == "__main__":
    unittest.main()
