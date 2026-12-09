"""The first screen (2026-12-09): the three most important deal movers, most impactful first.

The owner's question, asked of the judge for every card: "What are the most important deal movers
for my rep facing this competitor this morning? Select top 3. Select most impactful and make it
first." The judge chooses from everything on the card a rep can open with; code validates the
choice against the card and adds nothing to it. There is no rule about days anywhere: an earlier
version had one, and "hardcoding any number of days misses the point".

Pinned here with no network, no model and no spend:

  1. when a card is due for a judgment, and when it is not
  2. a verdict is validated against the card: only items on the card count, in the judge's order
  3. the page: the first of the three leads, the other two follow, whatever their kind
  4. a card with no stored result renders exactly as before, and an older stored result still renders
  5. the run step writes meta alone, says what moved, and never fails the run
"""
import asyncio
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from scout import config, monitor, page, plays, store


def _play(sk, title, zone="where_we_win", order=0, persona=None, as_of="2026-12-01"):
    c = {"id": "c_" + sk.replace(" ", "_"), "subject_key": sk, "section": "battlecard", "zone": zone, "order": order,
         "as_of": as_of, "source_url": "https://example.com/" + sk.replace(" ", "-"),
         "claim": f"**{title}.**\n\nWhy it matters in a deal.\n\n**Soundbite:** \"Say {title}.\""}
    if persona:
        c["persona"] = persona
    return c


CLAIMS = [
    _play("win | old-a", "Old play A", order=0, as_of="2026-04-29"),
    _play("win | old-b", "Old play B", order=1, as_of="2026-07-31"),
    _play("win | old-c", "Old play C", order=2, as_of="2026-05-20"),
    _play("win | barclays", "Barclays is moving half its developers", order=14),
    _play("they | distribution", "Their distribution is the threat", zone="where_they_win", order=3, as_of="2026-12-07"),
    _play("fight | pricing", "Pricing is contested and their overage billing just started", zone="contested", order=4, as_of="2026-12-03"),
    {"id": "c_exec", "subject_key": "verdict | august", "section": "executive_summary", "order": 0, "as_of": "2026-08-24",
     "claim": "**The August angle.**\n\nOld opener.\n\n**So what:** Old move."},
    {"id": "c_v2", "subject_key": "verdict | stall", "section": "executive_summary", "order": 1, "as_of": "2026-12-03",
     "claim": "**Their revenue has stalled while ours leads.**\n\nFresh opener.\n\n**So what:** Open with the stall."},
    {"id": "c_v3", "subject_key": "verdict | buyer", "section": "executive_summary", "order": 2, "as_of": "2026-12-05",
     "persona": "economic_buyer", "claim": "**A buyer's own lead.**\n\nFor one audience.\n\n**So what:** Theirs."},
    {"id": "c_f", "subject_key": "snap | x", "section": "snapshot", "order": 0, "as_of": "2026-12-08", "claim": "A plain fact."},
]
VERDICT = {"top": ["verdict | stall", "they | distribution", "win | barclays"],
           "reasons": {"verdict | stall": "their flat revenue, reported December 3, is what every buyer will have read this week"},
           "rationale": "the December items outrank the standing plays from spring and summer"}


class ThePool(unittest.TestCase):
    def test_everything_a_rep_can_open_with_and_nothing_else(self):
        keys = [c["subject_key"] for c in plays.movers_pool(CLAIMS)]
        self.assertEqual(set(keys), {"win | old-a", "win | old-b", "win | old-c", "win | barclays", "they | distribution",
                                     "fight | pricing", "verdict | august", "verdict | stall"})
        self.assertNotIn("verdict | buyer", keys, "a buyer's own lead belongs to the audience view")
        self.assertNotIn("snap | x", keys)
        retired = [dict(c, status="retired") if c["subject_key"] == "win | barclays" else c for c in CLAIMS]
        self.assertNotIn("win | barclays", [c["subject_key"] for c in plays.movers_pool(retired)])

    def test_the_three_kinds(self):
        by = {c["subject_key"]: c for c in CLAIMS}
        self.assertEqual([plays.kind_of(by[k]) for k in ("win | barclays", "they | distribution", "fight | pricing", "verdict | stall")],
                         ["play", "warning", "angle", "angle"])


