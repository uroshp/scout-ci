"""Shadow-eval CHALLENGER for v3.5 (docs/vnext-roadmap.md §v3.5, decision-log §11).

The champion is the deterministic code grader (grounding) + the verifier's cut log — captured by
scout/shadow.py to shadow/<slug>/*.json. This module runs the CHALLENGER: a tools-off model that
INDEPENDENTLY re-judges each captured claim (kept or cut) keep-or-cut, over the claim's CAPTURED
EVIDENCE only (no re-research), so we can mine DISAGREEMENTS with the code grader:

  - champion CUT  + challenger KEEP  -> recovery candidate  (model would keep what code cut)
  - champion KEPT + challenger CUT   -> slop candidate      (model would cut what code kept)

Disagreements are the unit of study; a human later adjudicates each (was the challenger right?).
NON-DISRUPTION: read-only over already-captured data, no card is ever touched, the whole pass is a
separate offline step (scripts/run_challenger.py / shadow-eval.yml).

MODEL = config.CHALLENGER_MODEL (Sonnet, NOT Haiku — decision-log §11). The challenger judges over
the captured source excerpt, the reference-based regime where agreement with ground truth is highest.

Two agreement numbers (don't conflate):
  - kappa_champion_vs_challenger: computed HERE, free, no human. "How aligned is the model judge with
    the code floor." A sanity/aggregate number, NOT the promotion metric.
  - kappa_challenger_vs_human: the PROMOTION metric (lab practice, target ~0.6+). Needs a human to
    adjudicate the disagreements first (shadow_eval/challenger_labels.jsonl); scaffolded below,
    populated once labels exist. TODO until adjudication is done.
"""
import asyncio
import hashlib
import json
import re
import sys
from datetime import datetime

from claude_agent_sdk import ClaudeAgentOptions

from scout import config, modelwatch, selfserve
from scout.generate import _drive, _extract_json
from scout import judgment

SCHEMA_VERSION = 1
SHADOW_EVAL_DIR = "shadow_eval"
LABELS_PATH = "shadow_eval/challenger_labels.jsonl"   # human adjudication of disagreements (delta_id -> agree|disagree)

_CHALLENGER_SYSTEM = (
    judgment.get("challenger._CHALLENGER_SYSTEM")
)

# Neutral variant — used by the prompt-bias A/B (decision-log §11). Same task, but NOT adversarial,
# and it explicitly tells the judge that the supplied excerpt may be only ONE of several supporting
# snippets, so it should not cut merely because the excerpt is partial. If the slop count collapses
# under this prompt, the adversarial framing + single-excerpt capture were driving the disagreements.
_CHALLENGER_SYSTEM_NEUTRAL = (
    judgment.get("challenger._CHALLENGER_SYSTEM_NEUTRAL")
)
_SYSTEMS = {"adversarial": _CHALLENGER_SYSTEM, "neutral": _CHALLENGER_SYSTEM_NEUTRAL}


def _items(record: dict) -> tuple[list, dict]:
    """Build (model_items, champion_by_id) from a captured champion record. model_items is what the
    challenger sees (NO champion label — judge fresh); champion_by_id maps item_id -> 'keep'|'cut'.
    Kept claims carry their real id + evidence excerpt; cut entries get a synthetic id and their
    recorded cut reason as a neutral note (the only evidence captured for a cut)."""
    model_items, champion = [], {}
    for i, c in enumerate(record.get("kept") or []):
        if not isinstance(c, dict):
            continue
        # SCOPE (decision-log §11): the challenger judges EXCERPT-groundedness. A kept claim with no
        # evidence excerpt is an interpretation (objection/play) grounded structurally via its parent
        # facts, not via an excerpt — out of this judge's scope (it belongs to the AUTHORSHIP track).
        # Judging it against a blank excerpt produced ~all the false "slop" cuts (the 7 of 9 Uroš ruled
        # over-cut). Skip it; only excerpt-bearing claims (facts — including a MIS-grounded fact we DO
        # want caught) are judged here.
        parent = c.get("parent") if isinstance(c.get("parent"), dict) else None
        if not str(c.get("evidence_excerpt") or "").strip() and not parent:
            continue
        item_id = c.get("id") or f"keep:{i}"
        champion[item_id] = "keep"
        if parent:
            # DERIVED item (2026-09-28): the evidence is the PARENT FACT + its excerpt; the question is
            # whether the interpretation is supported by that fact (no numbers/entities beyond it).
            model_items.append({
                "item_id": item_id,
                "claim": c.get("claim"),
                "evidence_mode": "parent_fact",
                "supporting_fact": parent.get("claim"),
                "evidence": parent.get("evidence_excerpt"),
                "source_url": parent.get("source_url"),
                "source_tier": parent.get("source_tier"),
            })
            continue
        model_items.append({
            "item_id": item_id,
            "claim": c.get("claim"),
            "evidence_mode": "own_excerpt",
            "evidence": c.get("evidence_excerpt"),
            "source_url": c.get("source_url"),
            "source_tier": c.get("source_tier"),
        })
    for j, e in enumerate(record.get("cut") or []):
        if not isinstance(e, dict):
            continue
        item_id = f"cut:{j}"
        champion[item_id] = "cut"
        model_items.append({
            "item_id": item_id,
            "claim": e.get("claim"),
            "evidence": None,                       # a cut claim had no surviving grounded excerpt
            "note": e.get("reason"),                # the recorded reason, framed neutrally below
        })
    return model_items, champion


