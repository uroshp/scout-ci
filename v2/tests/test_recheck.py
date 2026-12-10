"""The re-check (2026-12-09): old claims are re-checked against newer data, never against the calendar.

Uroš: "old plays need to be re-checked. nothing can be stale, but it should be superseeded by better
data, not itme limits." A re-check run gives each claim a rep reads that nothing has looked at since
the search went blind one look for newer data on its subject. Newer or contradicting data goes to the
normal fact check and card writing. A claim that is still the best data there is stays, marked
confirmed with the date. Nothing is dropped or demoted for its age.

Pinned here with no network, no model and no spend:

  1. which claims a re-check run takes, in what order, and that each is taken once
  2. how an answer is read: only a searched "current" confirms; a finding becomes a candidate
  3. on the real write path: no sensors screen, no window search, marks saved, findings fact-checked
  4. the page says "confirmed <date>" beside the evidence date, and only for a confirmed claim
  5. outside a re-check run nothing here does anything
"""
import asyncio
import json
import os
import unittest
from unittest import mock

from scout import config, monitor, page
from tests.test_monitor_live_wiring import _Live, SLUG, _load


def _c(cid, section, as_of, zone=None, order=0, updated_on=None, status=None, title="A claim"):
    c = {"id": cid, "subject_key": f"{section} | {cid}", "section": section, "order": order, "as_of": as_of,
         "claim": f"**{title} {cid}.**\n\nBody.\n\n**So what:** Use it."}
    if zone:
        c["zone"] = zone
    if updated_on:
        c["updated_on"] = updated_on
    if status:
        c["status"] = status
    return c


CLAIMS = [
    _c("obj1", "objection_handling", "2026-05-01"),
    _c("pos1", "positioning", "2026-06-01"),
    _c("ver1", "executive_summary", "2026-08-24"),
    _c("they1", "battlecard", "2026-07-01", zone="where_they_win", order=3),
    _c("win2", "battlecard", "2026-04-27", zone="where_we_win", order=2),
    _c("win1", "battlecard", "2026-04-29", zone="where_we_win", order=1),
    _c("fresh", "battlecard", "2026-12-03", zone="where_we_win", order=0),              # touched since: not taken
    _c("rewritten", "battlecard", "2026-04-01", zone="where_we_win", updated_on="2026-12-09"),  # rewritten since: not taken
    _c("gone", "battlecard", "2026-04-01", zone="where_we_win", status="retired"),
    _c("fact", "snapshot", "2026-03-01"),                                               # a fact section: not a rep-facing claim
]


class WhichClaims(unittest.TestCase):
    def test_outside_a_re_check_run_nothing_is_taken(self):
        self.assertFalse(config.RECHECK)
        self.assertEqual(monitor._recheck_items({}, CLAIMS), ([], 0))

    def test_the_claims_nothing_has_looked_at_first_screen_material_first(self):
        with mock.patch.object(config, "RECHECK", True):
            items, left = monitor._recheck_items({}, CLAIMS)
        self.assertEqual([c["id"] for c in items], ["win1", "win2", "they1", "ver1", "obj1", "pos1"])
        self.assertEqual(left, 0)

    def test_a_claim_is_looked_at_once_and_a_bounded_number_per_run(self):
        with mock.patch.object(config, "RECHECK", True), mock.patch.object(config, "RECHECK_MAX_PER_RUN", 2):
            items, left = monitor._recheck_items({}, CLAIMS)
            self.assertEqual(([c["id"] for c in items], left), (["win1", "win2"], 4))
            done = {"recheck": {"win1": {"result": "current"}, "win2": {"result": "newer"}}}
            self.assertEqual([c["id"] for c in monitor._recheck_items(done, CLAIMS)[0]], ["they1", "ver1"])
            self.assertEqual(monitor._recheck_items({}, CLAIMS, room=0), ([], 6))

    def test_age_alone_takes_nothing_off_the_card_and_adds_no_rule(self):
        # the cutoff names the backlog (what the blind search never looked at); it is a setting, and
        # a claim touched after it is not taken however old its evidence
        with mock.patch.object(config, "RECHECK", True), mock.patch.object(config, "RECHECK_UNTOUCHED_SINCE", "2026-05-15"):
            self.assertEqual([c["id"] for c in monitor._recheck_items({}, CLAIMS)[0]], ["win1", "win2", "obj1"])


