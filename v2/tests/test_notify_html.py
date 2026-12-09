"""Rich HTML emails (2026-07-31): the plain-text WHAT-CHANGED diff was unreadable, so the owner's
emails now carry a scannable HTML alternative (additions bold-green highlighted, removals struck
red) with the plain text as fallback. These tests pin the diff rendering, HTML-escaping (email
bodies embed fact text + URLs, so XSS-escaping is load-bearing), and that send_* pass html to
_dispatch. All dry-run — no network. Run from v2/:

    python -m unittest discover -s tests
"""
import unittest

from scout import notify

META = {"my_company": "Anthropic", "competitor": "OpenAI"}
_GREEN = "#1a7f37"      # additions
_RED = "#b0301c"        # removals


class DiffHtml(unittest.TestCase):
    def test_insert_is_bold_green(self):
        h = notify._diff_html("Opus at $5", "Opus 5 at $5")
        self.assertIn(_GREEN, h)
        self.assertIn("font-weight:700", h)
        self.assertIn("5", h)

    def test_delete_is_struck_red_in_parentheses(self):
        h = notify._diff_html("Opus 4.8 at $5", "Opus at $5")
        self.assertIn(_RED, h)
        self.assertIn("line-through", h)
        self.assertIn("(<span", h)          # removals wrapped in parentheses
        self.assertIn("</span>)", h)

    def test_unchanged_words_are_plain(self):
        h = notify._diff_html("Opus 4.8 at $5", "Opus 5 at $5")
        # 'Opus', 'at', '$5' unchanged -> not inside any colored span
        self.assertNotIn(f'<span style="{notify._C_ADD}">Opus', h)

    def test_replace_shows_old_then_new(self):
        h = notify._diff_html("cost 4.8", "cost 5")
        self.assertIn(_RED, h)          # 4.8 struck
        self.assertIn(_GREEN, h)        # 5 added

    def test_pure_addition_when_no_old(self):
        h = notify._diff_html(None, "brand new claim")
        self.assertIn(_GREEN, h)
        self.assertIn("brand new claim", h)

    def test_html_escaped(self):
        h = notify._diff_html("a", "a <script>x</script> & b")
        self.assertNotIn("<script>x", h)
        self.assertIn("&lt;script&gt;", h)


class ProposalsHtml(unittest.TestCase):
    D = [{"operation": "revise", "section": "pricing", "zone": None, "change_kind": "update",
          "subject_key": "anthropic | api-list-price | current",
          "old_text": "Opus 4.8 at $5/$25.", "new_text": "Opus 5 at $5/$25, same price.",
          "judge_reason": "clean reconcile", "trigger_source_url": "https://a/x"}]

    def test_revise_shows_tracked_changes_paragraph(self):
        h = notify.render_propagation_proposals_html("slug", META, self.D)
        self.assertIn("Edited paragraph", h)
        self.assertIn(_GREEN, h)                     # additions green
        self.assertIn("line-through", h)             # removals struck
        self.assertNotIn("<details", h)              # no redundant collapsed full-text block
        self.assertIn("api-list-price", h)           # subject_key shown

    def test_add_is_shown_plainly_not_all_green(self):
        add = [{"operation": "add", "section": "battlecard", "zone": "where_we_win",
                "subject_key": "x | y | z", "old_text": None,
                "new_text": "A brand new play with several words."}]
        h = notify.render_propagation_proposals_html("slug", META, add)
        self.assertIn("New (all content is added)", h)
        self.assertNotIn(_GREEN, h)                  # an add is NOT rendered as a green diff
        self.assertIn("A brand new play", h)

    def test_feed_note_and_judge_are_own_readable_blocks(self):
        d = [dict(self.D[0], feed_note="the feed note text")]
        h = notify.render_propagation_proposals_html("slug", META, d)
        self.assertIn('<div style="font-weight:600">Feed note</div>', h)
        self.assertIn('<div style="font-weight:600">Judge</div>', h)
        self.assertNotIn("font-size:13px;margin-top:6px\">Feed note:", h)   # not the old tiny-grey inline

    def test_exhausted_and_held_are_red_amber_callouts(self):
        h = notify.render_propagation_proposals_html(
            "slug", META, [],
            exhausted=[{"operation": "add", "section": "obj", "subject_key": "a|b|c",
                        "attempts": [{"reason": "invented", "claim": "bad"}]}],
            held=[{"operation": "add", "section": "obj", "subject_key": "d|e|f",
                   "hold_reason": "over cap", "new_text": "held text"}])
        self.assertIn("AUTHORING FAILED", h)
        self.assertIn("NEEDS CURING", h)
        self.assertIn(_RED, h)

    def test_body_text_is_escaped(self):
        d = [{"operation": "add", "section": "x", "subject_key": "a|b|c",
              "new_text": "<script>evil</script> & co"}]
        h = notify.render_propagation_proposals_html("s", META, d)
        self.assertNotIn("<script>evil", h)
        self.assertIn("&lt;script&gt;", h)


