"""The play ranking (2026-12-09): the first screen follows the plays that move deals.

Before: the top three plays were the first three by stored order, so a new play landed at the bottom
and never surfaced, and "Today's angle" was a separate claim that only moved when a contest was won.
Now the judge ranks a card's plays on the morning one changes; the three strongest are the top plays
and the strongest leads the briefing, or a warning does when the judge names one.

Pinned here with no network, no model and no spend:

  1. when a card is due for a ranking, and when it is not
  2. a verdict is validated against the card: only plays on the card count
  3. the page: the strongest play leads, the list holds the plays after it, a warning can lead
  4. a card with no ranking renders exactly as before
  5. the run step writes meta alone, says what moved, and never fails the run
"""
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from scout import config, monitor, page, plays, store


def _play(sk, title, zone="where_we_win", order=0, persona=None, cid=None):
    c = {"id": cid or "c_" + sk.replace(" ", "_"), "subject_key": sk, "section": "battlecard", "zone": zone, "order": order,
         "as_of": "2026-12-01", "source_url": "https://example.com/" + sk.replace(" ", "-"),
         "claim": f"**{title}.** Why it wins a deal. **Soundbite:** \"Say {title}.\""}
    if persona:
        c["persona"] = persona
    return c


CLAIMS = [
    _play("win | old-a", "Old play A", order=0),
    _play("win | old-b", "Old play B", order=1),
    _play("win | old-c", "Old play C", order=2),
    _play("win | barclays", "Barclays is moving half its developers", order=14),
    _play("they | distribution", "Their distribution is the threat", zone="where_they_win", order=3),
    {"id": "c_exec", "subject_key": "exec | lead", "section": "executive_summary", "order": 0, "as_of": "2026-08-24",
     "claim": "**The August angle.** Old opener. **So what:** Old move."},
]
VERDICT = {"top": ["win | barclays", "win | old-b", "win | old-a"], "warning": None,
           "reasons": {"win | barclays": "a bank committing half its developers is this week's strongest proof"},
           "rationale": "the new reference outranks the standing plays"}


class Due(unittest.TestCase):
    def test_a_card_with_no_ranking_is_due(self):
        self.assertEqual(plays.due({}, CLAIMS, "2026-12-09", 14), "no ranking yet")

    def test_a_ranked_card_is_quiet_until_a_play_changes(self):
        rank, _ = plays.build(VERDICT, CLAIMS, None, "2026-12-09", "judge")
        meta = {"play_rank": rank}
        self.assertIsNone(plays.due(meta, CLAIMS, "2026-12-10", 14))
        rewritten = [dict(c) for c in CLAIMS]
        rewritten[1]["claim"] += " Now with a new number."
        self.assertEqual(plays.due(meta, rewritten, "2026-12-10", 14), "a play was added, rewritten or retired")
        self.assertEqual(plays.due(meta, CLAIMS + [_play("win | new", "A new play", order=15)], "2026-12-10", 14),
                         "a play was added, rewritten or retired")
        self.assertEqual(plays.due(meta, CLAIMS[1:], "2026-12-10", 14), "a play was added, rewritten or retired")

    def test_a_fact_changing_elsewhere_on_the_card_does_not_make_it_due(self):
        rank, _ = plays.build(VERDICT, CLAIMS, None, "2026-12-09", "judge")
        other = CLAIMS + [{"id": "c_f", "subject_key": "snap | x", "section": "snapshot", "claim": "A fact."}]
        self.assertIsNone(plays.due({"play_rank": rank}, other, "2026-12-10", 14))

    def test_an_old_ranking_is_refreshed(self):
        rank, _ = plays.build(VERDICT, CLAIMS, None, "2026-12-09", "judge")
        self.assertIsNone(plays.due({"play_rank": rank}, CLAIMS, "2026-12-22", 14))
        self.assertEqual(plays.due({"play_rank": rank}, CLAIMS, "2026-12-23", 14), "the ranking is 14 days old")

    def test_a_card_with_no_winning_play_is_never_due(self):
        self.assertIsNone(plays.due({}, [c for c in CLAIMS if c.get("zone") != "where_we_win"], "2026-12-09", 14))