ITEMS = [CLAIMS[5], CLAIMS[4], CLAIMS[3], CLAIMS[2]]          # win1, win2, they1, ver1
META = {"competitor": "Cognition", "my_company": "Cursor"}


class ReadingTheAnswer(unittest.TestCase):
    def read(self, results):
        return monitor._recheck_read(ITEMS, {"results": results}, META, "2026-12-09")

    def test_a_searched_current_confirms_and_sends_nothing(self):
        cands, marks = self.read([{"id": "win1", "verdict": "current", "note": "Searched the subject; nothing newer."}])
        self.assertEqual(cands, [])
        self.assertEqual(marks["win1"], {"on": "2026-12-09", "result": "current", "evidence_as_of": "2026-04-29",
                                         "note": "Searched the subject; nothing newer."})

    def test_newer_or_contradicting_data_becomes_a_candidate_for_the_fact_check(self):
        cands, marks = self.read([
            {"id": "win1", "verdict": "newer", "finding": "Cognition raised $3B at $78B on December 3, 2026.", "source_hint": "https://x.test/a"},
            {"id": "win2", "verdict": "contradicted", "finding": "Cursor ended the free tier on November 1, 2026."}])
        self.assertEqual([(c["recheck_id"], c["about"], c["substantial"], c["subject_key"]) for c in cands],
                         [("win1", "competitor", True, "NEW"), ("win2", "my_company", True, "NEW")])
        self.assertIn("$78B", cands[0]["signal"])
        self.assertEqual(cands[0]["source_hint"], "https://x.test/a")
        self.assertIn("evidence 2026-04-29", cands[0]["why_new"])
        self.assertEqual((marks["win1"]["result"], marks["win2"]["result"]), ("newer", "contradicted"))
        self.assertIn("finding", marks["win1"])

    def test_anything_short_of_a_clear_answer_is_unverified_and_confirms_nothing(self):
        cands, marks = self.read([
            {"id": "win1", "verdict": "newer", "finding": ""},            # a verdict with no finding
            {"id": "win2", "verdict": "fine"},                             # an unknown word
            {"id": "nope", "verdict": "current"},                          # not a claim we asked about
            {"id": "they1"}])                                              # no verdict
        self.assertEqual(cands, [])
        self.assertEqual({k: v["result"] for k, v in marks.items()},
                         {"win1": "unverified", "win2": "unverified", "they1": "unverified", "ver1": "unverified"})
        for bad in (None, "text", [], {"results": "x"}):
            c2, m2 = monitor._recheck_read(ITEMS, bad, META, "2026-12-09")
            self.assertEqual((c2, {v["result"] for v in m2.values()}), ([], {"unverified"}))


