"""The tap game: the sample, the card, the deal and collect steps (scout/tapgame.py), the Slack half
against a fake client (slackbot/taps.py), the canary rule and the nightly hook. Everything runs in
a temp folder; nothing reaches Slack or the store."""
import importlib.util
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from unittest import mock
from zoneinfo import ZoneInfo

from scout import replaybackends as rb, research, tapgame
from slackbot import taps

PT = ZoneInfo("America/Los_Angeles")
NOW = datetime(2026, 12, 15, 2, 0, tzinfo=PT)
_SCRIPTS = os.path.join(os.path.dirname(__file__), "..", "scripts")


def _script(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(_SCRIPTS, name + ".py"))
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    return mod


def _rec(i, *, judge_right=True, verdict="reject", status="pending", arms=("ollama_gemma4", "ollama_bolt"), days_ago=3):
    grades = {"live_judge": {"verdict": "confirm", "right": judge_right, "modes": []}}
    grades.update({a: {"verdict": "reject", "right": n % 2 == 0, "modes": []} for n, a in enumerate(arms)})
    return {"delta_id": f"m_{i:04d}", "slug": "anthropic__vs__openai__enterprise-coding-developers", "run_ts": "2026-12-09T09:50:02",
            "arbitrated_at": (NOW.replace(tzinfo=None) - timedelta(days=days_ago)).isoformat(timespec="seconds"),
            "verdict": verdict, "confidence": 0.8, "resolution": f"ARBITER-WHY-{i}", "arbiter_model": "claude-opus-5-5",
            "grades": grades, "arms": [{"who": "live_judge", "verdict": "confirm"}] + [{"who": a, "verdict": "reject"} for a in arms],
            "content": {"op": {"operation": "revise", "section": "objection_handling", "zone": None, "subject_key": f"k | {i}",
                               "claim": f"**Lead {i}.** It stays. A new sentence {i} arrives."},
                        "current": f"**Lead {i}.** It stays. An old sentence {i} leaves.",
                        "facts": [{"id": "f1", "claim": f"Fact {i} says <one> & two."}]},
            "review": {"status": status, "by": None, "at": None, "truth": None, "note": None}}


