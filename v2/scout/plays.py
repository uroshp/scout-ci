"""The first screen (2026-12-09): the three most important deal movers, most impactful first.

The question the judge answers for each card, in the owner's words: "What are the most important
deal movers for my rep facing this competitor this morning? Select top 3. Select most impactful and
make it first."

How it got here, all on 12/9: the first screen used to show a separate "angle" claim that moved only
when a contest was won, and the first three plays by stored order, so a new play landed at the bottom
and five of eight angles stood for three months or more. A first fix ranked only the winning plays
and weighed proof before recency: Notion vs Atlassian led with a July play and Teams vs Slack with an
April one. A second fix added a 45-day rule for the lead. Uroš: "hardcoding any number of days
misses the point, the whole point of using ai for this is to make smart judgements". So there is no
rule about days here. The judge is given today's date and every item's dates, and chooses.

What it chooses FROM is everything on the card a rep can open a call with: the battlecard's plays of
every zone (where we win, where they win, contested) and the summary verdicts written for every
buyer. It picks three and orders them; the first leads the briefing.

This module is the pure part: the stored result (meta["play_rank"]), reading it, and validating a
judge's verdict into it. The judge call lives in monitor. No model, no network, no store here.
"""
import hashlib
from datetime import date

WIN_ZONE = "where_we_win"
TOP_N = 3


def _active(c: dict) -> bool:
    return str(c.get("status", "active")) == "active"


def _key(c: dict) -> str:
    return str(c.get("subject_key") or "")


def _hash(c: dict) -> str:
    return hashlib.sha1(str(c.get("claim") or "").encode()).hexdigest()[:10]


def movers_pool(claims: list) -> list:
    """Everything a rep can open a call with: the battlecard's plays of every zone, then the summary
    verdicts written for every buyer (a buyer's own lead belongs to the audience view)."""
    out = [c for c in claims or [] if _active(c) and (c.get("section") == "battlecard"
           or (c.get("section") == "executive_summary" and not c.get("persona")))]
    return sorted(out, key=lambda c: (c.get("section") != "battlecard", c.get("order", 0)))


def wins(claims: list) -> list:
    """The winning plays, in stored order (the audience view and the full brief still list these)."""
    return sorted([c for c in claims or [] if _active(c) and c.get("section") == "battlecard" and c.get("zone") == WIN_ZONE],
                  key=lambda c: c.get("order", 0))


def kind_of(c: dict) -> str:
    """How an item reads on the first screen: a winning 'play', a 'warning' (the competitor's
    strength), or a plain 'angle' (a summary verdict or a contested play)."""
    if c.get("section") == "battlecard" and c.get("zone") == WIN_ZONE:
        return "play"
    if c.get("section") == "battlecard" and c.get("zone") == "where_they_win":
        return "warning"
    return "angle"


def basis(claims: list) -> str:
    """A fingerprint of everything that can be on the first screen, as it stands. It changes when a
    play or a summary verdict is added, rewritten or retired, which makes the card due again."""
    rows = sorted(f"{_key(c)}|{c.get('section')}|{c.get('zone')}|{_hash(c)}" for c in movers_pool(claims))
    return hashlib.sha1("\n".join(rows).encode()).hexdigest()[:16]


def current(meta: dict | None) -> dict | None:
    """The stored result, or None when the card has none (or a malformed one). A result stored by
    the first version (an `order` of winning plays and a `lead`) is still read."""
    r = (meta or {}).get("play_rank")
    if not isinstance(r, dict):
        return None
    ok = lambda v: isinstance(v, list) and bool(v) and all(isinstance(k, str) for k in v)
    return r if (ok(r.get("movers")) or ok(r.get("order"))) else None


def due(meta: dict | None, claims: list, today: str, max_age_days: int) -> str | None:
    """Why this card's first screen needs judging today, or None. A card with nothing to open with
    is never due. Age is a cadence, not a rule about what may lead: with no change on the card the
    judge still looks again after `max_age_days`, because "this morning" moves even when the card
    does not."""
    if not movers_pool(claims):
        return None
    r = current(meta)
    if r is None:
        return "no first screen judged yet"
    if not r.get("movers"):
        return "the first screen was set by the earlier rule (winning plays only)"
    if r.get("basis") != basis(claims):
        return "a play or a summary verdict was added, rewritten or retired"
    try:
        age = (date.fromisoformat(today[:10]) - date.fromisoformat(str(r.get("ranked_on"))[:10])).days
    except ValueError:
        return "the stored result has no usable date"
    if max_age_days and age >= max_age_days:
        return f"last judged {age} days ago"
    return None


