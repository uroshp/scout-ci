"""The product check (2026-12-09). Uroš: "from now on it needs to be assured that the product is
working well." Every failure of 12/9 was invisible to the run: the search had gone stale for two
months, a first screen led with an old play, a rewrite moved a lead's date from December 8 to
September 22, a card showed tomorrow's date. These rules read the finished card the way a visitor
reads it. Run from v2/:  python -m unittest tests.test_productcheck
"""
import os
import sys
import unittest
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scout import page, productcheck, store
from scout.display import list_battlecards

TODAY = date(2026, 12, 9)


def _src(asof):
    return f'<div class="srcline"><span class="verified">Verified</span><span class="sep">·</span>as of {asof}</div>'


def _page(lead="Slack arrives inside the CRM", lead_asof="Dec 7", items=(("The agent layer", "Dec 2"), ("The meeting fix", "Nov 13")),
          since="Dec 9", lead_body="<p>Salesforce says Slack was part of every deal.</p>", header=True):
    """A card page with the live first-screen markup (read from agent-scout.ai on 12/9)."""
    plays = "".join(f'<div class="play"><div class="num">DEAL MOVER 0{i + 2}</div><h4>{h}</h4><p>Body.</p>'
                    f'<div class="callout sb"><b>Soundbite</b>"x"</div>{_src(d)}</div>' for i, (h, d) in enumerate(items))
    lead_html = (f'<div class="angle"><div class="leadtag">01 · MOST IMPACTFUL TODAY</div><p class="ah"><strong>{lead}</strong></p>'
                 f'{lead_body}<div class="callout sb"><b>Say</b>"y"</div>{_src(lead_asof)}</div>') if lead is not None else ""
    return ('<html><body><div id="scout-page"><div class="bhead"><span class="l">Your Daily Briefing</span>'
            f'<span class="r">the 2-min version before your call · leads since {since}</span></div>'
            f'<div class="bbody"><div class="bsub">Today\'s angle</div>{lead_html}'
            + ('<div class="bsub two" id="brief2">Deal movers 2 and 3</div>' if header else "")
            + f'<div class="playbox">{plays}</div></div>'
            '<div class="section"><div class="playbox"><div class="play"><h4>A later section, as of Jan 3</h4></div></div></div>'
            '</div></body></html>')


class ReadingTheFirstScreen(unittest.TestCase):
    def test_it_reads_the_lead_the_list_and_the_dates(self):
        fs = productcheck.first_screen(_page())
        self.assertTrue(fs["has_lead_box"])
        self.assertEqual(fs["lead"], "Slack arrives inside the CRM")
        self.assertEqual(fs["items"], ["The agent layer", "The meeting fix"])
        self.assertEqual(fs["dates"], [("as of", "Dec 7"), ("as of", "Dec 2"), ("as of", "Nov 13"), ("leads since", "Dec 9")])
        self.assertNotIn("A later section", fs["text"], "only the briefing is read, not the sections under it")

    def test_a_sound_first_screen_has_no_problems(self):
        self.assertEqual(productcheck.first_screen_problems(_page(), TODAY), [])

    def test_a_card_with_only_a_lead_is_sound(self):
        self.assertEqual(productcheck.first_screen_problems(_page(items=(), header=False), TODAY), [])


