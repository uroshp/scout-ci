"""Detection-gate invariants born from the 2026-07-01 Fable-lift miss: the deterministic
escalation floor (a tracked-subject candidate escalates regardless of the cheap triage grade),
my_company about-tag normalization (company-name tags must not slip through the competitor arm),
and window-hold semantics (an unrelated alert or one empty re-scan must never erase a held
window; abandonment is bounded and loud). Run from v2/:  python -m unittest discover -s tests
"""
import json
import unittest
from unittest import mock

from scout import config, monitor


class EscalationFloor(unittest.TestCase):
    CLAIMS = [{"subject_key": "objection | model-govt-disable-fable-mythos | current"},
              {"subject_key": "openai | ipo-filing | 2026"}]

    def test_minor_grade_on_tracked_subject_is_forced_substantial(self):
        c = [{"subject_key": "objection | model-govt-disable-fable-mythos | current",
              "substantial": False}]
        monitor._escalation_floor(c, self.CLAIMS)
        self.assertTrue(c[0]["substantial"])
        self.assertEqual(c[0]["escalated_by"], "tracked_subject_floor")

    def test_new_and_missing_subject_keys_keep_their_grade(self):
        c = [{"subject_key": "NEW", "substantial": False},
             {"substantial": False}]                      # the 7/1 candidate omitted the field
        monitor._escalation_floor(c, self.CLAIMS)
        self.assertFalse(c[0]["substantial"])
        self.assertFalse(c[1]["substantial"])
        self.assertNotIn("escalated_by", c[0])

    def test_already_substantial_is_untouched(self):
        c = [{"subject_key": "openai | ipo-filing | 2026", "substantial": True}]
        monitor._escalation_floor(c, self.CLAIMS)
        self.assertTrue(c[0]["substantial"])
        self.assertNotIn("escalated_by", c[0])


class MyCompanyTag(unittest.TestCase):
    def test_literal_my_company_tag(self):
        self.assertTrue(monitor._is_mine({"about": "my_company"}, "Anthropic"))

    def test_company_name_tag_counts_as_mine(self):
        # 7/1: the same Anthropic story was tagged "anthropic" one run and "my_company" the next;
        # the name-tagged one routed through the competitor arm.
        self.assertTrue(monitor._is_mine({"about": "Anthropic"}, "Anthropic"))
        self.assertTrue(monitor._is_mine({"about": " anthropic "}, "Anthropic"))

    def test_competitor_tag_is_not_mine(self):
        self.assertFalse(monitor._is_mine({"about": "competitor"}, "Anthropic"))
        self.assertFalse(monitor._is_mine({"about": "OpenAI"}, "Anthropic"))

    def test_no_my_company_configured(self):
        self.assertFalse(monitor._is_mine({"about": "Anthropic"}, None))
        self.assertTrue(monitor._is_mine({"about": "my_company"}, None))


