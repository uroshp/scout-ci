"""scout/localagent.py: the one loop over both tool protocols, with fake backends and fake tools.
Turn cap, tool budget, tool_failure classification, arg-schema slips, the Apple fit pre-flight, and
the refusal of non-local backends. Nothing is called: httpx and the tool functions are mocked."""
import json
import unittest
from unittest import mock

from scout import localagent as la, replaybackends as rb


def rec(role="triage", user="Competitor: X\n\nTRACKED SUBJECTS (subject_key — current value already known):\n- x|price — $10\n",
        max_turns=4, run_ts="2026-09-27T04:10:00"):
    return {"call_id": "c_loop1", "role": role, "model": "claude-haiku-4-5-20251001", "fidelity": "toolsful",
            "system": {"kind": "preset", "preset": "claude_code", "append": "TRIAGE SYSTEM"}, "user": user,
            "transcript": [], "result": {"text": "{}"}, "truncated": [],
            "options": {"max_turns": max_turns, "max_budget_usd": 0.5}, "run_ts": run_ts}


FINAL = json.dumps({"has_candidates": True, "candidates": [
    {"signal": "X raised price 2026-09-26", "subject_key": "x|price", "about": "competitor", "valence": "back_foot",
     "substantial": True, "why_new": "new", "source_hint": "https://news.example.com/x"}]})


def _search_ok(query):
    return ("T | https://news.example.com/x | snippet",
            {"name": "search", "query": query, "status": "ok", "http_status": 200, "result_count": 3,
             "unresponsive_engines": [], "hosts": ["news.example.com"]})


def _search_dead(query):
    return ("NO_RESULTS", {"name": "search", "query": query, "status": "empty", "http_status": 200, "result_count": 0,
                           "unresponsive_engines": [["duckduckgo", "CAPTCHA"]], "hosts": []})


def _fetch_ok(url, query):
    return ("PAGE TEXT about the price", {"name": "fetch_page", "url": url, "query": query, "status": "ok",
                                          "http_status": 200, "chars": 25, "hosts": [la._host(url)]})


