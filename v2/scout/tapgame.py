"""The tap game: Uroš's check on the arbiter (designed 2026-10-19, built 2026-12-21).

The arbiter rules on every disagreement between the live judge and the on-device models, and a
ruling nobody reads is one model grading another. Twice a month five rulings go to Uroš in Slack,
one at a time: the edit, the facts, three buttons. He calls it before he sees the arbiter's call.
A tap is two things: a check on the arbiter and a human label for the on-device lane.

Two halves, joined by plain files in one folder on the mini (TAP_DIR):

  this module (store access, runs at the end of the nightly arbiter step)
    deal()     picks the sitting and writes deal-<period>.json: what the card shows and, apart
               from it, what the reveal shows
    collect()  turns answered taps into labels through arbiter.ratify (the same path as the
               label tool) and never ratifies a ruling twice
  slackbot/taps.py (no store access: it reads the deal, posts the cards, appends answers.jsonl)

The sample is seeded by the period, so a re-run deals the same five. Half the rulings in a month
went against Scout's own judge and half did not; within each half the picks spread across the
on-device models; rulings from the last month come first, so the taps follow the models running
now. No model call anywhere. Lever: a file named `off` in TAP_DIR stops dealing and posting.
"""
from __future__ import annotations

import json
import os
import random
import re
import tempfile
from collections import Counter
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

PT = ZoneInfo("America/Los_Angeles")
PER_DEAL = 5
RECENT_DAYS = 31
CALLS = ("confirm", "reject")
NAMES = {"live_judge": "Scout's judge", "anthropic": "Anthropic re-run", "ollama": "Magistral",
         "ollama_nemotron": "Nemotron Nano 4B", "ollama_nano30b": "Nemotron Nano 30B",
         "ollama_ministral": "Ministral", "ollama_gemma4": "Gemma", "ollama_gptoss": "gpt-oss",
         "ollama_bolt": "Nemotron Bolt", "ollama_lightning": "Nemotron Lightning"}
OPERATIONS = {"add": "an addition", "revise": "a revision", "retire": "a removal"}


def tap_dir() -> str:
    return os.path.expanduser(os.environ.get("SCOUT_TAP_DIR", "~/scout-slack/taps"))


def is_off() -> bool:
    return os.path.exists(os.path.join(tap_dir(), "off"))


def period(now: datetime) -> str:
    """The check-in a day belongs to: the 1st or the 15th on or before it."""
    return f"{now:%Y-%m}-{'15' if now.day >= 15 else '01'}"


# --- files --------------------------------------------------------------------------------------
def _write(path: str, obj) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tap-")
    with os.fdopen(fd, "w") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def _read(path: str, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def deals() -> list[dict]:
    d = tap_dir()
    try:
        names = sorted(n for n in os.listdir(d) if n.startswith("deal-") and n.endswith(".json"))
    except OSError:
        return []
    return [x for x in (_read(os.path.join(d, n), None) for n in names) if isinstance(x, dict)]


def answers() -> list[dict]:
    """Every tap the bot recorded, oldest first; the first answer to a card is the one that counts."""
    out, seen = [], set()
    try:
        with open(os.path.join(tap_dir(), "answers.jsonl")) as f:
            for line in f:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict) and row.get("id") and row["id"] not in seen:
                    seen.add(row["id"]); out.append(row)
    except OSError:
        pass
    return out


def open_cards() -> list[dict]:
    """Cards dealt and not yet answered, across every deal."""
    done = {a["id"] for a in answers()}
    return [c for d in deals() for c in d.get("cards") or [] if c.get("id") not in done]


# --- the sample ---------------------------------------------------------------------------------
def against_judge(rec: dict) -> bool:
    """The arbiter graded Scout's own judge wrong on this decision."""
    g = (rec.get("grades") or {}).get("live_judge")
    return bool(g) and g.get("right") is False


def eligible(rec: dict) -> bool:
    """A ruling Uroš can call from the card alone: unread, with a verdict, the edit and its facts."""
    c = rec.get("content") or {}
    op = c.get("op") or {}
    return ((rec.get("review") or {}).get("status") == "pending" and rec.get("verdict") in CALLS
            and bool(op.get("claim") or c.get("current")) and bool(c.get("facts")) and bool(rec.get("delta_id")))


def _when(rec: dict) -> datetime | None:
    try:
        return datetime.fromisoformat(str(rec.get("arbitrated_at")))
    except ValueError:
        return None


def _arms(rec: dict) -> set:
    return {a.get("who") for a in rec.get("arms") or [] if a.get("who") and a.get("who") != "live_judge"}


def _spread(pool: list[dict], n: int, covered: set) -> list[dict]:
    """n picks in the pool's order, each time preferring a ruling that brings a model not yet seen."""
    left, out = list(pool), []
    while left and len(out) < n:
        pick = next((r for r in left if _arms(r) - covered), left[0])
        left.remove(pick); out.append(pick); covered |= _arms(pick)
    return out


