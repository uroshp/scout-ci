"""Comparison + scorecard for the on-device model comparison (2026-09-28; plan section E, R4/R6/R7/R10).

A replay result pairs a captured live call (the REFERENCE: what production acted on) with a
candidate backend's output on the same inputs. Per role (scout/rolespecs.py) the two are aligned
into items with status agree / disagree / abstain; disagreements get an ITEM-keyed delta_id
(`m_` + sha256(call_id|item_id)[:12], no backend in the key) so ONE human truth label scores every
backend and the reference alike. The scorecard has the challenger.scorecard shape so the three eval
lanes are diffable, and every number is computed twice: on the `common` population (call_ids every
enabled backend could attempt) and on `full` (that backend's own eligibility).
"""
import hashlib
import json
import os
import re
import math
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from scout import config, judgment, challenger, evalrule, rolespecs, selfserve

SCHEMA_VERSION = 1
SHADOW_MODELS_DIR = "shadow_models"
LABELS_PATH = "shadow_models/labels.jsonl"
SIZE_BUCKETS = ((0, 4000, "<4k"), (4000, 8000, "4-8k"), (8000, 16000, "8-16k"), (16000, 10 ** 9, ">16k"))
# The label a rater emits when it makes the role's COSTLY error (docs/model-substitution-exit-criteria.md):
# judge wrong confirm; gate_judge false pass; challenger slop (kept a bad claim); route missed
# consequential; materiality missed material; triage local quiet on a live escalation.
COSTLY_LABEL = {"judge": "confirm", "gate_judge": "confirm", "challenger": "keep", "route": "routine",
                "materiality": "immaterial", "triage": "quiet", "ask_verify": "confirm",
                "screen": "minor", "audience_judge": "confirm"}   # ask_quick: generative, no label

# Roles whose unit is a candidate the rater itself names (the screen's findings, materiality's
# candidates): a reference item the candidate never named is its implicit verdict in the quiet
# direction, not a shrug. The scorecard counts such an item as a disagreement with that label when
# the reference said the other thing (a substantial finding left unnamed, a material candidate left
# out); a quiet reference item left unnamed stays an abstain, so agreement is never inflated. No
# delta id: a verdict that was never written gives the arbiter nothing to grade, so these never enter
# the adjudication queues. (2026-10-19: Nemotron returned an empty screen list on 79 of 79 calls and
# read as "agree n/a"; materiality read 100% on the 14 of 75 items the matcher aligned.)
MISS_IS_VERDICT = {"screen": "minor", "screen_sample": "immaterial", "materiality": "immaterial"}


_BASELINE_INSTR = None


def _baseline_instructions() -> dict:
    """{role: instructions_sha} for the calls captured before fingerprints were recorded."""
    global _BASELINE_INSTR
    if _BASELINE_INSTR is None:
        try:
            from scout import selfserve
            raw = selfserve.read_data("judgment/baseline_instructions.json")
            _BASELINE_INSTR = json.loads(raw) if raw else {}
        except Exception:
            _BASELINE_INSTR = {}
    return _BASELINE_INSTR


def _period_suffix(r: dict) -> str:
    sha = r.get("instructions_sha") or _baseline_instructions().get(r.get("role") or "")
    if sha:
        return f"instr:{sha}"
    jv = judgment.period_tag(r.get("judgment_version"))
    return f"pack:{jv}" if jv else "baseline"


def delta_id(call_id: str, item_id: str) -> str:
    return "m_" + hashlib.sha256(f"{call_id}|{item_id}".encode()).hexdigest()[:12]


def pair_delta_id(call_id: str, item_id: str, backend: str) -> str:
    """Prose roles: pair-keyed (the preference is between two specific outputs)."""
    return "p_" + hashlib.sha256(f"{call_id}|{item_id}|{backend}".encode()).hexdigest()[:12]


def size_bucket(est_tokens: int | None) -> str:
    n = est_tokens or 0
    for lo, hi, name in SIZE_BUCKETS:
        if lo <= n < hi:
            return name
    return ">16k"