class NativeProtocol(unittest.TestCase):
    def test_ollama_tool_calls_then_answer(self):
        steps = [
            {"status": "ok", "message": {"role": "assistant", "content": "", "tool_calls": [
                {"function": {"name": "search", "arguments": {"query": "X price"}}}]},
             "text": "", "tool_calls": [{"function": {"name": "search", "arguments": {"query": "X price"}}}],
             "thinking": "let me search", "duration_ms": 10, "tokens": {"input": 100, "output": 20}},
            {"status": "ok", "message": {"role": "assistant", "content": "", "tool_calls": [
                {"function": {"name": "fetch_page", "arguments": json.dumps({"url": "https://news.example.com/x", "query": "price"})}}]},
             "text": "", "tool_calls": [{"function": {"name": "fetch_page", "arguments": json.dumps({"url": "https://news.example.com/x", "query": "price"})}}],
             "duration_ms": 10, "tokens": {"input": 200, "output": 20}},
            {"status": "ok", "message": {"role": "assistant", "content": FINAL}, "text": FINAL, "tool_calls": [],
             "duration_ms": 10, "tokens": {"input": 300, "output": 80}},
        ]
        with mock.patch.object(la, "_ollama_turn", side_effect=steps) as turn, \
             mock.patch.object(la, "tool_search", side_effect=_search_ok), \
             mock.patch.object(la, "tool_fetch", side_effect=_fetch_ok), \
             mock.patch.object(rb, "ollama_version", return_value={"tag": "t"}):
            r = la.run_loop(rec(), "ollama_ministral")
        self.assertEqual(r["status"], "ok")
        self.assertEqual(r["text"], FINAL)
        self.assertEqual(r["loop"]["tool_protocol"], "native")
        self.assertEqual(r["loop"]["turns"], 3)
        self.assertEqual([t["name"] for t in r["loop"]["tool_calls"]], ["search", "fetch_page"])
        self.assertEqual(r["loop"]["hosts"], ["news.example.com"])
        self.assertFalse(r["loop"]["tool_failure"]); self.assertTrue(r["loop"]["tool_arg_schema_ok"])
        self.assertEqual(r["tokens"]["input"], 600); self.assertIn("let me search", r["thinking"])
        # the tool result went back as a role:tool message with the tool's name (the mock holds the
        # live list, so index the position, not the tail)
        msgs = turn.call_args_list[1][0][0]
        self.assertEqual(msgs[3]["role"], "tool"); self.assertEqual(msgs[3]["tool_name"], "search")

    def test_the_tool_loop_sends_the_arms_own_reasoning_prompt(self):
        # 2026-12-21: the direct path put Mistral's reasoning prompt in front of Scout's system prompt
        # and the tool loop did not, so Magistral answered all 34 of its tool-loop calls without
        # reasoning while every direct answer carried a trace. Both paths now send the same prompt.
        final = [{"status": "ok", "message": {"role": "assistant", "content": FINAL}, "text": FINAL, "tool_calls": [],
                  "thinking": "worked through it", "duration_ms": 10, "tokens": {"input": 300, "output": 80}}]
        with mock.patch.object(la, "_ollama_turn", side_effect=final) as turn, \
             mock.patch.object(rb, "ollama_version", return_value={"tag": "t"}):
            r = la.run_loop(rec(), "ollama_ministral")
        system = turn.call_args_list[0][0][0][0]
        self.assertEqual(system["role"], "system")
        self.assertTrue(system["content"].startswith(rb.MINISTRAL_SYSTEM))
        self.assertIn(la._LOOP_PREAMBLE, system["content"]); self.assertIn("TRIAGE SYSTEM", system["content"])
        self.assertEqual(r["thinking"], "worked through it")
        # an arm that reasons through the `think` setting gets Scout's prompt unchanged
        with mock.patch.object(la, "_ollama_turn", side_effect=final) as turn, \
             mock.patch.object(rb, "ollama_version", return_value={"tag": "t"}):
            la.run_loop(rec(), "ollama_bolt")
        self.assertTrue(turn.call_args_list[0][0][0][0]["content"].startswith(la._LOOP_PREAMBLE))
        self.assertIsNotNone(r["loop"]["replay_lag_hours"]); self.assertFalse(r["loop"]["format_retry"])
        self.assertEqual(r["cost_usd"], 0.0)

    def test_bad_args_are_a_schema_slip_not_a_crash(self):
        steps = [{"status": "ok", "message": {"role": "assistant", "content": ""}, "text": "",
                  "tool_calls": [{"function": {"name": "fetch_page", "arguments": {"url": "not-a-url"}}}],
                  "duration_ms": 1, "tokens": {}},
                 {"status": "ok", "message": {"role": "assistant", "content": FINAL}, "text": FINAL, "tool_calls": [],
                  "duration_ms": 1, "tokens": {}}]
        with mock.patch.object(la, "_ollama_turn", side_effect=steps), mock.patch.object(rb, "ollama_version", return_value={}):
            r = la.run_loop(rec(), "ollama_ministral")
        self.assertEqual(r["status"], "ok"); self.assertFalse(r["loop"]["tool_arg_schema_ok"])
        self.assertEqual(r["loop"]["tool_calls"][0]["status"], "bad_args")

    def test_turn_cap_forces_a_final_no_tools_turn(self):
        tool_step = {"status": "ok", "message": {"role": "assistant", "content": ""}, "text": "",
                     "tool_calls": [{"function": {"name": "search", "arguments": {"query": "q"}}}], "duration_ms": 1, "tokens": {}}
        final_step = {"status": "ok", "message": {"role": "assistant", "content": FINAL}, "text": FINAL, "tool_calls": [],
                      "duration_ms": 1, "tokens": {}}
        with mock.patch.object(la, "_ollama_turn", side_effect=[tool_step] * 4 + [final_step]) as turn, \
             mock.patch.object(la, "tool_search", side_effect=_search_ok), mock.patch.object(rb, "ollama_version", return_value={}):
            r = la.run_loop(rec(max_turns=4), "ollama_ministral")
        self.assertEqual(r["status"], "ok"); self.assertEqual(r["loop"]["turns"], 5)
        self.assertFalse(turn.call_args_list[-1].kwargs["tools"])           # the forced final turn has no tools
        self.assertIsNotNone(turn.call_args_list[-1].kwargs["schema"])      # and is schema-constrained
        self.assertIn("Turn limit reached", turn.call_args_list[-1][0][0][-1]["content"])

    def test_unparseable_final_gets_one_format_retry(self):
        steps = [{"status": "ok", "message": {"role": "assistant", "content": "Here is prose, no JSON"}, "text": "Here is prose, no JSON",
                  "tool_calls": [], "duration_ms": 1, "tokens": {}},
                 {"status": "ok", "message": {"role": "assistant", "content": FINAL}, "text": FINAL, "tool_calls": [],
                  "duration_ms": 1, "tokens": {}}]
        with mock.patch.object(la, "_ollama_turn", side_effect=steps) as turn, mock.patch.object(rb, "ollama_version", return_value={}):
            r = la.run_loop(rec(), "ollama_ministral")
        self.assertTrue(r["loop"]["format_retry"]); self.assertEqual(r["text"], FINAL)
        self.assertEqual(turn.call_count, 2)

    def test_tool_failure_when_every_search_is_dead(self):
        steps = [{"status": "ok", "message": {"role": "assistant", "content": ""}, "text": "",
                  "tool_calls": [{"function": {"name": "search", "arguments": {"query": "q1"}}}], "duration_ms": 1, "tokens": {}},
                 {"status": "ok", "message": {"role": "assistant", "content": ""}, "text": "",
                  "tool_calls": [{"function": {"name": "search", "arguments": {"query": "q2"}}}], "duration_ms": 1, "tokens": {}},
                 {"status": "ok", "message": {"role": "assistant", "content": '{"has_candidates": false, "candidates": []}'},
                  "text": '{"has_candidates": false, "candidates": []}', "tool_calls": [], "duration_ms": 1, "tokens": {}}]
        with mock.patch.object(la, "_ollama_turn", side_effect=steps), mock.patch.object(la, "tool_search", side_effect=_search_dead), \
             mock.patch.object(rb, "ollama_version", return_value={}):
            r = la.run_loop(rec(), "ollama_ministral")
        self.assertTrue(r["loop"]["tool_failure"])
        # one live search among dead ones is NOT a tool failure
        self.assertFalse(la._tool_failure([_search_dead("a")[1], _search_ok("b")[1]]))
        self.assertFalse(la._tool_failure([]))

    def test_identical_tool_calls_are_not_re_executed(self):
        tool_step = {"status": "ok", "message": {"role": "assistant", "content": ""}, "text": "",
                     "tool_calls": [{"function": {"name": "search", "arguments": {"query": "same"}}}], "duration_ms": 1, "tokens": {}}
        final_step = {"status": "ok", "message": {"role": "assistant", "content": FINAL}, "text": FINAL, "tool_calls": [],
                      "duration_ms": 1, "tokens": {}}
        with mock.patch.object(la, "_ollama_turn", side_effect=[tool_step, tool_step, tool_step, final_step]) as turn, \
             mock.patch.object(la, "tool_search", side_effect=_search_ok) as search, mock.patch.object(rb, "ollama_version", return_value={}):
            r = la.run_loop(rec(max_turns=6), "ollama_ministral")
        self.assertEqual(search.call_count, 1)                                  # executed once
        self.assertEqual(r["loop"]["repeated_tool_calls"], 2)
        self.assertEqual([t["status"] for t in r["loop"]["tool_calls"]], ["ok", "repeated", "repeated"])
        msgs = turn.call_args_list[2][0][0]
        self.assertIn("REPEATED CALL", msgs[5]["content"])                     # the nudge went back to the model
        self.assertFalse(r["loop"]["tool_failure"])

    def test_backend_error_mid_loop_is_surfaced(self):
        with mock.patch.object(la, "_ollama_turn", return_value={"status": "error", "reason": "transport", "text": "boom"}), \
             mock.patch.object(rb, "ollama_version", return_value={}):
            r = la.run_loop(rec(), "ollama_ministral")
        self.assertEqual((r["status"], r["reason"]), ("error", "transport"))


