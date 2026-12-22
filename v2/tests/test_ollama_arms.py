"""Three Ollama arms, one resident at a time, each its own name/results/column; the labelling
surface stays blind; a silent arm is a canary finding (2026-09-30)."""
import importlib.util
import io
import json
import os
import unittest
from contextlib import redirect_stdout
from unittest import mock

from scout import modelcompare as mc, replaybackends as rb, localagent

_SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")


def _script(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(_SCRIPTS, f"{name}.py"))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


class _Resp:
    def __init__(self, status, body): self.status_code, self._b, self.text = status, body, json.dumps(body)
    def json(self): return self._b


def _rec(role="gate_judge"):
    return {"call_id": "c_arm", "role": role, "run_ts": "2026-09-30T04:00:00", "model": "claude-opus-5",
            "system": {"kind": "string", "text": "sys"}, "user": "usr", "sizes": {"est_tokens_in": 10}, "truncated": [],
            "result": {"text": '{"verdict":"confirm","reason":"r"}', "cost_usd": 0.1}, "options": {}}


class Registry(unittest.TestCase):
    def test_three_arms_registered_and_unknown_still_raises(self):
        for name in ("ollama_ministral", "ollama_bolt", "ollama_gemma4", "ollama_gptoss", "ollama_lightning"):
            self.assertIn(name, rb.BACKENDS); self.assertIn(name, rb.LOCAL_BACKENDS)
            self.assertTrue(rb.is_ollama(name)); self.assertIn("tag", rb.ollama_cfg(name))
            self.assertIn(name, localagent.TOOL_PROTOCOL)
        self.assertFalse(rb.is_ollama("apple_ondevice"))
        # an unknown name raises, and so does a retired arm's: its history is read, never replayed
        for bad in ("ollama.gemma", "ollama_superfast", "mistral_hosted", "ollama", "ollama_nano30b"):
            with self.assertRaises(rb.UnknownBackend):
                rb.drive_replay(_rec(), bad)
        self.assertTrue(all("." not in n for n in rb.OLLAMA_MODELS))   # load_results skips dotted folders
        self.assertEqual(rb.OLLAMA_MODELS[rb.DEFAULT_OLLAMA]["tag"], rb.OLLAMA_TAG)   # the aliases follow the default arm

    def test_each_arm_sends_its_own_tag_and_context(self):
        body = {"message": {"role": "assistant", "content": '{"verdict":"confirm","reason":"r"}'},
                "prompt_eval_count": 8, "eval_count": 3}
        for name in ("ollama_bolt", "ollama_gemma4"):
            with mock.patch.object(rb.httpx, "post", return_value=_Resp(200, body)) as post, \
                 mock.patch.object(rb, "ollama_version", return_value={"tag": rb.ollama_cfg(name)["tag"]}):
                r = rb.drive_replay(_rec(), name)
            sent = post.call_args.kwargs["json"]
            self.assertEqual(sent["model"], rb.ollama_cfg(name)["tag"])
            self.assertEqual(sent["options"]["num_ctx"], rb.ollama_cfg(name)["num_ctx"])
            self.assertEqual(sent["options"]["num_predict"], rb.rolespecs.output_reserve("gate_judge") + rb.ollama_cfg(name)["think_reserve"])   # bounded generation
            self.assertEqual(r["status"], "ok"); self.assertEqual(r["backend_model"], rb.ollama_cfg(name)["tag"])
            self.assertIsNone(r["thinking"])       # a model with no `thinking` field still parses

    def test_each_arm_waits_its_own_time_and_the_wait_is_not_a_setting(self):
        # 2026-12-19: Magistral reads about 56 tokens a second and writes about 6, so its largest
        # call needs about 940 s; every arm waited 900 s and that call was cut each night. The wait
        # is the arm's own, it reaches both request paths, and it is NOT in the settings key: a
        # longer wait changes which calls get an answer, never the answer, so no period opens.
        # (Magistral retired 2026-12-21. Ministral, the Mistral model after it, writes about 12
        # tokens a second here and keeps the 1,800 s wait; every other arm waits 900 s.)
        for name in rb.OLLAMA_MODELS:
            self.assertEqual(rb.call_timeout(name), 1800.0 if name == "ollama_ministral" else 900.0)
        for name in rb.OLLAMA_MODELS:
            self.assertNotIn("timeout", json.dumps(rb.settings_key(name)))
        body = {"message": {"role": "assistant", "content": '{"verdict":"confirm","reason":"r"}'},
                "prompt_eval_count": 8, "eval_count": 3}
        for name, want in (("ollama_ministral", 1800.0), ("ollama_bolt", 900.0)):
            with mock.patch.object(rb.httpx, "post", return_value=_Resp(200, body)) as post, \
                 mock.patch.object(rb, "ollama_version", return_value={"tag": rb.ollama_cfg(name)["tag"]}), \
                 mock.patch.object(rb, "ollama_budget", return_value=(256, 8, "estimate")):
                rb.drive_replay(_rec(), name)
            self.assertEqual(post.call_args.kwargs["timeout"], want)
            from scout import localagent as la
            with mock.patch.object(la.httpx, "post", return_value=_Resp(200, body)) as post:
                la._ollama_turn([{"role": "user", "content": "u"}], tools=False, schema=None, backend=name)
            self.assertEqual(post.call_args.kwargs["timeout"], want)

    def test_fit_uses_the_arms_own_window(self):
        with mock.patch.dict(rb.OLLAMA_MODELS["ollama_bolt"], {"num_ctx": 64}):
            ok, reason, _ = rb.fits(_rec(), "ollama_bolt", "x" * 3000, "y" * 3000)
        self.assertEqual((ok, reason), (False, "context_exceeded"))
        ok, reason, _ = rb.fits(_rec(), "ollama_gemma4", "x" * 3000, "y" * 3000)
        self.assertTrue(ok)

    def test_resident_and_unload_target_the_arms_tag(self):
        with mock.patch.object(rb.httpx, "post") as post:
            rb.ollama_unload("ollama_gemma4")
        self.assertEqual(post.call_args.kwargs["json"]["model"], rb.ollama_cfg("ollama_gemma4")["tag"])


