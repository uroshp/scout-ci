"""The model watch (Uroš, 2026-12-26): exact names, checked every night, moved without a gate, tests
only, the next morning run confirms the move. No network, no spend: the two lists are fixtures, the
store is a temp folder, and every side effect of the nightly job is a fake."""
import importlib.util
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from scout import config, models_pinned, modelwatch as mw

V2 = config.APP_ROOT
NOW = datetime(2027, 1, 12, 20, 0, tzinfo=timezone.utc)          # a Tuesday, noon Pacific
PINNED = {"opus": "claude-opus-5-6", "sonnet": "claude-sonnet-5-6", "haiku": "claude-haiku-5-5",
          "min_cli": "2.1.354", "history": [("2026-12-24T21:41:00", "opus", "claude-opus-5-5", "claude-opus-5-6", "0.2.205", "hand")]}


def _write(path, text):
    with open(path, "w") as f:
        f.write(text)


def _read(path):
    with open(path) as f:
        return f.read()


def _m(mid, created="2026-12-21T00:00:00Z", **kw):
    return {"id": mid, "created_at": created, **kw}


LISTED = [_m("claude-fable-5-2"), _m("claude-mythos-5-2"), _m("claude-opus-5-6"), _m("claude-opus-5-5", "2026-10-01T00:00:00Z"),
          _m("claude-sonnet-5-6"), _m("claude-haiku-5-5", "2026-12-18T00:00:00Z"), _m("claude-haiku-4-5-20251001", "2025-10-01T00:00:00Z")]


def _pypi(*rows):
    return {"releases": {v: [{"upload_time_iso_8601": up, "yanked": yanked}] for v, up, yanked in rows}}


PYPI = _pypi(("0.2.204", "2026-12-23T03:46:00Z", False), ("0.2.205", "2026-12-24T04:37:00Z", False))


class Names(unittest.TestCase):
    def test_a_name_is_read_as_family_and_version(self):
        self.assertEqual(mw.parse("claude-opus-5-6"), ("opus", (5, 6)))
        self.assertEqual(mw.parse("claude-opus-6"), ("opus", (6, 0)))
        self.assertEqual(mw.parse("claude-haiku-4-5-20251001"), ("haiku", (4, 5)))
        self.assertEqual(mw.parse("claude-opus-6-20270301"), ("opus", (6, 0)), "a date is not a minor version")
        for other in ("claude-fable-5-2", "claude-mythos-5-2", "claude-opus-5-7-preview", "opus", "claude-3-5-sonnet-20241022", None):
            self.assertIsNone(mw.parse(other), other)
        self.assertEqual(mw.label("claude-sonnet-5-6"), "Sonnet 5.6")
        self.assertEqual(mw.label("claude-opus-6"), "Opus 6")
        self.assertEqual(mw.period_name("claude-sonnet-5-7"), "sonnet_5_7")

    def test_the_pinned_file_carries_exact_names_and_config_reads_them(self):
        for family, attr in mw.ATTR.items():
            self.assertEqual(mw.parse(getattr(models_pinned, attr))[0], family)
        code = "\n".join(line.split("#")[0] for line in _read(os.path.join(V2, "scout", "config.py")).splitlines())
        self.assertNotRegex(code, r"claude-(opus|sonnet|haiku)-\d", "config.py names no model itself: the pinned file does")
        self.assertEqual(config.MODEL_MIN_CLI, models_pinned.MIN_CLI)
        if not os.environ.get("ORCHESTRATOR_MODEL"):
            self.assertEqual(config.ORCHESTRATOR_MODEL, models_pinned.OPUS)