class TheRun(unittest.TestCase):
    def _call(self, results, seen=None):
        async def _fake(meta, group, today, system):
            if seen is not None:
                seen.append([c["id"] for c in group])
            return {"text": json.dumps({"results": [r for r in results if r["id"] in {c["id"] for c in group}]}), "cost_usd": 0.4}
        return _fake

    def test_no_block_in_the_pack_skips_and_marks_nothing(self):
        with mock.patch.object(monitor.judgment, "optional", return_value=None), \
             mock.patch.object(monitor, "_run_recheck", side_effect=AssertionError("must not run")):
            out = monitor._recheck_run(META, ITEMS, "2026-12-09")
        self.assertEqual((out["skipped"], out["marks"], out["candidates"]), ("the pack has no re-check block", {}, []))

    def test_batches_add_up(self):
        seen, items = [], [dict(ITEMS[0], id=f"c{i}") for i in range(8)]
        res = [{"id": f"c{i}", "verdict": "current"} for i in range(8)]
        with mock.patch.object(monitor.judgment, "optional", return_value="BLOCK"), \
             mock.patch.object(monitor, "_run_recheck", self._call(res, seen)):
            out = monitor._recheck_run(META, items, "2026-12-09")
        self.assertEqual([len(g) for g in seen], [6, 2])
        self.assertEqual((out["cost"], out["counts"]["current"], len(out["marks"])), (0.8, 8, 8))

    def test_a_batch_that_dies_marks_nothing_and_the_rest_still_run(self):
        n = {"i": 0}

        async def _flaky(meta, group, today, system):
            n["i"] += 1
            if n["i"] == 1:
                raise RuntimeError("stream closed")
            return {"text": json.dumps({"results": [{"id": c["id"], "verdict": "current"} for c in group]}), "cost_usd": 0.4}
        items = [dict(ITEMS[0], id=f"c{i}") for i in range(8)]
        with mock.patch.object(monitor.judgment, "optional", return_value="BLOCK"), mock.patch.object(monitor, "_run_recheck", _flaky):
            out = monitor._recheck_run(META, items, "2026-12-09")
        self.assertEqual(sorted(out["marks"]), ["c6", "c7"], "the dead batch's claims are looked at again next run")
        self.assertEqual(len(out["failed"]), 1)

    def test_the_request_carries_the_claims_their_dates_today_and_the_search_mode(self):
        seen = {}

        async def _drive(user, options, role):
            seen.update(user=user, options=options, role=role)
            return {"text": json.dumps({"results": []}), "cost_usd": 0.1, "tool_uses": []}
        with mock.patch.object(monitor, "_drive", _drive):
            asyncio.run(monitor._run_recheck(META, ITEMS[:2], "2026-12-09", "BLOCK"))
        self.assertEqual(seen["role"], "recheck")
        self.assertEqual(seen["options"].model, config.RECHECK_MODEL)
        self.assertIn("WebSearch", seen["options"].allowed_tools)
        self.assertIsNotNone(seen["options"].hooks, "the look for newer data searches in the thorough mode")
        for must in ('"id": "win1"', '"evidence_as_of": "2026-04-29"', "TODAY: 2026-12-09", 'pass mode "extended"'):
            self.assertIn(must, seen["user"])


class OnTheWritePath(_Live):
    def setUp(self):
        super().setUp()
        meta = dict(self.meta0)
        for k in ("unresolved_since", "unresolved_retries", "pending_candidates"):
            meta.pop(k, None)
        meta["last_checked"] = "2026-12-09T12:00:00"
        with open(os.path.join(self.card, "meta.json"), "w") as f:
            json.dump(meta, f)
        with mock.patch.object(config, "RECHECK", True), mock.patch.object(config, "RECHECK_MAX_PER_RUN", 3):
            self.first3 = [c["id"] for c in monitor._recheck_items(meta, self.claims0)[0]]
        self.assertEqual(len(self.first3), 3, "the archive card has old claims to re-check")

    def _answer(self, verdicts):
        async def _fake(meta, group, today, system):
            return {"text": json.dumps({"results": [dict(id=c["id"], **verdicts[c["id"]]) for c in group]}), "cost_usd": 0.5}
        return _fake

    def _check(self, verdicts, comp_arm):
        with mock.patch.object(config, "RECHECK", True), mock.patch.object(config, "RECHECK_MAX_PER_RUN", 3), \
             mock.patch.object(monitor.judgment, "optional", side_effect=lambda name, subs=None: "BLOCK" if name == "monitor._RECHECK_SYSTEM" else None), \
             mock.patch.object(monitor, "_run_recheck", self._answer(verdicts)), \
             mock.patch.object(monitor, "_sensor_screen", side_effect=AssertionError("no sensors screen on a re-check")), \
             mock.patch.object(monitor, "_run_triage", side_effect=AssertionError("no window search on a re-check")), \
             mock.patch.object(monitor, "_competitor_arm", comp_arm), \
             mock.patch.object(monitor, "_my_company_facts", side_effect=AssertionError("no own-side finding here")), \
             mock.patch.object(monitor, "propagate", side_effect=AssertionError("nothing grounded, nothing to write")), \
             mock.patch("scout.audience.refresh", self.audience_fake([])):
            res = monitor.check(SLUG, write=True)
            meta = _load(os.path.join(self.card, "meta.json"))
            nxt = [c["id"] for c in monitor._recheck_items(meta, _load(os.path.join(self.card, "claims.json")))[0]]
        return res, meta, nxt

    def test_a_finding_goes_to_the_fact_check_and_every_claim_is_marked_once(self):
        a, b, c = self.first3
        seen = {}

        def comp_arm(slug, meta, since, substantial, claims, result, sig_block=""):
            seen["ids"] = [x.get("recheck_id") for x in substantial]
            seen["since"] = since
            result["cost"]["materiality"] = 0.3
            return [], {"kept": [], "cut": [], "results": []}, []
        res, meta, nxt = self._check({a: {"verdict": "newer", "finding": "Cognition raised $3B at a $78B valuation on December 3, 2026."},
                                      b: {"verdict": "current", "note": "Searched; nothing newer."},
                                      c: {"verdict": "unverified"}}, comp_arm)
        self.assert_no_failed(res)
        rows = self.rows(res)
        self.assertEqual((rows["sensors"]["status"], rows["triage"]["status"], rows["recheck"]["status"]), ("skipped", "skipped", "ran"))
        self.assertIn("3 of 3 claim(s) looked at: 1 still the best data, 1 with newer data, 0 contradicted, 1 not settled", rows["recheck"]["detail"])
        self.assertEqual(seen["ids"], [a])
        self.assertLess(seen["since"], "2026-10-07", "the fact check's window reaches back to the claims' evidence")
        self.assertEqual({k: v["result"] for k, v in meta["recheck"].items()}, {a: "newer", b: "current", c: "unverified"})
        self.assertEqual(res["recheck"]["looked_at"], 3)
        self.assertEqual(res["cost"]["recheck"], 0.5)
        self.assertFalse(set(nxt) & {a, b, c}, "the next run takes none of them again")
        self.assertEqual(_load(os.path.join(self.card, "claims.json")), self.claims0, "the re-check itself rewrites nothing")

    def test_when_every_claim_is_still_current_the_card_only_gains_its_marks(self):
        res, meta, _ = self._check({i: {"verdict": "current"} for i in self.first3},
                                   mock.Mock(side_effect=AssertionError("nothing to fact-check")))
        self.assert_no_failed(res)
        self.assertEqual({v["result"] for v in meta["recheck"].values()}, {"current"})
        self.assertTrue(res["no_change"])