# --- alignment ---------------------------------------------------------------------------------------
def compare_call(record: dict, replay: dict) -> dict:
    """Align reference vs candidate for one call. Returns {unit, family, items[], summary{}, extra{}}."""
    role = record.get("role")
    spec = rolespecs.spec(role) or {}
    family = spec.get("family")
    ref_text = ((record.get("result") or {}).get("text")) or ""
    out = {"unit": spec.get("unit"), "family": family, "items": [], "summary": {}, "extra": {}}
    if replay.get("status") != "ok":
        out["summary"] = {"judged": 0, "agree": 0, "disagree": 0, "abstain": 0, "agreement_rate": None,
                          "kappa": None, "candidate_parse": replay.get("reason")}
        return out
    if (replay.get("loop") or {}).get("tool_failure"):
        # Every search came back empty with engine errors: a tooling outcome, not a model one.
        # Excluded from agreement/kappa; counted under its own bar (plan C, R13).
        out["summary"] = {"judged": 0, "agree": 0, "disagree": 0, "abstain": 0, "agreement_rate": None,
                          "kappa": None, "candidate_parse": "tool_failure"}
        _loop_extra(out, replay)
        return out
    parse = spec.get("parse")
    ref = parse(ref_text) if parse else None
    cand = parse(replay.get("text") or "") if parse else None
    if cand is None:
        out["summary"] = {"judged": 0, "agree": 0, "disagree": 0, "abstain": 0, "agreement_rate": None,
                          "kappa": None, "candidate_parse": "parse_fail"}
        return out
    out["extra"]["candidate_slips"] = cand.get("abstain") or {}
    if family == rolespecs.CLASSIFICATION and role not in ("triage", "materiality"):
        ref_items = (ref or {}).get("items") or {}
        ca, cb = [], []
        for iid, rlabel in ref_items.items():
            clabel = (cand.get("items") or {}).get(iid)
            if clabel is None:
                out["items"].append({"item_id": iid, "reference": rlabel, "candidate": None, "status": "abstain",
                                     "slip_kind": (cand.get("abstain") or {}).get(iid, "missing")})
                continue
            ca.append(rlabel)
            cb.append(clabel)
            if clabel == rlabel:
                out["items"].append({"item_id": iid, "reference": rlabel, "candidate": clabel, "status": "agree"})
            else:
                out["items"].append({"item_id": iid, "reference": rlabel, "candidate": clabel, "status": "disagree",
                                     "delta_id": delta_id(record["call_id"], iid)})
        agree = sum(1 for x, y in zip(ca, cb) if x == y)
        out["summary"] = {"judged": len(ca), "agree": agree, "disagree": len(ca) - agree,
                          "abstain": sum(1 for i in out["items"] if i["status"] == "abstain"),
                          "agreement_rate": round(agree / len(ca), 3) if ca else None,
                          "kappa": (round(k, 3) if ca and (k := challenger.cohens_kappa(ca, cb)) is not None else None),
                          "candidate_parse": "ok"}
        if role == "route":
            out["extra"]["ops"] = _set_compare(_route_keys((ref or {}).get("extra", {}).get("ops")),
                                               _route_keys(cand.get("extra", {}).get("ops")))
        if role == "lead_election":
            rw, cw = (ref or {}).get("extra", {}).get("winner_subject_key"), cand.get("extra", {}).get("winner_subject_key")
            out["extra"]["winner_agree"] = (str(rw).strip().lower() == str(cw).strip().lower()) if rw and cw else None
        return out
    if family == rolespecs.GENERATIVE:
        rt = (ref or {}).get("extra", {}).get("texts") or {}
        ct = cand.get("extra", {}).get("texts") or {}
        for iid, rtext in rt.items():
            ctext = ct.get(iid)
            if ctext is None:
                out["items"].append({"item_id": iid, "status": "abstain", "slip_kind": "missing"})
            else:
                out["items"].append({"item_id": iid, "status": "pair", "reference_len": len(rtext),
                                     "candidate_len": len(ctext),
                                     "pair_delta_id": pair_delta_id(record["call_id"], iid, replay.get("backend") or "")})
        pairs = sum(1 for i in out["items"] if i["status"] == "pair")
        out["summary"] = {"judged": pairs, "agree": None, "disagree": None,
                          "abstain": len(out["items"]) - pairs, "agreement_rate": None, "kappa": None,
                          "candidate_parse": "ok", "produced": len(ct), "expected": len(rt)}
        return out
    # run-level / set-valued (triage as escalation decision; materiality per candidate)
    if role == "triage":
        # The live path applies monitor._escalation_floor AFTER the model answers (a candidate naming
        # a tracked subject is forced substantial). Both sides get the same floor here, against the
        # tracked subjects captured in the prompt, so the unit is the escalation decision that
        # production would actually have made (plan E, R8).
        tracked = tracked_claims_from_prompt(record.get("user") or "")
        r_c = [dict(c) for c in (ref or {}).get("extra", {}).get("candidates") or [] if isinstance(c, dict)]
        c_c = [dict(c) for c in cand.get("extra", {}).get("candidates") or [] if isinstance(c, dict)]
        _apply_floor(r_c, tracked); _apply_floor(c_c, tracked)
        r_esc, c_esc = _escalates(r_c), _escalates(c_c)
        status = "agree" if r_esc == c_esc else "disagree"
        item = {"item_id": "escalation", "reference": "escalate" if r_esc else "quiet",
                "candidate": "escalate" if c_esc else "quiet", "status": status}
        if status == "disagree":
            item["delta_id"] = delta_id(record["call_id"], "escalation")
            if r_esc and not c_esc and (mk := _miss_kind(_hosts_of_candidates(r_c, record), replay)):
                item["miss_kind"] = mk
        out["items"].append(item)
        out["summary"] = {"judged": 1, "agree": int(status == "agree"), "disagree": int(status == "disagree"),
                          "abstain": 0, "agreement_rate": float(status == "agree"), "kappa": None,
                          "candidate_parse": "ok"}
        out["extra"]["floor_applied"] = {"reference": sum(1 for c in r_c if c.get("escalated_by")),
                                         "candidate": sum(1 for c in c_c if c.get("escalated_by"))}
        _loop_extra(out, replay)
        return out
    if role == "materiality":
        rm = {_sk(c) for c in (ref or {}).get("extra", {}).get("material", [])}
        cm = {_sk(c) for c in cand.get("extra", {}).get("material", [])}
        ri = {_sig(c) for c in (ref or {}).get("extra", {}).get("immaterial", [])}
        ci = {_sig(c) for c in cand.get("extra", {}).get("immaterial", [])}
        ca, cb = [], []
        for key in sorted((rm | ri) - {None}):
            rl = "material" if key in rm else "immaterial"
            cl = "material" if key in cm else ("immaterial" if key in ci else None)
            if cl is None:
                out["items"].append({"item_id": key, "reference": rl, "candidate": None, "status": "abstain", "slip_kind": "missing"})
                continue
            ca.append(rl); cb.append(cl)
            it = {"item_id": key, "reference": rl, "candidate": cl, "status": "agree" if rl == cl else "disagree"}
            if rl != cl:
                it["delta_id"] = delta_id(record["call_id"], key)
                if rl == "material":
                    srcs = [c for c in (ref or {}).get("extra", {}).get("material", []) if _sk(c) == key]
                    if (mk := _miss_kind(_hosts_of_material(srcs), replay)):
                        it["miss_kind"] = mk
            out["items"].append(it)
        agree = sum(1 for x, y in zip(ca, cb) if x == y)
        out["summary"] = {"judged": len(ca), "agree": agree, "disagree": len(ca) - agree,
                          "abstain": sum(1 for i in out["items"] if i["status"] == "abstain"),
                          "agreement_rate": round(agree / len(ca), 3) if ca else None,
                          "kappa": (round(k, 3) if ca and (k := challenger.cohens_kappa(ca, cb)) is not None else None),
                          "candidate_parse": "ok", "candidate_only_material": sorted(cm - rm - ri - {None})}
        _loop_extra(out, replay)
        return out
    out["summary"] = {"judged": 0, "agree": 0, "disagree": 0, "abstain": 0, "agreement_rate": None,
                      "kappa": None, "candidate_parse": "ok"}
    return out