class Build(unittest.TestCase):
    def test_the_first_ranking_puts_the_new_play_up_front(self):
        rank, change = plays.build(VERDICT, CLAIMS, None, "2026-12-09", "judge")
        self.assertEqual(rank["order"], ["win | barclays", "win | old-b", "win | old-a", "win | old-c"])
        self.assertEqual((rank["lead"], rank["lead_kind"], rank["lead_since"]), ("win | barclays", "play", "2026-12-09"))
        self.assertTrue(change["first"])
        self.assertEqual(change["entered"], ["win | barclays"])
        self.assertEqual(change["left"], ["win | old-c"])
        self.assertEqual([c["subject_key"] for c in plays.ranked_wins(CLAIMS, rank)][:3], VERDICT["top"])

    def test_keys_that_are_not_plays_on_the_card_are_ignored(self):
        v = {"top": ["win | invented", "they | distribution", "exec | lead", "win | old-c", "win | old-c"], "warning": "win | old-a"}
        rank, _ = plays.build(v, CLAIMS, None, "2026-12-09", "judge")
        self.assertEqual(rank["order"][0], "win | old-c")
        self.assertEqual(len(rank["order"]), len(set(rank["order"])))
        self.assertIsNone(rank["warning"], "a winning play cannot be the warning")

    def test_a_verdict_with_no_valid_play_is_refused(self):
        for v in ({}, {"top": []}, {"top": ["nope"]}, {"top": ["they | distribution"]}):
            with self.assertRaises(ValueError):
                plays.build(v, CLAIMS, None, "2026-12-09", "judge")

    def test_the_lead_keeps_its_date_while_it_stands_and_gets_a_new_one_when_it_changes(self):
        r1, _ = plays.build(VERDICT, CLAIMS, None, "2026-12-09", "judge")
        r2, ch2 = plays.build(VERDICT, CLAIMS, r1, "2026-12-12", "judge")
        self.assertEqual(r2["lead_since"], "2026-12-09")
        self.assertFalse(ch2["lead_changed"])
        self.assertEqual((ch2["entered"], ch2["left"]), ([], []))
        r3, ch3 = plays.build({"top": ["win | old-b", "win | barclays", "win | old-a"]}, CLAIMS, r2, "2026-12-15", "judge")
        self.assertEqual((r3["lead"], r3["lead_since"]), ("win | old-b", "2026-12-15"))
        self.assertTrue(ch3["lead_changed"])
        self.assertEqual(ch3["old_lead"], "win | barclays")

    def test_a_warning_leads_and_the_three_plays_stand_behind_it(self):
        v = dict(VERDICT, warning="they | distribution")
        rank, change = plays.build(v, CLAIMS, None, "2026-12-09", "judge")
        self.assertEqual((rank["lead"], rank["lead_kind"]), ("they | distribution", "warning"))
        lead, kind = plays.lead(CLAIMS, rank)
        self.assertEqual((lead["subject_key"], kind), ("they | distribution", "warning"))
        # the warning retires: the strongest play leads again without a new ranking
        lead, kind = plays.lead([c for c in CLAIMS if c["subject_key"] != "they | distribution"], rank)
        self.assertEqual((lead["subject_key"], kind), ("win | barclays", "play"))

    def test_a_play_written_after_the_ranking_follows_the_ranked_ones(self):
        rank, _ = plays.build(VERDICT, CLAIMS, None, "2026-12-09", "judge")
        later = CLAIMS + [_play("win | newer", "A newer play", order=1)]
        self.assertEqual([c["subject_key"] for c in plays.ranked_wins(later, rank)][-1], "win | newer")
        self.assertEqual(plays.changed_keys(later, rank), ["win | newer"])

    def test_headlines_for_the_report(self):
        self.assertEqual(plays.title_of(CLAIMS, "win | barclays"), "Barclays is moving half its developers")
        self.assertEqual(plays.title_of(CLAIMS, "missing"), "missing")