class DigestAndUrgentHtml(unittest.TestCase):
    def test_digest_shows_old_to_new_delta(self):
        h = notify.render_digest_html(META, [{"severity": "act", "headline": "Opus 5 shipped",
                                              "old_value": "Opus 4.8", "new_value": "Opus 5",
                                              "so_what": "update refs", "source_url": "https://x"}])
        self.assertIn(_RED, h)          # old struck
        self.assertIn(_GREEN, h)        # new highlighted
        self.assertIn("Opus 5 shipped", h)

    def test_urgent_leads_with_judge_diagnosis(self):
        h = notify.render_urgent_material_html("s", META, [{"operation": "add", "section": "obj",
            "subject_key": "o|c|current", "cure": "none",
            "judge_reason": "the material point and the correct grounded approach",
            "attempts": [{"claim": "bad draft"}]}])
        self.assertIn("diagnosis", h.lower())
        self.assertIn("correct grounded approach", h)
        self.assertIn(_RED, h)


class DispatchHtml(unittest.TestCase):
    def test_dry_run_preview_carries_html(self):
        out = notify._dispatch("subj", "plain body", dry_run=True, html="<b>rich</b>")
        self.assertFalse(out["sent"])
        self.assertEqual(out["preview"], "plain body")   # text fallback preserved
        self.assertEqual(out["html"], "<b>rich</b>")

    def test_html_is_optional_backcompat(self):
        out = notify._dispatch("subj", "plain only", dry_run=True)
        self.assertIsNone(out["html"])

    def test_sends_pass_html_through(self):
        p = notify.send_propagation_proposals("s", META, ProposalsHtml.D, dry_run=True)
        self.assertIn(_GREEN, p["html"])                 # the rich diff reached dispatch
        d = notify.send_digest(META, [{"severity": "act", "headline": "h", "old_value": "a",
                                       "new_value": "b"}], dry_run=True)
        self.assertIn(_GREEN, d["html"])


if __name__ == "__main__":
    unittest.main()