_SIG_TOKEN = re.compile(r"[A-Z][A-Za-z0-9.\-]{2,}|[A-Za-z]*\d[\w.\-]*")
_SIG_NUM = re.compile(r"\$?\d[\d,]*(?:\.\d+)?%?")
_SIG_STOP = {"the", "this", "that", "with", "from", "its", "their", "and", "but", "for", "not", "now", "new",
             "after", "before", "what", "when", "where", "which", "who", "why", "how", "ask", "soundbite",
             "so", "what:", "openai", "anthropic"}


def _signals(text) -> set:
    """The numbers and proper names in a text: what a grounding judge has to find a licence for."""
    t = str(text or "")
    out = {m.lower().strip(".,:;") for m in _SIG_TOKEN.findall(t)} | {m.lower() for m in _SIG_NUM.findall(t)}
    return {x for x in out if x and x not in _SIG_STOP}


def _relevant_facts(card_facts: list, model_items: list, cap: int = 40) -> list:
    """The card facts a derived item may draw on (2026-10-19): the ones that share a number or a name
    with any derived item's text, capped; all of them (capped) when that filter would leave fewer
    than three. [] when nothing is derived or no facts are known. Pure function."""
    derived = [i for i in model_items or [] if i.get("evidence_mode") == "parent_fact"]
    if not card_facts or not derived:
        return []
    want = set()
    for i in derived:
        want |= _signals(i.get("claim"))
    hits = [f for f in card_facts if isinstance(f, dict)
            and ((_signals(f.get("claim")) | _signals(f.get("evidence_excerpt"))) & want)]
    if len(hits) < 3:
        hits = [f for f in card_facts if isinstance(f, dict)]
    return hits[:cap]


async def _run_challenger(slug: str, model_items: list, system: str = _CHALLENGER_SYSTEM,
                          card_facts: list | None = None) -> dict:
    user = (
        f"Card: {slug}. Judge each of the following {len(model_items)} claims keep-or-cut on "
        "groundedness, independently.\n\n" + json.dumps(model_items, ensure_ascii=False, indent=2)
    )
    if card_facts:
        # the card's other sourced facts: the instructions say how a supporting_fact item may use them
        user += ("\n\nCARD FACTS (the sourced facts on this card at the time, each with its own excerpt "
                 "and source):\n\n" + json.dumps(card_facts, ensure_ascii=False, indent=2))
    options = ClaudeAgentOptions(
        model=config.CHALLENGER_MODEL,                # Sonnet — decision-log §11
        system_prompt=system,
        mcp_servers={},
        allowed_tools=[],                             # TOOLS-OFF: judge only the captured evidence
        disallowed_tools=["WebSearch", "WebFetch"],
        permission_mode="bypassPermissions",
        max_turns=config.CHALLENGER_MAX_TURNS,
        max_budget_usd=config.CHALLENGER_MAX_BUDGET_USD,
    )
    return await _drive(user, options, "challenger")