_TRACKED_LINE = re.compile(r"^- (?P<key>\S+) — ", re.M)


def tracked_claims_from_prompt(user: str) -> list[dict]:
    """Recover the tracked subject_keys from the captured triage prompt (monitor._tracked_digest
    writes one `- <subject_key> — <claim>` line per claim under TRACKED SUBJECTS)."""
    _, _, tail = user.partition("TRACKED SUBJECTS")
    return [{"subject_key": m.group("key")} for m in _TRACKED_LINE.finditer(tail)]


def _apply_floor(cands: list[dict], claims: list[dict]) -> None:
    from scout.monitor import _escalation_floor
    _escalation_floor(cands, claims)


def _host(url) -> str:
    from urllib.parse import urlparse
    try:
        return (urlparse(str(url)).hostname or "").lower().removeprefix("www.")
    except Exception:
        return ""


def _hosts_of_candidates(cands: list[dict], record: dict) -> set:
    """Hosts the LIVE run saw for its escalating candidates: source_hint URLs, else every URL the live
    transcript fetched (the tool_use inputs of fetch_page)."""
    hosts = {_host(c.get("source_hint")) for c in cands if c.get("substantial") and str(c.get("source_hint", "")).startswith("http")}
    hosts.discard("")
    if hosts:
        return hosts
    for row in record.get("transcript") or []:
        if row.get("kind") == "tool_use" and "fetch" in str(row.get("name", "")):
            h = _host((row.get("input") or {}).get("url"))
            if h:
                hosts.add(h)
    return hosts


def _hosts_of_material(items: list[dict]) -> set:
    hosts = set()
    for c in items:
        cl = c.get("claim") if isinstance(c, dict) else None
        for u in ([(cl or {}).get("source_url")] + [s.get("source_url") for s in ((cl or {}).get("candidate_sources") or []) if isinstance(s, dict)]):
            h = _host(u)
            if h:
                hosts.add(h)
    return hosts


def _miss_kind(live_hosts: set, replay: dict) -> str | None:
    """Loop mode only: a live-only item is a retrieval_miss when none of its hosts appear anywhere in
    the local tool transcript, else a judgment_miss (the model saw the source and still passed).
    costly_error_rate counts judgment_miss only (plan C)."""
    loop = replay.get("loop")
    if not loop:
        return None
    if not live_hosts:
        return "unknown"
    seen = set(loop.get("hosts") or [])
    return "judgment_miss" if live_hosts & seen else "retrieval_miss"


def _loop_extra(out: dict, replay: dict) -> None:
    loop = replay.get("loop")
    if not loop:
        return
    out["extra"]["loop"] = {k: loop.get(k) for k in ("tool_protocol", "turns", "turn_at_exceed", "tool_call_parse_ok",
                                                      "tool_arg_schema_ok", "tool_failure", "replay_lag_hours",
                                                      "format_retry", "repeated_tool_calls")}
    out["extra"]["loop"]["n_tool_calls"] = len(loop.get("tool_calls") or [])
    out["extra"]["loop"]["n_hosts"] = len(loop.get("hosts") or [])


def _escalates(cands) -> bool:
    return any(bool(c.get("substantial")) and str(c.get("about", "")).strip().lower() != "my_company"
               for c in (cands or []) if isinstance(c, dict))


def _sk(c):
    cl = c.get("claim") if isinstance(c, dict) else None
    return str((cl or {}).get("subject_key")).strip() if isinstance(cl, dict) and (cl or {}).get("subject_key") else None