class WhatIsOut(unittest.TestCase):
    def test_nothing_newer_means_no_move(self):
        p = mw.plan(PINNED, "0.2.205", LISTED, PYPI, NOW, last_sdk_change="2026-12-24T21:41:00")
        self.assertEqual((p["models"], p["sdk"], p["unread"]), ({}, None, []))

    def test_a_newer_model_in_the_same_family_is_the_move_and_takes_the_newest_sdk_at_once(self):
        listed = LISTED + [_m("claude-opus-5-7", "2027-01-12T18:00:00Z")]
        pypi = _pypi(("0.2.205", "2026-12-24T04:37:00Z", False), ("0.2.211", "2027-01-12T19:30:00Z", False))
        p = mw.plan(PINNED, "0.2.205", listed, pypi, NOW, last_sdk_change=NOW.isoformat(), every_days=7, soak_hours=24)
        self.assertEqual(p["models"], {"opus": ("claude-opus-5-6", "claude-opus-5-7")})
        self.assertEqual(p["sdk"], ("0.2.205", "0.2.211"), "a model move does not wait out the soak or the cadence")
        self.assertEqual(mw.headline(p), "Opus 5.6 to Opus 5.7, SDK 0.2.205 to 0.2.211")
        self.assertEqual(mw.target(p), "Opus 5.7")
        three = {"models": {"opus": ("a", "claude-opus-5-7"), "sonnet": ("b", "claude-sonnet-5-7"), "haiku": ("c", "claude-haiku-5-6")}}
        self.assertEqual(mw.target(three), "Haiku 5.6, Opus 5.7 and Sonnet 5.7")
        self.assertEqual(mw.target({"models": {}, "sdk": ("0.2.205", "0.2.209")}), "SDK 0.2.209")

    def test_a_higher_tier_never_replaces_a_family(self):
        listed = LISTED + [_m("claude-fable-6", "2027-01-12T18:00:00Z"), _m("claude-mythos-6", "2027-01-12T18:00:00Z")]
        self.assertEqual(mw.plan(PINNED, "0.2.205", listed, PYPI, NOW, last_sdk_change=NOW.isoformat())["models"], {})

    def test_it_never_moves_backwards_or_to_a_model_on_its_way_out(self):
        pinned = {**PINNED, "opus": "claude-opus-5-7"}
        self.assertEqual(mw.model_moves(pinned, mw.newest_listed(LISTED, NOW)[0]), {}, "the list's newest is older than the pin")
        for extra in (_m("claude-opus-5-8", lifecycle="deprecated"), _m("claude-opus-5-8", lifecycle="preview"),
                      _m("claude-opus-5-8", deprecated_at="2027-01-01T00:00:00Z")):
            self.assertEqual(mw.model_moves(PINNED, mw.newest_listed(LISTED + [extra], NOW)[0]), {}, extra)
        later = _m("claude-opus-5-8", retires_at="2028-01-01T00:00:00Z")
        self.assertIn("opus", mw.model_moves(PINNED, mw.newest_listed(LISTED + [later], NOW)[0]), "a retirement date in the future is a live model")

    def test_a_newer_name_it_cannot_read_is_reported_and_never_acted_on(self):
        listed = LISTED + [_m("claude-opus-next-1", "2027-01-12T18:00:00Z", line="opus"), _m("claude-opus-4-1-x", "2025-01-01T00:00:00Z", line="opus")]
        p = mw.plan(PINNED, "0.2.205", listed, PYPI, NOW, last_sdk_change=NOW.isoformat())
        self.assertEqual((p["models"], p["unread"]), ({}, ["claude-opus-next-1"]))

    def test_an_sdk_release_alone_waits_for_the_cadence_and_the_soak(self):
        pypi = _pypi(("0.2.205", "2026-12-24T04:37:00Z", False), ("0.2.209", "2027-01-10T19:00:00Z", False),
                     ("0.2.210", "2027-01-12T12:00:00Z", False), ("0.2.211rc1", "2027-01-01T00:00:00Z", False),
                     ("0.2.212", "2027-01-01T00:00:00Z", True))
        week_ago, yesterday = (NOW - timedelta(days=8)).isoformat(), (NOW - timedelta(days=1)).isoformat()
        due = mw.plan(PINNED, "0.2.205", LISTED, pypi, NOW, last_sdk_change=week_ago, every_days=7, soak_hours=24)
        self.assertEqual(due["sdk"], ("0.2.205", "0.2.209"), "0.2.210 is 8 hours old, the release candidate and the yanked one never count")
        self.assertIsNone(mw.plan(PINNED, "0.2.205", LISTED, pypi, NOW, last_sdk_change=yesterday, every_days=7)["sdk"])
        every = mw.plan(PINNED, "0.2.205", LISTED, pypi, NOW, last_sdk_change=yesterday, every_days=0, soak_hours=0)
        self.assertEqual(every["sdk"], ("0.2.205", "0.2.210"), "the levers at 0 take every release")
        self.assertIsNone(mw.pick_sdk(mw.sdk_releases(pypi), "0.2.210", NOW), "never below the pin")

    def test_one_target_one_key(self):
        a = {"models": {"opus": ("claude-opus-5-6", "claude-opus-5-7")}, "sdk": ("0.2.205", "0.2.211")}
        self.assertEqual(mw.target_key(a), mw.target_key(json.loads(json.dumps(a))))
        self.assertNotEqual(mw.target_key(a), mw.target_key({**a, "sdk": ("0.2.205", "0.2.212")}))