def judge_record(record: dict, variant: str = "neutral") -> dict:
    """Run the challenger over one captured champion record. Returns
    {verdicts: {item_id: {verdict, reason, confidence}}, cost_usd, model}. Never raises into the
    caller — a parse failure yields empty verdicts (the run still cost money; cost is reported).
    `variant` selects the system prompt ('adversarial' default, or 'neutral' for the prompt-bias A/B)."""
    model_items, _ = _items(record)
    if not model_items:
        return {"verdicts": {}, "cost_usd": 0.0, "model": config.CHALLENGER_MODEL}
    facts = record.get("card_facts")
    if not facts and any(i.get("evidence_mode") == "parent_fact" for i in model_items):
        # a record captured before 2026-10-19 carries no facts: read the card as it is now
        try:
            from scout import shadow, store
            facts = shadow.card_facts(store.load_claims(record.get("slug")))
        except Exception as e:
            print(f"[challenger] card facts unavailable ({type(e).__name__}: {e})", file=sys.stderr)
            facts = None
    res = asyncio.run(_run_challenger(record.get("slug", "?"), model_items,
                                      _SYSTEMS.get(variant, _CHALLENGER_SYSTEM),
                                      card_facts=_relevant_facts(facts or [], model_items)))
    verdicts = {}
    try:
        for v in _extract_json(res["text"]).get("verdicts", []) or []:
            iid = v.get("item_id")
            verd = str(v.get("verdict", "")).strip().lower()
            if iid and verd in ("keep", "cut"):
                verdicts[iid] = {"verdict": verd, "reason": v.get("reason"),
                                 "confidence": v.get("confidence")}
    except Exception as e:
        print(f"[challenger] verdict parse failed ({type(e).__name__}: {e})", file=sys.stderr)
    return {"verdicts": verdicts, "cost_usd": res.get("cost_usd"), "model": config.CHALLENGER_MODEL}


def cohens_kappa(rater_a: list, rater_b: list) -> float | None:
    """Cohen's kappa for two raters over paired categorical labels. Model-free, pure, testable.
    None when undefined (no items, or expected agreement == 1 i.e. a rater used a single class)."""
    n = len(rater_a)
    if n == 0 or n != len(rater_b):
        return None
    po = sum(1 for x, y in zip(rater_a, rater_b) if x == y) / n
    labels = set(rater_a) | set(rater_b)
    pe = sum((rater_a.count(l) / n) * (rater_b.count(l) / n) for l in labels)
    if pe >= 1.0:
        return None
    return (po - pe) / (1.0 - pe)


def _delta_id(slug: str, run_ts, item_id: str) -> str:
    """Stable id for one champion-vs-challenger disagreement (the human-label key)."""
    return "x_" + hashlib.sha256(f"{slug}|{run_ts}|{item_id}".encode("utf-8")).hexdigest()[:12]


def compare(record: dict, judged: dict) -> dict:
    """Compare the challenger's verdicts to the champion's keep/cut for one record. Classifies each
    item agree/disagree (+ direction) and computes the champion-vs-challenger Cohen's kappa over the
    items the challenger actually judged."""
    _, champion = _items(record)
    verdicts = judged.get("verdicts", {})
    slug, run_ts = record.get("slug"), record.get("run_ts")
    items, ca, cb = [], [], []
    by_id = {c.get("id"): c for c in (record.get("kept") or []) if isinstance(c, dict)}
    mode_by_id = {m["item_id"]: m.get("evidence_mode") for m in _items(record)[0]}
    cut_by_idx = {f"cut:{j}": e for j, e in enumerate(record.get("cut") or []) if isinstance(e, dict)}
    for item_id, champ in champion.items():
        v = verdicts.get(item_id)
        if not v:
            items.append({"item_id": item_id, "champion": champ, "challenger": None,
                          "status": "abstain", "evidence_mode": mode_by_id.get(item_id)})
            continue
        chal = v["verdict"]
        ca.append(champ); cb.append(chal)
        if chal == champ:
            items.append({"item_id": item_id, "champion": champ, "challenger": chal,
                          "status": "agree", "evidence_mode": mode_by_id.get(item_id)})
            continue
        direction = "recovery_candidate" if (champ == "cut" and chal == "keep") else "slop_candidate"
        src = by_id.get(item_id) or cut_by_idx.get(item_id) or {}
        items.append({
            "delta_id": _delta_id(slug, run_ts, item_id),
            "item_id": item_id, "champion": champ, "challenger": chal, "status": "disagree",
            "direction": direction, "evidence_mode": mode_by_id.get(item_id),
            "claim": src.get("claim"),
            "challenger_reason": v.get("reason"), "challenger_confidence": v.get("confidence"),
        })
    disagreements = [x for x in items if x["status"] == "disagree"]
    return {
        "slug": slug, "run_ts": run_ts, "source": record.get("source"),
        "items": items,
        "summary": {
            "judged": len(ca), "abstain": sum(1 for x in items if x["status"] == "abstain"),
            "agree": sum(1 for x in items if x["status"] == "agree"),
            "disagree": len(disagreements),
            "recovery_candidates": sum(1 for x in disagreements if x["direction"] == "recovery_candidate"),
            "slop_candidates": sum(1 for x in disagreements if x["direction"] == "slop_candidate"),
            "agreement_rate": (round(sum(1 for x in items if x["status"] == "agree") / len(ca), 3)
                               if ca else None),
            "kappa_champion_vs_challenger": (round(k, 3) if (k := cohens_kappa(ca, cb)) is not None
                                             else None),
        },
    }