class ThePage(unittest.TestCase):
    def test_a_confirmed_claim_says_so_beside_its_evidence_date(self):
        c = {"id": "win1", "source_url": "https://example.com/a"}
        t = page._RECHECK.set({"win1": {"on": "2026-12-09", "result": "current"}, "win2": {"on": "2026-12-09", "result": "newer"},
                               "bad": "x"})
        try:
            self.assertIn("as of Apr 29 · confirmed Dec 9", page._vsrc(c, "as of Apr 29"))
            self.assertIn("confirmed Dec 9", page._vsrc(c))
            self.assertNotIn("confirmed", page._vsrc({"id": "win2"}, "as of Apr 27"), "newer data found is not a confirmation")
            self.assertNotIn("confirmed", page._vsrc({"id": "other"}, "as of Apr 27"))
            self.assertEqual(page._confirmed({"id": "bad"}), "")
        finally:
            page._RECHECK.reset(t)
        self.assertNotIn("confirmed", page._vsrc(c, "as of Apr 29"), "no marks, no stamp")


class Plumbing(unittest.TestCase):
    def test_the_role_has_a_spec_for_the_eval_lanes(self):
        from scout import lifecycle, rolespecs
        self.assertEqual(lifecycle.roles_without_spec(["recheck", "play_rank", "triage"]), [])
        out = rolespecs.ROLE_SPECS["recheck"]["parse"](json.dumps({"results": [
            {"id": "a", "verdict": "current"}, {"id": "b", "verdict": "Newer"}, {"id": "c", "verdict": "maybe"}, {"verdict": "current"}]}))
        self.assertEqual(out["items"], {"a": "current", "b": "newer"})
        self.assertEqual(out["abstain"]["c"], "off_vocab")
        self.assertEqual(rolespecs.ROLE_SPECS["recheck"]["primary_model"](), config.RECHECK_MODEL)

    def test_the_workflow_takes_it_from_a_dispatch_input_and_it_is_off_by_default(self):
        import re
        with open(os.path.join(config.APP_ROOT, "..", ".github", "workflows", "monitor.yml")) as f:
            text = f.read()
        self.assertIn("SCOUT_MONITOR_RECHECK: ${{ inputs.recheck && '1' || '' }}", text)
        block = text.split("workflow_dispatch:", 1)[1].split("\njobs:", 1)[0].split("\npermissions:", 1)[0].split("\nconcurrency:", 1)[0]
        self.assertLessEqual(len(re.findall(r"^      ([a-z_]+):\s*$", block, re.M)), 25)
        self.assertFalse(config.RECHECK)