class WhatAVisitorWouldNotice(unittest.TestCase):
    def test_no_lead(self):
        self.assertEqual(productcheck.first_screen_problems(_page(lead=None), TODAY), ["the daily briefing has no lead"])
        self.assertEqual(productcheck.first_screen_problems(_page(lead=""), TODAY), ["the daily briefing has no lead"])
        self.assertEqual(productcheck.first_screen_problems("", TODAY), ["the daily briefing has no lead"])

    def test_an_empty_list_under_the_lead(self):
        self.assertIn("the list under the lead is empty", productcheck.first_screen_problems(_page(items=()), TODAY))

    def test_the_same_item_twice(self):
        out = productcheck.first_screen_problems(_page(items=(("Slack arrives inside the CRM", "Dec 2"),)), TODAY)
        self.assertEqual(len(out), 1)
        self.assertIn("two first-screen items carry the same headline", out[0])

    def test_raw_formatting_marks(self):
        out = productcheck.first_screen_problems(_page(lead_body="<p>**Soundbite:** raw text.</p>"), TODAY)
        self.assertEqual(out, ["raw formatting marks (**) show on the first screen"])

    def test_a_date_that_reads_as_tomorrow(self):
        out = productcheck.first_screen_problems(_page(lead_asof="Dec 10"), TODAY)
        self.assertEqual(out, ["a first-screen date reads later than today: as of Dec 10"])
        out = productcheck.first_screen_problems(_page(since="Dec 10"), TODAY)
        self.assertEqual(out, ["a first-screen date reads later than today: leads since Dec 10"])

    def test_an_old_date_is_never_a_problem(self):
        """No day rule: an old claim that is still the best data stands. Only the judge and newer
        data move it."""
        self.assertEqual(productcheck.first_screen_problems(_page(lead_asof="Apr 29", items=(("Old", "Jan 3"),)), TODAY), [])

    def test_a_december_date_read_in_january_is_last_year(self):
        self.assertEqual(productcheck.first_screen_problems(_page(lead_asof="Dec 30"), date(2027, 1, 2)), [])

    def test_a_paragraph_shown_as_a_headline(self):
        """12/10: the Google Cloud card's third item had no headline, so 690 characters showed as one."""
        wall = "Since December 9, IBM builds agents on Bedrock, " * 14
        out = productcheck.first_screen_problems(_page(items=(("The agent layer", "Dec 2"), (wall.strip(), "Dec 9"))), TODAY)
        self.assertEqual(len(out), 1)
        self.assertIn("a first-screen item has no headline", out[0])
        longest_real = "On independent tests, OpenAI's mid tier finishes a task for a fifth to a tenth of what Claude Sonnet 5.5 costs, and Sonnet's quality lead is down to a few points."
        self.assertEqual(productcheck.first_screen_problems(_page(lead=longest_real), TODAY), [])

    def test_a_long_paragraph_gets_its_first_sentence_as_the_headline(self):
        from scout import page as _page_mod
        first = ("Since December 9, 2026, IBM builds and certifies industry-specific AI agents on Amazon Bedrock and "
                 "AgentCore, using its 6,000 pre-built agents, with forward-deployed teams inside customer environments "
                 "in government, healthcare, energy and utilities and industrial firms.")
        head, body = _page_mod._headline({"title": "", "body": [first + " The June 4 joint practice is now shared ground. Ask early."]})
        self.assertEqual(head, first)
        self.assertEqual(body, ["The June 4 joint practice is now shared ground. Ask early."])
        self.assertEqual(_page_mod._headline({"title": "A title", "body": ["x"]}), ("A title", ["x"]))

    def test_a_crash_trace(self):
        self.assertIn("the page shows a crash trace",
                      productcheck.first_screen_problems(_page() + "Traceback (most recent call last)", TODAY))


def _c(id_, section="battlecard", as_of="2026-12-08", **kw):
    return {"id": id_, "subject_key": f"k | {id_}", "section": section, "zone": "where_we_win",
            "claim_type": "interpretation", "status": "active", "claim": f"**Play {id_}.**\n\nBody.", "as_of": as_of, **kw}