def _sig(c):
    return str(c.get("signal")).strip()[:80] if isinstance(c, dict) and c.get("signal") else None


def _route_keys(ops) -> set:
    from scout.schema import normalize_subject_key
    keys = set()
    for o in ops or []:
        op = str(o.get("operation", "")).lower()
        base = (o.get("derived_from"), o.get("section"), op)
        keys.add(base + ((normalize_subject_key(str(o.get("target_subject_key") or "")),) if op in ("revise", "retire") else ()))
    return keys


def _set_compare(a: set, b: set) -> dict:
    inter = len(a & b)
    return {"reference": len(a), "candidate": len(b), "matched": inter,
            "precision": round(inter / len(b), 3) if b else None,
            "recall": round(inter / len(a), 3) if a else None,
            "jaccard": round(inter / len(a | b), 3) if (a | b) else None}


# --- persistence ---------------------------------------------------------------------------------
def result_record(record: dict, replay: dict, comparison: dict, *, backend: str, mode: str,
                  rep: int = 0, call_ref: str | None = None) -> dict:
    return {
        "schema_version": SCHEMA_VERSION, "call_id": record["call_id"], "call_ref": call_ref,
        "backend": backend, "backend_model": replay.get("backend_model"),
        "backend_version": replay.get("backend_version"),
        "vendor": (replay.get("backend_version") or {}).get("vendor") if isinstance(replay.get("backend_version"), dict) else None,
        "role": record.get("role"),
        "slug": record.get("slug"), "run_ts": record.get("run_ts"), "source": record.get("source"),
        "fidelity": record.get("fidelity"), "mode": mode, "rep": rep,
        "replayed_at": datetime.now().isoformat(timespec="seconds"),
        "status": replay.get("status"), "reason": replay.get("reason"),
        "est_tokens_in": (record.get("sizes") or {}).get("est_tokens_in"),
        "observed_token_count": replay.get("observed_token_count"),
        "duration_ms": replay.get("duration_ms"), "tokens": replay.get("tokens"),
        "cost_usd": replay.get("cost_usd") or 0.0, "schema_enforced": replay.get("schema_enforced"),
        "reasoning": replay.get("reasoning"), "text": replay.get("text"), "thinking": replay.get("thinking"),
        # the reasoning budget's story for this call (2026-11-02): was the bound hit, was the answer
        # rescued by a continuation, how the prompt was counted, what budget it got
        "budget": {k: replay.get(k) for k in ("think_budget", "budget_hit", "continuation", "done_reason", "prompt_count")},
        "judgment_version": record.get("judgment_version"),
        "instructions_sha": record.get("instructions_sha") or judgment.instructions_sha(record.get("system")),
        "reference": {"model": record.get("model"), "cost_usd": (record.get("result") or {}).get("cost_usd"),
                      "duration_ms": (record.get("result") or {}).get("duration_ms"),
                      "eligible": rolespecs.reference_eligible(record)},
        "comparison": comparison,
    }


def result_month(run_ts: str | None) -> str:
    """Results shard by the LIVE call's month (shadow_models/<backend>/<YYYY-MM>/): the GitHub Contents
    API lists at most 1,000 entries per directory, which a flat per-backend dir would pass in weeks."""
    return (run_ts or "")[:7] if run_ts and len(run_ts) >= 7 and run_ts[4] == "-" else "unknown"


def result_name(call_id: str, mode: str = "exact", rep: int = 0) -> str:
    suffix = "" if mode == "exact" else f".{mode}"
    suffix += f".r{rep}" if rep else ""
    return f"{call_id}{suffix}.json"


def result_path(backend: str, call_id: str, mode: str = "exact", rep: int = 0, run_ts: str | None = None) -> str:
    return f"{SHADOW_MODELS_DIR}/{backend}/{result_month(run_ts)}/{result_name(call_id, mode, rep)}"


def persist(result: dict) -> str:
    path = result_path(result["backend"], result["call_id"], result.get("mode", "exact"), result.get("rep", 0),
                       result.get("run_ts"))
    selfserve.write_data(path, json.dumps(result, indent=1, ensure_ascii=False),
                         f"shadow-models: {result['backend']} {result['role']} {result['call_id']}")
    return path


def existing(backend: str, month: str) -> set:
    return set(selfserve.list_data(f"{SHADOW_MODELS_DIR}/{backend}/{month}") or [])


def stale_period_names(backend: str, month: str) -> set:
    """Result files of one arm and month written under settings other than the arm's current ones
    (`scripts/replay_calls.py --redo-period` replays those; one read per file, so run it with the
    store mirror env). Empty for non-Ollama arms."""
    from scout import replaybackends
    if not replaybackends.is_ollama(backend):
        return set()
    stale = set()
    mirror = os.environ.get("SCOUT_REPLAY_STALE_MIRROR")      # the store's clone on the mini: one read per file costs nothing there
    if mirror and os.path.isdir(os.path.join(mirror, SHADOW_MODELS_DIR, backend, month)):
        folder = os.path.join(mirror, SHADOW_MODELS_DIR, backend, month)
        for fn in sorted(os.listdir(folder)):
            if not fn.endswith(".json"):
                continue
            try:
                with open(os.path.join(folder, fn)) as fh:
                    r = json.load(fh)
            except (OSError, json.JSONDecodeError):
                continue
            if not replaybackends.is_current_period(r):
                stale.add(fn)
        return stale
    for fn in existing(backend, month):
        raw = selfserve.read_data(f"{SHADOW_MODELS_DIR}/{backend}/{month}/{fn}")
        try:
            r = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            r = None
        if r and not replaybackends.is_current_period(r):
            stale.add(fn)
    return stale