if __name__ == "__main__":
    unittest.main()


class ClosingTheLoop(unittest.TestCase):
    """12/9, the first rehearsal: the re-check found newer or contradicting data behind eight claims and
    one of them was rewritten. Two facts were graded "watch" and never reached card writing, the router
    was not told which claims were behind the data, and a contradicted claim stayed on the card."""

    MARKS = {"win1": {"result": "newer", "finding": "Projects went multiplayer on November 10, 2026."},
             "win2": {"result": "contradicted", "finding": "At-work use fell from 18% to 12%."},
             "they1": {"result": "current"}, "ver1": {"result": "unverified"}}

    def test_the_router_is_told_which_claims_are_behind_the_data(self):
        rows = monitor._recheck_rows(ITEMS, self.MARKS)
        self.assertEqual([(r["subject_key"], r["verdict"]) for r in rows],
                         [("battlecard | win1", "newer"), ("battlecard | win2", "contradicted")])
        self.assertIn("multiplayer", rows[0]["finding"])
        from scout import route
        self.assertEqual(route._recheck_note(), "", "no re-check, no note")
        t = route.RECHECK.set(rows)
        try:
            with mock.patch.object(route.judgment, "optional", return_value=None):
                self.assertEqual(route._recheck_note(), "", "no block in the pack, no note")
            with mock.patch.object(route.judgment, "optional", return_value="NOTE BLOCK"):
                note = route._recheck_note()
        finally:
            route.RECHECK.reset(t)
        self.assertIn("NOTE BLOCK", note)
        self.assertIn('"subject_key": "battlecard | win2"', note)
        self.assertIn('"verdict": "contradicted"', note)

    def test_the_note_rides_the_routing_request(self):
        from scout import route
        seen = {}

        async def _drive(user, options, role):
            seen["user"] = user
            return {"text": "{}", "cost_usd": 0.0}
        t = route.RECHECK.set(monitor._recheck_rows(ITEMS, self.MARKS))
        try:
            with mock.patch.object(route, "_drive", _drive), mock.patch.object(route.judgment, "optional", return_value="NOTE BLOCK"):
                asyncio.run(route._run_route(META, [], []))
            self.assertIn("NOTE BLOCK", seen["user"])
        finally:
            route.RECHECK.reset(t)
        with mock.patch.object(route, "_drive", _drive):
            asyncio.run(route._run_route(META, [], []))
        self.assertNotIn("NOTE BLOCK", seen["user"])

    def test_a_contradicted_claim_the_card_still_shows_is_a_needs_you_item(self):
        unchanged = [dict(c) for c in CLAIMS]
        out = monitor._recheck_unresolved(ITEMS, self.MARKS, unchanged)
        self.assertEqual([u["subject_key"] for u in out], ["battlecard | win2"], "only the contradicted one; newer is not listed")
        u = out[0]
        self.assertEqual((u["operation"], u["section"], u["zone"], u["recheck"]), ("revise", "battlecard", "where_we_win", True))
        self.assertIn("still shows it unchanged", u["held_reason"])
        self.assertIn("18% to 12%", u["judge_reason"])

    def test_a_contradicted_claim_that_was_rewritten_or_retired_is_resolved(self):
        rewritten = [dict(c, claim="**New text.**\n\nBody.") if c["id"] == "win2" else dict(c) for c in CLAIMS]
        retired = [dict(c, status="retired") if c["id"] == "win2" else dict(c) for c in CLAIMS]
        gone = [dict(c) for c in CLAIMS if c["id"] != "win2"]
        for now in (rewritten, retired, gone):
            self.assertEqual(monitor._recheck_unresolved(ITEMS, self.MARKS, now), [])