class PinnedFiles(unittest.TestCase):
    def test_the_real_file_reads_and_rewrites_to_itself(self):
        text = _read(os.path.join(V2, "scout", "models_pinned.py"))
        facts = mw.read_pinned(text)
        self.assertEqual((facts["opus"], facts["sonnet"], facts["haiku"], facts["min_cli"]),
                         (models_pinned.OPUS, models_pinned.SONNET, models_pinned.HAIKU, models_pinned.MIN_CLI))
        self.assertEqual([tuple(h) for h in models_pinned.HISTORY], facts["history"])
        self.assertEqual(mw.render_pinned(text, facts), text)

    def test_a_move_rewrites_the_names_the_floor_and_the_history_and_nothing_else(self):
        text = _read(os.path.join(V2, "scout", "models_pinned.py"))
        before = mw.read_pinned(text)
        moves = {"opus": (before["opus"], "claude-opus-9-9"), "sonnet": (before["sonnet"], "claude-sonnet-9-9")}
        after = mw.apply_to_pinned(before, moves, at="2027-01-12T20:20:00", sdk="0.2.211", min_cli="2.1.400")
        again = mw.read_pinned(mw.render_pinned(text, after))
        self.assertEqual((again["opus"], again["sonnet"], again["haiku"], again["min_cli"]),
                         ("claude-opus-9-9", "claude-sonnet-9-9", before["haiku"], "2.1.400"))
        self.assertEqual(again["history"][-2:], [("2027-01-12T20:20:00", "opus", before["opus"], "claude-opus-9-9", "0.2.211", "auto"),
                                                 ("2027-01-12T20:20:00", "sonnet", before["sonnet"], "claude-sonnet-9-9", "0.2.211", "auto")])
        self.assertEqual(mw.render_pinned(text, after).split("OPUS =")[0], text.split("OPUS =")[0], "the docstring is kept")
        sdk_only = mw.apply_to_pinned(before, {}, at="2027-01-12T20:20:00", sdk="0.2.211", min_cli="2.1.400")
        self.assertEqual(sdk_only, before, "an SDK release alone changes nothing in the pinned file")

    def test_the_sdk_pin_is_one_line_in_each_requirements_file(self):
        for name in ("requirements.txt", "requirements-engine.txt"):
            text = _read(os.path.join(V2, name))
            pin = mw.pinned_sdk(text)
            self.assertTrue(pin, name)
            bumped = mw.bump_pin(text, "9.9.9")
            self.assertEqual(mw.pinned_sdk(bumped), "9.9.9")
            self.assertEqual(bumped.replace("9.9.9", pin), text, "only the pin changes")
        with self.assertRaises(ValueError):
            mw.bump_pin("anthropic==0.105.2\n", "9.9.9")

    def test_a_model_that_just_landed_is_priced_as_the_one_it_replaced(self):
        history = [("t1", "opus", "claude-opus-5-5", "claude-opus-5-6", "x", "hand"), ("t2", "opus", "claude-opus-5-6", "claude-opus-5-7", "y", "auto")]
        table = {"claude-opus-5-5": (4.0, 20.0)}
        self.assertEqual(mw.priced_as("claude-opus-5-7", table, history), "claude-opus-5-5")
        self.assertEqual(mw.priced_as("claude-opus-5-5", table, history), "claude-opus-5-5")
        self.assertEqual(mw.priced_as("claude-unknown-1", table, history), "")
        from scout import arbiter
        from scout.sensors import screen
        with mock.patch.object(models_pinned, "HISTORY", models_pinned.HISTORY + [("t9", "haiku", models_pinned.HAIKU, "claude-haiku-9-9", "z", "auto"),
                                                                                  ("t9", "opus", models_pinned.OPUS, "claude-opus-9-9", "z", "auto")]):
            usage = {"input_tokens": 1000, "output_tokens": 100}
            self.assertEqual(screen.cost_of("claude-haiku-9-9", usage), screen.cost_of(models_pinned.HAIKU, usage))
            self.assertIsNone(screen.cost_of("claude-nobody-1", usage), "a model with no line and no predecessor still gets no figure")
            # read through priced_as on both sides: the day after a real move the current Opus has no line either
            self.assertEqual(mw.priced_as("claude-opus-9-9", arbiter.PRICE), mw.priced_as(models_pinned.OPUS, arbiter.PRICE))
            self.assertIn(mw.priced_as("claude-opus-9-9", arbiter.PRICE), arbiter.PRICE)

    def test_a_later_sonnet_move_opens_its_own_challenger_period(self):
        base = [("pre_fix", ""), ("sonnet_5_6", "2026-12-25T00:00:00")]
        history = [("2026-12-24T21:41:00", "sonnet", "claude-sonnet-5-5", "claude-sonnet-5-6", "0.2.205", "hand"),
                   ("2027-01-12T20:20:00", "opus", "claude-opus-5-6", "claude-opus-5-7", "0.2.211", "auto"),
                   ("2027-02-02T18:20:00", "sonnet", "claude-sonnet-5-6", "claude-sonnet-5-7", "0.2.220", "auto")]
        self.assertEqual(mw.periods_with_moves(base, history), base + [("sonnet_5_7", "2027-02-02T18:20:00")])
        from scout import challenger
        self.assertEqual(challenger.PERIODS, mw.periods_with_moves(challenger.PERIODS))


# --- the morning run, read from a temp store ---------------------------------------------------------------
MOVE = {"at": "2027-01-12T20:20:00", "commit": "abc1234def", "models": {"opus": ["claude-opus-5-6", "claude-opus-5-7"]},
        "sdk": ["0.2.205", "0.2.211"]}


def _call(role, model, status="ok", served=None, searches=None):
    result = {"cost_usd": 0.01}
    if served is not None:
        result["model_usage"] = {k: {} for k in served}
    out = {"role": role, "model": model, "status": status, "result": result}
    if searches is not None:
        out["transcript"] = [{"type": "tool_use", "name": "WebSearch", "input": s} for s in searches]
    return out


def _store_run(root, stamp, calls, *, sdk="0.2.211", audit="GREEN", failed_step=None, mode="live"):
    for sub in ("costs", "lifecycle", "calls/2027-01"):
        os.makedirs(os.path.join(root, sub), exist_ok=True)
    steps = [{"step": "triage", "status": "ran"}] + ([{"step": failed_step, "status": "failed"}] if failed_step else [])
    doc = {"mode": mode, "cards": [{"slug": "a__vs__b__c", "steps": steps}]}
    if sdk:
        doc["runtime"] = {"sdk": sdk, "cli": "2.1.400"}
    _write(os.path.join(root, "costs", f"{stamp}.json"), json.dumps(doc))
    if audit:
        _write(os.path.join(root, "lifecycle", f"{stamp}.json"), json.dumps({"verdict": audit}))
    _write(os.path.join(root, "calls", "2027-01", f"monitor_{stamp}_x.p1.json"), json.dumps({"calls": calls}))


EXT = {"query": "q", "mode": "extended"}
BEFORE = [_call("triage", "claude-haiku-5-5", served=["claude-haiku-5-5"], searches=[EXT, EXT]),
          _call("judge", "claude-opus-5-6", served=["claude-opus-5-6", "claude-haiku-5-5"])]