class WindowHold(unittest.TestCase):
    """unresolved_since must survive unrelated alerts and empty re-scans, resolve on a matching
    alert, and abandon loudly (never silently) at MONITOR_MAX_UNRESOLVED_RETRIES."""

    def setUp(self):
        self.assertGreaterEqual(config.MONITOR_MAX_UNRESOLVED_RETRIES, 2)

    def _held_meta(self, attempts=1, subjects=("anthropic | government-foreign-access-ban",)):
        return {"unresolved_since": "2026-06-27", "unresolved_attempts": attempts,
                "unresolved_subjects": list(subjects)}

    def test_unrelated_alert_keeps_the_window(self):
        meta, result = self._held_meta(), {}
        monitor._resolve_or_hold(meta, [{"subject_key": "github-copilot | billing-backlash"}], result)
        self.assertEqual(meta["unresolved_since"], "2026-06-27")
        self.assertEqual(meta["unresolved_attempts"], 2)
        self.assertIn("unresolved_held", result)

    def test_matching_alert_resolves_the_window(self):
        meta, result = self._held_meta(), {}
        monitor._resolve_or_hold(meta, [{"subject_key": "anthropic | government-foreign-access-ban"}], result)
        self.assertNotIn("unresolved_since", meta)
        self.assertNotIn("unresolved_attempts", meta)
        self.assertNotIn("unresolved_subjects", meta)
        self.assertIn("unresolved_resolved", result)

    def test_legacy_window_without_subjects_is_kept(self):
        # Pre-fix holds stored no subjects; nothing can match, so they persist to the bound.
        meta, result = {"unresolved_since": "2026-06-27", "unresolved_attempts": 1}, {}
        monitor._resolve_or_hold(meta, [{"subject_key": "github-copilot | billing-backlash"}], result)
        self.assertEqual(meta["unresolved_since"], "2026-06-27")

    def test_no_window_is_a_noop(self):
        meta, result = {"last_checked": "2026-07-01T11:00:00"}, {}
        monitor._resolve_or_hold(meta, [{"subject_key": "x"}], result)
        self.assertEqual(meta, {"last_checked": "2026-07-01T11:00:00"})
        self.assertEqual(result, {})

    def test_bound_abandons_loudly_and_clears(self):
        meta, result = self._held_meta(attempts=config.MONITOR_MAX_UNRESOLVED_RETRIES - 1), {}
        monitor._hold_window(meta, "2026-06-27", result)
        self.assertNotIn("unresolved_since", meta)
        self.assertNotIn("unresolved_subjects", meta)
        self.assertIn("abandoned_window", result)
        self.assertEqual(result["abandoned_window"]["subjects"],
                         ["anthropic | government-foreign-access-ban"])

    def test_hold_below_bound_increments(self):
        meta, result = self._held_meta(attempts=0), {}
        monitor._hold_window(meta, "2026-06-27", result)
        self.assertEqual(meta["unresolved_attempts"], 1)
        self.assertEqual(result["unresolved_held"], {"since": "2026-06-27", "attempt": 1})


if __name__ == "__main__":
    unittest.main()


class RunControls(unittest.TestCase):
    """SCOUT_MONITOR_SLUGS / force (2026-09-28): a dry test run or a signal-triggered run checks only
    the named cards; the scheduled run (no slugs) is unchanged."""

    def test_slug_filter_checks_only_the_named_cards(self):
        from scout import monitor
        seen = []
        def fake_check(slug, write=False):
            seen.append(slug)
            return {"slug": slug, "alerts": [], "material": [], "cost": {"triage": 0.1, "materiality": 0.0},
                    "decisions": [], "no_change": True, "my_company_error": None}
        with mock.patch("scout.display.list_battlecards", return_value=["a", "b", "c"]), \
             mock.patch.object(monitor, "check", side_effect=fake_check), \
             mock.patch.object(monitor.store, "load_meta", return_value={"monitored": True}), \
             mock.patch.object(monitor, "_persist_run_cost"), \
             mock.patch("scout.conseq.maybe_notify_ready"), \
             mock.patch("scout.notify.send_digest"):
            out = monitor._run_all_impl(write=False, send=False, email_dry_run=True, force=True, slugs=["b"])
        self.assertEqual(seen, ["b"])
        self.assertEqual([r.get("skipped") for r in out if r["slug"] != "b"], ["not selected", "not selected"])

    def test_no_slugs_means_every_due_card(self):
        from scout import monitor
        seen = []
        def fake_check(slug, write=False):
            seen.append(slug)
            return {"slug": slug, "alerts": [], "material": [], "cost": {"triage": 0.1, "materiality": 0.0},
                    "decisions": [], "no_change": True, "my_company_error": None}
        with mock.patch("scout.display.list_battlecards", return_value=["a", "b"]), \
             mock.patch.object(monitor, "check", side_effect=fake_check), \
             mock.patch.object(monitor.store, "load_meta", return_value={"monitored": True}), \
             mock.patch.object(monitor, "_persist_run_cost"), \
             mock.patch("scout.conseq.maybe_notify_ready"), \
             mock.patch("scout.notify.send_digest"):
            monitor._run_all_impl(write=False, send=False, email_dry_run=True, force=True)
        self.assertEqual(seen, ["a", "b"])