class ClosingTheLoopOnTheWritePath(OnTheWritePath):
    def test_every_grounded_fact_of_a_re_check_goes_to_card_writing_with_the_claims_named(self):
        from scout import route
        a, b, c = self.first3
        fact, alert = self.fact(severity="watch")              # the judge graded it background
        seen = {}

        def comp_arm(slug, meta, since, substantial, claims, result, sig_block=""):
            result["cost"]["materiality"] = 0.3
            return [(fact, alert)], {"kept": [fact], "cut": [], "results": []}, []

        def prop(meta, facts_with_alerts, strength_facts, claims, **k):
            seen["severities"] = [p["alert"].get("severity") for p in facts_with_alerts]
            seen["rows"] = route.RECHECK.get()
            seen["gate"] = config.CONSEQUENTIAL_FILTER
            return {"ops": [], "surface_ops": [], "no_surface": [], "no_change": [], "run_verdict": {"verdict": "routine"},
                    "floor_results": [], "verdicts": {}, "confirmed": [], "decisions": [], "cost_usd": {"route": 0.1}, "election": None}
        verdicts = {a: {"verdict": "contradicted", "finding": "Cognition says the figure no longer holds as of December 2026."},
                    b: {"verdict": "current"}, c: {"verdict": "current"}}
        with mock.patch.object(config, "RECHECK", True), mock.patch.object(config, "RECHECK_MAX_PER_RUN", 3), \
             mock.patch.object(config, "CONSEQUENTIAL_FILTER", "gate"), \
             mock.patch.object(monitor.judgment, "optional", side_effect=lambda name, subs=None: "BLOCK" if name == "monitor._RECHECK_SYSTEM" else None), \
             mock.patch.object(monitor, "_run_recheck", self._answer(verdicts)), \
             mock.patch.object(monitor, "_sensor_screen", side_effect=AssertionError("no sensors screen on a re-check")), \
             mock.patch.object(monitor, "_run_triage", side_effect=AssertionError("no window search on a re-check")), \
             mock.patch.object(monitor, "_competitor_arm", comp_arm), \
             mock.patch.object(monitor, "_my_company_facts", side_effect=AssertionError("no own-side finding here")), \
             mock.patch.object(monitor, "propagate", prop), \
             mock.patch("scout.audience.refresh", self.audience_fake([])):
            res = monitor.check(SLUG, write=True)
            seen["gate_after"] = config.CONSEQUENTIAL_FILTER
        self.assert_no_failed(res)
        self.assertEqual(seen["severities"], ["act"], "a watch-graded fact of a re-check still reaches card writing")
        self.assertEqual([(r["verdict"]) for r in seen["rows"]], ["contradicted"])
        self.assertIsNone(route.RECHECK.get(), "the note is set for the routing call only")
        self.assertEqual(seen["gate"], "shadow", "the consequentiality gate records its verdict and does not defer a re-check")
        self.assertEqual(seen["gate_after"], "gate", "and is restored after the call")
        self.assertEqual(self.alerts_on_disk()[-1]["severity"], "watch", "the feed keeps the judge's own grade")
        # nothing rewrote the contradicted claim, so it is put in front of the owner
        self.assertEqual([u["subject_key"] for u in res["recheck_unresolved"]],
                         [next(x["subject_key"] for x in self.claims0 if x["id"] == a)])