def load_results(backend: str | None = None) -> list:
    out = []
    for b in (selfserve.list_data(SHADOW_MODELS_DIR, include_dirs=True) or []):
        if "." in b or (backend and b != backend):
            continue
        for month in (selfserve.list_data(f"{SHADOW_MODELS_DIR}/{b}", include_dirs=True) or []):
            if "." in month:
                continue
            for fn in (selfserve.list_data(f"{SHADOW_MODELS_DIR}/{b}/{month}") or []):
                if not fn.endswith(".json"):
                    continue
                raw = selfserve.read_data(f"{SHADOW_MODELS_DIR}/{b}/{month}/{fn}")
                if raw:
                    try:
                        out.append(json.loads(raw))
                    except json.JSONDecodeError:
                        pass
    return out


def load_labels() -> dict:
    return evalrule.load_label_rows(LABELS_PATH)


def human_labels(labels: dict | None = None) -> int:
    """How many items carry a human truth. A row with no truth is the marker of an earlier draft of a
    card place that counts once (arbiter.mark_repeats, 2026-12-26): on record, never counted."""
    labels = load_labels() if labels is None else labels
    return sum(1 for row in labels.values() if row.get("truth") is not None)


def current_period(results: list) -> tuple[list, dict]:
    """Rows written under each Ollama arm's CURRENT settings, plus how many earlier-period rows were
    set aside per backend. Results are never pooled across settings periods (the doc's rule since
    9/30; until 2026-11-02 nothing enforced it, and the window held Magistral's 16k and 48k results
    and the 9/30 reasoning-on smoke rows side by side). Other arms pass through untouched."""
    from scout import replaybackends
    kept, history = [], defaultdict(int)
    for r in results:
        if replaybackends.is_current_period(r):
            kept.append(r)
        else:
            history[r.get("backend")] += 1
    return kept, dict(history)


def current_reference(results: list) -> tuple[list, dict]:
    """Rows whose reference is a call the role's CURRENT production model answered, plus how many
    rows per backend were set aside because an earlier model (or a fallback) answered the call. A
    production model move closes the period for every role that model answers, and results are
    never pooled across it. Until 2026-12-26 only the doc said so: the period key named the
    reference model while every cell counted both lines together, so after the move to Opus 5.6
    and Sonnet 5.6 the judge cells mixed agreement with 5.5 and with 5.6. The test is made at read
    time against today's model, never against the `eligible` stamp a row was written with (a row
    written the night before a move is stamped usable). A row with no reference model on record
    (fixtures, rows from before the field existed) is kept, never dropped unseen."""
    kept, closed = [], defaultdict(int)
    for r in results:
        model = (r.get("reference") or {}).get("model")
        if model and rolespecs.spec(r.get("role")) and not rolespecs.on_current_model({"role": r.get("role"), "model": model}):
            closed[r.get("backend")] += 1
        else:
            kept.append(r)
    return kept, dict(closed)


# --- scorecard ----------------------------------------------------------------------------------------
def _wilson(k: int, n: int, z: float = 1.96) -> tuple | None:
    if not n:
        return None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (round(c - h, 3), round(c + h, 3))


def _p(vals, q):
    vals = sorted(v for v in vals if v is not None)
    if not vals:
        return None
    return vals[min(len(vals) - 1, int(round(q * (len(vals) - 1))))]