class LoopSettings(unittest.TestCase):
    """2026-12-21 (Uroš): the tool loop runs an arm under the arm's own settings. Until then every arm
    ran it at temperature 0 with reasoning as a plain on/off, while each stored row carried the arm's
    vendor sampling as if it had applied."""

    class _Resp:
        status_code = 200
        def json(self):
            return {"message": {"role": "assistant", "content": FINAL, "thinking": "t"}, "prompt_eval_count": 9, "eval_count": 4}

    def _sent(self, backend):
        with mock.patch.object(la.httpx, "post", return_value=self._Resp()) as post:
            step = la._ollama_turn([{"role": "system", "content": "S"}, {"role": "user", "content": "U"}],
                                   tools=True, schema=None, backend=backend)
        self.assertEqual(step["status"], "ok")
        return post.call_args.kwargs["json"]

    def test_a_loop_turn_sends_the_arms_sampling_and_reasoning_level(self):
        bolt = self._sent("ollama_bolt")
        self.assertEqual((bolt["options"]["temperature"], bolt["options"]["top_p"], bolt["options"]["top_k"]), (1.0, 0.95, 64))
        self.assertIs(bolt["think"], True); self.assertEqual(bolt["options"]["seed"], rb.OLLAMA_SEED)
        gpt = self._sent("ollama_gptoss")
        self.assertEqual(gpt["think"], "medium"); self.assertEqual(gpt["options"]["temperature"], 1.0)
        self.assertNotIn("top_p", gpt["options"]); self.assertNotIn("top_k", gpt["options"])
        for name in rb.OLLAMA_MODELS:                       # no arm runs the loop at temperature 0 any more
            sent = self._sent(name)
            self.assertEqual(sent["options"]["temperature"], rb.ollama_cfg(name)["temperature"])
            self.assertGreater(sent["options"]["temperature"], 0)

    def test_a_loop_turn_for_an_arm_without_a_reasoning_switch_sends_no_think_field(self):
        # the server refuses `think: true` for the Mistral model; its reasoning comes from its prompt
        self.assertNotIn("think", self._sent("ollama_ministral"))
        for name in rb.OLLAMA_MODELS:
            self.assertIs(self._sent(name)["truncate"], False)

    def test_a_conversation_that_outgrows_the_window_ends_as_too_large_never_as_an_answer(self):
        # 2026-12-21: left alone, the server cuts an oversized conversation to half the window and
        # answers. With `truncate: false` it refuses, and the loop records the turn it happened on.
        class Refused:
            status_code = 400
            text = '{"error":"request (51200 tokens) exceeds the available context size (49152 tokens), try increasing it"}'
        with mock.patch.object(la.httpx, "post", return_value=Refused()):
            step = la._ollama_turn([{"role": "system", "content": "S"}, {"role": "user", "content": "U"}],
                                   tools=True, schema=None, backend="ollama_bolt")
        self.assertEqual((step["status"], step["reason"], step["observed_token_count"]), ("skipped", "context_exceeded", 51200))
        with mock.patch.object(la, "_ollama_turn", side_effect=[step]), \
             mock.patch.object(rb, "ollama_version", return_value={**rb.settings_key("ollama_bolt")}):
            r = la.run_loop(rec(), "ollama_bolt")
        self.assertEqual((r["status"], r["reason"], r["loop"]["turn_at_exceed"]), ("skipped", "context_exceeded", 1))

    def test_loop_rows_carry_the_mark_and_older_loop_rows_are_history(self):
        final = [{"status": "ok", "message": {"role": "assistant", "content": FINAL}, "text": FINAL, "tool_calls": [],
                  "thinking": "t", "duration_ms": 10, "tokens": {"input": 300, "output": 80}}]
        key = rb.settings_key("ollama_bolt")
        with mock.patch.object(la, "_ollama_turn", side_effect=final), \
             mock.patch.object(rb, "ollama_version", return_value={**key, "digest": "d"}):
            r = la.run_loop(rec(), "ollama_bolt")
        self.assertEqual(r["backend_version"]["loop_settings"], rb.LOOP_SETTINGS)
        row = {"backend": "ollama_bolt", "mode": "loop", "backend_version": r["backend_version"]}
        self.assertTrue(rb.is_current_period(row))
        old = {"backend": "ollama_bolt", "mode": "loop", "backend_version": {**key, "digest": "d"}}
        self.assertFalse(rb.is_current_period(old))         # written while the loop ran at temperature 0
        # a direct row never carried the mark and is judged on the arm's settings alone
        self.assertTrue(rb.is_current_period({"backend": "ollama_bolt", "mode": "exact", "backend_version": {**key, "digest": "d"}}))
        self.assertTrue(rb.is_current_period({"backend": "ollama_bolt", "mode": "frozen", "backend_version": {**key, "digest": "d"}}))
        # a retired arm's loop rows stay as they were read before
        last = rb.RETIRED_OLLAMA["ollama_nano30b"]
        self.assertTrue(rb.is_current_period({"backend": "ollama_nano30b", "mode": "loop", "backend_version": dict(last)}))


