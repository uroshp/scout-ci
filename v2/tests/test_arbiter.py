"""The research layer: context parsing, anonymisation, grade mapping, aggregates (no model calls)."""
import json
import unittest
from unittest import mock

from scout import arbiter, research

USER = ("Competitor: OpenAI   We are: Anthropic\n\n"
        "GROUNDED FACTS (the ONLY admissible evidence; judge every op strictly against these):\n"
        + json.dumps([{"id": "c_1", "claim": "OpenAI canceled Astra.", "source_url": "https://x", "as_of": "2026-09-29"}])
        + "\n\nCURRENT ACTIVE PLAYS + OBJECTIONS (full prose for the ops' targets — the old_text a revise/retire would change; "
          "other claims truncated, enough to catch a duplicate add):\n"
        + json.dumps([{"subject_key": "k1", "claim": "old text"}])
        + "\n\nPROPOSED OPS TO JUDGE (confirm or reject each by op_index):\n"
        + json.dumps([{"op_index": 0, "operation": "revise", "section": "battlecard", "target_subject_key": "k1", "claim": "new text", "derived_from": "c_1"}]))
RECORD = {"call_id": "c_call", "role": "judge", "run_ts": "2026-10-01T04:00:00", "model": "claude-opus-4-8",
          "system": {"kind": "string", "text": "sys"}, "user": USER,
          "result": {"text": json.dumps({"verdicts": [{"op_index": 0, "verdict": "confirm", "reason": "live reason"}]})}}
RESULTS = [{"call_id": "c_call", "backend": "ollama", "backend_model": "magistral:24b", "mode": "exact", "rep": 0, "status": "ok",
            "text": json.dumps({"verdicts": [{"op_index": 0, "verdict": "reject", "reason": "local reason"}]})}]
ROW = {"delta_id": "m_abc", "call_id": "c_call", "role": "judge", "slug": "s", "item_id": "0", "reference": "confirm", "candidates": {"ollama": "reject"}}


class Context(unittest.TestCase):
    def test_judge_context_parses_facts_current_and_op(self):
        ctx = arbiter.judge_context(RECORD, "0")
        self.assertEqual(ctx["facts"][0]["id"], "c_1"); self.assertEqual(ctx["current"]["claim"], "old text")
        self.assertEqual(ctx["op"]["claim"], "new text"); self.assertEqual(ctx["competitor"], "OpenAI"); self.assertEqual(ctx["my_company"], "Anthropic")

    def test_arm_texts_and_anonymise_hide_identity_but_keep_the_key(self):
        arms = arbiter.arm_texts(ROW, RECORD, RESULTS)
        self.assertEqual([a["who"] for a in arms], ["live_judge", "ollama"])
        labelled, key = arbiter.anonymise(arms, "m_abc")
        self.assertEqual(sorted(a["label"] for a in labelled), ["A", "B"])
        self.assertEqual(sorted(key.values()), ["live_judge", "ollama"])
        for a in labelled:
            self.assertNotIn("who", a)
        self.assertEqual(arbiter.anonymise(arms, "m_abc")[1], key)      # deterministic per item