class LiveMode(unittest.TestCase):
    """The authorship judge goes LIVE (decided 2026-09-28, wired 2026-09-29): confirmed ops apply
    through the review path's protections (anchor refresh + provenance gate), and the run sends ONE
    cumulative FYI plus ONE "needs you" email only when something needs him. Nothing per card."""

    @staticmethod
    def _res(slug, alerts=(), decisions=(), applied=(), provenance=(), health=None, gated=None):
        return {"slug": slug, "alerts": list(alerts), "material": [], "cost": {"triage": 0.1, "materiality": 0.2},
                "no_change": not alerts, "my_company_error": None, "pipeline_health": health, "last_checked": "t",
                "propagation": {"decisions": list(decisions), "applied": list(applied), "held": [], "skipped": [],
                                "provenance_issues": list(provenance), "gated": gated, "run_verdict": None}}

    def test_one_fyi_and_one_issues_email_per_run(self):
        from scout import monitor, config
        ok_op = {"subject_key": "x | y", "operation": "revise", "judge_verdict": "confirm", "new_text": "n", "old_text": "o", "feed_note": "moved"}
        held_op = {"subject_key": "h | h", "operation": "add", "judge_verdict": "confirm", "held_for_format": True, "new_text": "long", "held_reason": "over cap"}
        results = {
            "a": self._res("a", alerts=[{"headline": "price", "old_value": "1", "new_value": "2"}], decisions=[ok_op, held_op], applied=[{"subject_key": "x | y", "operation": "revise"}]),
            "b": self._res("b", decisions=[{"subject_key": "q | q", "operation": "revise", "judge_verdict": "gated_routine"}], gated="routine"),
            "c": self._res("c", provenance=["citation mismatch on z"], health="judge unavailable on c"),
            "d": self._res("d"),
        }
        sent = {}
        with mock.patch("scout.display.list_battlecards", return_value=list(results)), \
             mock.patch.object(monitor, "check", side_effect=lambda slug, write=False: results[slug]), \
             mock.patch.object(monitor.store, "load_meta", return_value={"monitored": True, "competitor": "X", "my_company": "Y"}), \
             mock.patch.object(monitor, "_persist_run_cost"), mock.patch("scout.conseq.maybe_notify_ready"), \
             mock.patch.object(config, "PROPAGATE_MODE", "live"), mock.patch.object(config, "CONSEQUENTIAL_FILTER", "off"), \
             mock.patch("scout.notify.send_digest") as digest, mock.patch("scout.notify.send_propagation_proposals") as props, \
             mock.patch("scout.notify.send_lead_election_fyi") as lead, mock.patch("scout.notify._dispatch") as disp, \
             mock.patch("scout.notify.send_run_fyi", side_effect=lambda cards, cost, dry_run=True, **kw: sent.__setitem__("fyi", (cards, cost, kw)) or {"sent": True}) as fyi, \
             mock.patch("scout.notify.send_run_issues", side_effect=lambda cards, dry_run=True: sent.__setitem__("issues", cards) or {"sent": True}) as iss:
            monitor._run_all_impl(write=False, send=True, email_dry_run=True, force=True)
        digest.assert_not_called(); props.assert_not_called(); lead.assert_not_called(); disp.assert_not_called()
        fyi.assert_called_once(); iss.assert_called_once()
        cards, cost, kw = sent["fyi"]
        self.assertEqual([c["slug"] for c in cards], ["a", "b"])                       # d was quiet, c had only issues
        self.assertEqual([d["subject_key"] for d in cards[0]["applied"]], ["x | y"])   # the held op is NOT in "applied"
        self.assertEqual(cards[1]["deferred_n"], 1); self.assertAlmostEqual(cost, 1.2)
        issues = sent["issues"]
        self.assertEqual([c["slug"] for c in issues], ["a", "c"])
        self.assertEqual([d["subject_key"] for d in issues[0]["held"]], ["h | h"])
        self.assertEqual(issues[1]["provenance_issues"], ["citation mismatch on z"])
        # EMAIL POLICY (2026-10-10): a propagation crash is run health (one FYI line), not a needs-you item
        self.assertNotIn("pipeline_health", issues[1]); self.assertNotIn("errors", issues[1])
        health = {h["slug"]: h for h in kw["health"]}
        self.assertTrue(any("judge unavailable on c" in n for n in health["c"]["notes"]))

    def test_an_undrafted_material_point_is_one_needs_you_item_and_no_urgent_email(self):
        from scout import monitor, config
        exhausted = {"subject_key": "lead | x", "operation": "revise", "judge_verdict": "reject", "material": True, "cure": "prose",
                     "rewrite_exhausted": True, "material_uncured": True, "rewrite_attempts": 2, "judge_reason": "three defects",
                     "attempts": [{"claim": "v1", "reason": "r1"}, {"claim": "v2", "reason": "r2"}, {"claim": "v3", "reason": "three defects"}]}
        never = {"subject_key": "obj | y", "operation": "add", "judge_verdict": "reject", "material": True, "cure": "none",
                 "rewrite_exhausted": False, "material_uncured": True, "judge_reason": "no grounded expression"}
        res = self._res("a", decisions=[exhausted, never])
        sent = {}
        with mock.patch("scout.display.list_battlecards", return_value=["a"]), \
             mock.patch.object(monitor, "check", side_effect=lambda slug, write=False: res), \
             mock.patch.object(monitor.store, "load_meta", return_value={"monitored": True, "competitor": "X", "my_company": "Y"}), \
             mock.patch.object(monitor, "_persist_run_cost"), mock.patch("scout.conseq.maybe_notify_ready"), \
             mock.patch.object(config, "PROPAGATE_MODE", "live"), mock.patch.object(config, "CONSEQUENTIAL_FILTER", "off"), \
             mock.patch("scout.notify.send_urgent_material") as urgent, mock.patch("scout.notify._dispatch") as disp, \
             mock.patch("scout.notify.send_run_fyi", return_value={"sent": False}), \
             mock.patch("scout.notify.send_run_issues", side_effect=lambda cards, dry_run=True: sent.__setitem__("issues", cards) or {"sent": True}):
            monitor._run_all_impl(write=False, send=True, email_dry_run=True, force=True)
        urgent.assert_not_called(); disp.assert_not_called()
        items = sent["issues"][0]["exhausted"]
        self.assertEqual([d["subject_key"] for d in items], ["lead | x", "obj | y"])
        self.assertIn("no grounded correct expression", items[1]["held_reason"])
        from scout import notify
        subject, text, html = notify.render_run_issues(sent["issues"])
        self.assertEqual(subject, "Scout needs you: 2 items on 1 card")
        self.assertIn("three defects", html); self.assertIn("v3", html); self.assertIn("Could not be written", html)
        for word in ("URGENT", "ERROR", "AUTHORING FAILED"):
            self.assertNotIn(word, subject + text + html)

    def test_a_rewrite_the_judge_dropped_is_not_a_needs_you_item(self):
        # 2026-12-24: the 12/17 Teams lead and the 12/24 Anthropic lead went through the rewrite loop and
        # the judge's last ruling was that leaving them out loses nothing deal-moving; both were emailed
        # as "Could not be written". Only a point the judge still calls deal-moving waits on Uroš.
        from scout import monitor, config
        dropped = {"subject_key": "lead | dropped", "operation": "revise", "judge_verdict": "reject", "material": False, "cure": "none",
                   "rewrite_exhausted": True, "material_uncured": False, "rewrite_attempts": 2, "judge_reason": "dropping it is correct"}
        kept = {"subject_key": "obj | kept", "operation": "revise", "judge_verdict": "reject", "material": True, "cure": "prose",
                "rewrite_exhausted": True, "material_uncured": True, "rewrite_attempts": 2, "judge_reason": "prose only"}
        unruled = {"subject_key": "obj | unruled", "operation": "add", "judge_verdict": "reject",
                   "rewrite_exhausted": True, "rewrite_attempts": 2, "judge_reason": "no ruling on materiality"}
        results = {"a": self._res("a", decisions=[dropped, kept, unruled]), "b": self._res("b", decisions=[dict(dropped)])}
        sent = {}
        with mock.patch("scout.display.list_battlecards", return_value=["a", "b"]), \
             mock.patch.object(monitor, "check", side_effect=lambda slug, write=False: results[slug]), \
             mock.patch.object(monitor.store, "load_meta", return_value={"monitored": True, "competitor": "X", "my_company": "Y"}), \
             mock.patch.object(monitor, "_persist_run_cost"), mock.patch("scout.conseq.maybe_notify_ready"), \
             mock.patch.object(config, "PROPAGATE_MODE", "live"), mock.patch.object(config, "CONSEQUENTIAL_FILTER", "off"), \
             mock.patch("scout.notify.send_urgent_material") as urgent, mock.patch("scout.notify._dispatch") as disp, \
             mock.patch("scout.notify.send_run_fyi", return_value={"sent": False}), \
             mock.patch("scout.notify.send_run_issues", side_effect=lambda cards, dry_run=True: sent.__setitem__("issues", cards) or {"sent": True}):
            monitor._run_all_impl(write=False, send=True, email_dry_run=True, force=True)
        urgent.assert_not_called(); disp.assert_not_called()
        self.assertEqual([c["slug"] for c in sent["issues"]], ["a"])              # card b had only the dropped rewrite
        self.assertEqual([d["subject_key"] for d in sent["issues"][0]["exhausted"]], ["obj | kept", "obj | unruled"])
        from scout import notify
        subject, text, html = notify.render_run_issues(sent["issues"])
        self.assertEqual(subject, "Scout needs you: 2 items on 1 card")
        self.assertNotIn("lead | dropped", text)

    def test_review_mode_emails_are_unchanged(self):
        from scout import monitor, config
        res = self._res("a", alerts=[{"headline": "price"}], decisions=[{"subject_key": "x | y", "operation": "revise", "judge_verdict": "confirm", "new_text": "n"}])
        with mock.patch("scout.display.list_battlecards", return_value=["a"]), \
             mock.patch.object(monitor, "check", side_effect=lambda slug, write=False: res), \
             mock.patch.object(monitor.store, "load_meta", return_value={"monitored": True}), \
             mock.patch.object(monitor, "_persist_run_cost"), mock.patch("scout.conseq.maybe_notify_ready"), \
             mock.patch.object(config, "PROPAGATE_MODE", "review"), mock.patch.object(config, "CONSEQUENTIAL_FILTER", "off"), \
             mock.patch("scout.notify.send_digest") as digest, mock.patch("scout.notify.send_propagation_proposals") as props, \
             mock.patch("scout.notify.send_run_fyi") as fyi, mock.patch("scout.notify.send_run_issues") as iss:
            monitor._run_all_impl(write=False, send=True, email_dry_run=True, force=True)
        digest.assert_called_once(); props.assert_called_once(); fyi.assert_not_called(); iss.assert_not_called()


