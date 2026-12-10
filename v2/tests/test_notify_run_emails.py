"""The run's two emails after dispatched runs (2026-12-10). The morning report said "68 material
changes, 93 card updates applied (19 cards)" for a morning run that landed 12 facts and 5 edits on 7
of 8 cards: it listed five evening runs as extra cards, counted them into the headline and added
their cost. Needs-you said 5 cards where 4 had items. Run from v2/:
    python -m unittest tests.test_notify_run_emails
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scout import notify

META_A = {"competitor": "OpenAI", "my_company": "Anthropic"}
META_B = {"competitor": "Slack", "my_company": "Microsoft Teams"}


def _alert(h):
    return {"headline": h, "old_value": "", "new_value": h, "severity": "act"}


def _applied(k):
    return {"operation": "revise", "subject_key": k, "feed_note": f"note {k}", "section": "battlecard"}


class OneSectionPerCard(unittest.TestCase):
    def cards(self):
        return [
            {"slug": "a", "meta": META_A, "alerts": [_alert("evening one"), _alert("evening two")], "applied": [_applied("e1")],
             "dispatched": "2026-12-10T01:22:36"},
            {"slug": "b", "meta": META_B, "alerts": [_alert("evening b")], "applied": [], "dispatched": "2026-12-10T01:08:28"},
            {"slug": "a", "meta": META_A, "alerts": [_alert("later evening")], "applied": [_applied("e2"), _applied("e3")],
             "dispatched": "2026-12-10T02:00:22"},
            {"slug": "a", "meta": META_A, "alerts": [_alert("this morning")], "applied": [_applied("m1")]},
        ]

    def test_entries_of_one_card_fold_into_one(self):
        merged = notify.merge_cards(self.cards())
        self.assertEqual([c["slug"] for c in merged], ["a", "b"])
        a = merged[0]
        self.assertEqual(len(a["alerts"]), 4)
        self.assertEqual([x.get("earlier") for x in a["alerts"]],
                         ["2026-12-10T01:22:36", "2026-12-10T01:22:36", "2026-12-10T02:00:22", None])
        self.assertNotIn("dispatched", a)

    def test_the_subject_counts_this_morning_and_names_the_rest_apart(self):
        subject, text, html = notify.render_run_fyi(self.cards(), 8.11, earlier_cost=31.04)
        self.assertEqual(subject, "Scout this morning: 1 material change, 1 card update applied (1 card); "
                                  "plus 4 changes and 3 updates from earlier runs")
        self.assertEqual(text.count("== Anthropic vs OpenAI =="), 1, "one section per card")
        self.assertIn("(from the run of Dec 9, 5:22 PM PT)", text)
        self.assertIn("(from the run of Dec 9, 6:00 PM PT)", text)
        self.assertLess(text.index("this morning"), text.index("(from the run of Dec 9, 5:22 PM PT)"), "this run's work first")
        self.assertIn("This run cost: $8.11 (the earlier runs listed above cost $31.04)", text)
        self.assertIn("From the run of Dec 9, 5:22 PM PT", html)

    def test_a_morning_with_no_earlier_runs_reads_as_before(self):
        subject, text, _ = notify.render_run_fyi([{"slug": "a", "meta": META_A, "alerts": [_alert("x")], "applied": []}], 2.0)
        self.assertEqual(subject, "Scout this morning: 1 material change (1 card)")
        self.assertIn("This run cost: $2.00", text)
        self.assertNotIn("earlier", text)

    def test_only_earlier_work_is_never_called_this_morning(self):
        only = [c for c in self.cards() if c.get("dispatched")]
        subject, _, _ = notify.render_run_fyi(only, 0.5)
        self.assertTrue(subject.startswith("Scout this morning: nothing new on any card"), subject)
        self.assertIn("plus 4 changes and 3 updates from earlier runs", subject)

    def test_the_stamp_is_read_in_pacific_time(self):
        self.assertEqual(notify._run_when("2026-12-10T01:22:36"), "Dec 9, 5:22 PM PT")
        self.assertEqual(notify._run_when("garbage"), "")


class NeedsYou(unittest.TestCase):
    def issue(self, k, op="revise"):
        return {"operation": op, "subject_key": k, "section": "battlecard", "judge_reason": "why", "attempts": []}

    def test_one_section_per_card_and_an_honest_count(self):
        cards = [{"slug": "p", "meta": META_A, "held": [self.issue("h1")], "exhausted": [self.issue("x1")], "dispatched": "2026-12-10T02:00:22"},
                 {"slug": "q", "meta": META_B, "exhausted": [self.issue("x2")]},
                 {"slug": "p", "meta": META_A, "exhausted": [self.issue("x3", op="add")]}]
        subject, text, _ = notify.render_run_issues(cards)
        self.assertEqual(subject, "Scout needs you: 4 items on 2 cards")
        self.assertEqual(text.count("== Anthropic vs OpenAI =="), 1)

    def test_a_rewrite_that_did_not_land_says_the_old_text_is_still_on_the_card(self):
        cards = [{"slug": "p", "meta": META_A, "exhausted": [self.issue("x1"), self.issue("x3", op="add")]}]
        _, text, html = notify.render_run_issues(cards)
        lines = [l for l in text.splitlines() if l.startswith("- COULD NOT BE WRITTEN")]
        self.assertIn("The card still shows this point's earlier text.", lines[0])
        self.assertNotIn("still shows", lines[1], "a new point that was never on the card has no earlier text")
        self.assertEqual(html.count("The card still shows this point"), 1)
        self.assertNotIn("ERROR", text)
        self.assertNotIn("URGENT", text)


if __name__ == "__main__":
    unittest.main()