class _Dir(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        p = mock.patch.dict(os.environ, {"SCOUT_TAP_DIR": self.tmp.name, "SCOUT_SLACK_OWNER": ""})
        p.start(); self.addCleanup(p.stop); self.addCleanup(self.tmp.cleanup)
        taps._OWNER["id"] = None

    def _deal(self, n=5, **kw):
        recs = [_rec(i, judge_right=i % 2 == 0, **kw) for i in range(40)]
        with mock.patch("scout.store.load_meta", return_value={"my_company": "Anthropic", "competitor": "OpenAI"}), \
             mock.patch("scout.store.load_claims", return_value=[{"subject_key": "k | 3", "claim": "What is there now.", "updated_on": "2026-12-12"}]):
            return tapgame.deal(NOW, recs), recs


class Sample(unittest.TestCase):
    def test_the_period_is_the_first_or_the_fifteenth(self):
        self.assertEqual(tapgame.period(datetime(2026, 12, 14, 23, 0)), "2026-12-01")
        self.assertEqual(tapgame.period(datetime(2026, 12, 15, 2, 0)), "2026-12-15")
        self.assertEqual(tapgame.period(datetime(2027, 1, 1, 2, 0)), "2027-01-01")

    def test_five_a_sitting_half_against_the_judge_over_a_month_and_the_same_five_on_a_rerun(self):
        recs = [_rec(i, judge_right=i % 3 != 0) for i in range(60)]
        first = tapgame.sample(recs, "2026-12-01", set(), NOW)
        second = tapgame.sample(recs, "2026-12-15", {r["delta_id"] for r in first}, NOW)
        self.assertEqual((len(first), len(second)), (5, 5))
        self.assertEqual(sum(map(tapgame.against_judge, first)), 3)
        self.assertEqual(sum(map(tapgame.against_judge, second)), 2)
        self.assertFalse({r["delta_id"] for r in first} & {r["delta_id"] for r in second})
        self.assertEqual([r["delta_id"] for r in tapgame.sample(recs, "2026-12-01", set(), NOW)], [r["delta_id"] for r in first])

    def test_only_unread_rulings_he_can_call_from_the_card_and_the_recent_ones_first(self):
        old = [_rec(i, days_ago=60) for i in range(20)]
        new = [_rec(100 + i) for i in range(8)]
        read = [_rec(200 + i, status="agreed") for i in range(5)]
        bare = _rec(300); bare["content"]["facts"] = []
        picks = tapgame.sample(old + new + read + [bare], "2026-12-15", set(), NOW)
        self.assertTrue(all(100 <= int(r["delta_id"][2:]) < 108 for r in picks))
        # fewer recent than a sitting: the older ones are used
        self.assertEqual(len(tapgame.sample(old + new[:2], "2026-12-15", set(), NOW)), 5)

    def test_the_picks_spread_across_the_models_and_a_short_half_is_filled(self):
        recs = [_rec(i, arms=("ollama_gemma4",)) for i in range(30)]
        recs += [_rec(50, arms=("ollama_ministral",)), _rec(51, arms=("ollama_lightning",), judge_right=False)]
        picks = tapgame.sample(recs, "2026-12-15", set(), NOW)
        seen = set().union(*(tapgame._arms(r) for r in picks))
        self.assertEqual(seen, {"ollama_gemma4", "ollama_ministral", "ollama_lightning"})
        self.assertEqual(len(picks), 5)                               # one ruling against the judge: the rest fill

    def test_every_lane_has_a_name_he_can_read(self):
        for who in ["live_judge", *rb.OLLAMA_MODELS, *rb.RETIRED_OLLAMA]:
            self.assertIn(who, tapgame.NAMES, who)


class Card(unittest.TestCase):
    def test_a_revision_shows_what_it_adds_and_drops(self):
        adds, drops = tapgame.changed("**Lead.** It stays. A new one.", "**Lead.** It stays. An old one.")
        self.assertEqual((adds, drops), (["A new one."], ["An old one."]))
        self.assertEqual(tapgame.changed("Only new.", ""), ([], []))

    def test_the_card_is_blind_and_the_reveal_holds_the_rest(self):
        c = tapgame.card(_rec(3, judge_right=False), 1, 5, meta={"my_company": "Anthropic", "competitor": "OpenAI"},
                         claims=[{"subject_key": "k | 3", "claim": "What is there now.", "updated_on": "2026-12-12"}])
        shown = json.dumps(c["show"])
        for hidden in ("ARBITER-WHY", "reject", "confirm", "Scout's judge", "Gemma"):
            self.assertNotIn(hidden, shown)
        self.assertEqual(c["show"]["where"], "Anthropic vs OpenAI · objection handling · a revision")
        self.assertEqual(c["show"]["attempt"], "Dec 9")                # 09:50 UTC is 1:50 AM Pacific, the same day
        self.assertEqual(c["reveal"]["verdict"], "reject"); self.assertIn("Scout's judge", c["reveal"]["wrong"])
        self.assertEqual(c["reveal"]["landed"], {"text": "What is there now.", "updated_on": "Dec 12"})
        late = _rec(4); late["run_ts"] = "2026-12-09T03:00:00"         # 7 PM Pacific the evening before
        self.assertEqual(tapgame.card(late, 1, 5)["show"]["attempt"], "Dec 8")
        self.assertIsNone(tapgame.card(late, 1, 5)["reveal"]["landed"])
        self.assertEqual(tapgame._card_name("microsoft-teams__vs__slack__general", None), "Microsoft Teams vs Slack")


class DealAndCollect(_Dir):
    def test_a_sitting_is_dealt_once_and_never_while_one_waits(self):
        d, recs = self._deal()
        self.assertEqual((d["period"], len(d["cards"])), ("2026-12-15", 5))
        self.assertTrue(os.path.exists(os.path.join(self.tmp.name, "deal-2026-12-15.json")))
        self.assertIsNone(tapgame.deal(NOW, recs))                                         # this period is dealt
        self.assertIsNone(tapgame.deal(datetime(2027, 1, 1, 2, 0, tzinfo=PT), recs))      # five still wait
        self.assertEqual(len(tapgame.open_cards()), 5)
        for c in d["cards"]:
            taps.record("2026-12-15", c["id"], "pass", "U1")
        with mock.patch("scout.store.load_meta", return_value=None), mock.patch("scout.store.load_claims", side_effect=FileNotFoundError):
            nxt = tapgame.deal(datetime(2027, 1, 1, 2, 0, tzinfo=PT), recs)                # a retired card deals fine
        self.assertEqual(nxt["period"], "2027-01-01")
        self.assertFalse({c["id"] for c in nxt["cards"]} & {c["id"] for c in d["cards"]})  # never the same ruling twice

    def test_the_off_file_stops_the_deal(self):
        open(os.path.join(self.tmp.name, "off"), "w").close()
        self.assertEqual(self._deal()[0], None)
        self.assertEqual(tapgame.sync(NOW), ["[taps] off (the file `off` is in the tap folder)"])

    def test_taps_become_labels_once(self):
        d, recs = self._deal()
        by = {r["delta_id"]: r for r in recs}
        a, b, c, e, f = [x["id"] for x in d["cards"]]
        taps.record("2026-12-15", a, by[a]["verdict"], "U1")                       # agrees with the arbiter
        taps.record("2026-12-15", b, "confirm", "U1")                              # the arbiter said reject
        taps.record("2026-12-15", c, "pass", "U1")
        taps.record("2026-12-15", e, "reject", "U1"); by[e]["review"]["status"] = "agreed"   # read elsewhere meanwhile
        with mock.patch("scout.arbiter.ratify") as ratify:
            got = tapgame.collect(recs)
            self.assertEqual(dict(got), {"agreed": 1, "overruled": 1, "passed": 1, "already_read": 1})
            self.assertEqual([(k.args[0]["delta_id"], k.args[1]) for k in ratify.call_args_list], [(a, "reject"), (b, "confirm")])
            self.assertIn("called blind", ratify.call_args.kwargs["note"])
            self.assertEqual(dict(tapgame.collect(recs)), {})                      # a second night repeats nothing
            self.assertEqual(ratify.call_count, 2)
        taps.record("2026-12-15", f, "reject", "U1")
        with mock.patch("scout.arbiter.ratify", side_effect=SystemExit("not a pending disagreement")), redirect_stdout(io.StringIO()):
            self.assertEqual(dict(tapgame.collect(recs)), {"refused": 1})
            self.assertEqual(dict(tapgame.collect(recs)), {})

    def test_the_arbiter_is_flagged_when_more_than_one_tap_in_five_of_thirty_overrules_it(self):
        def read(n_over, n):
            out = [_rec(i, status="overruled" if i < n_over else "agreed") for i in range(n)]
            for i, r in enumerate(out):
                r["review"]["at"] = f"2026-12-{1 + i % 28:02d}T10:00:00"
            return out
        self.assertTrue(tapgame.tally(read(7, 30))["flag"])
        self.assertFalse(tapgame.tally(read(6, 30))["flag"])              # exactly one in five is not more than one in five
        self.assertFalse(tapgame.tally(read(7, 29))["flag"])              # thirty taps first
        self.assertEqual(research.review(read(7, 30) + [_rec(99)])["flag"], True)

    def test_the_nightly_hook_never_fails_the_arbiter(self):
        out = io.StringIO()
        with mock.patch("scout.tapgame.sync", side_effect=RuntimeError("boom")), redirect_stdout(out):
            tapgame.nightly()
        self.assertIn("[taps] sync failed (RuntimeError: boom)", out.getvalue())
        with mock.patch("scout.tapgame.sync", return_value=["[taps] nothing waiting"]), redirect_stdout(out):
            tapgame.nightly()
        self.assertIn("[taps] nothing waiting", out.getvalue())
        # the arbiter script calls it after its own count line, and only on a real run (read as text:
        # importing that script loads the lane's credentials)
        with open(os.path.join(_SCRIPTS, "run_arbiter.py")) as f:
            src = f.read()
        self.assertLess(src.index('print(f"[arbiter] {n} arbitrated")'), src.index("tapgame.nightly()"))
        self.assertLess(src.index("if args.dry:"), src.index("tapgame.nightly()"))


class FakeSlack:
    def __init__(self, owner="U_OWNER"):
        self.owner, self.posts, self.updates = owner, [], []

    def users_list(self, **kw):
        return {"members": [{"id": "U_GUEST"}, {"id": self.owner, "is_primary_owner": True}], "response_metadata": {}}

    def conversations_open(self, users):
        return {"channel": {"id": "D_" + users[0]}}

    def chat_postMessage(self, **kw):
        self.posts.append(kw)
        return {"ts": f"100.{len(self.posts)}"}

    def chat_update(self, **kw):
        self.updates.append(kw)


def _press(card_id, action="tap_confirm", user="U_OWNER", ts="100.1"):
    return {"actions": [{"action_id": action, "value": card_id}], "user": {"id": user},
            "channel": {"id": "D_U_OWNER"}, "message": {"ts": ts}}


class Slack(_Dir):
    def test_a_card_carries_four_buttons_and_nothing_of_the_ruling(self):
        d, _ = self._deal()
        text, blocks = taps.card_blocks(d["cards"][0])
        raw = json.dumps(blocks, ensure_ascii=False)
        self.assertEqual([b["action_id"] for b in blocks[-1]["elements"]], ["tap_confirm", "tap_reject", "tap_pass", "tap_full"])
        self.assertNotIn("ARBITER-WHY", raw); self.assertNotIn("Arbiter", raw); self.assertNotIn("Scout's judge", raw)
        self.assertIn("Ruling check 1 of 5 · a first attempt from Dec 9", raw)
        self.assertIn("*The edit adds*", raw); self.assertIn("*and drops*", raw); self.assertIn("*The facts behind it*", raw)
        self.assertIn("&lt;one&gt; &amp; two", raw)                       # the facts' own symbols are escaped
        self.assertIn(taps.QUESTION, raw)
        self.assertNotIn("\u2014", raw + text)

    def test_the_reveal_says_who_agreed_and_what_is_on_the_card_today(self):
        d, recs = self._deal()
        card = next(c for c in d["cards"] if c["id"] == "m_0003") if any(c["id"] == "m_0003" for c in d["cards"]) else d["cards"][0]
        verdict = card["reveal"]["verdict"]
        other = "confirm" if verdict == "reject" else "reject"
        self.assertIn("You and the arbiter agree.", json.dumps(taps.reveal_blocks(card, verdict)[1]))
        raw = json.dumps(taps.reveal_blocks(card, other)[1])
        self.assertIn("You and the arbiter disagree, and your call is the label.", raw)
        self.assertIn("ARBITER-WHY", raw); self.assertIn("80% sure", raw); self.assertIn("Right: ", raw)
        self.assertNotIn("tap_confirm", raw)                              # the call cannot be changed after the reveal
        self.assertIn("You passed. Nothing is recorded", json.dumps(taps.reveal_blocks(card, "pass")[1]))
        full = "\n".join(taps.full_text(card))
        self.assertIn("The edit in full", full); self.assertIn("On the card before it", full)

    def test_one_card_at_a_time_in_daytime_to_the_owner_only(self):
        d, _ = self._deal()
        slack = FakeSlack()
        self.assertFalse(taps.post_next(slack, datetime(2026, 12, 15, 8, 59, tzinfo=PT)))      # before 9 AM
        self.assertFalse(taps.post_next(slack, datetime(2026, 12, 15, 20, 0, tzinfo=PT)))      # 8 PM and later
        self.assertTrue(taps.post_next(slack, datetime(2026, 12, 15, 9, 0, tzinfo=PT)))
        self.assertEqual(slack.posts[0]["channel"], "D_U_OWNER")
        self.assertFalse(taps.post_next(slack, datetime(2026, 12, 15, 9, 5, tzinfo=PT)))       # it is already in front of him
        self.assertEqual(len(slack.posts), 1)
        first = d["cards"][0]["id"]
        taps.on_tap(slack, _press(first, user="U_GUEST"))                                      # somebody else's press
        self.assertEqual((taps.answers(), slack.updates), ({}, []))
        taps.on_tap(slack, _press(first, "tap_reject"))
        self.assertEqual(taps.answers()[first]["call"], "reject")
        self.assertEqual(len(slack.updates), 1); self.assertEqual(slack.updates[0]["ts"], "100.1")
        self.assertEqual(len(slack.posts), 2)                                                  # the next card follows the tap
        taps.on_tap(slack, _press(first, "tap_confirm"))                                       # a second press on the same card
        self.assertEqual(taps.answers()[first]["call"], "reject")
        self.assertEqual(len(slack.posts), 2)

    def test_the_last_tap_ends_with_the_count_and_the_off_file_stops_sending(self):
        d, _ = self._deal()
        slack = FakeSlack()
        for c in d["cards"]:
            taps.on_tap(slack, _press(c["id"], "tap_confirm" if c["reveal"]["verdict"] == "confirm" else "tap_pass"))
        self.assertIn("That is all 5 for this check-in.", slack.posts[-1]["text"])
        self.assertEqual(taps.next_card(), (None, None))
        self.assertEqual(len(tapgame.open_cards()), 0)
        taps.on_full(slack, _press(d["cards"][0]["id"], "tap_full"))
        self.assertIn("The edit in full", slack.posts[-1]["text"]); self.assertEqual(slack.posts[-1]["thread_ts"], "100.1")
        n = len(slack.posts)
        taps.on_full(slack, _press(d["cards"][0]["id"], "tap_full", user="U_GUEST"))
        self.assertEqual(len(slack.posts), n)
        open(os.path.join(self.tmp.name, "off"), "w").close()
        self.assertFalse(taps.post_next(FakeSlack(), datetime(2026, 12, 16, 10, 0, tzinfo=PT), force=True))

    def test_the_rest_of_the_judges_facts_come_on_request_in_slack_sized_pieces(self):
        rec = _rec(7)
        every = [{"id": "f1", "claim": "Fact 7 says <one> & two."}] + [{"id": f"x{i}", "claim": f"Other fact {i}. " + "y" * 900} for i in range(9)]
        c = tapgame.card(rec, 1, 5, all_facts=every)
        self.assertEqual(len(c["show"]["facts"]), 1); self.assertEqual(len(c["show"]["more_facts"]), 9)
        self.assertIn("The judge had 9 more facts. Full text shows them.", json.dumps(taps.card_blocks(c)[1]))
        pieces = taps.full_text(c)
        self.assertGreater(len(pieces), 1); self.assertTrue(all(len(p) <= 3600 for p in pieces))
        self.assertEqual("\n".join(pieces).count("Other fact"), 9)
        # deal() reads the full list from the captured judge call when it is given one
        recs = [_rec(i) for i in range(10)]
        calls = {None: {"user": "x"}}
        with mock.patch("scout.store.load_meta", return_value=None), mock.patch("scout.store.load_claims", return_value=[]), \
             mock.patch("scout.arbiter.judge_context", return_value={"facts": every}):
            for r in recs:
                r["call_id"] = None
            d = tapgame.deal(NOW, recs, calls)
        self.assertTrue(all(len(c["show"]["more_facts"]) == 9 for c in d["cards"]))

    def test_his_word_brings_the_waiting_card_and_is_not_asked_as_a_question(self):
        d, _ = self._deal()
        slack = FakeSlack()
        self.assertFalse(taps.on_word(slack, "U_OWNER", "D_U_OWNER", "What will a Teams rep say?"))
        self.assertFalse(taps.on_word(slack, "U_GUEST", "D_U_GUEST", "taps"))
        self.assertEqual(slack.posts, [])
        self.assertTrue(taps.on_word(slack, "U_OWNER", "D_U_OWNER", " Taps. "))             # any hour
        self.assertEqual(len(slack.posts), 1); self.assertIn("blocks", slack.posts[0])
        self.assertTrue(taps.on_word(slack, "U_OWNER", "D_U_OWNER", "taps"))                # the same card again, at the bottom
        self.assertEqual(len(slack.posts), 2); self.assertEqual(slack.posts[1]["text"], slack.posts[0]["text"])
        for c in d["cards"]:
            taps.record("2026-12-15", c["id"], "pass", "U_OWNER")
        self.assertTrue(taps.on_word(slack, "U_OWNER", "D_U_OWNER", "taps"))
        self.assertIn("Nothing is waiting.", slack.posts[-1]["text"])

    def test_a_workspace_with_no_owner_sends_nothing(self):
        self._deal()
        slack = FakeSlack()
        slack.users_list = lambda **kw: {"members": [{"id": "U_GUEST"}], "response_metadata": {}}
        self.assertFalse(taps.post_next(slack, datetime(2026, 12, 15, 10, 0, tzinfo=PT)))
        self.assertEqual(slack.posts, [])


class Canary(_Dir):
    def test_a_failed_nightly_step_and_a_sitting_nobody_sent_are_findings(self):
        lc = _script("lanes_canary")
        self.assertEqual(lc.tap_problems("[taps] nothing waiting\n", NOW), [])
        self.assertEqual(lc.tap_problems("[taps] sync failed (RuntimeError: boom)\n", NOW),
                         ["tap game: the nightly step failed (RuntimeError: boom)"])
        self._deal()
        self.assertEqual(lc.tap_problems("", NOW + timedelta(hours=20)), [])                   # the bot has until tomorrow
        late = lc.tap_problems("", NOW + timedelta(hours=30))
        self.assertEqual(late, ["tap game: 5 rulings were dealt for 2026-12-15 and the Slack bot has sent none"])
        taps.post_next(FakeSlack(), datetime(2026, 12, 15, 10, 0, tzinfo=PT))
        self.assertEqual(lc.tap_problems("", NOW + timedelta(hours=30)), [])


if __name__ == "__main__":
    unittest.main()