def ranked_wins(claims: list, rank: dict | None) -> list:
    """The winning plays in first-screen order: those the result names, in its order, then the rest in
    stored order. No result = stored order, as before."""
    ws = wins(claims)
    if not rank:
        return ws
    pos = {k: i for i, k in enumerate(rank.get("order") or [])}
    return sorted(ws, key=lambda c: (pos.get(_key(c), len(pos)), c.get("order", 0)))


def first_screen(claims: list, rank: dict | None) -> list:
    """[(claim, kind), ...]: the deal movers as the first screen shows them, most impactful first, at
    most TOP_N. Only items still on the card count. When the stored lead has left the card, the next
    one leads. [] without a result (the page then shows the stored order, as before).

    A result stored by the first version carries no `movers`: its lead, then its winning plays."""
    if not rank:
        return []
    by = {_key(c): c for c in movers_pool(claims)}
    out, seen = [], set()
    named = list(rank.get("movers") or [])
    if not named:                                        # the first version's shape
        named = [k for k in (rank.get("lead") or rank.get("warning"),) if k] + list(rank.get("order") or [])
    for k in named:
        c = by.get(k)
        if c is not None and k not in seen:
            seen.add(k)
            out.append((c, kind_of(c)))
    if not out:                                          # everything named has left the card
        out = [(c, "play") for c in wins(claims)]
    return out[:TOP_N]


def lead(claims: list, rank: dict | None) -> tuple[dict | None, str | None]:
    """(the claim that leads the briefing, its kind), or (None, None) without a result."""
    screen = first_screen(claims, rank)
    return screen[0] if screen else (None, None)


def changed_keys(claims: list, rank: dict | None) -> list[str]:
    """The items the last judgment did not see as they are now (new, or rewritten since)."""
    seen = (rank or {}).get("seen") or {}
    return [_key(c) for c in movers_pool(claims) if seen.get(_key(c)) != _hash(c)]


def build(verdict: dict, claims: list, prior: dict | None, today: str, judged_by: str) -> tuple[dict, dict]:
    """Validate a judge's verdict against the card and build the stored result.

    verdict: {"top": [subject_key, ...] most impactful first, "reasons": {subject_key: str}, "rationale": str}
    Only keys that name an item on the card count, each once, at most TOP_N. A verdict naming none
    raises ValueError (the caller keeps the prior result). Code adds nothing to the judge's choice
    and reorders nothing. `order` keeps the winning plays in first-screen order for the views that
    list plays only: the named ones first, then the rest in their prior order.
    Returns (rank, change) where change says what moved on the first screen."""
    by = {_key(c): c for c in movers_pool(claims)}
    movers = []
    for k in verdict.get("top") or []:
        k = str(k)
        if k in by and k not in movers:
            movers.append(k)
    movers = movers[:TOP_N]
    if not movers:
        raise ValueError("the verdict names nothing that is on the card")
    named_wins = [k for k in movers if kind_of(by[k]) == "play"]
    order = named_wins + [_key(c) for c in ranked_wins(claims, prior) if _key(c) not in named_wins]

    prior_screen = [_key(c) for c, _k in first_screen(claims, prior)] if prior else []
    prior_lead = prior_screen[0] if prior_screen else None
    new_lead = movers[0]
    lead_since = (prior or {}).get("lead_since") if (prior and prior_lead == new_lead) else today[:10]
    rank = {
        "movers": movers, "kinds": {k: kind_of(by[k]) for k in movers},
        "lead": new_lead, "lead_kind": kind_of(by[new_lead]), "lead_since": lead_since or today[:10],
        "lead_as_of": str(by[new_lead].get("as_of") or "")[:10] or None,
        "order": order, "ranked_on": today[:10], "basis": basis(claims),
        "seen": {_key(c): _hash(c) for c in movers_pool(claims)},
        "reasons": {str(k): str(v)[:300] for k, v in (verdict.get("reasons") or {}).items() if str(k) in movers},
        "rationale": str(verdict.get("rationale") or "")[:500], "judged_by": judged_by,
    }
    change = {
        "first": prior is None,
        "lead_changed": prior_lead != new_lead if prior else True,
        "old_lead": prior_lead, "new_lead": new_lead, "lead_kind": rank["lead_kind"],
        "entered": [k for k in movers if k not in prior_screen] if prior else list(movers),
        "left": [k for k in prior_screen if k not in movers],
        "top": list(movers),
    }
    return rank, change


def title_of(claims: list, key: str | None) -> str:
    """An item's headline (its leading **bold** phrase), for the step table and the morning report."""
    c = next((c for c in claims or [] if _key(c) == key), None)
    if not c:
        return str(key or "")
    text = str(c.get("claim") or "").strip()
    if text.startswith("**") and "**" in text[2:]:
        return text[2:text.index("**", 2)].strip().rstrip(".:")
    return (text[:80] + "…") if len(text) > 80 else text