class RunHealthAndRehearsal(unittest.TestCase):
    """2026-10-03: the FYI footer carries every checked card's step table; a rehearsal marks every
    email subject so the inbox shows exactly what the morning would have sent, labelled."""

    def test_health_footer_lists_failures_and_collapses_clean_cards(self):
        health = [
            {"slug": "a", "meta": {"my_company": "A", "competitor": "B"}, "steps": [{"step": "triage", "status": "ran"}, {"step": "write", "status": "ran"}]},
            {"slug": "c", "meta": {"my_company": "C", "competitor": "D"}, "steps": [{"step": "triage", "status": "ran"},
                                                                                   {"step": "audience", "status": "failed", "detail": "NameError: name 'today' is not defined"}]},
            {"slug": "e", "meta": {"my_company": "E", "competitor": "F"}, "skipped": "not monitored"},
            {"slug": "g", "meta": {"my_company": "G", "competitor": "H"}, "steps": [{"step": "triage", "status": "failed", "detail": "x"}], "error": "RuntimeError: store down"},
        ]
        cards = [{"meta": {"my_company": "A", "competitor": "B"}, "alerts": [{"headline": "h", "subject_key": "s", "old_value": "1", "new_value": "2"}], "applied": []}]
        subject, text, html = notify.render_run_fyi(cards, 3.21, health=health)
        self.assertIn("Run health:", text)
        self.assertIn("1 card checked, every step ran or was skipped by design", text)
        # EMAIL POLICY (2026-10-10): plain words, never ERROR or FAILED; the footer is coloured, not red-alarmed
        self.assertIn("audience did not finish (NameError", text)
        self.assertIn("not checked this morning, the check did not finish (RuntimeError: store down", text)
        self.assertIn("skipped (not monitored)", text)
        self.assertIn("Run health:", html)
        self.assertIn("#8a4a1c", html)                                     # something did not finish: the footer is coloured
        for word in ("ERROR", "FAILED", "URGENT"):
            self.assertNotIn(word, text)
        self.assertNotIn("today' is not defined", subject)                  # the subject stays the headline
        # notes (an abandoned window, a ceiling deferral) are one line each, and lifecycle rules are named per card
        health2 = [{"slug": "a", "meta": {"my_company": "A", "competitor": "B"}, "steps": [{"step": "triage", "status": "ran"}],
                    "notes": ["found but never verified against a source in 3 mornings of re-checks since 2026-10-06; no longer re-checked: Argon GA"]}]
        lc = {"verdict": "RED", "summary": "1 of 7 cards failed a rule", "cards": [{"slug": "a", "failed": True, "invariants": [
            {"id": "A1", "rule": "focus coverage", "status": "fail", "evidence": "0 focus searches"}]}]}
        _, text2, html2 = notify.render_run_fyi([], 0.0, health=health2, lifecycle=lc)
        self.assertIn("no longer re-checked: Argon GA", text2)
        self.assertIn("Lifecycle audit: RED, 1 of 7 cards failed a rule", text2)
        self.assertIn("a: rule A1 did not hold, focus coverage (0 focus searches)", text2)
        self.assertFalse(notify._health_clean(health2)); self.assertTrue(notify._health_clean(health[:1]))

    def test_a_day_with_no_card_due_sends_nothing_and_a_forced_fyi_says_why(self):
        """2026-10-11: the Sunday run (no card due) wrote an EMPTY audit and the FYI still went out,
        "quiet run" across 0 cards. Nothing happened, so nothing is sent. When the FYI exists only
        because something did not finish or the audit did not hold, its subject says so."""
        empty = {"verdict": "EMPTY", "summary": "0 check(s) on 0 card(s), 0 failed", "cards": []}
        self.assertEqual(notify.send_run_fyi([], 0.0, dry_run=True, health=[], lifecycle=empty), {"sent": False, "reason": "nothing to report"})
        self.assertEqual(notify.send_run_fyi([], 0.0, dry_run=True, health=[], lifecycle=None), {"sent": False, "reason": "nothing to report"})
        green = {"verdict": "GREEN", "summary": "3 check(s) on 3 card(s), 0 failed", "cards": []}
        clean = [{"slug": "a", "meta": {"my_company": "A", "competitor": "B"}, "steps": [{"step": "triage", "status": "ran"}], "notes": []}]
        self.assertEqual(notify.send_run_fyi([], 0.0, dry_run=True, health=clean, lifecycle=green), {"sent": False, "reason": "nothing to report"})
        # red or amber still forces the FYI out, and the subject names it instead of "quiet run"
        red = {"verdict": "RED", "summary": "1 of 3 cards failed a rule", "cards": [{"slug": "a", "failed": True, "invariants": [
            {"id": "A1", "rule": "focus coverage", "status": "fail", "evidence": "0 focus searches"}]}]}
        r = notify.send_run_fyi([], 0.0, dry_run=True, health=clean, lifecycle=red)
        self.assertNotEqual(r.get("reason"), "nothing to report")
        self.assertEqual(r["subject"], "Scout this morning: nothing new on any card; lifecycle audit RED")   # the fact first (2026-12-09)
        amber = dict(red, verdict="AMBER")
        self.assertEqual(notify.render_run_fyi([], 0.0, health=clean, lifecycle=amber)[0], "Scout this morning: nothing new on any card; lifecycle audit AMBER")
        # something that did not finish: the subject is the footer's first line, never ERROR or FAILED
        unwell = [{"slug": "a", "meta": {"my_company": "A", "competitor": "B"}, "steps": [{"step": "triage", "status": "ran"},
                   {"step": "propagation", "status": "failed", "detail": "TimeoutError"}], "notes": []}]
        r2 = notify.send_run_fyi([], 0.0, dry_run=True, health=unwell, lifecycle=green)
        self.assertNotEqual(r2.get("reason"), "nothing to report")
        self.assertTrue(r2["subject"].startswith("Scout this morning: nothing new on any card; A vs B: propagation did not finish"), r2["subject"])
        for word in ("ERROR", "FAILED", "URGENT", "quiet run"):
            self.assertNotIn(word, r2["subject"])
        # both reasons at once, in one subject; a morning with material changes keeps its headline
        both = notify.render_run_fyi([], 0.0, health=unwell, lifecycle=red)[0]
        self.assertIn("propagation did not finish", both); self.assertIn("lifecycle audit RED", both)
        cards = [{"meta": {"my_company": "A", "competitor": "B"}, "alerts": [{"headline": "h", "subject_key": "s"}], "applied": []}]
        self.assertEqual(notify.render_run_fyi(cards, 1.0, health=unwell, lifecycle=red)[0], "Scout this morning: 1 material change (1 card)")

    def test_clean_health_footer_is_muted(self):
        health = [{"slug": "a", "meta": {"my_company": "A", "competitor": "B"}, "steps": [{"step": "triage", "status": "ran"}]}]
        cards = [{"meta": {"my_company": "A", "competitor": "B"}, "alerts": [{"headline": "h", "subject_key": "s"}], "applied": []}]
        _, text, html = notify.render_run_fyi(cards, 1.0, health=health)
        self.assertIn("1 card checked, every step ran or was skipped by design", text)
        self.assertNotIn("#8a4a1c", html.split("Run health:")[1])

    def test_rehearsal_prefixes_every_subject_once(self):
        from unittest import mock
        from scout import config
        with mock.patch.object(config, "REHEARSAL", True), mock.patch.object(config, "ALERT_EMAIL_TO", "o@x.test"):
            r = notify._dispatch("Scout this morning: quiet run", "body", dry_run=True)
            self.assertEqual(r["subject"], "[rehearsal] Scout this morning: quiet run")
            r2 = notify._dispatch("[rehearsal] already", "body", dry_run=True)
            self.assertEqual(r2["subject"], "[rehearsal] already")
        with mock.patch.object(config, "REHEARSAL", False), mock.patch.object(config, "ALERT_EMAIL_TO", "o@x.test"):
            self.assertEqual(notify._dispatch("Scout this morning", "body", dry_run=True)["subject"], "Scout this morning")