def _content_hash(record: dict) -> str:
    model_items, _ = _items(record)
    blob = json.dumps([(i.get("item_id"), i.get("claim")) for i in model_items],
                      ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(f"{record.get('slug')}|{record.get('run_ts')}|{blob}".encode()).hexdigest()[:12]


def result_record(record: dict, judged: dict, comparison: dict) -> dict:
    """The persisted challenger result for one champion record (idempotency-keyed by content hash)."""
    return {
        "schema_version": SCHEMA_VERSION,
        "slug": record.get("slug"), "run_ts": record.get("run_ts"),
        "champion_source": record.get("source"),
        "challenger_model": judged.get("model"),
        "content_hash": _content_hash(record),
        "judged_at": datetime.now().isoformat(timespec="seconds"),
        "cost_usd": judged.get("cost_usd"),
        "summary": comparison["summary"],
        "items": comparison["items"],
    }


def persist(result: dict) -> str:
    """Write a challenger result to shadow_eval/<slug>/<content_hash>.json (idempotent — re-judging
    the same champion record overwrites the same file). Returns the path."""
    path = f"{SHADOW_EVAL_DIR}/{result['slug']}/{result['content_hash']}.json"
    selfserve.write_data(path, json.dumps(result, indent=2, ensure_ascii=False),
                         f"shadow-eval: challenger {result['slug']} {result['content_hash']}")
    return path


def already_judged(slug: str, content_hash: str) -> bool:
    """True if this exact champion record already has a challenger result (so the Action skips it)."""
    return bool(selfserve.read_data(f"{SHADOW_EVAL_DIR}/{slug}/{content_hash}.json"))


# --- aggregate scorecard ------------------------------------------------------
def load_labels() -> dict:
    """delta_id -> human verdict ('agree' the challenger was right | 'disagree' it was wrong).
    Empty until a human adjudicates the disagreements (see scout.adjudicate for the analog)."""
    raw = selfserve.read_data(LABELS_PATH)
    out = {}
    for line in (raw or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
            out[d["delta_id"]] = d["human_verdict"]
        except (json.JSONDecodeError, KeyError):
            continue
    return out



# DERIVED-CAPTURE FIX (2026-09-28): results judged before this stamp were produced under the old
# capture (interpretations shown with no evidence -> the June over-cuts, then skipped). The
# scoreboard keeps every label but reports the two periods separately rather than resetting.
DERIVED_FIX_STAMP = "2026-09-28T00:00:00"
# Named periods (2026-11-02; the 10/19 brief asked for a list, not one stamp): a row belongs to the
# last period whose start is at or before its judged_at. pre_fix / post_fix stay as the two legacy
# slices the check-in prints; `periods` carries every boundary and `current` names the live one.
PERIODS = [
    ("pre_fix", ""),                                    # old capture: interpretations judged blind
    ("post_fix", DERIVED_FIX_STAMP),                    # derived capture with the parent fact
    ("card_facts", "2026-10-19T19:30:00"),              # pack 883a36c25267c7a6: CARD FACTS handed to the challenger
    ("sonnet_5_5", "2026-11-03T00:00:00"),              # challenger model claude-sonnet-4-6 -> claude-sonnet-5-5
    ("sonnet_5_6", "2026-12-25T00:00:00"),              # challenger model claude-sonnet-5-5 -> claude-sonnet-5-6
]
# Every later Sonnet move opens its own period at the moment it was made (2026-12-26: the model watch
# moves the model by itself and records the move in models_pinned.HISTORY).
PERIODS = modelwatch.periods_with_moves(PERIODS)


def period_of(judged_at: str | None) -> str:
    name = PERIODS[0][0]
    for n, start in PERIODS:
        if (judged_at or "") >= start:
            name = n
    return name


def _slice(disagreements: list, labels: dict) -> dict:
    adj = [d for d in disagreements if d.get("delta_id") in labels]
    right = sum(1 for d in adj if labels[d["delta_id"]] == "agree")
    return {"disagreements": len(disagreements), "adjudicated": len(adj), "challenger_right": right,
            "challenger_wrong": len(adj) - right,
            "precision": round(right / len(adj), 3) if adj else None}


def scorecard_slices(results: list) -> dict:
    """Disagreement precision by PERIOD (pre/post the derived-capture fix, keyed on judged_at) and by
    EVIDENCE MODE (own_excerpt = a fact judged on its excerpt; parent_fact = an interpretation judged
    on its parent fact; legacy = items judged before modes were recorded)."""
    labels = load_labels()
    rows = []
    for r in results:
        for it in r.get("items", []):
            if it["status"] == "disagree":
                rows.append({**it, "judged_at": r.get("judged_at") or "", "challenger_model": r.get("challenger_model")})
    pre = [d for d in rows if d["judged_at"] < DERIVED_FIX_STAMP]
    post = [d for d in rows if d["judged_at"] >= DERIVED_FIX_STAMP]
    modes = {}
    for m in sorted({d.get("evidence_mode") or "legacy" for d in rows}):
        modes[m] = _slice([d for d in rows if (d.get("evidence_mode") or "legacy") == m], labels)
    named = {n: _slice([d for d in rows if period_of(d["judged_at"]) == n], labels) for n, _ in PERIODS}
    return {"fix_stamp": DERIVED_FIX_STAMP,
            "period": {"pre_fix": _slice(pre, labels), "post_fix": _slice(post, labels)},
            "periods": named, "current": PERIODS[-1][0],
            "by_model": {m: _slice([d for d in rows if (d.get("challenger_model") or "?") == m], labels)
                         for m in sorted({d.get("challenger_model") or "?" for d in rows})},
            "by_evidence_mode": modes}


def scorecard(results: list) -> dict:
    """Aggregate across challenger result records. The champion-vs-challenger kappa is recomputed on
    the POOLED item labels (not averaged per card). The challenger-vs-human kappa is computed only
    over disagreements a human has labeled (empty until adjudication happens)."""
    ca, cb, disagreements = [], [], []
    cost = 0.0
    for r in results:
        cost += r.get("cost_usd") or 0.0
        for it in r.get("items", []):
            if it["status"] in ("agree", "disagree") and it.get("challenger"):
                ca.append(it["champion"]); cb.append(it["challenger"])
            if it["status"] == "disagree":
                # stamp the parent record's slug/run_ts onto the flat disagreement (items don't carry them)
                disagreements.append({**it, "slug": r.get("slug"), "run_ts": r.get("run_ts")})
    labels = load_labels()
    # Promotion metric: was the challenger right on the disagreements the human adjudicated?
    adjudicated = [d for d in disagreements if d.get("delta_id") in labels]
    judged_right = sum(1 for d in adjudicated if labels[d["delta_id"]] == "agree")
    # challenger-vs-human over adjudicated deltas: human 'agree' => challenger's label was correct
    human_truth = ["keep" if (d["challenger"] == "keep") == (labels[d["delta_id"]] == "agree")
                   else "cut" for d in adjudicated]
    chal_on_adj = [d["challenger"] for d in adjudicated]
    return {
        "records": len(results),
        "items_judged": len(ca),
        "agree": sum(1 for x, y in zip(ca, cb) if x == y),
        "disagreements": len(disagreements),
        "recovery_candidates": sum(1 for d in disagreements if d["direction"] == "recovery_candidate"),
        "slop_candidates": sum(1 for d in disagreements if d["direction"] == "slop_candidate"),
        "agreement_rate": round(sum(1 for x, y in zip(ca, cb) if x == y) / len(ca), 3) if ca else None,
        "kappa_champion_vs_challenger": (round(k, 3) if (k := cohens_kappa(ca, cb)) is not None else None),
        "cost_usd": round(cost, 4),
        "adjudication": {
            "disagreements": len(disagreements),
            "adjudicated": len(adjudicated),
            "challenger_right": judged_right,
            "challenger_wrong": len(adjudicated) - judged_right,
            # PROMOTION metric — needs human labels; None until any disagreement is adjudicated.
            "kappa_challenger_vs_human": (round(k2, 3)
                                          if (k2 := cohens_kappa(chal_on_adj, human_truth)) is not None
                                          else None),
        },
        "pending_disagreements": [d for d in disagreements if d.get("delta_id") not in labels],
        "slices": scorecard_slices(results),
    }