def sample(records: list[dict], seed: str, seen: set, now: datetime, n: int = PER_DEAL) -> list[dict]:
    pool = sorted((r for r in records if eligible(r) and r["delta_id"] not in seen), key=lambda r: r["delta_id"])
    cut = now.replace(tzinfo=None) - timedelta(days=RECENT_DAYS)
    recent = [r for r in pool if (_when(r) or datetime.min) >= cut]
    if len(recent) >= n:
        pool = recent
    random.Random(seed).shuffle(pool)
    a = [r for r in pool if against_judge(r)]
    b = [r for r in pool if not against_judge(r)]
    want_a = (n + 1) // 2 if seed.endswith("-01") else n // 2       # 3 and 2, then 2 and 3: five each a month
    covered: set = set()
    picks = _spread(a, want_a, covered)
    picks += _spread(b, n - len(picks), covered)
    if len(picks) < n:                                              # one half ran short: the other fills
        rest = [r for r in a if r not in picks]
        picks += _spread(rest, n - len(picks), covered)
    random.Random(seed + ":order").shuffle(picks)                   # the order must not give the half away
    return picks


# --- the card -----------------------------------------------------------------------------------
def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text or "") if s.strip()]


def _norm(s: str) -> str:
    return re.sub(r"[\s*_]+", " ", s).strip().lower()


def changed(new: str, old: str) -> tuple[list[str], list[str]]:
    """(sentences the edit adds, sentences it drops). Both empty when either text is missing."""
    if not new or not old:
        return [], []
    n, o = _sentences(new), _sentences(old)
    was, now = {_norm(s) for s in o}, {_norm(s) for s in n}
    return [s for s in n if _norm(s) not in was], [s for s in o if _norm(s) not in now]


def _names(whos) -> str:
    return ", ".join(NAMES.get(w, w) for w in whos)


def _card_name(slug: str, meta: dict | None) -> str:
    if meta and meta.get("my_company") and meta.get("competitor"):
        return f"{meta['my_company']} vs {meta['competitor']}"
    parts = (slug or "").split("__")                                # ours__vs__theirs__focus
    return " vs ".join(x.replace("-", " ").title() for x in (parts[0], parts[2])) if len(parts) >= 3 else (slug or "a card")


def _attempt_date(run_ts) -> str:
    """The morning the edit was first proposed, in Pacific time (run stamps are UTC)."""
    try:
        t = datetime.fromisoformat(str(run_ts)).replace(tzinfo=timezone.utc).astimezone(PT)
        return f"{t:%b} {t.day}"
    except ValueError:
        return ""


def _day(stamp) -> str:
    """'2026-12-17' or a full stamp as 'Dec 17'; anything else as it came."""
    try:
        t = datetime.fromisoformat(str(stamp)[:10])
        return f"{t:%b} {t.day}"
    except ValueError:
        return str(stamp or "")


def card(rec: dict, n: int, of: int, *, meta: dict | None = None, claims: list | None = None,
         all_facts: list | None = None) -> dict:
    """One card. `show` is what Uroš sees before he taps; `reveal` stays in the file until he has.
    The card carries the fact the edit cites and the ones the ruling turned on (what the record
    keeps); `more_facts` are the rest of what the judge had, shown on request (a median of eight
    facts a decision is too long for a tap, measured 2026-12-21)."""
    c = rec.get("content") or {}
    op = c.get("op") or {}
    edit, before = (op.get("claim") or "").strip(), (c.get("current") or "").strip()
    adds, drops = changed(edit, before)
    where = [_card_name(rec.get("slug") or "", meta), (op.get("section") or "").replace("_", " ")]
    if op.get("zone"):
        where.append(op["zone"].replace("_", " "))
    where.append(OPERATIONS.get(op.get("operation"), op.get("operation") or "an edit"))
    grades = rec.get("grades") or {}
    key = op.get("subject_key")
    now_on_card = next((x for x in claims or [] if x.get("subject_key") == key), None) if key else None
    return {
        "id": rec["delta_id"], "n": n, "of": of,
        "show": {"where": " · ".join(w for w in where if w), "attempt": _attempt_date(rec.get("run_ts")),
                 "operation": op.get("operation"), "edit": edit, "before": before, "adds": adds, "drops": drops,
                 "facts": [f.get("claim") for f in c.get("facts") or [] if f.get("claim")],
                 "more_facts": [f.get("claim") for f in all_facts or [] if isinstance(f, dict) and f.get("claim")
                                and f.get("id") not in {x.get("id") for x in c.get("facts") or []}]},
        "reveal": {"verdict": rec.get("verdict"), "confidence": rec.get("confidence"), "why": rec.get("resolution") or "",
                   "right": _names(sorted(w for w, g in grades.items() if g.get("right"))),
                   "wrong": _names(sorted(w for w, g in grades.items() if not g.get("right"))),
                   "landed": {"text": now_on_card.get("claim"), "updated_on": _day(now_on_card.get("updated_on"))} if now_on_card else None},
    }