class TheCardsFiles(unittest.TestCase):
    def test_a_play_whose_date_moved_backward_is_named(self):
        """12/9: a lead about a December 8 launch read 'as of Sep 22'."""
        before = [_c("a"), _c("b", as_of="2026-11-10")]
        after = [_c("a", as_of="2026-09-22"), _c("b", as_of="2026-12-01")]
        self.assertEqual(productcheck.date_regressions(before, after),
                         [{"title": "Play a", "was": "2026-12-08", "now": "2026-09-22"}])

    def test_facts_new_claims_and_retired_claims_are_not_listed(self):
        before = [_c("f", section="positioning", claim_type="fact"), _c("r"), _c("x", section="pricing")]
        after = [_c("f", section="positioning", claim_type="fact", as_of="2026-01-01"),
                 _c("r", as_of="2026-01-01", status="retired"), _c("x", section="pricing", as_of="2026-01-01"),
                 _c("new", as_of="2026-01-01")]
        self.assertEqual(productcheck.date_regressions(before, after), [])

    def test_a_date_later_than_the_day_of_the_run(self):
        claims = [_c("a", as_of="2026-12-11"), _c("b", updated_on="2026-12-12"), _c("c"), _c("d", as_of="2027-01-01", status="retired")]
        got = productcheck.future_dates(claims, "2026-12-10")
        self.assertEqual([(g["title"], g["date"]) for g in got], [("Play a", "2026-12-11"), ("Play b", "2026-12-12")])

    def test_the_first_screen_names_only_claims_on_the_card(self):
        claims = [_c("a"), _c("b", status="retired")]
        self.assertEqual(productcheck.ranking_problems({"play_rank": {"movers": ["k | a"]}}, claims), [])
        out = productcheck.ranking_problems({"play_rank": {"movers": ["k | a", "k | b", "k | gone"]}}, claims)
        self.assertEqual(len(out), 2)
        self.assertIn("no longer on the card", out[0])
        self.assertEqual(productcheck.ranking_problems({}, claims), [], "a card with no ranking renders the stored order")
        self.assertEqual(productcheck.ranking_problems({"play_rank": {"movers": ["k | gone"]}}, claims, rank_on=False), [])

    def test_the_card_report_is_plain_sentences(self):
        before = [_c("a")]
        after = [_c("a", as_of="2026-09-22"), _c("z", as_of="2026-12-11")]
        out = productcheck.card_problems(before, after, {}, "2026-12-10")
        self.assertEqual(len(out), 2)
        self.assertIn("1 claim(s) lost their evidence date to an older one in this run: 'Play a' 2026-12-08 to 2026-09-22", out[0])
        self.assertIn("1 claim(s) carry a date later than the day of the run: 'Play z' 2026-12-11", out[1])
        self.assertEqual(productcheck.card_problems(after, after, {}, "2026-12-11"), [])


class TheSearchIsAlive(unittest.TestCase):
    """Measured on the cards' history: over six mornings 16 to 50 facts landed while the search worked
    (25 of 26 windows) and 0 to 14 while it returned stale pages (48 of 48)."""

    def test_the_window_is_six_mornings(self):
        days = ["2026-12-08", "2026-12-02", "2026-12-01", "2026-12-09"]
        self.assertEqual(productcheck.landed(days, "2026-12-08"), 2)      # Dec 2 to Dec 8 inclusive

    def test_a_blind_week_and_a_healthy_week(self):
        blind = ["2026-11-1%d" % (i % 7) for i in range(14)]
        self.assertEqual(productcheck.search_alive(blind, "2026-11-16"), (False, 14))
        healthy = blind + ["2026-11-16"]
        self.assertEqual(productcheck.search_alive(healthy, "2026-11-16"), (True, 15))
        self.assertEqual(productcheck.search_alive([], "2026-11-16"), (False, 0))
        self.assertEqual(productcheck.search_alive(["x"], "not a day"), (False, 0))

    def test_the_floor_is_the_measured_one(self):
        self.assertEqual(productcheck.SIX_MORNINGS_FLOOR, 15)


class EveryCommittedCard(unittest.TestCase):
    """The cards in this checkout, rendered by the real page code, pass the first-screen rules."""

    def test_every_card_renders_a_sound_first_screen(self):
        slugs = list_battlecards()
        self.assertTrue(slugs)
        for slug in slugs:
            html = page.render_page(slug)
            self.assertEqual(productcheck.first_screen_problems(html), [], slug)
            fs = productcheck.first_screen(html)
            self.assertTrue(fs["lead"], slug)
            meta = store.load_meta(slug) or {}
            self.assertEqual(productcheck.ranking_problems(meta, store.load_claims(slug)), [], slug)

    def test_the_module_needs_nothing_but_the_standard_library(self):
        src = open(productcheck.__file__).read()
        self.assertNotIn("from scout", src.split('"""', 2)[2])
        self.assertNotIn("import scout", src)


if __name__ == "__main__":
    unittest.main()