class Arbitrate(unittest.TestCase):
    def test_grades_map_back_to_arms_and_record_is_persisted(self):
        writes = {}
        def fake_call(prompt, searches=3):
            self.assertIn("[A]", prompt); self.assertNotIn("live_judge", prompt); self.assertNotIn("magistral", prompt)
            return {"parsed": {"verdict": "reject", "decisive_facts": ["c_1"], "resolution": "r", "searched": "",
                               "best": "none", "best_why": "", "confidence": 0.7,
                               "grades": {"A": {"right": False, "modes": ["overreach", "bogus"], "diagnosis": "d"},
                                          "B": {"right": True, "modes": [], "diagnosis": "ok"}}},
                    "text": "{}", "cost_usd": 0.1, "duration_ms": 1000, "searches_used": 0, "model": "claude-opus-5-5"}
        with mock.patch.object(arbiter, "call_arbiter", side_effect=fake_call), \
             mock.patch.object(arbiter.selfserve, "write_data", side_effect=lambda p, t, m: writes.__setitem__(p, t)):
            rec = arbiter.arbitrate(ROW, RECORD, RESULTS)
        self.assertEqual(rec["verdict"], "reject"); self.assertIsNone(rec["best"])
        self.assertEqual(set(rec["grades"]), {"live_judge", "ollama"})
        for g in rec["grades"].values():
            self.assertTrue(set(g["modes"]) <= set(arbiter.FAILURE_MODES))     # unknown modes dropped
        self.assertEqual(rec["content"]["facts"][0]["id"], "c_1"); self.assertEqual(rec["review"]["status"], "pending")
        self.assertIn("research/arbiter/2026-10/m_abc.json", writes)
        self.assertGreater(rec["prompt_chars"], 0)

    def test_ratify_agree_and_overrule_write_the_label(self):
        rec = {"delta_id": "m_abc", "verdict": "reject", "arbiter_model": "claude-opus-5-5", "run_ts": "2026-10-01T04:00:00", "review": {}}
        labels = []
        with mock.patch.object(arbiter.adjudicate_models, "label", side_effect=lambda d, t, n: labels.append((d, t)) or {}), \
             mock.patch.object(arbiter.selfserve, "write_data"):
            arbiter.ratify(dict(rec), None)
            arbiter.ratify(dict(rec), "confirm", "the arbiter missed the materiality")
        self.assertEqual(labels, [("m_abc", "reject"), ("m_abc", "confirm")])


def _judge_call(call_id, seq, ops, run_ts="2026-12-25T12:01:00", slug="a__vs__b__c"):
    user = USER[:USER.index("PROPOSED OPS TO JUDGE")] + "PROPOSED OPS TO JUDGE (confirm or reject each by op_index):\n" + json.dumps(ops)
    return {"call_id": call_id, "role": "judge", "run_ts": run_ts, "slug": slug, "seq": seq, "user": user}


def _op(index, key, section="battlecard", claim="text"):
    return {"op_index": index, "operation": "revise", "section": section, "target_subject_key": key, "claim": claim, "derived_from": "c_1"}


def _row(delta, call_id, item="0", role="judge", label=None, slug="a__vs__b__c"):
    return {"delta_id": delta, "call_id": call_id, "role": role, "slug": slug, "item_id": item,
            "reference": "reject", "candidates": {"ollama": "confirm"}, "label": label}


