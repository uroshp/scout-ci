"""The play ranking (2026-12-09): which plays lead the first screen.

Until now the first screen showed the first three plays by stored order, so a new play landed at
the bottom and never surfaced, and "Today's angle" was a separate claim that only moved when a
contest was won (five of eight stood for three months or more). Uroš: "the top plays should change
whenever they are significant movers of deals, and the strongest one of the three should be up and
front."

The rule now: the judge ranks a card's plays by how much each moves a deal today, on the morning any
play is added, rewritten or retired (and at least every PLAY_RANK_MAX_AGE_DAYS). The three strongest
are the top plays; the strongest leads the briefing. When the card's most deal-moving point is a
competitor strength the rep must be ready for, that warning leads instead.

This module is the pure part: the stored ranking (meta["play_rank"]), reading it, and validating a
judge's verdict into it. The judge call lives in monitor. No model, no network, no store here.
"""
import hashlib
from datetime import date

WIN_ZONE = "where_we_win"
WARN_ZONES = ("where_they_win", "contested")
TOP_N = 3


def _active(c: dict) -> bool:
    return str(c.get("status", "active")) == "active"


def pool(claims: list) -> list:
    """Every active play on the card, in stored order: the ranking's input."""
    return sorted([c for c in claims or [] if c.get("section") == "battlecard" and _active(c)],
                  key=lambda c: c.get("order", 0))


def wins(claims: list) -> list:
    return [c for c in pool(claims) if c.get("zone") == WIN_ZONE]


def basis(claims: list) -> str:
    """A fingerprint of the plays as they stand. It changes when a play is added, rewritten or
    retired, which is what makes the card due for a new ranking."""
    rows = sorted(f"{c.get('subject_key')}|{c.get('zone')}|{hashlib.sha1(str(c.get('claim') or '').encode()).hexdigest()[:10]}"
                  for c in pool(claims))
    return hashlib.sha1("\n".join(rows).encode()).hexdigest()[:16]


def _key(c: dict) -> str:
    return str(c.get("subject_key") or "")


def current(meta: dict | None) -> dict | None:
    """The stored ranking, or None when the card has none (or a malformed one)."""
    r = (meta or {}).get("play_rank")
    if not isinstance(r, dict) or not isinstance(r.get("order"), list) or not r.get("order"):
        return None
    return r


def due(meta: dict | None, claims: list, today: str, max_age_days: int) -> str | None:
    """Why this card needs a ranking today, or None. A card with no winning play is never due."""
    if not wins(claims):
        return None
    r = current(meta)
    if r is None:
        return "no ranking yet"
    if r.get("basis") != basis(claims):
        return "a play was added, rewritten or retired"
    try:
        age = (date.fromisoformat(today[:10]) - date.fromisoformat(str(r.get("ranked_on"))[:10])).days
    except ValueError:
        return "the ranking has no usable date"
    if max_age_days and age >= max_age_days:
        return f"the ranking is {age} days old"
    return None


def ranked_wins(claims: list, rank: dict | None) -> list:
    """The winning plays, strongest first: the ranked ones in the judge's order, then any play the
    ranking does not name (written since) in stored order. No ranking = stored order, as before."""
    ws = wins(claims)
    if not rank:
        return ws
    pos = {k: i for i, k in enumerate(rank.get("order") or [])}
    return sorted(ws, key=lambda c: (pos.get(_key(c), len(pos)), c.get("order", 0)))


def lead(claims: list, rank: dict | None) -> tuple[dict | None, str | None]:
    """(the claim that leads the briefing, 'warning' | 'play'), or (None, None) without a ranking.
    A named warning leads only while that play is still on the card."""
    if not rank:
        return None, None
    w = rank.get("warning")
    if w:
        hit = next((c for c in pool(claims) if _key(c) == w and c.get("zone") in WARN_ZONES), None)
        if hit:
            return hit, "warning"
    top = ranked_wins(claims, rank)
    return (top[0], "play") if top else (None, None)


def changed_keys(claims: list, rank: dict | None) -> list[str]:
    """The plays the last ranking did not see as they are now (new, or rewritten since)."""
    seen = (rank or {}).get("seen") or {}
    out = []
    for c in pool(claims):
        h = hashlib.sha1(str(c.get("claim") or "").encode()).hexdigest()[:10]
        if seen.get(_key(c)) != h:
            out.append(_key(c))
    return out


def build(verdict: dict, claims: list, prior: dict | None, today: str, judged_by: str) -> tuple[dict, dict]:
    """Validate a judge's verdict against the card and build the stored ranking.

    verdict: {"top": [subject_key, ...] strongest first, "warning": subject_key | null,
              "reasons": {subject_key: str}, "rationale": str}
    Only keys that name a play on the card count. Fewer than one valid winning play raises ValueError
    (the caller keeps the prior ranking). The order is the judge's top plays followed by the rest in
    their prior ranked order, so one verdict never shuffles what it did not judge.
    Returns (rank, change) where change says what moved on the first screen."""
    ws = wins(claims)
    win_keys = [_key(c) for c in ws]
    top = []
    for k in verdict.get("top") or []:
        k = str(k)
        if k in win_keys and k not in top:
            top.append(k)
    if not top:
        raise ValueError("the verdict names no winning play that is on the card")
    rest = [_key(c) for c in ranked_wins(claims, prior) if _key(c) not in top]
    order = top + rest
    warn = verdict.get("warning")
    warn = str(warn) if warn and any(_key(c) == str(warn) and c.get("zone") in WARN_ZONES for c in pool(claims)) else None

    prior_lead_c, prior_kind = lead(claims, prior)
    prior_lead = _key(prior_lead_c) if prior_lead_c else None
    new_lead = warn or order[0]
    lead_since = (prior or {}).get("lead_since") if (prior and prior_lead == new_lead) else today[:10]
    reasons = {str(k): str(v)[:300] for k, v in (verdict.get("reasons") or {}).items()
               if str(k) in order[:TOP_N] or str(k) == warn}
    rank = {
        "order": order, "warning": warn, "lead": new_lead, "lead_kind": "warning" if warn else "play",
        "lead_since": lead_since or today[:10], "ranked_on": today[:10], "basis": basis(claims),
        "seen": {_key(c): hashlib.sha1(str(c.get("claim") or "").encode()).hexdigest()[:10] for c in pool(claims)},
        "reasons": reasons, "rationale": str(verdict.get("rationale") or "")[:500], "judged_by": judged_by,
    }
    prior_top = [_key(c) for c in ranked_wins(claims, prior)[:TOP_N]] if prior else [_key(c) for c in ws[:TOP_N]]
    change = {
        "first": prior is None,
        "lead_changed": prior_lead != new_lead if prior else True,
        "old_lead": prior_lead, "new_lead": new_lead, "lead_kind": rank["lead_kind"],
        "entered": [k for k in order[:TOP_N] if k not in prior_top],
        "left": [k for k in prior_top if k not in order[:TOP_N]],
        "top": order[:TOP_N],
    }
    return rank, change


def title_of(claims: list, key: str | None) -> str:
    """A play's headline (its leading **bold** phrase), for the step table and the morning report."""
    c = next((c for c in claims or [] if _key(c) == key), None)
    if not c:
        return str(key or "")
    text = str(c.get("claim") or "").strip()
    if text.startswith("**") and "**" in text[2:]:
        return text[2:text.index("**", 2)].strip().rstrip(".:")
    return (text[:80] + "…") if len(text) > 80 else text