class ThePage(unittest.TestCase):
    def _brief(self, rank, persona=None):
        t1, t2 = page._RANK.set(rank), page._PERSONA.set(persona)
        try:
            return page._briefing([dict(c) for c in CLAIMS])
        finally:
            page._PERSONA.reset(t2); page._RANK.reset(t1)

    def test_without_a_ranking_the_first_screen_is_the_old_one(self):
        html = self._brief(None)
        self.assertIn("The August angle", html)
        self.assertIn("Top 3 plays", html)
        self.assertLess(html.index("Old play A"), html.index("Old play B"))
        self.assertNotIn("Barclays", html)
        self.assertIn("lead as of Aug 24", html)

    def test_with_a_ranking_the_strongest_play_leads_and_the_list_follows_it(self):
        rank, _ = plays.build(VERDICT, CLAIMS, None, "2026-12-09", "judge")
        html = self._brief(rank)
        self.assertNotIn("The August angle", html)
        angle, rest = html.split('id="brief2"')
        self.assertIn("PLAY 01 · STRONGEST TODAY", angle)
        self.assertIn("Barclays is moving half its developers", angle)
        self.assertIn("Plays 2 and 3", rest)
        self.assertIn("PLAY 02", rest); self.assertIn("PLAY 03", rest)
        self.assertNotIn("PLAY 01", rest)
        self.assertNotIn("Barclays", rest, "the lead is not repeated in the list")
        self.assertLess(rest.index("Old play B"), rest.index("Old play A"))
        self.assertNotIn("Old play C", html)
        self.assertIn("leads since Dec 9", html)

    def test_a_warning_leads_above_all_three_plays(self):
        rank, _ = plays.build(dict(VERDICT, warning="they | distribution"), CLAIMS, None, "2026-12-09", "judge")
        html = self._brief(rank)
        angle, rest = html.split('id="brief2"')
        self.assertIn("HEADS UP", angle)
        self.assertIn("Their distribution is the threat", angle)
        self.assertIn("Top 3 plays", rest)
        self.assertIn("PLAY 01", rest)
        self.assertIn("Barclays", rest)

    def test_a_malformed_ranking_never_breaks_the_page(self):
        for bad in ({"order": "x"}, {"order": []}, "nope", {"order": ["win | gone"], "warning": 7}):
            html = self._brief(page._rank_of({"play_rank": bad}))
            self.assertIn("Today's angle", html)

    def test_the_call_sheet_leads_with_the_same_play(self):
        rank, _ = plays.build(VERDICT, CLAIMS, None, "2026-12-09", "judge")
        t = page._RANK.set(rank)
        try:
            html = page.call_sheet_from_claims([dict(c) for c in CLAIMS], {"competitor": "OpenAI", "my_company": "Anthropic"})
        finally:
            page._RANK.reset(t)
        self.assertIn("Barclays is moving half its developers", html.split("Plays 2 and 3")[0])
        self.assertIn("PLAY 02", html)