class ActionJsonProtocol(unittest.TestCase):
    def test_apple_actions_then_answer(self):
        steps = [{"status": "ok", "message": {}, "text": json.dumps({"action": "search", "query": "X price"}), "duration_ms": 1, "tokens": {"input": 50, "output": 5}},
                 {"status": "ok", "message": {}, "text": json.dumps({"action": "fetch_page", "url": "https://news.example.com/x", "query": "price"}), "duration_ms": 1, "tokens": {}},
                 {"status": "ok", "message": {}, "text": json.dumps({"action": "answer", "answer": FINAL}), "duration_ms": 1, "tokens": {}}]
        with mock.patch.object(la, "_apple_turn", side_effect=steps) as turn, mock.patch.object(la, "_apple_fits", return_value=(True, 1000)), \
             mock.patch.object(la, "tool_search", side_effect=_search_ok), mock.patch.object(la, "tool_fetch", side_effect=_fetch_ok), \
             mock.patch.object(rb, "apple_version", return_value={"macos_build": "x"}):
            r = la.run_loop(rec(), "apple_ondevice")
        self.assertEqual(r["status"], "ok"); self.assertEqual(r["text"], FINAL)
        self.assertEqual(r["loop"]["tool_protocol"], "action_json"); self.assertTrue(r["schema_enforced"])
        self.assertEqual(turn.call_args_list[0].kwargs["schema"], la.ACTION_SCHEMA)
        # tool results come back as user messages tagged with the action
        msgs = turn.call_args_list[1][0][0]
        self.assertEqual(msgs[3]["role"], "user"); self.assertTrue(msgs[3]["content"].startswith("[search result]"))
        self.assertEqual(r["reasoning"], "unsupported")

    def test_apple_context_exceeded_mid_loop_records_the_turn(self):
        steps = [{"status": "ok", "message": {}, "text": json.dumps({"action": "search", "query": "q"}), "duration_ms": 1, "tokens": {}}]
        fits = [(True, 1000), (False, 9000)]
        with mock.patch.object(la, "_apple_turn", side_effect=steps), mock.patch.object(la, "_apple_fits", side_effect=fits), \
             mock.patch.object(la, "tool_search", side_effect=_search_ok), mock.patch.object(rb, "apple_version", return_value={}):
            r = la.run_loop(rec(), "apple_ondevice")
        self.assertEqual((r["status"], r["reason"]), ("skipped", "context_exceeded"))
        self.assertEqual(r["loop"]["turn_at_exceed"], 2); self.assertEqual(r["observed_token_count"], 9000)

    def test_unparseable_action_is_a_parse_fail(self):
        with mock.patch.object(la, "_apple_turn", return_value={"status": "ok", "message": {}, "text": "not json", "duration_ms": 1, "tokens": {}}), \
             mock.patch.object(la, "_apple_fits", return_value=(True, 10)), mock.patch.object(rb, "apple_version", return_value={}):
            r = la.run_loop(rec(), "apple_ondevice")
        self.assertEqual((r["status"], r["reason"]), ("error", "parse_fail")); self.assertFalse(r["loop"]["tool_call_parse_ok"])