# --- deal and collect ---------------------------------------------------------------------------
def _captured_calls() -> dict:
    """call_id -> the captured judge call, for the full fact list. Empty when it cannot be read."""
    try:
        from scout import adjudicate_models
        return adjudicate_models._bundle_index()
    except Exception as e:  # noqa: BLE001
        print(f"[taps] the captured calls could not be read ({type(e).__name__}); cards carry the stored facts only")
        return {}


def deal(now: datetime | None = None, records: list | None = None, calls: dict | None = None) -> dict | None:
    """Write this period's sitting, once. None when it is already dealt, a sitting is still waiting
    (never more than five in front of him), the game is off, or nothing is left to check."""
    from scout import arbiter, store
    now = now or datetime.now(PT)
    per = period(now)
    path = os.path.join(tap_dir(), f"deal-{per}.json")
    if is_off() or os.path.exists(path) or open_cards():
        return None
    if records is None:
        records, calls = arbiter.load_records(), (_captured_calls() if calls is None else calls)
    seen = {c.get("id") for d in deals() for c in d.get("cards") or []} | {a["id"] for a in answers()}
    picks = sample(records, per, seen, now)
    if not picks:
        return None
    cards = []
    for i, rec in enumerate(picks):
        slug = rec.get("slug") or ""
        try:
            meta, claims = store.load_meta(slug), store.load_claims(slug)
        except Exception:                                           # a retired card: the tap needs neither
            meta, claims = None, []
        call = (calls or {}).get(rec.get("call_id"))
        every = arbiter.judge_context(call, rec.get("item_id"))["facts"] if call else []
        cards.append(card(rec, i + 1, len(picks), meta=meta, claims=claims, all_facts=every))
    out = {"period": per, "dealt_at": now.isoformat(timespec="seconds"), "cards": cards}
    _write(path, out)
    return out


def collect(records: list | None = None) -> Counter:
    """Answered taps become labels. A confirm or a reject is Uroš's verdict on the edit, written
    through arbiter.ratify: equal to the arbiter's ruling it reads `agreed`, otherwise `overruled`.
    A pass writes nothing. Each answer is handled once (ingested.json), and a ruling the store
    already shows as read is left alone."""
    from scout import arbiter
    out: Counter = Counter()
    done_path = os.path.join(tap_dir(), "ingested.json")
    done = set(_read(done_path, []))
    todo = [a for a in answers() if a["id"] not in done]
    if not todo:
        return out
    by_id = None
    for a in todo:
        if a.get("call") not in CALLS:
            out["passed"] += 1; done.add(a["id"]); continue
        if by_id is None:
            by_id = {r.get("delta_id"): r for r in (arbiter.load_records() if records is None else records)}
        rec = by_id.get(a["id"])
        if not rec:
            out["not_found"] += 1; continue                         # a stale read: tomorrow's run sees it
        if (rec.get("review") or {}).get("status") != "pending":
            out["already_read"] += 1; done.add(a["id"]); continue
        try:
            arbiter.ratify(rec, a["call"], note=f"tap game {a.get('period') or ''}, called blind".strip())
        except SystemExit as e:                                     # the label writer refuses a decision it no longer lists
            out["refused"] += 1; done.add(a["id"])
            print(f"[taps] {a['id']}: label refused ({str(e)[:120]})")
            continue
        out["agreed" if a["call"] == rec.get("verdict") else "overruled"] += 1
        done.add(a["id"])
        _write(done_path, sorted(done))                             # after every write: a crash never repeats a label
    _write(done_path, sorted(done))
    return out


def tally(records: list) -> dict:
    """Uroš's taps against the arbiter, over everything he has read: the last thirty decide the flag
    (more than one disagreement in five means the arbiter needs a look)."""
    read = sorted((r for r in records if (r.get("review") or {}).get("status") in ("agreed", "overruled")),
                  key=lambda r: str((r.get("review") or {}).get("at") or ""))
    last = read[-30:]
    over = sum(1 for r in last if r["review"]["status"] == "overruled")
    return {"read": len(read), "last": len(last), "overruled": over,
            "flag": len(last) >= 30 and over / len(last) > 0.2}


def sync(now: datetime | None = None) -> list[str]:
    """The nightly step: collect, then deal. Returns the lines for the run's log."""
    if is_off():
        return ["[taps] off (the file `off` is in the tap folder)"]
    lines = []
    got = collect()
    if got:
        lines.append("[taps] collected: " + ", ".join(f"{n} {k.replace('_', ' ')}" for k, n in sorted(got.items())))
    d = deal(now)
    if d:
        lines.append(f"[taps] dealt {len(d['cards'])} for {d['period']}")
    waiting = len(open_cards())
    lines.append(f"[taps] {waiting} waiting for a tap" if waiting else "[taps] nothing waiting")
    return lines


def nightly() -> None:
    """What the nightly arbiter step calls last: print sync's lines, and never fail the arbiter."""
    try:
        for line in sync():
            print(line)
    except Exception as e:  # noqa: BLE001
        print(f"[taps] sync failed ({type(e).__name__}: {str(e)[:160]})")