class LiveApplyGate(unittest.TestCase):
    def test_provenance_failure_writes_nothing_and_is_reported(self):
        from scout import monitor
        src = __import__("inspect").getsource(monitor)
        i = src.find('config.PROPAGATE_MODE == "live" and prop["confirmed"]')
        block = src[i:i + 2600]
        self.assertIn("refresh_anchor_facts(", block); self.assertIn("provenance_issues(", block)
        self.assertIn("new_claims = pre_claims", block)                      # gate failed: card keeps its state
        self.assertIn('result["propagation"]["provenance_issues"] = issues', block)


class SignalsInTheRun(unittest.TestCase):
    """WS3: open signals and the hiring context reach triage and materiality; alerts from a
    signal's document carry `triggered_by`; a write consumes the signals."""

    def test_block_and_stamp(self):
        from scout import monitor, config
        opened = [{"kind": "filing", "summary": "New 8-K filed 2026-09-29", "source_url": "https://www.sec.gov/Archives/edgar/data/1108524/000110852426000205/x.htm",
                   "accession": "0001108524-26-000205", "source_class": "filing", "filed": "2026-09-29", "fingerprint": "f1", "detected_at": "t"}]
        with mock.patch.object(config, "SIGNALS_ENABLED", True), mock.patch("scout.signals.open_signals", return_value=opened), \
             mock.patch("scout.signals.context_block", return_value="\n\nHIRING CONTEXT (…): - ashby board: 40 open roles, net +2"):
            block, got = monitor._signals_block("s")
            ctx = monitor._hiring_context("s")
        self.assertIn("SIGNALS TO INVESTIGATE FIRST", block); self.assertIn("New 8-K", block); self.assertEqual(got, opened)
        self.assertNotIn("HIRING CONTEXT", block)                                     # hiring never reaches triage
        self.assertIn("HIRING CONTEXT", ctx)                                          # it goes to materiality / the own-side pass
        with mock.patch.object(config, "SIGNALS_ENABLED", False):
            self.assertEqual(monitor._signals_block("s"), ("", []))
        alerts = [{"source_url": "https://www.sec.gov/Archives/edgar/data/1108524/000110852426000205/x.htm", "headline": "a"},
                  {"source_url": "https://www.cnbc.com/x", "headline": "b"}]
        out = monitor._stamp_triggers(alerts, opened)
        self.assertEqual(out[0]["triggered_by"]["kind"], "filing"); self.assertNotIn("triggered_by", out[1])
        with mock.patch("scout.signals.consume") as c:
            monitor._consume_signals("s", opened, "2026-09-29T11:00:00"); c.assert_called_once_with("s", "2026-09-29T11:00:00", ["f1"])