class Due(unittest.TestCase):
    def test_a_card_never_judged_is_due(self):
        self.assertEqual(plays.due({}, CLAIMS, "2026-12-09", 7), "no first screen judged yet")

    def test_a_judged_card_is_quiet_until_something_a_rep_can_open_with_changes(self):
        rank, _ = plays.build(VERDICT, CLAIMS, None, "2026-12-09", "judge")
        meta = {"play_rank": rank}
        changed = "a play or a summary verdict was added, rewritten or retired"
        self.assertIsNone(plays.due(meta, CLAIMS, "2026-12-10", 7))
        rewritten = [dict(c) for c in CLAIMS]
        rewritten[1]["claim"] += " Now with a new number."
        self.assertEqual(plays.due(meta, rewritten, "2026-12-10", 7), changed)
        self.assertEqual(plays.due(meta, CLAIMS + [_play("win | new", "A new play", order=15)], "2026-12-10", 7), changed)
        self.assertEqual(plays.due(meta, CLAIMS[1:], "2026-12-10", 7), changed)
        verdict_rewritten = [dict(c) for c in CLAIMS]
        verdict_rewritten[7]["claim"] = "**A new summary verdict.** Fresher opener. **So what:** Use it."
        self.assertEqual(plays.due(meta, verdict_rewritten, "2026-12-10", 7), changed)

    def test_a_fact_or_a_buyers_lead_changing_does_not_make_it_due(self):
        rank, _ = plays.build(VERDICT, CLAIMS, None, "2026-12-09", "judge")
        other = [dict(c) for c in CLAIMS]
        other[-1]["claim"] = "A different plain fact."
        other[-2]["claim"] = "**Another buyer lead.** x **So what:** y"
        self.assertIsNone(plays.due({"play_rank": rank}, other, "2026-12-10", 7))

    def test_this_morning_moves_even_when_the_card_does_not(self):
        rank, _ = plays.build(VERDICT, CLAIMS, None, "2026-12-09", "judge")
        self.assertIsNone(plays.due({"play_rank": rank}, CLAIMS, "2026-12-15", 7))
        self.assertEqual(plays.due({"play_rank": rank}, CLAIMS, "2026-12-16", 7), "last judged 7 days ago")

    def test_a_result_from_the_earlier_rule_is_judged_again(self):
        old = {"order": ["win | old-b", "win | old-a"], "lead": "win | old-b", "lead_kind": "play", "ranked_on": "2026-12-09"}
        self.assertEqual(plays.due({"play_rank": old}, CLAIMS, "2026-12-09", 7),
                         "the first screen was set by the earlier rule (winning plays only)")

    def test_a_card_with_nothing_to_open_with_is_never_due(self):
        self.assertIsNone(plays.due({}, [CLAIMS[-1]], "2026-12-09", 7))