def _score_cell(rows: list, labels: dict) -> dict:
    """rows = results of one (backend, role) on one population."""
    n = len(rows)
    attempted = [r for r in rows if r.get("reason") != "context_exceeded" and r.get("reason") != "truncated"]
    ok = [r for r in attempted if r.get("status") == "ok"]
    parse_ok = [r for r in ok if (r.get("comparison") or {}).get("summary", {}).get("candidate_parse") == "ok"]
    refusals = sum(1 for r in attempted if r.get("reason") in ("refusal", "guardrail"))
    ca, cb, disagreements, adjud_c, adjud_r = [], [], [], [], []
    cand_on_adj, truth_on_adj, costly_c, costly_r = [], [], 0, 0
    slips = 0
    period = defaultdict(int)
    miss_kinds = defaultdict(int)
    role = rows[0]["role"] if rows else None
    costly_label = COSTLY_LABEL.get(role)
    implied = MISS_IS_VERDICT.get(role)
    missed_costly = candidate_only = 0
    for r in ok:
        cmp_ = r.get("comparison") or {}
        slips += len((cmp_.get("extra") or {}).get("candidate_slips") or {})
        candidate_only += len((cmp_.get("summary") or {}).get("candidate_only_material") or [])
        for it in cmp_.get("items") or []:
            if (implied and it["status"] == "abstain" and it.get("slip_kind") == "missing"
                    and it.get("reference") not in (None, implied)):
                ca.append(it["reference"]); cb.append(implied)      # unnamed = the quiet verdict (see MISS_IS_VERDICT)
                missed_costly += 1
                continue
            if it["status"] in ("agree", "disagree"):
                ca.append(it["reference"]); cb.append(it["candidate"])
            if it["status"] == "disagree":
                d = {**it, "call_id": r["call_id"], "role": r["role"], "slug": r.get("slug"), "backend": r["backend"]}
                disagreements.append(d)
                lab = labels.get(it.get("delta_id"))
                if lab and lab.get("truth") is not None:
                    truth = lab["truth"]
                    adjud_c.append(1 if truth == it["candidate"] else 0)
                    adjud_r.append(1 if truth == it["reference"] else 0)
                    cand_on_adj.append(it["candidate"]); truth_on_adj.append(truth)
                    if costly_label:
                        # loop mode: a retrieval_miss is a tooling gap, not a judgment error (plan C)
                        judged_miss = it.get("miss_kind") != "retrieval_miss"
                        costly_c += int(judged_miss and it["candidate"] == costly_label and truth != costly_label)
                        costly_r += int(it["reference"] == costly_label and truth != costly_label)
            if it["status"] == "disagree" and it.get("miss_kind"):
                miss_kinds[it["miss_kind"]] += 1
        # A prompt edit is a new period, like a model or settings change, but only for the ROLES whose
        # instructions changed (2026-10-03): the key is the fingerprint of the system text the call
        # received. A result captured before fingerprints existed takes its role's baseline
        # fingerprint (judgment/baseline_instructions.json in the private store); a role with no
        # baseline on record falls back to the whole-pack version, as before.
        ref_model = (r.get("reference") or {}).get("model")
        period[(json.dumps(r.get("backend_version"), sort_keys=True), f"{ref_model}+{_period_suffix(r)}")] += 1
    tool_failures = [r for r in ok if (r.get("comparison") or {}).get("summary", {}).get("candidate_parse") == "tool_failure"]
    right = sum(adjud_c)
    kappa_vs_human = (round(k, 3) if cand_on_adj and (k := challenger.cohens_kappa(cand_on_adj, truth_on_adj)) is not None
                      else None)
    return {
        "n_results": n, "attempted": len(attempted), "coverage": round(len(attempted) / n, 3) if n else None,
        "parse_ok": round(len(parse_ok) / len([r for r in ok if r not in tool_failures]), 3) if [r for r in ok if r not in tool_failures] else None,
        "parse_slip_items": slips,
        "tool_failure_rate": round(len(tool_failures) / len(ok), 3) if ok and rows and rows[0].get("mode") == "loop" else None,
        "miss_kinds": dict(miss_kinds) if miss_kinds else None,
        "refusal_rate": round(refusals / len(attempted), 3) if attempted else None,
        "items_judged": len(ca), "agree": sum(1 for x, y in zip(ca, cb) if x == y),
        "agreement_rate": round(sum(1 for x, y in zip(ca, cb) if x == y) / len(ca), 3) if ca else None,
        "kappa_candidate_vs_reference": (round(k, 3) if ca and (k := challenger.cohens_kappa(ca, cb)) is not None else None),
        "disagreements": len(disagreements), "adjudicated": len(adjud_c),
        "missed_costly": missed_costly if implied else None,          # reference items the candidate never named
        "candidate_only": candidate_only if implied else None,        # items only the candidate named (materiality)
        "candidate_right": right, "candidate_wrong": len(adjud_c) - right,
        "precision": round(right / len(adjud_c), 3) if adjud_c else None,
        "precision_ci95": _wilson(right, len(adjud_c)),
        "reference_right_on_adjudicated": sum(adjud_r),
        "kappa_candidate_vs_human": kappa_vs_human,
        "costly_error_rate": round(costly_c / len(adjud_c), 3) if adjud_c and costly_label else None,
        "reference_costly_error_rate": round(costly_r / len(adjud_c), 3) if adjud_c and costly_label else None,
        "latency_ms_p50": _p([r.get("duration_ms") for r in ok], 0.5),
        "latency_ms_p95": _p([r.get("duration_ms") for r in ok], 0.95),
        "n_calls": len({r["call_id"] for r in rows}), "n_cards": len({r.get("slug") for r in rows if r.get("slug")}),
        "periods": {f"{k[0]}|{k[1]}": v for k, v in period.items()},
        "pending_disagreements": [d for d in disagreements if d.get("delta_id") not in labels],
    }


COMMON_MIN_RESULTS = 20   # an arm has really run (is not "warming up") once it has attempted this many calls
COMMON_COVERAGE = 0.9     # an arm joins a ROLE's common population once it attempted this share of the role's calls
REFERENCE_ARM = "anthropic"   # the paid self-consistency re-run: scored like any arm, never defines a common population


