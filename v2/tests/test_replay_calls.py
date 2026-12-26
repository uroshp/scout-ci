"""scripts/replay_calls.py + scripts/model_checkin.py: the runner's spend-safety and idempotency
(per call/backend/mode/rep, month-sharded; a rep needs its rep-0 twin), backend ordering, window /
deadline exits, the 14-day lookback replacing shared state, and the check-in's rule that the streak
advances only with --snapshot. Store, backends and the loop are mocked; nothing is called."""
import importlib.util
import io
import json
import os
import sys
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from unittest import mock

from scout import modelcompare as mc, replaybackends as rb, selfserve

_SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")


def _load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(_SCRIPTS, f"{name}.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


rc = _load("replay_calls")
mck = _load("model_checkin")

JUDGE_REF = '{"verdicts":[{"op_index":0,"verdict":"confirm","reason":"r"}]}'


def call(call_id, role="judge", run_ts="2026-09-27T04:10:00", slug="a__vs__b"):
    from scout import rolespecs
    return {"call_id": call_id, "role": role, "slug": slug, "run_ts": run_ts, "source": "monitor", "status": "ok",
            "fidelity": "exact" if role == "judge" else "toolsful",
            "model": rolespecs.spec(role)["primary_model"](),
            "system": {"kind": "string", "text": "S"} if role == "judge" else {"kind": "preset", "preset": "claude_code", "append": "A"},
            "user": "U", "transcript": [], "result": {"text": JUDGE_REF if role == "judge" else '{"has_candidates":false,"candidates":[]}',
                                                       "cost_usd": 0.2}, "sizes": {"est_tokens_in": 1000}, "truncated": [],
            "options": {"max_turns": 4}}


class _Store:
    """In-memory private store: calls/ bundles in, shadow_models/ results out."""

    def __init__(self, calls):
        self.files = {"calls/2026-09/monitor_20260927T041000_abc123.json": json.dumps({"calls": calls})}
        self.writes = []

    def list_data(self, path, include_dirs=False):
        if path == "costs":
            return ["ledger.json"]
        out = set()
        for p in self.files:
            if p.startswith(path + "/"):
                rest = p[len(path) + 1:]
                head = rest.split("/")[0]
                if "/" in rest and not include_dirs:
                    continue
                out.add(head)
        return sorted(out)

    def read_data(self, path):
        return self.files.get(path)

    def write_data(self, path, text, message):
        self.files[path] = text
        self.writes.append(path)


# the fixture bundle is stamped 2026-09-27; the runner's default window is the last LOOKBACK_DAYS, so the
# tests run on a frozen clock two days after the bundle (2026-10-11: four tests went red on the real clock
# the day the fixture aged out of the window, with nothing wrong in the runner)
FROZEN_NOW = datetime(2026, 9, 29, 3, 0, 0)


def _run(argv, store, *, replay=None, loop=None, now=FROZEN_NOW, state=None):
    ok = {"status": "ok", "reason": None, "text": JUDGE_REF, "duration_ms": 5, "backend_model": "m",
          "backend_version": {"v": 1}, "cost_usd": 0.0}
    patches = [
        mock.patch.object(sys, "argv", ["replay_calls.py"] + argv),
        mock.patch.object(selfserve, "use_github", return_value=True),
        mock.patch.object(selfserve, "list_data", side_effect=store.list_data),
        mock.patch.object(selfserve, "read_data", side_effect=store.read_data),
        mock.patch.object(selfserve, "write_data", side_effect=store.write_data),
        mock.patch.object(rb, "drive_replay", side_effect=replay or (lambda c, b, **kw: dict(ok))),
        mock.patch.object(rb, "ollama_resident", return_value=None),
        mock.patch.object(rb, "ollama_unload"),
        # `state` (a dict) stands in for ~/scout-replay/state.json across runs: what one run saves
        # the next one reads
        mock.patch.object(rc, "_save_state", side_effect=(lambda st: (state.clear(), state.update(json.loads(json.dumps(st)))) if state is not None else None)),
        mock.patch.object(rc, "_state", side_effect=lambda: json.loads(json.dumps(state)) if state is not None else {}),
        mock.patch.object(rc, "_load_env"),
    ]
    if loop is not None:
        import scout.localagent as la
        patches.append(mock.patch.object(la, "run_loop", side_effect=loop))
        patches.append(mock.patch.object(rc.httpx, "get", return_value=mock.Mock(status_code=200)))
    if now is not None:
        class _DT(datetime):
            @classmethod
            def now(cls, tz=None):
                return now
        patches.append(mock.patch.object(rc, "datetime", _DT))
    buf = io.StringIO()
    with redirect_stdout(buf):
        for p in patches:
            p.start()
        try:
            rc.main()
        finally:
            for p in patches:
                p.stop()
    return buf.getvalue()


class Runner(unittest.TestCase):
    def test_default_is_estimate_only_and_calls_nothing(self):
        store = _Store([call("c_1"), call("c_2")])
        with mock.patch.object(rb, "drive_replay") as dr:
            out = _run(["--backend", "apple_ondevice", "--no-window"], store)
        self.assertIn("ESTIMATE ONLY", out); self.assertIn("planned=2", out)
        self.assertEqual(store.writes, [])

    def test_run_without_write_persists_nothing(self):
        store = _Store([call("c_1")])
        out = _run(["--backend", "apple_ondevice", "--no-window", "--run"], store)
        self.assertIn("NOT persisted", out); self.assertEqual(store.writes, [])

    def test_write_lands_month_sharded_and_is_idempotent(self):
        store = _Store([call("c_1"), call("c_2", run_ts="2026-10-01T04:00:00")])
        _run(["--backend", "apple_ondevice", "--no-window", "--run", "--write"], store)
        self.assertEqual(sorted(store.writes), ["shadow_models/apple_ondevice/2026-09/c_1.json",
                                                "shadow_models/apple_ondevice/2026-10/c_2.json"])
        store.writes.clear()
        out = _run(["--backend", "apple_ondevice", "--no-window", "--run", "--write"], store)
        self.assertEqual(store.writes, []); self.assertIn("0 replayed, 2 already done", out)
        # --force replays anyway (overwrites, same paths)
        _run(["--backend", "apple_ondevice", "--no-window", "--run", "--write", "--force"], store)
        self.assertEqual(len(store.writes), 2)

    def test_a_call_an_earlier_production_model_answered_is_never_replayed(self):
        # 2026-12-26: the night after the move to Opus 5.6 and Sonnet 5.6 the lane spent 48 of its
        # 117 replays on calls the 5.5 models had answered. Such a result can never count, and each
        # one stood in front of a call that can.
        old = call("c_old"); old["model"] = "claude-opus-0-0"
        store = _Store([call("c_new"), old])
        out = _run(["--backend", "apple_ondevice", "--no-window"], store)
        self.assertIn("planned=1", out)
        self.assertIn("left out: 1 call(s) an earlier production model answered", out)
        seen = []
        ok = {"status": "ok", "reason": None, "text": JUDGE_REF, "duration_ms": 5, "backend_model": "m",
              "backend_version": {"v": 1}, "cost_usd": 0.0}
        _run(["--backend", "apple_ondevice", "--no-window", "--run", "--write", "--force"], store,
             replay=lambda c, b, **kw: (seen.append(c["call_id"]), dict(ok))[1])
        self.assertEqual(seen, ["c_new"])
        self.assertEqual(store.writes, ["shadow_models/apple_ondevice/2026-09/c_new.json"])
        # nothing left out, nothing said
        self.assertNotIn("left out", _run(["--backend", "apple_ondevice", "--no-window"], _Store([call("c_1")])))

    def test_redo_period_replays_only_results_from_earlier_settings(self):
        # 2026-11-02: a stored result written under the arm's earlier settings (reasoning off) is
        # redone with --redo-period; one under the current settings stays done; without the flag
        # both count as done (the nightly lane never backfills on its own)
        store = _Store([call("c_1"), call("c_2")])
        old = {"backend": "ollama_gemma4", "call_id": "c_1", "backend_version":
               {"tag": "gemma4:26b-a4b-it-qat", "num_ctx": 32768, "thinking": False, "vendor": "Google"}}
        cur = {"backend": "ollama_gemma4", "call_id": "c_2", "backend_version": {**rb.settings_key("ollama_gemma4"), "digest": "d"}}
        store.files["shadow_models/ollama_gemma4/2026-09/c_1.json"] = json.dumps(old)
        store.files["shadow_models/ollama_gemma4/2026-09/c_2.json"] = json.dumps(cur)
        out = _run(["--backend", "ollama_gemma4", "--no-window", "--run", "--write"], store)
        self.assertEqual(store.writes, []); self.assertIn("0 replayed, 2 already done", out)
        out = _run(["--backend", "ollama_gemma4", "--no-window", "--run", "--write", "--redo-period"], store)
        self.assertEqual(store.writes, ["shadow_models/ollama_gemma4/2026-09/c_1.json"])
        # newest first under --redo-period: a later capture is replayed before an earlier stale one
        store2 = _Store([call("c_old", run_ts="2026-09-27T04:10:00"), call("c_new", run_ts="2026-09-28T04:10:00")])
        _run(["--backend", "ollama_gemma4", "--no-window", "--run", "--write", "--redo-period"], store2)
        self.assertEqual([w.rsplit("/", 1)[1] for w in store2.writes], ["c_new.json", "c_old.json"])
        self.assertIn("1 of 2 stored results are from an earlier settings period", out); self.assertIn("1 replayed, 1 already done", out)

    def test_backends_run_in_the_given_order_each_with_its_own_done_set(self):
        store = _Store([call("c_1")])
        seen = []
        def replay(c, b, **kw):
            seen.append(b)
            return {"status": "ok", "reason": None, "text": JUDGE_REF, "duration_ms": 1, "backend_model": b, "backend_version": {}, "cost_usd": 0.0}
        _run(["--backend", "ollama_ministral", "--backend", "apple_ondevice", "--no-window", "--run", "--write"], store, replay=replay)
        self.assertEqual(seen, ["ollama_ministral", "apple_ondevice"])
        self.assertEqual(sorted(store.writes), ["shadow_models/apple_ondevice/2026-09/c_1.json", "shadow_models/ollama_ministral/2026-09/c_1.json"])

    def test_a_call_that_times_out_twice_is_stored_and_stops_blocking_the_arm(self):
        # 2026-12-19: Magistral's screen call on the largest card needed about 940 s against a 900 s
        # wait. Nothing was stored, so every attempt of every night began with that call, and the
        # arm replayed 10 calls in 10 nights. First timeout: nothing stored, the arm exits 3 for the
        # server restart, the strike is saved. Second: the call is stored as skipped/timeout. Third
        # run: it counts as done and the call behind it is replayed.
        store = _Store([call("c_slow", run_ts="2026-09-28T04:10:00"), call("c_next", run_ts="2026-09-27T04:10:00")])
        state = {}
        seen = []
        def replay(c, b, **kw):
            seen.append(c["call_id"])
            if c["call_id"] == "c_slow":
                return {"status": "error", "reason": "transport", "text": "ReadTimeout: timed out",
                        "backend_model": "m", "backend_version": dict(rb.settings_key("ollama_ministral"))}
            return {"status": "ok", "reason": None, "text": JUDGE_REF, "duration_ms": 5, "backend_model": "m",
                    "backend_version": dict(rb.settings_key("ollama_ministral")), "cost_usd": 0.0}
        argv = ["--backend", "ollama_ministral", "--no-window", "--run", "--write", "--redo-period"]
        with self.assertRaises(SystemExit) as cm:
            _run(argv, store, replay=replay, state=state)
        self.assertEqual(cm.exception.code, 3)
        self.assertEqual(store.writes, [])
        self.assertEqual(state["timeouts"]["ollama_ministral:c_slow.json"]["n"], 1)
        with self.assertRaises(SystemExit) as cm:
            _run(argv, store, replay=replay, state=state)
        self.assertEqual(cm.exception.code, 3)
        self.assertEqual(store.writes, ["shadow_models/ollama_ministral/2026-09/c_slow.json"])
        rec = json.loads(store.files["shadow_models/ollama_ministral/2026-09/c_slow.json"])
        self.assertEqual((rec["status"], rec["reason"]), ("skipped", "timeout"))
        self.assertEqual(rec["duration_ms"], int(rb.call_timeout("ollama_ministral")) * 1000)
        self.assertTrue(rb.is_current_period(rec))                 # stored under the arm's current settings
        self.assertNotIn("ollama_ministral:c_slow.json", state["timeouts"])   # the count is cleared once stored
        out = _run(argv, store, replay=replay, state=state)
        self.assertEqual(seen, ["c_slow", "c_slow", "c_next"])
        self.assertIn("1 replayed, 1 already done", out)
        self.assertEqual(store.writes[-1], "shadow_models/ollama_ministral/2026-09/c_next.json")

    def test_a_lost_server_is_never_stored_and_an_old_strike_is_forgotten(self):
        # a connection error is the server, not the call: no strike, nothing stored, however often
        store = _Store([call("c_1")])
        state = {}
        down = lambda c, b, **kw: {"status": "error", "reason": "transport", "text": "ConnectError: refused"}
        for _ in range(3):
            with self.assertRaises(SystemExit):
                _run(["--backend", "ollama_ministral", "--no-window", "--run", "--write"], store, replay=down, state=state)
        self.assertEqual(store.writes, []); self.assertFalse(state.get("timeouts"))
        # a strike from four days ago does not pair with one today
        st = {"timeouts": {"ollama_ministral:c_1.json": {"n": 1, "at": (FROZEN_NOW - timedelta(days=4)).isoformat()}}}
        self.assertEqual(rc._strike(st, "ollama_ministral:c_1.json", FROZEN_NOW), 1)
        self.assertEqual(rc._strike(st, "ollama_ministral:c_1.json", FROZEN_NOW), 2)
        # without --write nothing is counted (a dry look never changes what the lane does next)
        state2 = {}
        slow = lambda c, b, **kw: {"status": "error", "reason": "transport", "text": "ReadTimeout: timed out"}
        with self.assertRaises(SystemExit):
            _run(["--backend", "ollama_ministral", "--no-window", "--run"], store, replay=slow, state=state2)
        self.assertEqual(state2, {})

    def test_anthropic_refused_without_allow_spend(self):
        store = _Store([call("c_1")])
        with mock.patch.object(rb, "drive_replay") as dr:
            out = _run(["--backend", "anthropic", "--no-window", "--run", "--write"], store)
        self.assertIn("refused", out); dr.assert_not_called(); self.assertEqual(store.writes, [])

    def test_modes_pick_the_right_roles_and_rep_needs_its_twin(self):
        store = _Store([call("c_j"), call("c_t", role="triage")])
        out = _run(["--backend", "ollama_ministral", "--no-window"], store)
        self.assertIn("exact  judge", out); self.assertNotIn("triage", out.split("ESTIMATE")[0].split("planned")[1])
        out = _run(["--backend", "ollama_ministral", "--no-window", "--mode", "all"], store)
        self.assertIn("frozen triage", out); self.assertIn("loop   triage", out); self.assertIn("planned=3", out)
        loop_ok = {"status": "ok", "reason": None, "text": '{"has_candidates":false,"candidates":[]}', "duration_ms": 1,
                   "backend_model": "m", "backend_version": {}, "cost_usd": 0.0, "loop": {"tool_protocol": "native", "tool_calls": [], "hosts": [], "tool_failure": False}}
        # a rep-1 loop run with no rep-0 result is skipped
        _run(["--backend", "ollama_ministral", "--no-window", "--mode", "loop", "--repeat", "1", "--run", "--write"], store, loop=lambda c, b, rep=0: dict(loop_ok))
        self.assertEqual(store.writes, [])
        _run(["--backend", "ollama_ministral", "--no-window", "--mode", "loop", "--run", "--write"], store, loop=lambda c, b, rep=0: dict(loop_ok))
        self.assertEqual(store.writes, ["shadow_models/ollama_ministral/2026-09/c_t.loop.json"])
        _run(["--backend", "ollama_ministral", "--no-window", "--mode", "loop", "--repeat", "1", "--run", "--write"], store, loop=lambda c, b, rep=0: dict(loop_ok))
        self.assertEqual(store.writes[-1], "shadow_models/ollama_ministral/2026-09/c_t.loop.r1.json")

    def test_window_and_deadline_stop_cleanly(self):
        store = _Store([call("c_1"), call("c_2")])
        out = _run(["--backend", "apple_ondevice", "--run", "--write", "--window", "01:00-06:00"], store,
                   now=datetime(2026, 9, 29, 12, 0, 0))
        self.assertIn("outside the window", out); self.assertEqual(store.writes, [])
        out = _run(["--backend", "apple_ondevice", "--run", "--write", "--no-window", "--deadline", "03:00"], store,
                   now=datetime(2026, 9, 29, 3, 0, 0))
        self.assertIn("deadline reached", out); self.assertEqual(store.writes, [])

    def test_lookback_default_replaces_shared_state(self):
        old = call("c_old", run_ts="2026-08-01T04:00:00")
        store = _Store([old])
        store.files["calls/2026-08/monitor_20260801T040000_old001.json"] = store.files.pop("calls/2026-09/monitor_20260927T041000_abc123.json")
        out = _run(["--backend", "apple_ondevice", "--no-window"], store, now=datetime(2026, 9, 29, 3, 0, 0))
        self.assertIn("bundles=0", out)
        out = _run(["--backend", "apple_ondevice", "--no-window", "--since", "20260701T000000"], store, now=datetime(2026, 9, 29, 3, 0, 0))
        self.assertIn("bundles=1", out)

    def test_creds_missing_hard_exits_before_any_store_call(self):
        with mock.patch.object(selfserve, "use_github", return_value=False), mock.patch.object(selfserve, "list_data") as ld:
            with self.assertRaises(SystemExit) as cm:
                rc._require_store()
        self.assertIn("CREDS MISSING", str(cm.exception)); ld.assert_not_called()
        with mock.patch.object(selfserve, "use_github", return_value=True), mock.patch.object(selfserve, "list_data", return_value=[]):
            with self.assertRaises(SystemExit) as cm:
                rc._require_store()
        self.assertIn("STORE READ BROKEN", str(cm.exception))


class Checkin(unittest.TestCase):
    def _results(self, n_adj_right, n_adj_wrong, backend="apple_ondevice"):
        """n disagreeing judge items with labels; enough distinct calls/cards for sufficiency."""
        from tests.test_modelcompare import rec, rep
        rows, labels = [], {}
        cand = '{"verdicts":[{"op_index":0,"verdict":"reject","reason":"r"}]}'
        for i in range(n_adj_right + n_adj_wrong):
            r = rec("judge", JUDGE_REF, call_id=f"c_{i:03d}", slug=f"card{i % 3}")
            rp = rep(cand, backend=backend)
            row = mc.result_record(r, rp, mc.compare_call(r, rp), backend=backend, mode="exact")
            rows.append(row)
            did = row["comparison"]["items"][0]["delta_id"]
            labels[did] = {"truth": "reject" if i < n_adj_right else "confirm"}
        return rows, labels

    def test_streak_advances_only_with_snapshot(self):
        rows, labels = self._results(6, 12)                      # precision 0.33 < bar, 18 adjudicated
        prior_snap = {"cells": {"apple_ondevice|judge": {"period_key": json.dumps(sorted({'{"v": 1}|' + rows[0]["reference"]["model"] + "+instr:" + rows[0]["instructions_sha"]})),
                                                         "precision": 0.4, "adjudicated": 18, "no_improve_streak": 1}}}
        store = {"model_checkin/20260915T060000.json": json.dumps(prior_snap)}
        with mock.patch.object(mc, "load_results", return_value=rows), mock.patch.object(mc, "load_labels", return_value=labels), \
             mock.patch.object(selfserve, "list_data", side_effect=lambda p, include_dirs=False: [k.split("/")[-1] for k in store if k.startswith(p + "/")]), \
             mock.patch.object(selfserve, "read_data", side_effect=store.get), \
             mock.patch.object(mck, "_recent_bundles", return_value=[]):
            snap1, body1 = mck.build(datetime(2026, 9, 29, 1, 30))
            snap2, body2 = mck.build(datetime(2026, 9, 30, 1, 30))      # a second night, nothing snapshotted
        c1, c2 = snap1["cells"]["apple_ondevice|judge"], snap2["cells"]["apple_ondevice|judge"]
        self.assertEqual(c1["no_improve_streak"], 2)                      # prior streak 1 + this below-bar, not improving
        self.assertEqual(c2["no_improve_streak"], 2)                      # unchanged: the prior did not advance
        self.assertEqual(c1["verdict"], "DIAGNOSE")
        self.assertIn("| apple_ondevice | judge | full |", body1)

    def test_a_stored_timeout_is_named_on_the_arms_line(self):
        # 2026-12-19: a call stored as timed out must be visible in the read-out, never a quiet loss
        rows, labels = self._results(3, 3, backend="ollama_ministral")
        late = dict(rows[0]); late.update(call_id="c_late", status="skipped", reason="timeout")
        with mock.patch.object(mc, "load_results", return_value=rows + [late]), mock.patch.object(mc, "load_labels", return_value=labels), \
             mock.patch.object(selfserve, "list_data", return_value=[]), mock.patch.object(selfserve, "read_data", return_value=None), \
             mock.patch.object(mck, "_recent_bundles", return_value=[]):
            _, body = mck.build(datetime(2026, 9, 29, 1, 30))
        line = next(l for l in body.splitlines() if l.startswith("- ollama_ministral:"))
        self.assertIn("1 stored as timed out (no answer inside the wait)", line)
        other = next(l for l in body.splitlines() if l.startswith("- ollama_bolt:"))
        self.assertNotIn("timed out", other)

    def test_an_arm_that_reasons_on_one_path_only_is_marked_on_its_line(self):
        # 2026-12-21: Magistral reasoned on all 195 direct answers and on none of its 34 tool-loop
        # answers for a month. The read-out counted both together, so the line showed traces and no
        # one saw it. The count is per path now, and a path with answers and no trace is marked.
        rows, labels = self._results(3, 3, backend="ollama_ministral")
        today = "2026-09-29T01:00:00"
        for r in rows:
            r.update(replayed_at=today, thinking="worked through it")
        loop = [dict(rows[0], call_id=f"c_loop{i}", mode="loop", thinking=None) for i in range(2)]
        def build(extra):
            with mock.patch.object(mc, "load_results", return_value=rows + extra), mock.patch.object(mc, "load_labels", return_value=labels), \
                 mock.patch.object(selfserve, "list_data", return_value=[]), mock.patch.object(selfserve, "read_data", return_value=None), \
                 mock.patch.object(mck, "_recent_bundles", return_value=[]):
                _, body = mck.build(datetime(2026, 9, 29, 1, 30))
            return next(l for l in body.splitlines() if l.startswith("- ollama_ministral:"))
        line = build(loop)
        self.assertIn("reasoning traces 6 of 8 answers today (tool loop 0 of 2)", line)
        self.assertIn("<-- NO REASONING TRACE in the tool-loop answers", line)
        ok = build([dict(r, thinking="searched, then answered") for r in loop])
        self.assertIn("(tool loop 2 of 2)", ok); self.assertNotIn("<--", ok)
        none = build([])
        self.assertIn("reasoning traces 6 of 6 answers today, budget hit", none); self.assertNotIn("<--", none)

    def test_the_read_out_counts_only_calls_todays_models_answered_and_says_what_it_set_aside(self):
        # 2026-12-26: after a production model move the read-out's table mixed both model lines
        from tests.test_modelcompare import rec, rep
        rows, labels = self._results(3, 3, backend="ollama_bolt")
        old = []
        for i in range(4):
            r = rec("judge", JUDGE_REF, call_id=f"c_old{i}", model="claude-opus-0-0")
            rp = rep('{"verdicts":[{"op_index":0,"verdict":"reject","reason":"r"}]}', backend="ollama_bolt")
            old.append(mc.result_record(r, rp, mc.compare_call(r, rp), backend="ollama_bolt", mode="exact"))
        with mock.patch.object(mc, "load_results", return_value=rows + old), mock.patch.object(mc, "load_labels", return_value=labels), \
             mock.patch.object(selfserve, "list_data", return_value=[]), mock.patch.object(selfserve, "read_data", return_value=None), \
             mock.patch.object(mck, "_recent_bundles", return_value=[]):
            snap, body = mck.build(datetime(2026, 9, 29, 1, 30))
        self.assertIn("results on calls an earlier production model answered, set aside, never pooled: {'ollama_bolt': 4}", body)
        self.assertEqual(snap["closed_reference"], {"ollama_bolt": 4})
        self.assertEqual(snap["results"], 6)
        full = next(l for l in body.splitlines() if l.startswith("| ollama_bolt | judge | full |"))
        self.assertEqual(full.split("|")[4].strip(), "6")                 # n: the six current rows, not ten
        line = next(l for l in body.splitlines() if l.startswith("- ollama_bolt:"))
        self.assertIn("6 results", line)

    def test_new_period_resets_the_prior(self):
        rows, labels = self._results(10, 8)
        prior_snap = {"cells": {"apple_ondevice|judge": {"period_key": '["OLD"]', "precision": 0.2, "adjudicated": 18, "no_improve_streak": 2}}}
        store = {"model_checkin/20260915T060000.json": json.dumps(prior_snap)}
        with mock.patch.object(mc, "load_results", return_value=rows), mock.patch.object(mc, "load_labels", return_value=labels), \
             mock.patch.object(selfserve, "list_data", side_effect=lambda p, include_dirs=False: [k.split("/")[-1] for k in store if k.startswith(p + "/")]), \
             mock.patch.object(selfserve, "read_data", side_effect=store.get), \
             mock.patch.object(mck, "_recent_bundles", return_value=[]):
            snap, body = mck.build(datetime(2026, 9, 29, 1, 30))
        self.assertIn("new period, no prior", body)
        self.assertEqual(snap["cells"]["apple_ondevice|judge"]["no_improve_streak"], 0)
        self.assertEqual(snap["cells"]["apple_ondevice|judge"]["verdict"], "BASELINE")


if __name__ == "__main__":
    unittest.main()