class Build(unittest.TestCase):
    def test_the_judges_three_stand_in_the_judges_order(self):
        rank, change = plays.build(VERDICT, CLAIMS, None, "2026-12-09", "judge")
        self.assertEqual(rank["movers"], ["verdict | stall", "they | distribution", "win | barclays"])
        self.assertEqual(rank["kinds"], {"verdict | stall": "angle", "they | distribution": "warning", "win | barclays": "play"})
        self.assertEqual((rank["lead"], rank["lead_kind"], rank["lead_since"], rank["lead_as_of"]),
                         ("verdict | stall", "angle", "2026-12-09", "2026-12-03"))
        self.assertTrue(change["first"])
        self.assertEqual(change["top"], rank["movers"])
        # the views that list plays only: the named winning play first, the rest in stored order
        self.assertEqual(rank["order"], ["win | barclays", "win | old-a", "win | old-b", "win | old-c"])

    def test_code_adds_nothing_to_the_judges_choice_and_has_no_rule_about_days(self):
        # the judge may lead with the oldest item on the card: that is its call, and the audit's to question
        rank, _ = plays.build({"top": ["win | old-a", "verdict | august"]}, CLAIMS, None, "2026-12-09", "judge")
        self.assertEqual(rank["movers"], ["win | old-a", "verdict | august"])
        self.assertEqual(rank["lead_as_of"], "2026-04-29")
        with open(plays.__file__) as f:
            src = f.read()
        self.assertNotIn("timedelta", src)
        self.assertFalse(hasattr(plays, "LEAD_FRESH_DAYS"))

    def test_only_items_on_the_card_count_each_once_at_most_three(self):
        v = {"top": ["win | invented", "snap | x", "verdict | buyer", "win | old-c", "win | old-c", "fight | pricing",
                     "they | distribution", "win | barclays"]}
        rank, _ = plays.build(v, CLAIMS, None, "2026-12-09", "judge")
        self.assertEqual(rank["movers"], ["win | old-c", "fight | pricing", "they | distribution"])

    def test_a_verdict_naming_nothing_on_the_card_is_refused(self):
        for v in ({}, {"top": []}, {"top": ["nope"]}, {"top": ["snap | x", "verdict | buyer"]}):
            with self.assertRaises(ValueError):
                plays.build(v, CLAIMS, None, "2026-12-09", "judge")

    def test_the_lead_keeps_its_date_while_it_stands_and_gets_a_new_one_when_it_changes(self):
        r1, _ = plays.build(VERDICT, CLAIMS, None, "2026-12-09", "judge")
        r2, ch2 = plays.build(VERDICT, CLAIMS, r1, "2026-12-12", "judge")
        self.assertEqual(r2["lead_since"], "2026-12-09")
        self.assertFalse(ch2["lead_changed"])
        self.assertEqual((ch2["entered"], ch2["left"]), ([], []))
        r3, ch3 = plays.build({"top": ["win | barclays", "verdict | stall", "fight | pricing"]}, CLAIMS, r2, "2026-12-15", "judge")
        self.assertEqual((r3["lead"], r3["lead_since"]), ("win | barclays", "2026-12-15"))
        self.assertTrue(ch3["lead_changed"])
        self.assertEqual((ch3["old_lead"], ch3["entered"], ch3["left"]), ("verdict | stall", ["fight | pricing"], ["they | distribution"]))

    def test_headlines_for_the_report(self):
        self.assertEqual(plays.title_of(CLAIMS, "win | barclays"), "Barclays is moving half its developers")
        self.assertEqual(plays.title_of(CLAIMS, "missing"), "missing")


class TheFirstScreen(unittest.TestCase):
    def test_the_stored_three_while_they_are_on_the_card(self):
        rank, _ = plays.build(VERDICT, CLAIMS, None, "2026-12-09", "judge")
        self.assertEqual([(c["subject_key"], k) for c, k in plays.first_screen(CLAIMS, rank)],
                         [("verdict | stall", "angle"), ("they | distribution", "warning"), ("win | barclays", "play")])
        lead, kind = plays.lead(CLAIMS, rank)
        self.assertEqual((lead["subject_key"], kind), ("verdict | stall", "angle"))

    def test_when_the_lead_leaves_the_card_the_next_one_leads(self):
        rank, _ = plays.build(VERDICT, CLAIMS, None, "2026-12-09", "judge")
        left = [c for c in CLAIMS if c["subject_key"] != "verdict | stall"]
        self.assertEqual([c["subject_key"] for c, _k in plays.first_screen(left, rank)], ["they | distribution", "win | barclays"])
        gone = [c for c in CLAIMS if c["subject_key"] not in VERDICT["top"]]
        self.assertEqual(plays.first_screen(gone, rank)[0][1], "play", "with nothing named left, the winning plays stand in")

    def test_a_result_stored_by_the_earlier_rule_still_renders(self):
        old = {"order": ["win | old-b", "win | barclays", "win | old-a"], "warning": "they | distribution",
               "lead": "they | distribution", "lead_kind": "warning", "lead_since": "2026-12-09"}
        self.assertEqual([(c["subject_key"], k) for c, k in plays.first_screen(CLAIMS, old)],
                         [("they | distribution", "warning"), ("win | old-b", "play"), ("win | barclays", "play")])
        self.assertEqual(plays.first_screen(CLAIMS, None), [])

    def test_the_winning_plays_keep_an_order_for_the_views_that_list_only_plays(self):
        rank, _ = plays.build(VERDICT, CLAIMS, None, "2026-12-09", "judge")
        self.assertEqual([c["subject_key"] for c in plays.ranked_wins(CLAIMS, rank)][0], "win | barclays")
        self.assertEqual([c["subject_key"] for c in plays.ranked_wins(CLAIMS, None)][0], "win | old-a")