def scorecard(results: list, labels: dict | None = None) -> dict:
    """Per (backend, role): the cell above on `full` (all that backend's results) and on `common`.
    The common population is PER ROLE (2026-10-19): the call_ids every COMPARABLE arm attempted (not
    context_exceeded/truncated), an arm being comparable for a role once it attempted at least
    COMMON_COVERAGE of the role's calls. Until then one intersection ran across every established
    arm, so Apple (8k context, 14% of the calls) and the paid reference re-run (judge and triage
    only) emptied it for arms that had run the whole set, and the 1st/15th brief printed "n/a on 0".
    The reference arm never defines a common population; a cell on an arm that is not comparable for
    its role is marked so and reports its partial numbers for what they are. Rows an Ollama arm
    wrote under earlier settings are set aside first (`history`), never pooled (2026-11-02), and so
    are rows on a call an earlier production model answered (`closed_reference`, 2026-12-26)."""
    labels = labels if labels is not None else load_labels()
    results, history = current_period(results)
    results, closed = current_reference(results)
    by_cell = defaultdict(list)
    backends = sorted({r["backend"] for r in results})
    calls_by_role = defaultdict(set)
    attempted = defaultdict(set)                       # (backend, role) -> attempted call_ids
    attempted_by_backend = defaultdict(set)
    for r in results:
        if r.get("mode", "exact") != "exact" or r.get("rep"):
            continue
        by_cell[(r["backend"], r["role"])].append(r)
        calls_by_role[r["role"]].add(r["call_id"])
        if r.get("reason") not in ("context_exceeded", "truncated"):
            attempted[(r["backend"], r["role"])].add(r["call_id"])
            attempted_by_backend[r["backend"]].add(r["call_id"])
    # an arm still warming up (a model added mid-period, or one the window cut short) is reported as
    # such; it is kept out of every common population by the coverage rule below (2026-09-30).
    established = [b for b in backends if len(attempted_by_backend[b]) >= COMMON_MIN_RESULTS]
    coverage_of_role, comparable_by_role, common_by_role = {}, {}, {}
    for role, ids in calls_by_role.items():
        arms = []
        for b in backends:
            cov = len(attempted[(b, role)] & ids) / len(ids) if ids else 0.0
            coverage_of_role[(b, role)] = round(cov, 3)
            if b != REFERENCE_ARM and cov >= COMMON_COVERAGE:
                arms.append(b)
        comparable_by_role[role] = arms
        common_by_role[role] = set.intersection(*(attempted[(b, role)] for b in arms)) if arms else set()
    headline = "judge" if "judge" in common_by_role else (max(calls_by_role, key=lambda k: len(calls_by_role[k])) if calls_by_role else None)
    out = {"backends": backends, "headline_role": headline,
           "common_n": len(common_by_role.get(headline, set())) if headline else 0,    # the headline role's; per role below
           "common_n_by_role": {role: len(ids) for role, ids in sorted(common_by_role.items())},
           "comparable_by_role": {role: arms for role, arms in sorted(comparable_by_role.items())},
           "reference_arm": REFERENCE_ARM, "cells": {},
           "warming_up": [b for b in backends if b not in established]}
    for (b, role), rows in sorted(by_cell.items()):
        common_ids = common_by_role.get(role, set())
        out["cells"][f"{b}|{role}"] = {
            "backend": b, "role": role, "family": (rolespecs.spec(role) or {}).get("family"),
            "coverage_of_role": coverage_of_role.get((b, role)),
            "comparable": b in comparable_by_role.get(role, []),
            "common_n": len(common_ids),
            "full": _score_cell(rows, labels),
            "common": _score_cell([r for r in rows if r["call_id"] in common_ids], labels),
            "slices": scorecard_slices(rows, labels),
        }
    out["modes"] = mode_summary(results, labels)
    out["history"] = history            # earlier-period rows per backend, set aside (2026-11-02)
    out["closed_reference"] = closed    # rows on calls an earlier production model answered, set aside (2026-12-26)
    return out


def scorecard_slices(rows: list, labels: dict) -> dict:
    by_size, by_card = defaultdict(list), defaultdict(list)
    for r in rows:
        by_size[size_bucket(r.get("est_tokens_in"))].append(r)
        by_card[r.get("slug") or "?"].append(r)
    return {"by_prompt_size": {k: _slim(_score_cell(v, labels)) for k, v in sorted(by_size.items())},
            "by_card": {k: _slim(_score_cell(v, labels)) for k, v in sorted(by_card.items())}}


def _slim(cell: dict) -> dict:
    return {k: cell[k] for k in ("n_results", "coverage", "parse_ok", "agreement_rate",
                                 "kappa_candidate_vs_reference", "disagreements", "adjudicated", "precision")}


def mode_summary(results: list, labels: dict) -> dict:
    """Loop / frozen / repeat rows for the tools-on roles, kept apart from exact. Loop cells also carry
    the tool_protocol and replay-lag slices (plan C) and the tool-failure rate."""
    out = defaultdict(list)
    for r in results:
        if r.get("mode", "exact") != "exact":
            out[f"{r['backend']}|{r['role']}|{r['mode']}{'|rep' if r.get('rep') else ''}"].append(r)
    summary = {}
    for k, v in sorted(out.items()):
        cell = _score_cell(v, labels)
        slim = _slim(cell)
        if v and v[0].get("mode") == "loop":
            slim["tool_failure_rate"] = cell.get("tool_failure_rate")
            slim["miss_kinds"] = cell.get("miss_kinds")
            by_proto, by_lag = defaultdict(list), defaultdict(list)
            for r in v:
                lp = ((r.get("comparison") or {}).get("extra") or {}).get("loop") or {}
                by_proto[lp.get("tool_protocol") or "?"].append(r)
                by_lag[_lag_slice(lp.get("replay_lag_hours"))].append(r)
            slim["by_tool_protocol"] = {p: _slim(_score_cell(rs, labels)) for p, rs in sorted(by_proto.items())}
            slim["by_replay_lag"] = {p: _slim(_score_cell(rs, labels)) for p, rs in sorted(by_lag.items())}
        summary[k] = slim
    return summary