GOOD = [_call("screen", "claude-haiku-5-5"),
        _call("triage", "claude-haiku-5-5", served=["claude-haiku-5-5"], searches=[EXT, {**EXT, "allowed_domains": ["x.com"]}]),
        _call("judge", "claude-opus-5-7", served=["claude-opus-5-7", "claude-haiku-5-5"]),
        _call("author", "claude-sonnet-5-6", served=["claude-sonnet-5-6", "claude-haiku-5-5"])]
QUIET = GOOD[:2]


class Confirm(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        _store_run(self.root, "20270112T120100", BEFORE, sdk="0.2.205")            # the run before the move
        self.addCleanup(self.tmp.cleanup)

    def _verdict(self, move=MOVE):
        return mw.confirm(move, self.root)

    def test_no_run_after_the_move_is_waiting(self):
        self.assertEqual(self._verdict()["state"], "waiting")
        _store_run(self.root, "20270113T020000", GOOD, mode="rehearsal")
        self.assertEqual(self._verdict()["state"], "waiting", "only a live run counts")

    def test_a_clean_run_on_the_new_model_and_sdk_is_confirmed(self):
        _store_run(self.root, "20270113T120100", GOOD)
        v = self._verdict()
        self.assertEqual((v["state"], v["seen"], v["unseen"], v["notes"]), ("confirmed", {"claude-opus-5-7": 1}, [], []))
        self.assertEqual((v["runs"][-1]["sdk"], v["runs"][-1]["audit"], v["runs"][-1]["calls"]), ("0.2.211", "GREEN", 4))

    def test_a_quiet_morning_is_clean_so_far_and_the_next_run_that_calls_the_model_confirms(self):
        _store_run(self.root, "20270113T120100", QUIET)
        v = self._verdict()
        self.assertEqual((v["state"], v["unseen"]), ("partly", ["claude-opus-5-7"]))
        _store_run(self.root, "20270114T120100", GOOD)
        self.assertEqual(self._verdict()["state"], "confirmed")

    def test_each_hard_failure_fails_the_move(self):
        cases = {
            "still asked": GOOD + [_call("route", "claude-opus-5-6", served=["claude-opus-5-6"])],
            "every": GOOD[:2] + [_call("judge", "claude-opus-5-7", status="failed")],
            "none was answered by it": GOOD[:2] + [_call("judge", "claude-opus-5-7", served=["claude-opus-5-6", "claude-haiku-5-5"])],
            "did not go out in extended mode": GOOD[:1] + [_call("triage", "claude-haiku-5-5", served=["claude-haiku-5-5"],
                                                                 searches=[{"query": "q", "mode": "standard"}])] + GOOD[2:],
        }
        for needle, calls in cases.items():
            with tempfile.TemporaryDirectory() as root:
                _store_run(root, "20270112T120100", BEFORE, sdk="0.2.205")
                _store_run(root, "20270113T120100", calls)
                v = mw.confirm(MOVE, root)
                self.assertEqual(v["state"], "failed", needle)
                self.assertTrue(any(needle in p for p in v["problems"]), (needle, v["problems"]))
        for kwargs, needle in (({"failed_step": "propagate"}, "step(s) failed"), ({"sdk": "0.2.205"}, "not 0.2.211"),
                               ({"sdk": None}, "did not record which SDK"), ({"audit": None}, "no lifecycle audit")):
            with tempfile.TemporaryDirectory() as root:
                _store_run(root, "20270113T120100", GOOD, **kwargs)
                v = mw.confirm(MOVE, root)
                self.assertEqual(v["state"], "failed", needle)
                self.assertTrue(any(needle in p for p in v["problems"]), (needle, v["problems"]))

    def test_what_a_move_did_not_cause_is_a_note_and_never_a_failure(self):
        calls = GOOD + [_call("rewrite", "claude-opus-5-7", status="failed"),
                        _call("triage", "claude-haiku-5-5", served=["claude-haiku-5-5"], searches=[{**EXT, "freshness": "day"}])]
        _store_run(self.root, "20270113T120100", calls, audit="RED")
        v = self._verdict()
        self.assertEqual(v["state"], "confirmed", v)
        self.assertEqual(len(v["notes"]), 3, v["notes"])       # a RED audit, 1 of 2 calls unfinished, a new search argument
        with tempfile.TemporaryDirectory() as root:            # the search lever was already off before the move
            _store_run(root, "20270112T120100", [_call("triage", "claude-haiku-5-5", searches=[EXT, {"query": "q", "mode": "standard"}])])
            _store_run(root, "20270113T120100", GOOD[:1] + [_call("triage", "claude-haiku-5-5", served=["claude-haiku-5-5"],
                                                                  searches=[{"query": "q", "mode": "standard"}])] + GOOD[2:])
            self.assertEqual(mw.confirm(MOVE, root)["state"], "confirmed")

    def test_the_binary_s_own_background_model_is_not_read_as_the_old_model(self):
        move = {**MOVE, "models": {"haiku": ["claude-haiku-5-5", "claude-haiku-5-6"]}, "sdk": None}
        calls = [_call("triage", "claude-haiku-5-6", served=["claude-haiku-5-6"]),
                 _call("judge", "claude-opus-5-6", served=["claude-opus-5-6", "claude-haiku-5-5"])]
        _store_run(self.root, "20270113T120100", calls)
        self.assertEqual(mw.confirm(move, self.root)["state"], "confirmed")

    def test_an_sdk_move_alone_is_confirmed_by_the_sdk_the_run_recorded(self):
        _store_run(self.root, "20270113T120100", BEFORE)
        v = mw.confirm({**MOVE, "models": {}}, self.root)
        self.assertEqual((v["state"], v["seen"]), ("confirmed", {}))

    def test_a_run_that_stored_nothing_is_overdue_four_hours_after_4_am_on_a_run_day(self):
        tue_1pm = "2027-01-12T21:00:00"                           # Tuesday 1 PM Pacific
        self.assertFalse(mw.run_overdue(tue_1pm, datetime(2027, 1, 13, 15, 59, tzinfo=timezone.utc)))   # Wed 7:59 AM
        self.assertTrue(mw.run_overdue(tue_1pm, datetime(2027, 1, 13, 16, 0, tzinfo=timezone.utc)))     # Wed 8:00 AM
        sat_1pm = "2027-01-16T21:00:00"                           # no Sunday run
        self.assertFalse(mw.run_overdue(sat_1pm, datetime(2027, 1, 17, 20, 0, tzinfo=timezone.utc)))
        self.assertTrue(mw.run_overdue(sat_1pm, datetime(2027, 1, 18, 16, 0, tzinfo=timezone.utc)))


class RunRecordsWhatRanIt(unittest.TestCase):
    def test_the_cost_table_carries_the_installed_sdk_and_never_shells_out_in_a_unit_test(self):
        from scout import monitor, sdkcheck
        with mock.patch.object(sdkcheck, "cli_version", side_effect=AssertionError("a unit test must not shell out")):
            got = monitor._runtime({})
        self.assertEqual(got["cli"], None)
        try:
            from importlib.metadata import version
            self.assertEqual(got["sdk"], version("claude-agent-sdk"))
        except Exception:
            self.assertIsNone(got["sdk"])
        with mock.patch.object(sdkcheck, "cli_version", return_value="2.1.400"):
            self.assertEqual(monitor._runtime({"GITHUB_REF_NAME": "main"})["cli"], "2.1.400")
        written = {}
        with mock.patch.object(monitor.selfserve, "write_data", side_effect=lambda path, body, msg: written.update({path: json.loads(body)})), \
                mock.patch.object(monitor, "_runtime", return_value={"sdk": "0.2.211", "cli": "2.1.400"}):
            monitor._persist_run_cost(datetime(2027, 1, 13, 12, 1), [{"slug": "a", "total": 0.1, "claims": 0}], True)
        self.assertEqual(next(iter(written.values()))["runtime"], {"sdk": "0.2.211", "cli": "2.1.400"})


# --- the nightly job, every side effect faked -----------------------------------------------------------------
def _script(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(V2, "scripts", f"{name}.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class Tick(unittest.TestCase):
    def setUp(self):
        self.job = _script("model_watch")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        home = self.tmp.name
        self.emails, self.pushed, self.built = [], [], []
        plan = {"models": {"opus": ("claude-opus-5-6", "claude-opus-5-7")}, "sdk": ("0.2.205", "0.2.211"), "unread": []}
        self.survey = {"pinned": PINNED, "sdk_pin": "0.2.205", "text": "", "plan": plan, "listed": {}, "n_models": 9, "sdk_latest": "0.2.211"}
        self.suite = {"ok": True, "ran": 1200, "seconds": 27, "failed": [], "last": "OK"}

        def build(p, *a, **k):
            self.built.append(p)
            return {"at": "2027-01-12T20:20:00", "files": ["v2/scout/models_pinned.py"], "cli": "2.1.400", "suite": self.suite, "after": {}}

        def push(files, message):
            self.pushed.append((files, message))
            self.assertIsNone(self.job.load_state().get("pending"), "nothing is on record before the push lands")
            return "abc1234def5678"

        def follow_up(sha, sdk):
            self.assertEqual(self.job.load_state()["pending"]["commit"], sha, "the move is on record before any follow-up can fail")
            return self.follow
        self.follow = (True, ["The mini's environment: SDK 0.2.211.", "Site: built, healthcheck 200.", "Ask engine: revision r, image :abc1234, healthcheck 200."])
        for name, value in (("HOME", home), ("STATE", os.path.join(home, "state.json")), ("LOG", os.path.join(home, "watch.log")),
                            ("LOCK", os.path.join(home, "lock")), ("LANE_LOCK", os.path.join(home, "lane-lock")), ("REF", "origin/main"),
                            ("survey", lambda state, now, pretend=None: self.survey), ("build", build), ("push", push),
                            ("follow_up", follow_up), ("email", lambda subject, lines: self.emails.append((subject, lines))),
                            ("handle_pending", lambda state, now: None), ("now_utc", lambda: NOW), ("log", lambda msg: None)):
            p = mock.patch.object(self.job, name, value)
            p.start()
            self.addCleanup(p.stop)

    def _live(self, on=True):
        return mock.patch.dict(os.environ, {"SCOUT_MODELWATCH_LIVE": "1" if on else ""})

    def test_a_hand_run_moves_nothing(self):
        with self._live(False):
            self.assertEqual(self.job.tick([]), 0)
        self.assertEqual((self.built, self.pushed, self.emails), ([], [], []))
        with self._live(False):
            self.job.tick(["--build"])
        self.assertEqual((len(self.built), self.pushed, self.emails), (1, [], []), "a dry build tests and stops before the push")
        self.suite = {"ok": False, "ran": 1200, "seconds": 27, "failed": [], "last": "FAILED (failures=1)"}
        with self._live(False):
            self.job.tick(["--build"])
        self.assertFalse(self.job.load_state().get("held"), "a dry proof that fails leaves no hold behind")

    def test_a_model_move_is_built_tested_pushed_and_emailed_once(self):
        with self._live():
            self.assertEqual(self.job.tick([]), 0)
        self.assertEqual(len(self.pushed), 1)
        self.assertIn("models: Opus 5.6 to Opus 5.7, SDK 0.2.205 to 0.2.211 (model watch)", self.pushed[0][1])
        state = self.job.load_state()
        self.assertEqual((state["pending"]["models"], state["pending"]["sdk"], state["sdk_changed_at"]),
                         ({"opus": ["claude-opus-5-6", "claude-opus-5-7"]}, ["0.2.205", "0.2.211"], "2027-01-12T20:20:00"))
        subject, lines = self.emails[0]
        self.assertEqual((len(self.emails), subject), (1, "Scout moved to Opus 5.7"))
        body = "\n".join(lines)
        for needle in ("Scout now runs Opus 5.7 where it ran Opus 5.6, SDK 0.2.211 where it ran 0.2.205.", "1,200 unit tests passed",
                       "Claude Code 2.1.400", "Wed 01/13 at 4 AM", "Ask engine: revision r", "commit abc1234"):
            self.assertIn(needle, body)
        self.assertNotIn("\u2014", subject + body, "no em dash in anything sent")
        with self._live():
            self.job.tick([])
        self.assertEqual((len(self.pushed), len(self.emails)), (1, 1), "nothing else moves while a move waits for its run")

    def test_a_follow_up_that_did_not_hold_is_said_in_the_subject(self):
        self.follow = (False, ["The mini's environment: SDK 0.2.211.", "Site: built, healthcheck 200.", "Ask engine: NOT rebuilt (it keeps running the version before this move): x"])
        with self._live():
            self.job.tick([])
        self.assertEqual(self.emails[0][0], "Scout moved to Opus 5.7: one step needs a look")

    def test_an_sdk_release_alone_goes_live_without_an_email(self):
        self.survey["plan"] = {"models": {}, "sdk": ("0.2.205", "0.2.209"), "unread": []}
        with self._live():
            self.job.tick([])
        self.assertEqual((len(self.pushed), self.emails), (1, []))
        self.assertEqual(self.job.load_state()["pending"]["sdk"], ["0.2.205", "0.2.209"])
        self.assertEqual((self.job.SDK_DAYS, self.job.SDK_SOAK_H), (0, 6), "every night, and only a release at least 6 hours old")

    def test_an_sdk_release_alone_whose_step_did_not_hold_is_emailed(self):
        self.survey["plan"] = {"models": {}, "sdk": ("0.2.205", "0.2.209"), "unread": []}
        self.follow = (False, ["The mini's environment did NOT update (it has SDK 0.2.205, the pin is 0.2.209): x", "Site: built, healthcheck 200.", "Ask engine: revision r, image :abc1234, healthcheck 200."])
        with self._live():
            self.job.tick([])
        self.assertEqual([s for s, _l in self.emails], ["Scout moved to SDK 0.2.209: one step needs a look"])

    def test_an_sdk_release_that_fails_its_tests_is_silent_until_the_sdk_has_been_stuck_a_week(self):
        self.survey["plan"] = {"models": {}, "sdk": ("0.2.205", "0.2.209"), "unread": []}
        self.suite = {"ok": False, "ran": 1200, "seconds": 27, "failed": ["test_x (tests.test_y.Z)"], "last": "FAILED (failures=1)"}
        with self._live():
            self.job.tick([])
        self.assertEqual((self.pushed, self.emails, len(self.built)), ([], [], 1))
        for day in (3, 8, 9):
            with mock.patch.object(self.job, "now_utc", lambda day=day: NOW + timedelta(days=day)), self._live():
                self.job.tick([])
        self.assertEqual([s for s, _l in self.emails], ["Scout's SDK has not been able to move for a week"], "once, on day 8")
        self.assertEqual(len(self.built), 1, "the held release is not rebuilt every night")
        self.survey["plan"] = {"models": {}, "sdk": ("0.2.205", "0.2.210"), "unread": []}
        self.suite = {"ok": True, "ran": 1200, "seconds": 27, "failed": [], "last": "OK"}
        with mock.patch.object(self.job, "now_utc", lambda: NOW + timedelta(days=10)), self._live():
            self.job.tick([])
        state = self.job.load_state()
        self.assertEqual((len(self.pushed), state.get("sdk_behind_since"), state.get("sdk_stuck_told")), (1, None, None), "the next release passes and clears it")

    def test_failed_tests_push_nothing_hold_that_exact_move_and_say_so_once(self):
        self.suite = {"ok": False, "ran": 1200, "seconds": 27, "failed": ["test_x (tests.test_y.Z)"], "last": "FAILED (failures=1)"}
        with self._live():
            self.job.tick([])
            self.job.tick([])
        self.assertEqual((self.pushed, len(self.built), len(self.emails)), ([], 1, 1))
        self.assertEqual(self.emails[0][0], "Scout did not move to Opus 5.7: its tests failed")
        self.survey["plan"] = {**self.survey["plan"], "sdk": ("0.2.205", "0.2.212")}
        self.suite = {"ok": True, "ran": 1200, "seconds": 27, "failed": [], "last": "OK"}
        with self._live():
            self.job.tick([])
        self.assertEqual(len(self.pushed), 1, "a newer SDK is a new move and is tried")

    def test_an_sdk_that_does_not_name_the_new_model_waits_without_an_email(self):
        def build(p, *a, **k):
            self.built.append(p)
            raise self.job.Stop("wait:claude-opus-5-7")
        with mock.patch.object(self.job, "build", build), self._live():
            self.job.tick([])
            self.job.tick([])
        self.assertEqual((self.pushed, self.emails, len(self.built)), ([], [], 1), "one build, then it waits for a newer SDK")

    def test_nothing_moves_in_the_morning_run_s_window_or_while_the_lane_runs(self):
        with mock.patch.object(self.job, "now_utc", lambda: datetime(2027, 1, 12, 12, 20, tzinfo=timezone.utc)), self._live():   # 4:20 AM Pacific
            self.job.tick([])
        _write(self.job.LANE_LOCK, str(os.getpid()))
        with self._live():
            self.job.tick([])
        self.assertEqual((self.built, self.pushed), ([], []))
        _write(self.job.LANE_LOCK, "999999999")                                         # a lock left by a dead process
        with self._live():
            self.job.tick([])
        self.assertEqual(len(self.pushed), 1)

    def test_a_stop_holds_everything_until_released(self):
        self.job.save_state({"stopped": {"at": "2027-01-12T16:00:00+00:00", "why": "the morning run did not hold"}})
        with self._live():
            self.job.tick([])
        self.assertEqual((self.built, self.pushed), ([], []))
        self.job.release()
        with self._live():
            self.job.tick([])
        self.assertEqual(len(self.pushed), 1)

    def test_a_live_tick_refuses_a_made_up_model(self):
        with self._live():
            self.assertEqual(self.job.tick(["--pretend", "opus=claude-opus-9-9"]), 2)
            self.assertEqual(self.job.tick(["--skip-binary"]), 2)
        self.assertEqual((self.built, self.pushed), ([], []))

    def test_a_refused_push_changes_nothing_and_is_said_once(self):
        def push(files, message):
            raise self.job.Stop("the push to main was refused (x)")
        with mock.patch.object(self.job, "push", push), self._live():
            self.assertEqual(self.job.tick([]), 1)
            self.job.tick([])
        self.assertEqual(len(self.emails), 1)
        self.assertIsNone(self.job.load_state().get("pending"))


class Pending(unittest.TestCase):
    def setUp(self):
        self.job = _script("model_watch")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.emails, self.rolled = [], []
        for name, value in (("HOME", self.tmp.name), ("STATE", os.path.join(self.tmp.name, "state.json")),
                            ("LOG", os.path.join(self.tmp.name, "watch.log")), ("STORE", self.tmp.name),
                            ("LANE_LOCK", os.path.join(self.tmp.name, "lane-lock")),
                            ("git", lambda *a, **k: (0, "")), ("email", lambda subject, lines: self.emails.append((subject, lines))),
                            ("roll_back", lambda state, move, problems: self.rolled.append(problems)), ("log", lambda msg: None)):
            p = mock.patch.object(self.job, name, value)
            p.start()
            self.addCleanup(p.stop)
        _store_run(self.tmp.name, "20270112T120100", BEFORE, sdk="0.2.205")
        self.state = {"pending": dict(MOVE)}
        self.job.save_state(self.state)

    def test_a_confirmed_run_is_emailed_once_and_the_move_is_closed(self):
        _store_run(self.tmp.name, "20270113T120100", GOOD)
        self.job.handle_pending(self.state, datetime(2027, 1, 13, 15, 20, tzinfo=timezone.utc))
        subject, lines = self.emails[0]
        self.assertEqual(subject, "Scout's first run on Opus 5.7: confirmed")
        body = "\n".join(lines)
        for needle in ("Wed 01/13 4:01 AM Pacific", "Opus 5.7 answered 1 call(s)", "4 stored calls, no failed step, lifecycle audit GREEN",
                       "The run recorded SDK 0.2.211 (Claude Code 2.1.400)"):
            self.assertIn(needle, body)
        self.assertIsNone(self.job.load_state()["pending"])
        self.assertEqual(self.rolled, [])

    def test_an_sdk_release_alone_is_confirmed_in_the_log_and_never_emailed(self):
        self.state["pending"] = {**MOVE, "models": {}}
        _store_run(self.tmp.name, "20270113T120100", BEFORE)
        self.job.handle_pending(self.state, datetime(2027, 1, 13, 16, 20, tzinfo=timezone.utc))
        self.assertEqual((self.emails, self.rolled), ([], []))
        state = self.job.load_state()
        self.assertEqual((state["pending"], state["done"][-1]["confirmed"]), (None, "20270113T120100"))

    def test_an_sdk_release_alone_that_did_not_hold_is_rolled_back_like_any_move(self):
        self.state["pending"] = {**MOVE, "models": {}}
        _store_run(self.tmp.name, "20270113T120100", BEFORE, sdk="0.2.205")
        self.job.handle_pending(self.state, datetime(2027, 1, 13, 16, 20, tzinfo=timezone.utc))
        self.assertEqual(len(self.rolled), 1)
        self.assertIn("ran on SDK 0.2.205, not 0.2.211", self.rolled[0][0])

    def test_the_morning_job_confirms_and_never_looks_for_anything_new(self):
        _store_run(self.tmp.name, "20270113T120100", GOOD)
        looked = []
        with mock.patch.object(self.job, "survey", lambda *a, **k: looked.append(1)), \
                mock.patch.object(self.job, "LOCK", os.path.join(self.tmp.name, "lock")), \
                mock.patch.object(self.job, "now_utc", lambda: datetime(2027, 1, 13, 16, 20, tzinfo=timezone.utc)), \
                mock.patch.dict(os.environ, {"SCOUT_MODELWATCH_LIVE": "1"}):
            self.assertEqual(self.job.confirm_cmd(), 0)
            self.assertEqual(self.job.confirm_cmd(), 0)
        self.assertEqual(([s for s, _l in self.emails], looked), (["Scout's first run on Opus 5.7: confirmed"], []))
        self.assertIsNone(self.job.load_state()["pending"])

    def test_a_quiet_morning_is_said_once_and_stays_open(self):
        _store_run(self.tmp.name, "20270113T120100", QUIET)
        for _ in range(2):
            self.job.handle_pending(self.state, datetime(2027, 1, 13, 15, 20, tzinfo=timezone.utc))
        self.assertEqual([s for s, _l in self.emails], ["Scout's first run on Opus 5.7: clean so far"])
        self.assertTrue(self.job.load_state()["pending"])

    def test_a_run_that_did_not_hold_is_rolled_back_at_the_first_hour_it_may_move(self):
        _store_run(self.tmp.name, "20270113T120100", GOOD, failed_step="propagate")
        self.job.handle_pending(self.state, datetime(2027, 1, 13, 13, 20, tzinfo=timezone.utc))     # 5:20 AM Pacific: inside the window
        self.assertEqual(self.rolled, [])
        self.job.handle_pending(self.state, datetime(2027, 1, 13, 15, 20, tzinfo=timezone.utc))
        self.assertEqual(len(self.rolled), 1)
        self.assertIn("step(s) failed", self.rolled[0][0])

    def test_no_run_by_8_am_on_a_run_day_is_rolled_back(self):
        self.job.handle_pending(self.state, datetime(2027, 1, 13, 15, 20, tzinfo=timezone.utc))     # 7:20 AM: still inside the grace
        self.assertEqual(self.rolled, [])
        self.job.handle_pending(self.state, datetime(2027, 1, 13, 16, 20, tzinfo=timezone.utc))
        self.assertEqual(self.rolled, [["a morning run was due after the move and stored nothing"]])


class BuildPieces(unittest.TestCase):
    def test_a_binary_that_does_not_carry_a_model_s_name_is_caught(self):
        job = _script("model_watch")
        with tempfile.NamedTemporaryFile() as f:
            f.write(b"\x00junk claude-opus-5-6 \x00 claude-haiku-5-5\x00")
            f.flush()
            self.assertEqual(job.names_missing(f.name, ["claude-opus-5-6", "claude-opus-5-7", "claude-haiku-5-5"]), ["claude-opus-5-7"])

    def test_the_edits_touch_the_pinned_file_and_the_two_pins_and_nothing_else(self):
        job = _script("model_watch")
        with tempfile.TemporaryDirectory() as work:
            for rel in (job.PINNED,) + job.PINS:
                os.makedirs(os.path.dirname(os.path.join(work, rel)), exist_ok=True)
                _write(os.path.join(work, rel), _read(os.path.join(os.path.dirname(V2), rel)))
            text = _read(os.path.join(work, job.PINNED))
            before = mw.read_pinned(text)
            after = mw.apply_to_pinned(before, {"opus": (before["opus"], "claude-opus-9-9")}, at="2027-01-12T20:20:00", sdk="9.9.9", min_cli="9.9.9")
            with mock.patch.object(job, "WORK", work):
                self.assertEqual(job.write_edits(text, after, "9.9.9"), [job.PINNED, *job.PINS])
                self.assertEqual(job.write_edits(text, after, None), [job.PINNED])
            self.assertEqual(mw.read_pinned(_read(os.path.join(work, job.PINNED)))["opus"], "claude-opus-9-9")
            for rel in job.PINS:
                self.assertEqual(mw.pinned_sdk(_read(os.path.join(work, rel))), "9.9.9")


class Canary(unittest.TestCase):
    def test_a_watch_that_stopped_running_or_reading_is_a_finding_and_a_quiet_one_is_not(self):
        lc = _script("lanes_canary")
        now = datetime(2027, 1, 12, 20, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "state.json")
            self.assertEqual(lc.check_modelwatch(now, path), [], "no state file: the job is not installed here")

            def state(**kw):
                _write(path, json.dumps(kw))
                return lc.check_modelwatch(now, path)
            hour_ago, long_ago = (now - timedelta(hours=22)).isoformat(), (now - timedelta(hours=60)).isoformat()
            self.assertEqual(state(last_tick=hour_ago, last_ok_check=hour_ago), [], "last night's run is current")
            self.assertIn("last ran 60 hours ago", state(last_tick=long_ago, last_ok_check=long_ago)[0])
            self.assertIn("has not read", state(last_tick=hour_ago, last_ok_check=long_ago)[0])
            self.assertEqual(state(last_tick=hour_ago, last_ok_check=long_ago, pending={"commit": "x"}), [], "a waiting move skips the read by design")
            self.assertEqual(state(last_tick=hour_ago, last_ok_check=long_ago, stopped={"why": "x"}), [])
            _write(path, "{not json")
            self.assertIn("unreadable", lc.check_modelwatch(now, path)[0])


if __name__ == "__main__":
    unittest.main()