class ThePage(unittest.TestCase):
    def _brief(self, rank, persona=None):
        t1, t2 = page._RANK.set(rank), page._PERSONA.set(persona)
        try:
            return page._briefing([dict(c) for c in CLAIMS])
        finally:
            page._PERSONA.reset(t2); page._RANK.reset(t1)

    def test_without_a_result_the_first_screen_is_the_old_one(self):
        html = self._brief(None)
        self.assertIn("The August angle", html)
        self.assertIn("Top 3 plays", html)
        self.assertLess(html.index("Old play A"), html.index("Old play B"))
        self.assertNotIn("Barclays", html)
        self.assertIn("lead as of Aug 24", html)

    def test_the_first_of_the_three_leads_and_the_other_two_follow_whatever_their_kind(self):
        rank, _ = plays.build(VERDICT, CLAIMS, None, "2026-12-09", "judge")
        html = self._brief(rank)
        self.assertNotIn("The August angle", html)
        angle, rest = html.split('id="brief2"')
        self.assertIn("01 · MOST IMPACTFUL TODAY", angle)
        self.assertIn("Their revenue has stalled while ours leads", angle)
        self.assertIn("Open with the stall", angle, "a verdict that leads keeps its move")
        self.assertIn("Deal movers 2 and 3", rest)
        self.assertIn("02 · HEADS UP", rest)
        self.assertIn("DEAL MOVER 03", rest)
        self.assertLess(rest.index("Their distribution is the threat"), rest.index("Barclays is moving"))
        self.assertNotIn("Their revenue has stalled", rest, "the lead is not repeated in the list")
        for old in ("Old play A", "Old play B", "Old play C"):
            self.assertNotIn(old, html)
        self.assertIn("leads since Dec 9", html)

    def test_an_item_written_without_a_bold_headline_still_gets_one(self):
        claims = [dict(c) for c in CLAIMS]
        claims[7]["claim"] = "Their revenue has stalled while ours leads.\nTwo flat months, reported December 3.\n\n**So what:** Open with the stall."
        rank, _ = plays.build({"top": ["win | barclays", "verdict | stall"]}, claims, None, "2026-12-09", "judge")
        t = page._RANK.set(rank)
        try:
            html = page._briefing(claims)
        finally:
            page._RANK.reset(t)
        self.assertIn("<h4>Their revenue has stalled while ours leads.</h4>", html)
        self.assertIn("<p>Two flat months, reported December 3.</p>", html)
        self.assertEqual(page._headline({"title": "", "body": ["One sentence that is the whole point of it. And the rest follows here."]}),
                         ("One sentence that is the whole point of it.", ["And the rest follows here."]))
        self.assertEqual(page._headline({"title": "T", "body": ["b"]}), ("T", ["b"]))
        self.assertEqual(page._headline({"title": "", "body": []}), ("", []))

    def test_a_warning_that_leads_says_so(self):
        rank, _ = plays.build({"top": ["they | distribution", "win | barclays"]}, CLAIMS, None, "2026-12-09", "judge")
        angle, rest = self._brief(rank).split('id="brief2"')
        self.assertIn("01 · HEADS UP", angle)
        self.assertIn("Deal mover 2", rest)
        self.assertIn("DEAL MOVER 02", rest)

    def test_a_malformed_result_never_breaks_the_page(self):
        for bad in ({"movers": "x"}, {"movers": []}, "nope", {"movers": ["win | gone"]}, {"order": [3]}, {"movers": [1, 2]}):
            html = self._brief(page._rank_of({"play_rank": bad}))
            self.assertIn("Today's angle", html)

    def test_the_audience_view_keeps_that_buyers_own_lead_and_plays(self):
        rank, _ = plays.build(VERDICT, CLAIMS, None, "2026-12-09", "judge")
        html = self._brief(rank, persona="economic_buyer")
        self.assertIn("A buyer's own lead", html.split('id="brief2"')[0])
        self.assertNotIn("Deal movers 2 and 3", html)

    def test_the_call_sheet_shows_the_same_three(self):
        rank, _ = plays.build(VERDICT, CLAIMS, None, "2026-12-09", "judge")
        t = page._RANK.set(rank)
        try:
            html = page.call_sheet_from_claims([dict(c) for c in CLAIMS], {"competitor": "OpenAI", "my_company": "Anthropic"})
        finally:
            page._RANK.reset(t)
        head, rest = html.split("Deal movers 2 and 3")
        self.assertIn("Their revenue has stalled while ours leads", head)
        self.assertIn("DEAL MOVER 02", rest); self.assertIn("Their distribution is the threat", rest)
        self.assertIn("DEAL MOVER 03", rest); self.assertIn("Barclays", rest)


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
            return {"text": "the three:\n```json\n" + json.dumps(verdict) + "\n```", "cost_usd": 0.09}
        return _fake

    def _run(self, judge, day="2026-12-09", block="BLOCK"):
        steps, res = [], {"last_checked": day + "T12:00:00", "cost": {}}
        with mock.patch.object(monitor.judgment, "optional", return_value=block), mock.patch.object(monitor, "_run_play_rank", judge):
            monitor._rank_step(self.slug, steps, res)
        return steps, res

    def test_off_by_default_so_nothing_reaches_a_model(self):
        with mock.patch.object(config, "PLAY_RANK", False):
            steps, _res = self._run(mock.Mock(side_effect=AssertionError("must not run")))
        self.assertEqual(steps, [])
        self.assertNotIn("play_rank", store.load_meta(self.slug))

    def test_the_first_judgment_is_written_and_the_step_row_shows_the_three(self):
        before = store.load_claims(self.slug)
        steps, res = self._run(self._judge(VERDICT))
        row = steps[0]
        self.assertEqual((row["step"], row["status"]), ("play_rank", "ran"))
        self.assertIn("no first screen judged yet; first judgment; 1. Their revenue has stalled while ours leads (angle, evidence 2026-12-03)", row["detail"])
        self.assertIn("2. Their distribution is the threat (warning, evidence 2026-12-07)", row["detail"])
        self.assertEqual(res["cost"]["play_rank"], 0.09)
        self.assertEqual(store.load_meta(self.slug)["play_rank"]["lead"], "verdict | stall")
        self.assertEqual(store.load_claims(self.slug), before, "the step writes meta alone")
        steps2, _ = self._run(mock.Mock(side_effect=AssertionError("must not run")), day="2026-12-10")
        self.assertEqual((steps2[0]["status"], steps2[0]["detail"]),
                         ("skipped", "nothing a rep can open with changed since the first screen was last judged"))

    def test_a_change_on_the_card_is_judged_again_and_a_new_lead_is_said(self):
        self._run(self._judge(VERDICT))
        claims = store.load_claims(self.slug)
        claims[3]["claim"] = "**Barclays went live with every developer.** A much bigger proof landed. **Soundbite:** \"Say Barclays.\""
        store.write_claims(self.slug, claims)
        seen = []
        steps, res = self._run(self._judge({"top": ["win | barclays", "verdict | stall", "they | distribution"]}, seen), day="2026-12-11")
        self.assertEqual(seen[0]["prior"]["lead"], "verdict | stall")
        self.assertIn("the lead changed from 'Their revenue has stalled while ours leads'", steps[0]["detail"])
        self.assertTrue(res["play_rank"]["lead_changed"])
        self.assertEqual(res["play_rank"]["lead_title"], "Barclays went live with every developer")
        self.assertEqual(store.load_meta(self.slug)["play_rank"]["lead_since"], "2026-12-11")

    def test_no_block_in_the_pack_skips_with_a_reason(self):
        steps, _ = self._run(mock.Mock(side_effect=AssertionError("must not run")), block=None)
        self.assertEqual((steps[0]["status"], steps[0]["detail"]), ("skipped", "the pack has no ranking block"))

    def test_a_bad_verdict_or_a_dead_call_keeps_the_first_screen_and_never_raises(self):
        async def _dead(*a, **k):
            raise RuntimeError("stream closed")
        for judge in (self._judge({"top": ["nope"]}), self._judge("not json at all"), _dead):
            steps, _ = self._run(judge)
            self.assertEqual(steps[0]["status"], "failed")
            self.assertIn("the first screen keeps what it shows", steps[0]["detail"])
            self.assertNotIn("play_rank", store.load_meta(self.slug))

    def test_the_request_carries_what_a_rep_can_open_with_their_dates_and_today(self):
        seen = {}

        async def _drive(user, options, role):
            seen.update(user=user, options=options, role=role)
            return {"text": json.dumps(VERDICT), "cost_usd": 0.09}
        with mock.patch.object(monitor, "_drive", _drive):
            asyncio.run(monitor._run_play_rank({"competitor": "B", "my_company": "A"}, CLAIMS, None, "2026-12-09", "BLOCK"))
        self.assertEqual(seen["role"], "play_rank")
        self.assertEqual(seen["options"].model, config.PLAY_RANK_MODEL)
        self.assertEqual(seen["options"].allowed_tools, [])
        self.assertIn("WebSearch", seen["options"].disallowed_tools)
        for must in ("win | barclays", "they | distribution", "fight | pricing", "verdict | stall", "verdict | august",
                     "TODAY: 2026-12-09", '"evidence_as_of": "2026-04-29"', '"kind": "warning"'):
            self.assertIn(must, seen["user"])
        self.assertNotIn("A buyer's own lead", seen["user"])
        self.assertNotIn("A plain fact", seen["user"])
        self.assertNotIn(" days", seen["user"], "the request carries no rule about days")