class Guards(unittest.TestCase):
    def test_non_local_backends_are_refused(self):
        for b in ("anthropic", "apple_pcc", "mistral_hosted"):
            with self.assertRaises(la.UnsupportedBackend):
                la.run_loop(rec(), b)

    def test_prompts_and_turn_cap_come_from_the_record(self):
        system, user = la.loop_prompts(rec(), "native")
        self.assertTrue(system.startswith(la._LOOP_PREAMBLE)); self.assertIn("TRIAGE SYSTEM", system)
        self.assertIn("TRACKED SUBJECTS", user)
        self.assertEqual(la.turn_cap(rec(max_turns=8)), 8)
        r = rec(); r["options"] = {}
        self.assertEqual(la.turn_cap(r), la.config.TRIAGE_MAX_TURNS)

    def test_search_tool_reads_searxng_json_and_budgets_hits(self):
        class _R:
            status_code = 200
            def json(self):
                return {"results": [{"title": f"t{i}", "url": f"https://h{i}.example.com/p", "content": "x" * 500} for i in range(9)],
                        "unresponsive_engines": [["duckduckgo", "CAPTCHA"]]}
        with mock.patch.object(la.httpx, "get", return_value=_R()):
            text, meta = la.tool_search("q")
        self.assertEqual(len(text.splitlines()), la.LOOP_BUDGET["search_hits"])
        self.assertTrue(all(len(line.split(" | ")[2]) <= la.LOOP_BUDGET["hit_chars"] for line in text.splitlines()))
        self.assertEqual(meta["result_count"], 9); self.assertEqual(meta["unresponsive_engines"], [["duckduckgo", "CAPTCHA"]])
        self.assertEqual(meta["hosts"][0], "h0.example.com")

    def test_fetch_tool_uses_the_loop_budget_not_the_live_one(self):
        from scout import fetch_tool
        page = "price " * 5000
        with mock.patch.object(la, "tool_fetch", wraps=la.tool_fetch), \
             mock.patch("scout.grounding._fetch_response", return_value=mock.Mock(status_code=200)), \
             mock.patch("scout.grounding._extract_text", return_value=(page, "html")):
            text, meta = la.tool_fetch("https://x.example.com/p", "price")
        self.assertLessEqual(len(text), la.LOOP_BUDGET["fetch_chars"] + 50)
        self.assertLess(len(text), fetch_tool.WINDOW_BUDGET_CHARS)
        self.assertEqual(meta["hosts"], ["x.example.com"])


if __name__ == "__main__":
    unittest.main()