class Scorecard(unittest.TestCase):
    def _row(self, backend, call_id, role="gate_judge"):
        return {"backend": backend, "call_id": call_id, "role": role, "mode": "exact", "rep": 0, "status": "ok",
                "reason": None, "comparison": {"summary": {"agree": 1, "judged": 1}}, "duration_ms": 10,
                "reference": {"eligible": True}}

    def test_warming_or_lagging_arm_never_shrinks_common(self):
        rows = [self._row("ollama", f"c{i}") for i in range(25)] + [self._row("apple_ondevice", f"c{i}") for i in range(25)]
        rows += [self._row("ollama_gemma4", "c1")]        # one result: warming up
        sc = mc.scorecard(rows, labels={})
        self.assertEqual(sc["common_n"], 25); self.assertEqual(sc["warming_up"], ["ollama_gemma4"])
        rows += [self._row("ollama_gemma4", f"c{i}") for i in range(2, 22)]   # 21 of 25 = 84%: no longer warming, still not comparable
        sc = mc.scorecard(rows, labels={})
        self.assertEqual(sc["warming_up"], []); self.assertEqual(sc["common_n"], 25)
        self.assertFalse(sc["cells"]["ollama_gemma4|gate_judge"]["comparable"])
        rows += [self._row("ollama_gemma4", f"c{i}") for i in (22, 23)]      # 23 of 25 = 92%: joins, and the population is its 23
        sc = mc.scorecard(rows, labels={})
        self.assertTrue(sc["cells"]["ollama_gemma4|gate_judge"]["comparable"]); self.assertEqual(sc["common_n"], 23)


class Blind(unittest.TestCase):
    def test_digest_never_names_an_arm(self):
        from scout import adjudicate_models as am
        pend = [{"delta_id": "m_1", "role": "gate_judge", "slug": "s", "item_id": "i",
                 "candidates": ["ollama_gemma4", "ollama_nemotron"]}]
        buf = io.StringIO()
        with mock.patch.object(am, "pending", return_value=pend), mock.patch.object(mc, "load_labels", return_value={}), \
             redirect_stdout(buf):
            am._print_digest()
        out = buf.getvalue()
        for name in rb.OLLAMA_MODELS:
            self.assertNotIn(name, out)
        self.assertIn("disagreed by 2 arms", out)