class DispatchedRun(unittest.TestCase):
    """A signal-dispatched run is QUIET (no emails of its own; findings ride the next scheduled
    FYI) and counts as the day's check for the due gate."""

    def _res(self, slug, alerts=()):
        return {"slug": slug, "alerts": list(alerts), "material": [], "cost": {"triage": 0.4}, "no_change": not alerts, "my_company_error": None,
                "pipeline_health": None, "last_checked": "t", "propagation": {"decisions": [], "applied": [], "held": [], "skipped": [], "gated": None, "run_verdict": None}}

    def test_quiet_run_stashes_and_the_next_run_sends_it(self):
        from scout import monitor, config
        files = {}
        st_read = lambda p: files.get(p)
        st_update = lambda p, tx, msg, **kw: files.__setitem__(p, tx(files.get(p))) or True
        st_write = lambda p, text, msg, **kw: files.__setitem__(p, text) or True
        res_a = self._res("a", alerts=[{"headline": "8-K: guidance raised", "triggered_by": {"kind": "filing", "summary": "New 8-K"}}])
        common = [mock.patch("scout.display.list_battlecards", return_value=["a"]), mock.patch.object(monitor.store, "load_meta", return_value={"monitored": True, "competitor": "X", "my_company": "Y"}),
                  mock.patch.object(monitor, "_persist_run_cost"), mock.patch("scout.conseq.maybe_notify_ready"),
                  mock.patch.object(config, "PROPAGATE_MODE", "live"), mock.patch.object(config, "CONSEQUENTIAL_FILTER", "off"),
                  mock.patch("scout.selfserve.read_data", side_effect=st_read), mock.patch("scout.selfserve.update_data", side_effect=st_update),
                  mock.patch("scout.selfserve.write_data", side_effect=st_write)]
        from contextlib import ExitStack
        with ExitStack() as es:
            for c in common:
                es.enter_context(c)
            es.enter_context(mock.patch.object(monitor, "check", side_effect=lambda slug, write=False: res_a))
            fyi = es.enter_context(mock.patch("scout.notify.send_run_fyi")); iss = es.enter_context(mock.patch("scout.notify.send_run_issues"))
            urg = es.enter_context(mock.patch("scout.notify.send_urgent_material"))
            es.enter_context(mock.patch.dict(monitor.os.environ, {"SCOUT_MONITOR_REASON": "New 8-K filed"}))
            monitor._run_all_impl(write=True, send=True, email_dry_run=True, force=True, slugs=["a"], quiet=True)
        fyi.assert_not_called(); iss.assert_not_called(); urg.assert_not_called()
        stash = json.loads(files["signals/_pending_fyi.json"])
        self.assertEqual(len(stash), 1); self.assertEqual(stash[0]["fyi_cards"][0]["slug"], "a"); self.assertEqual(stash[0]["reason"], "New 8-K filed")
        self.assertNotIn("meta", stash[0]["fyi_cards"][0])
        sent = {}
        with ExitStack() as es:
            for c in common:
                es.enter_context(c)
            es.enter_context(mock.patch.object(monitor, "check", side_effect=lambda slug, write=False: self._res("a")))
            es.enter_context(mock.patch("scout.notify.send_run_fyi", side_effect=lambda cards, cost, dry_run=True, **kw: sent.__setitem__("fyi", (cards, cost)) or sent.__setitem__("kw", kw) or {"sent": True}))
            es.enter_context(mock.patch("scout.notify.send_run_issues", return_value={"sent": False}))
            monitor._run_all_impl(write=True, send=True, email_dry_run=True, force=True)               # the scheduled run
        cards, cost = sent["fyi"]
        self.assertEqual([c["slug"] for c in cards], ["a"]); self.assertEqual(cards[0]["alerts"][0]["headline"], "8-K: guidance raised")
        self.assertEqual(cards[0]["meta"]["competitor"], "X")                                              # meta re-attached
        # 2026-12-10: this run's cost and the earlier run's are reported apart, and the stashed card
        # carries its run's stamp so the email can fold it into the card's one section
        self.assertAlmostEqual(cost, 0.4)
        self.assertAlmostEqual(sent["kw"].get("earlier_cost"), 0.4)
        self.assertTrue(cards[0].get("dispatched"))
        self.assertEqual(json.loads(files["signals/_pending_fyi.json"]), [])                                # cleared once taken
        # the lifecycle audit of a written run lands in the SAME fake store (2026-10-10: it reached the real one)
        self.assertGreaterEqual(len([p for p in files if p.startswith("lifecycle/")]), 1)   # both runs may share a second
        from scout import selfserve
        self.assertFalse(selfserve.use_github())                                                           # never under the runner

    def test_due_gate_counts_a_signal_run(self):
        from scout import monitor, config
        from datetime import datetime
        now = datetime(2026, 9, 29, 11, 2)                                                               # 2 min after the 11:00 UTC anchor
        with mock.patch.object(config, "MONITOR_SKIP_WEEKDAYS", []), mock.patch.object(config, "MONITOR_ANCHORS_UTC", ["11:00"]):
            self.assertTrue(monitor._is_due({"last_checked": "2026-09-28T21:00:00"}, now))                # a plain check last evening: due
            self.assertFalse(monitor._is_due({"last_checked": "2026-09-28T21:00:00", "last_check_reason": "signal"}, now))   # a signal run 14 h ago serves this anchor
            self.assertTrue(monitor._is_due({"last_checked": "2026-09-28T09:00:00", "last_check_reason": "signal"}, now))    # 26 h ago: due again
            self.assertFalse(monitor._is_due({"last_checked": "2026-09-29T11:00:30", "last_check_reason": "scheduled"}, now))