class TheEvalLanes(unittest.TestCase):
    """The 12/9 rehearsal's audit went RED on one rule: the step ran and was captured, but under a
    role with no spec (D1). Every model step has a spec, so the lanes can read its output."""

    ROLES_THE_REHEARSAL_CAPTURED = ["audience_author", "audience_judge", "author", "judge", "lead_election", "materiality",
                                    "my_facts", "play_rank", "reformat", "rewrite", "route", "screen", "screen_sample", "triage"]

    def test_every_role_the_rehearsal_captured_has_a_spec(self):
        from scout import lifecycle
        self.assertEqual(lifecycle.roles_without_spec(self.ROLES_THE_REHEARSAL_CAPTURED), [])

    def test_the_verdict_parses_into_a_lead_and_the_two_after_it(self):
        from scout import rolespecs
        spec = rolespecs.ROLE_SPECS["play_rank"]
        out = spec["parse"]("```json\n" + json.dumps(VERDICT) + "\n```")
        self.assertEqual(out["items"], {"verdict | stall": "lead", "they | distribution": "top", "win | barclays": "top"})
        self.assertEqual(out["abstain"], {})
        self.assertEqual(set(out["items"].values()) - set(spec["label_set"]), set())
        self.assertEqual(spec["primary_model"](), config.PLAY_RANK_MODEL)
        self.assertIsNone(spec["parse"]("no json here"))
        self.assertEqual(spec["parse"]('{"top": []}')["abstain"], {"*": "wrong_type"})
        self.assertIn("top", spec["schema"]()["required"])