class Freshness(unittest.TestCase):
    def test_capture_staleness_follows_the_monitor_calendar(self):
        """2026-10-25: the monitor skips Sunday, so the Sunday 23:00 replay found Saturday's capture
        and seven invocations each emailed "no fresh capture". The rule is the monitor's calendar,
        not an hour count, and the script only logs; the lanes canary reports a missing capture.
        2026-10-29: one rule (modelcompare.stale_capture) behind the lane's log line and the canary's finding."""
        from datetime import datetime
        rc_ = mc
        sat = "20261024T110142"                                   # Saturday 10/24, 04:01 PDT
        self.assertIsNone(rc_.stale_capture(sat, datetime(2026, 10, 25, 23, 0)))          # Sunday night
        why = rc_.stale_capture(sat, datetime(2026, 10, 26, 23, 0))                          # Monday night
        self.assertIn("Sat 10/24", why); self.assertIn("Mon 10/26", why)
        self.assertIsNone(rc_.stale_capture("20261022T110053", datetime(2026, 10, 23, 0, 22)))   # 00:22 catch-up
        self.assertIsNone(rc_.stale_capture("20261026T110000", datetime(2026, 10, 26, 23, 0)))
        self.assertEqual(rc_.stale_capture(None, datetime(2026, 10, 26, 23, 0)), "no capture bundle at all")
        self.assertIn("unreadable", rc_.stale_capture("garbage", datetime(2026, 10, 26, 23, 0)))
        src = open(os.path.join(_SCRIPTS, "replay_calls.py")).read()
        self.assertNotIn("send_could_not_run", src)
        self.assertIn("modelcompare.stale_capture(", src)
        self.assertIn("modelcompare.stale_capture(", open(os.path.join(_SCRIPTS, "lanes_canary.py")).read())