class AFindingFiledAsThePlayItself(unittest.TestCase):
    """12/9, the first live card: asked about two plays, the fact check answered with the plays' own
    keys and no soundbite. The schema dropped both, so the newer data behind them never reached a
    source check. On a re-check run such an answer is filed as a fact about the play."""

    STORED = [{"id": "p1", "subject_key": "battlecard | win | tpu-silicon-scale", "section": "battlecard", "zone": "where_we_win",
               "claim_type": "interpretation", "status": "active", "claim": "**We win on silicon.**\n\n**Soundbite:** x"}]

    def emitted(self):
        return {"subject_key": "battlecard | win | tpu-silicon-scale", "section": "battlecard", "zone": "where_we_win",
                "claim_type": "interpretation", "confidence": "high", "order": 0, "persona": "eng_led",
                "claim": "On October 28, 2026 the CEO said capacity is constrained daily and stays tight into 2027.",
                "as_of": "2026-10-28", "source_url": "https://example.com/q3", "source_tier": "primary",
                "evidence_excerpt": "We are capacity constrained on a daily basis, and we expect compute to stay tight into 2027 as demand keeps outrunning supply.",
                "status": "active"}

    def test_it_is_filed_as_a_fact_under_its_own_key(self):
        c = monitor._refile_as_fact(self.emitted(), self.STORED)
        self.assertEqual((c["section"], c["zone"], c["persona"], c["claim_type"]), ("recent_moves", None, None, "fact"))
        self.assertEqual(c["subject_key"], "battlecard | win | tpu-silicon-scale | fact", "never the play's own key")
        again = monitor._refile_as_fact(dict(c), self.STORED)
        self.assertEqual(again["subject_key"], c["subject_key"], "filing twice changes nothing")
        new = monitor._refile_as_fact(dict(self.emitted(), subject_key="aws | trainium | new"), self.STORED)
        self.assertEqual(new["subject_key"], "aws | trainium | new", "a key the card does not hold is kept")

    def _arm(self, recheck_on):
        async def mat(meta, since, substantial, claims, extra=""):
            return {"text": json.dumps({"material": [{"claim": self.emitted(), "alert": {"severity": "act", "headline": "h"}}], "immaterial": []}),
                    "cost_usd": 0.1}
        sent = {}

        def ground(to_ground):
            sent["keys"] = [(c["subject_key"], c["section"]) for c in to_ground]
            return {"kept": list(to_ground), "cut": [], "results": [], "failed": []}
        result = {"cost": {}}
        with mock.patch.object(config, "RECHECK", recheck_on), mock.patch.object(monitor, "_run_materiality", mat), \
             mock.patch.object(monitor, "_ground_best", ground):
            try:
                monitor._competitor_arm_one(SLUG, META, "2026-10-01", [{"signal": "s"}], self.STORED, result)
            except Exception:
                pass                                            # what follows the source check is not under test
        return sent.get("keys"), result.get("materiality_schema_rejected")

    def test_on_a_re_check_the_finding_reaches_the_source_check(self):
        keys, rejected = self._arm(True)
        self.assertEqual(keys, [("battlecard | win | tpu-silicon-scale | fact", "recent_moves")])
        self.assertEqual(rejected, [])

    def test_an_ordinary_morning_is_unchanged(self):
        keys, rejected = self._arm(False)
        self.assertEqual(keys, [])
        self.assertEqual(len(rejected), 1)
        self.assertIn("Soundbite", rejected[0])


class TheStampNeverReadsAsTomorrow(unittest.TestCase):
    def test_an_evening_run_stamped_with_the_next_utc_day_shows_today_in_pacific_time(self):
        from datetime import date
        from scout import page
        t = page._RECHECK.set({"c1": {"on": "2026-12-10", "result": "current"}})
        try:
            self.assertEqual(page._confirmed({"id": "c1"}, today=date(2026, 12, 9)), "confirmed Dec 9")
            self.assertEqual(page._confirmed({"id": "c1"}, today=date(2026, 12, 12)), "confirmed Dec 10")
            self.assertTrue(page._confirmed({"id": "c1"}).startswith("confirmed Dec "))
        finally:
            page._RECHECK.reset(t)

    def test_no_evidence_date_reads_as_tomorrow_either(self):
        from datetime import date
        from scout import page
        self.assertEqual(page._fmt_asof("2026-12-10", today=date(2026, 12, 9)), "as of Dec 9")
        self.assertEqual(page._fmt_asof("2026-11-02", today=date(2026, 12, 9)), "as of Nov 2")
        self.assertEqual(page._fmt_asof("2026-12-10T02:00:00", today=date(2026, 12, 11)), "as of Dec 10")
        self.assertEqual(page._fmt_asof(None), "")
        self.assertEqual(page._fmt_asof("not a date"), "")
        self.assertEqual(page._fmt_asof(20261210), "")


class NoFactIsDatedAfterTheDayItWasFound(unittest.TestCase):
    """12/10: a fact about a product retirement on December 11 was stamped December 11, a day ahead.
    The page hid it; the stored date was wrong and the product check reported it."""

    def test_a_future_stamp_becomes_the_run_day(self):
        c = monitor._no_future_date({"as_of": "2026-12-11", "claim": "Retires on December 11, 2026."}, today="2026-12-10")
        self.assertEqual(c["as_of"], "2026-12-10")
        self.assertIn("December 11", c["claim"], "the event's own date stays in the text")

    def test_today_and_the_past_are_left_alone(self):
        self.assertEqual(monitor._no_future_date({"as_of": "2026-12-10"}, today="2026-12-10")["as_of"], "2026-12-10")
        self.assertEqual(monitor._no_future_date({"as_of": "2026-09-22"}, today="2026-12-10")["as_of"], "2026-09-22")
        self.assertEqual(monitor._no_future_date({}, today="2026-12-10"), {})
        self.assertEqual(monitor._no_future_date({"as_of": None}, today="2026-12-10"), {"as_of": None})