class OneRulingPerCardPlace(unittest.TestCase):
    """Uroš, 2026-12-26: the same update produced 17 things to grade; a card place is ruled on, read
    and counted once per run."""
    def setUp(self):
        self.bundles = {
            "c1": _judge_call("c1", 10, [_op(0, "k1", claim="draft one"), _op(1, "k2")]),
            "c2": _judge_call("c2", 14, [_op(0, "k1", claim="draft two")]),
            "c3": _judge_call("c3", 19, [_op(0, "k1", claim="draft three")]),
            "c9": _judge_call("c9", 3, [_op(0, "k1", claim="next morning")], run_ts="2026-12-26T12:01:00"),
            "cm": {"call_id": "cm", "role": "materiality", "run_ts": "2026-12-25T12:01:00", "seq": 5, "user": "x"},
        }

    def test_the_place_is_read_from_the_captured_call(self):
        self.assertEqual(arbiter.place_of(self.bundles["c1"], "0"), ("2026-12-25T12:01:00", "a__vs__b__c", "battlecard", "k1"))
        self.assertEqual(arbiter.place_of(self.bundles["c1"], "1")[3], "k2")
        self.assertIsNone(arbiter.place_of(self.bundles["c1"], "7"), "no such edit in the call")
        self.assertIsNone(arbiter.place_of({}, "0"))

    def test_three_drafts_of_one_place_are_one_item_the_last_one(self):
        rows = [_row("m_1", "c1"), _row("m_2", "c2"), _row("m_3", "c3"), _row("m_k2", "c1", item="1")]
        stand, repeats = arbiter.settle_places(rows, self.bundles, set())
        self.assertEqual(sorted(r["delta_id"] for r in stand), ["m_3", "m_k2"])
        self.assertEqual(sorted((r["delta_id"], s) for r, s in repeats), [("m_1", "m_3"), ("m_2", "m_3")])

    def test_a_place_already_ruled_on_stays_closed(self):
        rows = [_row("m_1", "c1"), _row("m_2", "c2"), _row("m_3", "c3")]
        stand, repeats = arbiter.settle_places(rows, self.bundles, {"m_1"})
        self.assertEqual([r["delta_id"] for r in stand], ["m_1"], "a later night's disagreement on a later draft does not reopen it")
        self.assertEqual(sorted(r["delta_id"] for r, _s in repeats), ["m_2", "m_3"])
        truth = {"truth": "reject", "note": "n", "labeled_at": "2026-12-26T14:00:00"}
        stand, repeats = arbiter.settle_places([_row("m_1", "c1"), _row("m_2", "c2", label=truth), _row("m_3", "c3")], self.bundles, {"m_1"})
        self.assertEqual([r["delta_id"] for r in stand], ["m_2"], "a human truth stands over a ruling")

    def test_another_run_another_card_another_job_are_other_places(self):
        rows = [_row("m_1", "c1"), _row("m_9", "c9"), _row("m_m", "cm", role="materiality"), _row("m_gone", "missing-call")]
        stand, repeats = arbiter.settle_places(rows, self.bundles, set())
        self.assertEqual((sorted(r["delta_id"] for r in stand), repeats), (["m_1", "m_9", "m_gone", "m_m"], []))

    def test_the_drafts_labelled_before_the_rule_are_counted_the_same_way(self):
        def truth(v):
            return {"truth": v, "note": "agreed the arbiter", "labeled_at": "2026-12-26T14:00:00"}
        rows = [_row("m_1", "c1", label=truth("reject")), _row("m_2", "c2", label=truth("reject")), _row("m_3", "c3", label=truth("confirm"))]
        stand, repeats = arbiter.settle_places(rows, self.bundles, {"m_1", "m_2", "m_3"})
        self.assertEqual([r["delta_id"] for r in stand], ["m_3"])
        written = []
        with mock.patch.object(arbiter.selfserve, "append_data", side_effect=lambda path, line, msg: written.append((path, line, msg))):
            marks = arbiter.mark_repeats(repeats)
        self.assertEqual(len(written), 1, "one store write for all of them")
        self.assertEqual(written[0][0], "shadow_models/labels.jsonl")
        self.assertEqual([json.loads(line)["delta_id"] for line in written[0][1].splitlines()], ["m_1", "m_2"])
        for m in marks:
            self.assertEqual((m["truth"], m["repeat_of"], m["set_aside"]["truth"]), (None, "m_3", "reject"), "his truth is kept inside the marker")
        # a second pass over the marked file changes nothing
        again = [_row("m_1", "c1", label=marks[0]), _row("m_2", "c2", label=marks[1]), _row("m_3", "c3", label=truth("confirm"))]
        self.assertEqual(arbiter.settle_places(again, self.bundles, {"m_1", "m_2", "m_3"})[1], [])

    def test_a_marked_draft_is_neither_pending_nor_counted(self):
        from scout import adjudicate_models, modelcompare
        mark = arbiter.repeat_row(_row("m_1", "c1"), "m_3")
        labels = {"m_1": mark, "m_3": {"delta_id": "m_3", "truth": "confirm"}}
        results = [{"call_id": c, "backend": "ollama", "role": "judge", "slug": "a__vs__b__c", "mode": "exact", "rep": 0, "status": "ok",
                    "comparison": {"items": [{"delta_id": d, "item_id": "0", "status": "disagree", "reference": "reject", "candidate": "confirm"}]}}
                   for c, d in (("c1", "m_1"), ("c2", "m_2"), ("c3", "m_3"))]
        with mock.patch.object(modelcompare, "load_labels", return_value=labels), mock.patch.object(adjudicate_models, "_load", return_value=results):
            self.assertEqual([p["delta_id"] for p in adjudicate_models.pending()], ["m_2"])
            self.assertNotIn("label", adjudicate_models.pending()[0])
            self.assertEqual([(d["delta_id"], bool(d["label"])) for d in adjudicate_models.disagreements()], [("m_1", True), ("m_2", False), ("m_3", True)])
        cell = modelcompare._score_cell(results, labels)
        self.assertEqual((cell["adjudicated"], cell["candidate_right"], [d["delta_id"] for d in cell["pending_disagreements"]]), (1, 1, ["m_2"]))
        self.assertEqual(modelcompare.human_labels(labels), 1)

    def test_the_research_digest_reads_every_month_by_the_same_rule(self):
        recs = [{"delta_id": d, "run_ts": "2026-12-25", "cost_usd": 0.1, "duration_ms": 1000, "searches_used": 0, "prompt_chars": 100,
                 "review": {"status": "pending"}, "verdict": "reject", "grades": {"ollama": {"right": False, "modes": ["overreach"]}}}
                for d in ("m_1", "m_2", "m_3")]
        labels = {"m_1": {"repeat_of": "m_3", "truth": None}, "m_2": {"repeat_of": "m_3", "truth": None}}
        rep = research.report(recs, [], labels)
        self.assertEqual((rep["set_aside_drafts"], rep["cost"]["items"], rep["outcomes"]["ollama"]["arbitrated"]), (2, 3, 1))
        self.assertIn("2 ruling(s) on another draft of a card place are set aside", research.render(rep))
        self.assertEqual(research.report(recs, [], {})["set_aside_drafts"], 0)