class Canary(unittest.TestCase):
    def test_silent_arm_is_a_finding(self):
        lc = _script("lanes_canary")
        # every registered arm but Gemma left its exit line (the fixture follows the registry, 2026-11-02)
        log = "2026-10-01 05:15:00 PDT  === replay start\n2026-10-01 05:18:00 PDT  apple arm exit 0\n" + "".join(
            f"2026-10-01 05:40:00 PDT  {name} arm exit 0\n" for name in rb.OLLAMA_MODELS if name != "ollama_gemma4")
        probs = lc.arm_problems(log)
        self.assertEqual(len(probs), 1); self.assertIn("ollama_gemma4", probs[0])
        self.assertEqual(lc.arm_problems(log + "2026-10-01 06:50:00 PDT  ollama_gemma4 arm exit 0\n"), [])
        self.assertEqual(lc.arm_problems("2026-10-01 05:15:00 PDT  ollama arms skipped tonight\n"), [])
        # an arm the runner skipped on purpose (the run's deadline passed before it started) left its trace
        self.assertEqual(lc.arm_problems(log + "2026-10-24 06:31:00 PDT  ollama_gemma4 arm skipped (deadline 06:30 "
                                               "passed before it started; it catches up tomorrow night)\n"), [])
        # Apple's arm is retired (2026-12-21): a night without its line is clean. While an arm of its
        # kind is live, its missing line is a finding again.
        no_apple = "2026-12-22 23:00:00 PST  === replay start\n" + "".join(
            f"2026-12-23 01:00:00 PST  {name} arm exit 0\n" for name in rb.OLLAMA_MODELS)
        self.assertEqual(lc.arm_problems(no_apple), [])
        with mock.patch.object(rb, "APPLE_ARM_LIVE", True):
            self.assertEqual(lc.arm_problems(no_apple), ["replay: the Apple arm left no exit line today"])

    def test_an_arm_added_after_the_run_began_is_not_a_silent_arm(self):
        # 2026-12-21: two arms joined the registry at 11:18 and the 15:15 pass called them silent in
        # a run that began the night before. The run's own list is what it owed.
        from datetime import datetime
        lc = _script("lanes_canary")
        new, old = list(rb.OLLAMA_MODELS)[-2:], list(rb.OLLAMA_MODELS)[:-2]
        began = datetime(2026, 12, 20, 23, 0, 4)
        log = ("2026-12-20 23:00:04 PST  === replay start\n"
               f"2026-12-21 00:04:55 PST  ollama up on 11435 (pid 1); arms in order: {' '.join(old)} ollama_nano30b ollama\n"
               + "".join(f"2026-12-21 02:00:00 PST  {name} arm exit 0\n" for name in old))
        with mock.patch.object(lc, "_registry_changed_at", return_value=datetime(2026, 12, 21, 11, 18, 14)):
            self.assertEqual(lc.arm_problems(log, began), [])
            # an arm the run did list still owes its line
            cut = log.replace(f"{old[0]} arm exit 0", "cut")
            self.assertEqual(len(lc.arm_problems(cut, began)), 1)
            self.assertIn(old[0], lc.arm_problems(cut, began)[0])
        # the registry is older than the run: the run should have listed them, so they are silent
        with mock.patch.object(lc, "_registry_changed_at", return_value=datetime(2026, 12, 20, 9, 0)):
            self.assertEqual([p.split()[2] for p in lc.arm_problems(log, began)], new)
        # no start time, or a run that printed no list, excuses nothing
        with mock.patch.object(lc, "_registry_changed_at", return_value=datetime(2026, 12, 21, 11, 18, 14)):
            self.assertEqual(len(lc.arm_problems(log)), 2)
            self.assertEqual(len(lc.arm_problems(log.replace("arms in order", "arms"), began)), 2)

    def test_arbiter_silence_is_a_finding(self):
        lc = _script("lanes_canary")
        base = "2026-10-19 05:15:00 PDT  === replay start\n2026-10-19 10:56:38 PDT  --- arbiter ---\n"
        end = "2026-10-19 11:03:54 PDT  === replay end ===\n"
        ok = "[arbiter] pending 41, not yet arbitrated 7, this run up to 20\n[arbiter] 7 arbitrated\n2026-10-19 11:03:54 PDT  arbiter exit 0\n"
        self.assertEqual(lc.arbiter_problems(base + ok + end), [])
        self.assertEqual(lc.arbiter_problems(base + "[arbiter] pending 41, not yet arbitrated 0, this run up to 20\n[arbiter] 0 arbitrated\narbiter exit 0\n" + end), [])
        dead = lc.arbiter_problems(base + "Traceback (most recent call last):\n  File x\nhttpx.HTTPStatusError: Client error '403 Forbidden' for url 'u'\n"
                                   "2026-10-19 11:03:54 PDT  arbiter exit 1\n" + end)
        self.assertEqual(len(dead), 1); self.assertIn("did not rule today", dead[0]); self.assertIn("403", dead[0])
        self.assertEqual(lc.arbiter_problems(base + "[arbiter] 7 arbitrated\narbiter exit 1\n" + end), ["arbiter: exit 1 today after ruling on 7"])
        stuck = lc.arbiter_problems(base + "[arbiter] pending 41, not yet arbitrated 7, this run up to 20\n[arbiter] 0 arbitrated\narbiter exit 0\n" + end)
        self.assertEqual(len(stuck), 1); self.assertIn("0 of 7", stuck[0])
        capped = base + "[arbiter] pending 41, not yet arbitrated 7, this run up to 20\n[arbiter] daily ceiling reached ($5.00); stopping\n[arbiter] 0 arbitrated\n" + end
        self.assertEqual(lc.arbiter_problems(capped), [])
        self.assertEqual(lc.arbiter_problems("2026-10-19 05:15:00 PDT  === replay start\n"), [])     # still running: not a finding
        self.assertEqual(len(lc.arbiter_problems("2026-10-19 05:15:00 PDT  === replay start\n" + end)), 1)   # ended without the section

    def test_night_lane_run_is_judged_by_its_start_marker(self):
        import json as _json, os as _os, tempfile
        from datetime import date as _date, datetime as _dt
        lc = _script("lanes_canary")
        run = ("2026-10-23 23:00:05 PDT  === replay start (deadline 06:30, arm cap 240 min) ===\n"
               "bundles=22 since=20261009T230005  calls=269  planned=403  backends=['apple_ondevice']\n"
               "newest bundle: 20261023T110053\n"
               "2026-10-23 23:07:00 PDT  apple arm exit 0 (attempt 1)\n"
               "2026-10-24 01:30:00 PDT  ollama arm exit 0 (attempt 1)\n"
               "2026-10-24 02:00:00 PDT  ollama_nemotron arm exit 0 (attempt 1)\n"
               "2026-10-24 02:25:00 PDT  ollama_gemma4 arm exit 0 (attempt 1)\n"
               + "".join(f"2026-10-24 02:25:30 PDT  {name} arm exit 0 (attempt 1)\n" for name in rb.OLLAMA_MODELS
                         if name not in ("ollama", "ollama_gemma4")) +
               "2026-10-24 02:26:00 PDT  --- arbiter ---\n[store] mirror abc (pulled; bulk reads from disk)\n"
               "[arbiter] pending 41, not yet arbitrated 0, this run up to 20\n[arbiter] 0 arbitrated\n"
               "2026-10-24 02:26:10 PDT  arbiter exit 0\n2026-10-24 02:26:10 PDT  === replay end ===\n")
        old = ("2026-10-22 05:15:05 PDT  === replay start (window 05:00-15:00, deadline 15:00) ===\n"
               "newest bundle: 20261022T110053\n2026-10-22 10:50:10 PDT  === replay end ===\n")
        self.assertTrue(lc.latest_replay_run(old + run).startswith("2026-10-23 23:00:05"))
        self.assertEqual(lc.latest_replay_run("no runs here"), "")
        with tempfile.TemporaryDirectory() as d:
            def write(text):
                open(_os.path.join(d, "launchd.out.log"), "w").write(text)
            _json.dump({"last_run": "2026-10-24T02:25:00"}, open(_os.path.join(d, "state.json"), "w"))
            write(old + run)
            with mock.patch.object(lc, "REPLAY_DIR", d), mock.patch.object(lc, "_replay_running", return_value=False):
                with mock.patch.object(lc, "_now", return_value=_dt(2026, 10, 24, 9, 0)):     # the morning after: clean
                    self.assertEqual(lc.check_replay(_date(2026, 10, 24)), [])
                with mock.patch.object(lc, "_now", return_value=_dt(2026, 10, 24, 15, 15)):   # the afternoon pass: still clean
                    self.assertEqual(lc.check_replay(_date(2026, 10, 24)), [])
                with mock.patch.object(lc, "_now", return_value=_dt(2026, 10, 25, 9, 0)):     # the next night did not run
                    probs = lc.check_replay(_date(2026, 10, 25))
                    self.assertEqual(len(probs), 1); self.assertIn("did not run", probs[0])
                # a catch-up started after midnight scores the morning before: fresh, not a backlog
                write(old + run.replace("2026-10-23 23:00:05", "2026-10-24 00:22:43"))
                with mock.patch.object(lc, "_now", return_value=_dt(2026, 10, 24, 9, 0)):
                    self.assertEqual(lc.check_replay(_date(2026, 10, 24)), [])
                # a run that scored only old bundles is still a finding, dated in Pacific
                write(old + run.replace("newest bundle: 20261023T110053", "newest bundle: 20261020T110053"))
                with mock.patch.object(lc, "_now", return_value=_dt(2026, 10, 24, 9, 0)):
                    probs = lc.check_replay(_date(2026, 10, 24))
                    self.assertEqual(len(probs), 1); self.assertIn("scored a backlog", probs[0])
                    self.assertIn("Tue 10/20", probs[0]); self.assertIn("Fri 10/23", probs[0])
                # 2026-10-29: a signal-dispatched check at 17:17 PT carries the next day's UTC date
                # (20261029T001811 landed Wed 10/28); the Wednesday night that scored it is clean, and a
                # later listing of Thursday's capture (the last repeat floor ran past 04:00) changes nothing
                _json.dump({"last_run": "2026-10-29T04:31:51"}, open(_os.path.join(d, "state.json"), "w"))
                write(old + run.replace("2026-10-23 23:00:05", "2026-10-28 23:00:02")
                                .replace("newest bundle: 20261023T110053",
                                         "newest bundle: 20261029T001811\n2026-10-28 23:06:19 PDT  apple arm exit 0 (attempt 1)\n"
                                         "newest bundle: 20261029T110050"))
                with mock.patch.object(lc, "_now", return_value=_dt(2026, 10, 29, 9, 0)):
                    self.assertEqual(lc.check_replay(_date(2026, 10, 29)), [])
            # in progress is not a finding; alive 12 h after it began is
            write(old + run)
            with mock.patch.object(lc, "REPLAY_DIR", d), mock.patch.object(lc, "_replay_running", return_value=True):
                with mock.patch.object(lc, "_now", return_value=_dt(2026, 10, 24, 9, 0)):
                    self.assertEqual(lc.check_replay(_date(2026, 10, 24)), [])
                with mock.patch.object(lc, "_now", return_value=_dt(2026, 10, 24, 12, 0)):
                    probs = lc.check_replay(_date(2026, 10, 24))
                    self.assertEqual(len(probs), 1); self.assertIn("still running", probs[0])

    def test_mirror_pull_failure_is_a_finding(self):
        lc = _script("lanes_canary")
        base = "2026-10-20 05:15:00 PDT  === replay start\n2026-10-20 09:40:00 PDT  --- read-out ---\n"
        end = "2026-10-20 10:03:54 PDT  === replay end ===\n"
        self.assertEqual(lc.mirror_problems(base + "[store] mirror a611f49e (pulled; bulk reads from disk)\n" + end), [])
        bad = lc.mirror_problems(base + "[store] mirror pull failed (fatal: could not read Username); reading what is on disk (a611f49e)\n" + end)
        self.assertEqual(len(bad), 1); self.assertIn("stale copy", bad[0]); self.assertIn("could not read Username", bad[0])
        self.assertEqual(lc.mirror_problems(base + "[store] mirror pull failed (x)\n"), [])    # still running: not yet a finding
        self.assertEqual(lc.mirror_problems(""), [])

    def test_an_arm_that_answered_without_reasoning_is_a_canary_finding(self):
        # 2026-12-21 (Uroš: every local model reasons). The read-out marks an arm whose answers carry
        # no reasoning trace; the canary turns that mark into a finding so it reaches a person.
        lc = _script("lanes_canary")
        clean = ("## Arms\n- ollama_ministral: Mistral AI tag: 40 results, 12 today; reasoning traces 12 of 12 answers today "
                 "(tool loop 3 of 3), budget hit 0\n- ollama_bolt: NVIDIA tag: 90 results, 30 today; reasoning traces 30 of 30 "
                 "answers today, budget hit 1\n")
        self.assertEqual(lc.reasoning_problems(clean), [])
        self.assertEqual(lc.reasoning_problems(""), [])
        bad = clean + ("- ollama_gemma4: Google tag: 50 results, 9 today; reasoning traces 6 of 9 answers today (tool loop 0 of 3), "
                       "budget hit 0  <-- NO REASONING TRACE in the tool-loop answers\n"
                       "- ollama_gptoss: OpenAI tag: 50 results, 4 today; reasoning traces 0 of 4 answers today, budget hit 0"
                       "  <-- REASONING SET ON BUT NO TRACE\n")
        probs = lc.reasoning_problems(bad)
        self.assertEqual(len(probs), 2)
        self.assertIn("arm ollama_gemma4 answered without reasoning last night (no reasoning trace in the tool-loop answers)", probs[0])
        self.assertIn("arm ollama_gptoss answered without reasoning last night", probs[1])


if __name__ == "__main__":
    unittest.main()