class TheOldElectionStandsDown(unittest.TestCase):
    """12/9, the first live run: the executive-summary election also ran, promoted a claim, and the
    change feed said "Today's angle changed" while the first screen led with something else. One
    mechanism decides the lead at a time."""

    def test_the_election_runs_as_before_without_the_judged_first_screen(self):
        from scout import propagate
        with mock.patch.object(config, "LEAD_ELECTION", True), mock.patch.object(config, "PLAY_RANK", False), \
             mock.patch.object(config, "PROPAGATE_MODE", "live"):
            self.assertTrue(propagate._election_on())
        with mock.patch.object(config, "LEAD_ELECTION", False), mock.patch.object(config, "PROPAGATE_MODE", "live"):
            self.assertFalse(propagate._election_on())
        with mock.patch.object(config, "LEAD_ELECTION", True), mock.patch.object(config, "PROPAGATE_MODE", "shadow"):
            self.assertFalse(propagate._election_on())

    def test_with_it_on_the_election_does_not_run(self):
        from scout import propagate
        with mock.patch.object(config, "LEAD_ELECTION", True), mock.patch.object(config, "PLAY_RANK", True), \
             mock.patch.object(config, "PROPAGATE_MODE", "live"):
            self.assertFalse(propagate._election_on())


class TheWorkflow(unittest.TestCase):
    def test_the_morning_run_takes_the_switch_from_a_repo_variable_and_it_starts_off(self):
        with open(os.path.join(config.APP_ROOT, "..", ".github", "workflows", "monitor.yml")) as f:
            self.assertIn("SCOUT_PLAY_RANK: ${{ vars.SCOUT_PLAY_RANK || '0' }}", f.read())

    def test_it_is_off_in_code(self):
        self.assertFalse(config.PLAY_RANK)


if __name__ == "__main__":
    unittest.main()