class Research(unittest.TestCase):
    def test_aggregates(self):
        recs = [{"run_ts": "2026-10-01", "cost_usd": 0.1, "duration_ms": 30000, "searches_used": 0, "prompt_chars": 40000,
                 "review": {"status": "agreed"},
                 "grades": {"live_judge": {"right": True, "modes": []}, "ollama": {"right": False, "modes": ["overreach"]}}},
                {"run_ts": "2026-10-01", "cost_usd": 0.1, "duration_ms": 30000, "searches_used": 1, "prompt_chars": 10000,
                 "review": {"status": "overruled"},
                 "grades": {"live_judge": {"right": False, "modes": ["misread_rule"]}, "ollama": {"right": True, "modes": ["right_for_wrong_reason"]}}}]
        results = [{"backend": "ollama", "role": "judge", "mode": "exact", "rep": 0, "status": "ok",
                    "comparison": {"items": [{"status": "agree"}, {"status": "disagree"}, {"status": "abstain"}]}}]
        rep = research.report(recs, results)
        self.assertEqual(rep["variance"]["judge"]["rate"], 0.5)
        self.assertEqual(rep["outcomes"]["ollama"]["precision"], 0.5); self.assertEqual(rep["outcomes"]["ollama"]["right_for_wrong_reason"], 1)
        self.assertEqual(rep["causes"]["overall"]["overreach"], 1)
        self.assertEqual(rep["review"]["overrule_rate"], 0.5)
        self.assertIn("30-45k", rep["by_size"]); self.assertIn("<15k chars", rep["by_size"])
        self.assertEqual(rep["cost"]["items_with_search"], 1)
        text = research.render(rep)
        self.assertIn("Variance", text); self.assertIn("overreach 1", text)


if __name__ == "__main__":
    unittest.main()