def _lag_slice(hours) -> str:
    if hours is None:
        return "unknown"
    return "<24h" if hours < 24 else "24-72h" if hours < 72 else ">72h"


def repeat_floor(results: list) -> dict:
    """$0 local-vs-local variance floor: for each loop call with a rep>0 twin, do the two local runs
    agree with each other? A loop-vs-live gap inside this floor is not a model effect (plan C)."""
    base, reps = {}, defaultdict(list)
    results, _ = current_period(results)
    results, _ = current_reference(results)
    for r in results:
        if r.get("mode") != "loop":
            continue
        key = (r["backend"], r["role"], r["call_id"])
        if r.get("rep"):
            reps[key].append(r)
        else:
            base[key] = r
    out = defaultdict(lambda: {"pairs": 0, "self_agree": 0})
    for key, rs in reps.items():
        b = base.get(key)
        if not b:
            continue
        b_items = {i["item_id"]: i.get("candidate") for i in ((b.get("comparison") or {}).get("items") or [])}
        for r in rs:
            r_items = {i["item_id"]: i.get("candidate") for i in ((r.get("comparison") or {}).get("items") or [])}
            for iid, lab in b_items.items():
                if iid in r_items and lab is not None and r_items[iid] is not None:
                    cell = out[f"{key[0]}|{key[1]}"]
                    cell["pairs"] += 1
                    cell["self_agree"] += int(lab == r_items[iid])
    return {k: {**v, "self_agreement": round(v["self_agree"] / v["pairs"], 3) if v["pairs"] else None}
            for k, v in sorted(out.items())}


def cost_view(bundles: list, days: int = 30) -> dict:
    """Live $ per role (from captured call records) + monthly projection; local backends are $0."""
    by_role = defaultdict(float)
    n_runs = len({b.get("stamp") for b in bundles})
    for b in bundles:
        for c in b.get("calls") or []:
            by_role[c.get("role")] += float((c.get("result") or {}).get("cost_usd") or 0.0)
    per_day = {r: round(v / max(days, 1), 4) for r, v in by_role.items()}
    return {"window_days": days, "runs": n_runs,
            "live_usd_by_role": {r: round(v, 4) for r, v in sorted(by_role.items())},
            "projected_monthly_usd_by_role": {r: round(v * 30, 2) for r, v in per_day.items()},
            "local_usd": 0.0}


def verdict_for_cell(cell: dict, prior: dict | None, *, bar: float = 0.50, min_adjudicated: int = 15) -> dict:
    """The shared rule on a cell's `full` numbers, with the sufficiency and coverage preconditions
    printed rather than fed to the streak."""
    full = cell["full"]
    cur = {"adjudicated": full["adjudicated"], "precision": full["precision"],
           "pending": len(full["pending_disagreements"])}
    sufficient = (full["adjudicated"] >= min_adjudicated and full["n_calls"] >= 5 and full["n_cards"] >= 2)
    v = evalrule.verdict(cell["role"], cur, prior, bar=bar, min_adjudicated=min_adjudicated,
                         bar_label=f"bar {bar} (parity)")
    if v["status"] != "ACCUMULATE" and not sufficient:
        v = {"status": "ACCUMULATE", "note": f"sufficiency not met (need >= {min_adjudicated} adjudicated, "
                                              f">= 5 calls, >= 2 cards; have {full['adjudicated']}/"
                                              f"{full['n_calls']}/{full['n_cards']})", "no_improve_streak": 0}
    v["coverage_ok"] = (full["coverage"] or 0) >= 0.95
    v["reliability_ok"] = ((full["parse_ok"] or 0) >= 0.98 and (full["refusal_rate"] or 0) <= 0.01)
    if v["status"] == "ELIGIBLE":
        v["note"] += " Non-inferior and sustained; no production switch exists."
    return v


def expected_capture_day(now: datetime) -> date:
    """The last day the monitor should have captured on: the latest weekday not in
    config.MONITOR_SKIP_WEEKDAYS, counting today only once its 4 AM capture has had time to land
    (06:00 PT). At 23:00 on a Sunday that is Saturday; at 00:22 on a Friday it is Thursday."""
    d = now.date() if now.hour >= 6 else now.date() - timedelta(days=1)
    while d.weekday() in config.MONITOR_SKIP_WEEKDAYS:
        d -= timedelta(days=1)
    return d


def stale_capture(newest: str | None, now: datetime) -> str | None:
    """One line when the newest bundle predates the expected capture day, else None. The one freshness
    rule for the replay lane (its log line) and the lanes canary (its finding), 2026-10-29. Bundle stamps
    are UTC (monitor_20261024T110142 landed 04:01 PDT; a signal-dispatched check at 17:17 PDT on 10/28
    landed as monitor_20261029T001811), so the comparison is on the local date."""
    if not newest:
        return "no capture bundle at all"
    try:
        landed = datetime.strptime(newest, "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc).astimezone().date()
    except ValueError:
        return f"unreadable bundle stamp {newest}"
    want = expected_capture_day(now)
    if landed < want:
        return f"newest capture landed {landed:%a %m/%d}, the last monitor day was {want:%a %m/%d}"
    return None