class TheRunStep(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.slug = "a__vs__b__general"
        os.makedirs(os.path.join(self.tmp, self.slug))
        self.p = [mock.patch.object(store, "STORE_ROOT", self.tmp), mock.patch.object(config, "PLAY_RANK", True)]
        for p in self.p:
            p.start()
        store.write_claims(self.slug, [dict(c) for c in CLAIMS])
        store.save_meta(self.slug, {"competitor": "B", "my_company": "A", "slug": self.slug})

    def tearDown(self):
        for p in reversed(self.p):
            p.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _judge(self, verdict, seen=None):
        async def _fake(meta, claims, prior, today, system):
            if seen is not None:
                seen.append({"prior": prior, "today": today, "n": len(claims)})
            return {"text": "ranking:\n```json\n" + json.dumps(verdict) + "\n```", "cost_usd": 0.04}
        return _fake

    def test_off_by_default_so_nothing_reaches_a_model(self):
        with mock.patch.object(config, "PLAY_RANK", False), \
             mock.patch.object(monitor, "_run_play_rank", side_effect=AssertionError("must not run")):
            steps, res = [], {"last_checked": "2026-12-09T12:00:00", "cost": {}}
            monitor._rank_step(self.slug, steps, res)
        self.assertEqual(steps, [])
        self.assertNotIn("play_rank", store.load_meta(self.slug))

    def test_the_first_ranking_is_written_and_reported(self):
        steps, res, seen = [], {"last_checked": "2026-12-09T12:00:00", "cost": {}}, []
        before = store.load_claims(self.slug)
        with mock.patch.object(monitor.judgment, "optional", return_value="RANK BLOCK"), \
             mock.patch.object(monitor, "_run_play_rank", self._judge(VERDICT, seen)):
            monitor._rank_step(self.slug, steps, res)
        row = steps[0]
        self.assertEqual((row["step"], row["status"]), ("play_rank", "ran"))
        self.assertIn("no ranking yet; first ranking; the lead is the play 'Barclays is moving half its developers'", row["detail"])
        self.assertEqual(res["cost"]["play_rank"], 0.04)
        self.assertEqual(store.load_meta(self.slug)["play_rank"]["lead"], "win | barclays")
        self.assertEqual(store.load_claims(self.slug), before, "the step writes meta alone")
        # the next morning, nothing changed: no call
        steps2 = []
        with mock.patch.object(monitor.judgment, "optional", return_value="RANK BLOCK"), \
             mock.patch.object(monitor, "_run_play_rank", side_effect=AssertionError("must not run")):
            monitor._rank_step(self.slug, steps2, {"last_checked": "2026-12-10T12:00:00", "cost": {}})
        self.assertEqual((steps2[0]["status"], steps2[0]["detail"]), ("skipped", "no play changed since the last ranking"))

    def test_a_changed_play_re_ranks_and_a_new_lead_is_said(self):
        with mock.patch.object(monitor.judgment, "optional", return_value="RANK BLOCK"), \
             mock.patch.object(monitor, "_run_play_rank", self._judge(VERDICT)):
            monitor._rank_step(self.slug, [], {"last_checked": "2026-12-09T12:00:00", "cost": {}})
        claims = store.load_claims(self.slug)
        claims[1]["claim"] = "**Old play B, rewritten.** A much bigger proof landed. **Soundbite:** \"Say B.\""
        store.write_claims(self.slug, claims)
        steps, res, seen = [], {"last_checked": "2026-12-11T12:00:00", "cost": {}}, []
        with mock.patch.object(monitor.judgment, "optional", return_value="RANK BLOCK"), \
             mock.patch.object(monitor, "_run_play_rank", self._judge({"top": ["win | old-b", "win | barclays", "win | old-a"]}, seen)):
            monitor._rank_step(self.slug, steps, res)
        self.assertEqual(seen[0]["prior"]["lead"], "win | barclays")
        self.assertIn("the lead changed from 'Barclays is moving half its developers'", steps[0]["detail"])
        self.assertTrue(res["play_rank"]["lead_changed"])
        self.assertEqual(res["play_rank"]["lead_title"], "Old play B, rewritten")
        self.assertEqual(store.load_meta(self.slug)["play_rank"]["lead_since"], "2026-12-11")

    def test_no_block_in_the_pack_skips_with_a_reason(self):
        steps = []
        with mock.patch.object(monitor.judgment, "optional", return_value=None), \
             mock.patch.object(monitor, "_run_play_rank", side_effect=AssertionError("must not run")):
            monitor._rank_step(self.slug, steps, {"last_checked": "2026-12-09T12:00:00", "cost": {}})
        self.assertEqual((steps[0]["status"], steps[0]["detail"]), ("skipped", "the pack has no ranking block"))

    def test_a_bad_verdict_or_a_dead_call_keeps_the_first_screen_and_never_raises(self):
        async def _dead(*a, **k):
            raise RuntimeError("stream closed")
        for judge in (self._judge({"top": ["nope"]}), self._judge("not json at all"), _dead):
            steps = []
            with mock.patch.object(monitor.judgment, "optional", return_value="RANK BLOCK"), \
                 mock.patch.object(monitor, "_run_play_rank", judge):
                monitor._rank_step(self.slug, steps, {"last_checked": "2026-12-09T12:00:00", "cost": {}})
            self.assertEqual(steps[0]["status"], "failed")
            self.assertIn("the first screen keeps its current order", steps[0]["detail"])
            self.assertNotIn("play_rank", store.load_meta(self.slug))

    def test_the_request_carries_the_plays_and_the_first_screen_but_no_other_section(self):
        seen = {}

        async def _drive(user, options, role):
            seen.update(user=user, options=options, role=role)
            return {"text": json.dumps(VERDICT), "cost_usd": 0.04}
        import asyncio
        with mock.patch.object(monitor, "_drive", _drive):
            asyncio.run(monitor._run_play_rank({"competitor": "B", "my_company": "A"}, CLAIMS, None, "2026-12-09", "RANK BLOCK"))
        self.assertEqual(seen["role"], "play_rank")
        self.assertEqual(seen["options"].model, config.PLAY_RANK_MODEL)
        self.assertEqual(seen["options"].allowed_tools, [])
        self.assertIn("WebSearch", seen["options"].disallowed_tools)
        self.assertIn("win | barclays", seen["user"])
        self.assertIn("they | distribution", seen["user"])
        self.assertNotIn("The August angle", seen["user"])
        self.assertIn("TODAY: 2026-12-09", seen["user"])


class TheWorkflow(unittest.TestCase):
    def test_the_morning_run_takes_the_ranking_from_a_repo_variable_and_it_starts_off(self):
        with open(os.path.join(config.APP_ROOT, "..", ".github", "workflows", "monitor.yml")) as f:
            self.assertIn("SCOUT_PLAY_RANK: ${{ vars.SCOUT_PLAY_RANK || '0' }}", f.read())

    def test_it_is_off_in_code(self):
        self.assertFalse(config.PLAY_RANK)


if __name__ == "__main__":
    unittest.main()


class TheEvalLanes(unittest.TestCase):
    """The 12/9 rehearsal's audit went RED on one rule: the ranking step ran and was captured, but
    under a role with no spec (D1). Every model step has a spec, so the lanes can read its output."""

    ROLES_THE_REHEARSAL_CAPTURED = ["audience_author", "audience_judge", "author", "judge", "lead_election", "materiality",
                                    "my_facts", "play_rank", "reformat", "rewrite", "route", "screen", "screen_sample", "triage"]

    def test_every_role_the_rehearsal_captured_has_a_spec(self):
        from scout import lifecycle
        self.assertEqual(lifecycle.roles_without_spec(self.ROLES_THE_REHEARSAL_CAPTURED), [])

    def test_the_ranking_verdict_parses_into_a_lead_and_the_plays_after_it(self):
        from scout import rolespecs
        spec = rolespecs.ROLE_SPECS["play_rank"]
        out = spec["parse"]("```json\n" + json.dumps(dict(VERDICT, warning="they | distribution")) + "\n```")
        self.assertEqual(out["items"], {"win | barclays": "lead", "win | old-b": "top", "win | old-a": "top"})
        self.assertEqual(out["extra"]["warning"], "they | distribution")
        self.assertEqual(out["abstain"], {})
        self.assertEqual(set(out["items"].values()) - set(spec["label_set"]), set())
        self.assertEqual(spec["primary_model"](), config.PLAY_RANK_MODEL)
        self.assertIsNone(spec["parse"]("no json here"))
        self.assertEqual(spec["parse"]('{"top": []}')["abstain"], {"*": "wrong_type"})
        self.assertIn("top", spec["schema"]()["required"])


class TheOldElectionStandsDown(unittest.TestCase):
    """12/9, the ranking's first live run: the executive-summary election also ran, promoted a claim,
    and the change feed said "Today's angle changed" while the first screen led with the ranked play.
    One mechanism decides the lead at a time."""

    def test_the_election_runs_as_before_without_the_ranking(self):
        from scout import propagate
        with mock.patch.object(config, "LEAD_ELECTION", True), mock.patch.object(config, "PLAY_RANK", False), \
             mock.patch.object(config, "PROPAGATE_MODE", "live"):
            self.assertTrue(propagate._election_on())
        with mock.patch.object(config, "LEAD_ELECTION", False), mock.patch.object(config, "PROPAGATE_MODE", "live"):
            self.assertFalse(propagate._election_on())
        with mock.patch.object(config, "LEAD_ELECTION", True), mock.patch.object(config, "PROPAGATE_MODE", "shadow"):
            self.assertFalse(propagate._election_on())

    def test_with_the_ranking_on_the_election_does_not_run(self):
        from scout import propagate
        with mock.patch.object(config, "LEAD_ELECTION", True), mock.patch.object(config, "PLAY_RANK", True), \
             mock.patch.object(config, "PROPAGATE_MODE", "live"):
            self.assertFalse(propagate._election_on())
