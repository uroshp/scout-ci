"""Model watch (Uroš, 2026-12-26): "keep exact names, automatically check for model recency and sdk
recency, update without any gate, notify me when updated, tests only ... the day after, the run
needs to be confirmed as successful with the new models/sdk".

This module is the part with no side effects: what counts as a newer model, which SDK release to
pin, how the pinned files are rewritten, and how a morning run's stored output is read to confirm a
move. scripts/model_watch.py does the fetching, the testing, the push, the deploys and the email.

Rules that hold here:
  - same family only: a newer Opus replaces Opus. Fable and Mythos are never picked.
  - never backwards: a model is newer only when its version number is higher.
  - exact names: the pinned file carries full model ids, never a short name ("opus").
  - a move is confirmed from what the run STORED (the calls, the step table, the audit, the SDK it
    recorded), never from the pins.
"""
from __future__ import annotations

import ast
import glob
import json
import os
import re
from datetime import datetime, timedelta, timezone

from scout import models_pinned

FAMILIES = ("opus", "sonnet", "haiku")
ATTR = {"opus": "OPUS", "sonnet": "SONNET", "haiku": "HAIKU"}
SDK_PACKAGE = "claude-agent-sdk"
# 'claude-opus-5-6', 'claude-opus-6', 'claude-haiku-4-5-20251001'. Anything else (a preview, a
# variant with a suffix, a renamed scheme) does not parse and is never picked.
_ID = re.compile(r"^claude-(opus|sonnet|haiku)-(\d{1,2})(?:-(\d{1,2}))?(?:-(\d{8}))?$")
_PIN = re.compile(rf"^{SDK_PACKAGE}==([0-9][0-9A-Za-z.]*)[ \t]*$", re.M)
STAMP = "%Y%m%dT%H%M%S"                     # the store's run stamp (UTC)
SEARCH_ARGS = {"query", "mode", "allowed_domains", "blocked_domains"}


# --- names ---------------------------------------------------------------------------------------
def parse(model_id: str | None) -> tuple[str, tuple] | None:
    """('opus', (5, 6)) from 'claude-opus-5-6'; None for a name this watch does not read."""
    m = _ID.match(model_id or "")
    if not m:
        return None
    family, major, minor, _date = m.groups()
    return family, (int(major), int(minor or 0))


def label(model_id: str) -> str:
    """'Opus 5.6' from 'claude-opus-5-6'; the id itself when it does not parse."""
    p = parse(model_id)
    if not p:
        return model_id
    family, (major, minor) = p
    return f"{family.capitalize()} {major}.{minor}" if minor else f"{family.capitalize()} {major}"


def period_name(model_id: str) -> str:
    """'sonnet_5_7' from 'claude-sonnet-5-7' (the challenger's period names)."""
    p = parse(model_id)
    if not p:
        return re.sub(r"[^a-z0-9]+", "_", (model_id or "").lower()).strip("_")
    family, (major, minor) = p
    return f"{family}_{major}_{minor}" if minor else f"{family}_{major}"


def periods_with_moves(periods: list, history=None, family: str = "sonnet") -> list:
    """The challenger's named periods plus one for every later move of its family: a move made after
    the last hand-written boundary opens its own period at the moment it was made."""
    history = models_pinned.HISTORY if history is None else history
    out = list(periods)
    for at, fam, _old, new, *_rest in history:
        if fam == family and at > out[-1][1]:
            out.append((period_name(new), at))
    return out


def priced_as(model: str, table: dict, history=None) -> str:
    """The id whose price line stands in for `model`: itself when the table lists it, else the model
    it replaced (and so on back through the moves). A model that just landed has no price line of its
    own; until someone adds one it is priced as its predecessor, which is an assumption."""
    history = models_pinned.HISTORY if history is None else history
    seen = set()
    while model and model not in table and model not in seen:
        seen.add(model)
        model = next((old for _at, _fam, old, new, *_rest in reversed(history) if new == model), None)
    return model or ""


# --- the pinned file and the SDK pin ---------------------------------------------------------------
def read_pinned(text: str) -> dict:
    """The pinned file's facts, read from its text (so the copy on origin/main can be read without
    importing it): {'opus','sonnet','haiku','min_cli','history'}."""
    out = {}
    for node in ast.parse(text).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            out[node.targets[0].id] = ast.literal_eval(node.value)
    return {"opus": out["OPUS"], "sonnet": out["SONNET"], "haiku": out["HAIKU"],
            "min_cli": out["MIN_CLI"], "history": [tuple(h) for h in out["HISTORY"]]}


def render_pinned(text: str, pinned: dict) -> str:
    """The pinned file with its five facts replaced and everything else (the docstring, the comments)
    kept. Raises when a line it must rewrite is not there exactly once."""
    def one(pattern, repl, s):
        new, n = re.subn(pattern, lambda _m: repl, s, flags=re.M | re.S)
        if n != 1:
            raise ValueError(f"models_pinned.py: expected one match for {pattern!r}, found {n}")
        return new
    for family in FAMILIES:
        text = one(rf'^{ATTR[family]} = "[^"\n]*"$', f'{ATTR[family]} = "{pinned[family]}"', text)
    text = one(r'^MIN_CLI = "[^"\n]*"$', f'MIN_CLI = "{pinned["min_cli"]}"', text)
    rows = "".join("    (" + ", ".join(json.dumps(x) for x in h) + "),\n" for h in pinned["history"])
    return one(r"^HISTORY = \[\n.*?^\]$", "HISTORY = [\n" + rows + "]", text)


def pinned_sdk(requirements_text: str) -> str | None:
    m = _PIN.search(requirements_text or "")
    return m.group(1) if m else None


def bump_pin(requirements_text: str, version: str) -> str:
    new, n = _PIN.subn(f"{SDK_PACKAGE}=={version}", requirements_text)
    if n != 1:
        raise ValueError(f"expected one {SDK_PACKAGE} pin, found {n}")
    return new


def _vt(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v or "")[:4]) or (0,)


# --- what is out -----------------------------------------------------------------------------------
def _when(value) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        d = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _retired(m: dict, now: datetime) -> bool:
    """A model Anthropic has marked on its way out: never a target."""
    life = str(m.get("lifecycle") or m.get("status") or "").lower()
    if any(w in life for w in ("deprecat", "retir", "legacy", "preview", "beta")):
        return True
    for k in ("deprecated_at", "retires_at", "retired_at"):
        d = _when(m.get(k)) if m.get(k) else None
        if d and d <= now:
            return True
    return False


def newest_listed(models: list, now: datetime | None = None) -> tuple[dict, list]:
    """(family -> {'id','version','created_at'} for the highest version Anthropic lists, names this
    watch could not read). `models` is the API's list, one dict per model."""
    now = now or datetime.now(timezone.utc)
    best, unread = {}, []
    for m in models or []:
        mid = m.get("id") or ""
        p = parse(mid)
        if not p:
            line = str(m.get("line") or "").lower()
            if line in FAMILIES or any(f"-{f}-" in mid or mid.endswith(f"-{f}") for f in FAMILIES):
                unread.append({"id": mid, "created_at": str(m.get("created_at") or ""), "line": line})
            continue
        if _retired(m, now):
            continue
        family, version = p
        if family not in best or version > best[family]["version"]:
            best[family] = {"id": mid, "version": version, "created_at": str(m.get("created_at") or "")}
    return best, unread


def model_moves(pinned: dict, listed: dict) -> dict:
    """{family: (from, to)} for every family whose listed newest is a higher version than the pin."""
    out = {}
    for family in FAMILIES:
        cur, new = parse(pinned.get(family)), listed.get(family)
        if cur and new and cur[0] == family and new["version"] > cur[1] and new["id"] != pinned[family]:
            out[family] = (pinned[family], new["id"])
    return out


def unread_newer(pinned: dict, models: list, unread: list) -> list:
    """Unread names created after the pinned model of their family: a newer model may be out under a
    name this watch cannot read. Reported once, never acted on."""
    made = {m.get("id"): _when(m.get("created_at")) for m in models or []}
    out = []
    for u in unread:
        family = u["line"] if u["line"] in FAMILIES else next((f for f in FAMILIES if f"-{f}" in u["id"]), None)
        cur, new = made.get(pinned.get(family)), _when(u["created_at"])
        if family and cur and new and new > cur:
            out.append(u["id"])
    return sorted(out)


def sdk_releases(pypi: dict) -> list:
    """[(version, uploaded UTC)] oldest first, final releases only, yanked ones left out."""
    out = []
    for v, files in (pypi.get("releases") or {}).items():
        if not re.fullmatch(r"\d+(\.\d+){1,3}", v) or not files or all(f.get("yanked") for f in files):
            continue
        ups = [d for d in (_when(f.get("upload_time_iso_8601") or f.get("upload_time")) for f in files) if d]
        if ups:
            out.append((v, min(ups)))
    return sorted(out, key=lambda r: _vt(r[0]))


def pick_sdk(releases: list, pinned: str, now: datetime, soak_hours: float = 0) -> str | None:
    """The newest release above the pin that has been out at least `soak_hours`, or None."""
    ok = [v for v, up in releases if _vt(v) > _vt(pinned) and now - up >= timedelta(hours=soak_hours)]
    return ok[-1] if ok else None


def sdk_only_due(last_change: str | None, now: datetime, every_days: float) -> bool:
    """An SDK release with no model move is taken at most every `every_days` (0 = every release)."""
    last = _when(last_change) if last_change else None
    return last is None or now - last >= timedelta(days=every_days)


def plan(pinned: dict, sdk_pin: str, models: list, pypi: dict, now: datetime, *,
         last_sdk_change: str | None = None, every_days: float = 7, soak_hours: float = 24) -> dict:
    """What to move this hour: {'models': {family: (from, to)}, 'sdk': (from, to) | None,
    'unread': [...]}. A model move takes the newest SDK at once (a new model can need it); an SDK
    release by itself waits out the soak and the cadence."""
    listed, unread = newest_listed(models, now)
    moves = model_moves(pinned, listed)
    releases = sdk_releases(pypi)
    if moves:
        new_sdk = pick_sdk(releases, sdk_pin, now, 0)
    else:
        new_sdk = pick_sdk(releases, sdk_pin, now, soak_hours) if sdk_only_due(last_sdk_change, now, every_days) else None
    return {"models": moves, "sdk": (sdk_pin, new_sdk) if new_sdk else None,
            "unread": unread_newer(pinned, models, unread)}


def target_key(p: dict) -> str:
    """One string per distinct target, for the hold list."""
    return json.dumps({"models": {f: to for f, (_old, to) in sorted((p.get("models") or {}).items())},
                       "sdk": (p.get("sdk") or [None, None])[1]}, sort_keys=True)


def apply_to_pinned(pinned: dict, moves: dict, *, at: str, sdk: str, min_cli: str | None) -> dict:
    """The pinned facts after the moves: new ids, the new floor (model moves only), one history row
    per family moved."""
    out = {**pinned, "history": list(pinned["history"])}
    for family, (old, new) in sorted(moves.items()):
        out[family] = new
        out["history"].append((at, family, old, new, sdk, "auto"))
    if moves and min_cli:
        out["min_cli"] = min_cli
    return out


def target(p: dict) -> str:
    """'Opus 5.7 and Sonnet 5.7' (or 'SDK 0.2.210' when no model moves): what a move goes TO."""
    new = [label(to) for _f, (_old, to) in sorted((p.get("models") or {}).items())]
    if not new:
        return f"SDK {p['sdk'][1]}" if p.get("sdk") else ""
    return new[0] if len(new) == 1 else ", ".join(new[:-1]) + " and " + new[-1]


def headline(p: dict) -> str:
    """'Opus 5.6 to Opus 5.7, SDK 0.2.205 to 0.2.210' for subjects, commits and the log."""
    parts = [f"{label(old)} to {label(new)}" for _f, (old, new) in sorted((p.get("models") or {}).items())]
    if p.get("sdk"):
        parts.append(f"SDK {p['sdk'][0]} to {p['sdk'][1]}")
    return ", ".join(parts)


# --- the next morning run, read from what it stored --------------------------------------------------
def _load(path: str):
    with open(path) as f:
        return json.load(f)


def _runs_after(store: str, after_utc: str) -> list:
    """Stamps of the LIVE morning runs stored after the move, oldest first."""
    cut = (_when(after_utc) or datetime.now(timezone.utc)).strftime(STAMP)
    out = []
    for path in sorted(glob.glob(os.path.join(store, "costs", "*.json"))):
        stamp = os.path.basename(path)[:-5]
        if stamp <= cut:
            continue
        try:
            doc = _load(path)
        except Exception:
            continue
        if doc.get("mode") == "live":
            out.append(stamp)
    return out


def _tool_inputs(obj, found: list) -> None:
    if isinstance(obj, dict):
        if obj.get("name") == "WebSearch" and isinstance(obj.get("input"), dict):
            found.append(obj["input"])
        for v in obj.values():
            _tool_inputs(v, found)
    elif isinstance(obj, list):
        for v in obj:
            _tool_inputs(v, found)


def _same_model(served: str, asked: str) -> bool:
    """A served name is the asked model when it is the same id, the id with a suffix, or the same
    family and version written another way."""
    return served == asked or served.startswith(asked) or (parse(served) is not None and parse(served) == parse(asked))


def read_run(store: str, stamp: str) -> dict:
    """One stored run, reduced to what a confirmation needs. No prompt or answer text leaves here."""
    out = {"stamp": stamp, "failed_steps": [], "audit": None, "sdk": None, "cli": None, "calls": 0,
           "asked": {}, "asked_ok": {}, "with_usage": {}, "served_self": {}, "failed_calls": {},
           "search_args": [], "search_modes": {}}
    try:
        doc = _load(os.path.join(store, "costs", f"{stamp}.json"))
    except Exception:
        doc = {}
    for card in doc.get("cards") or []:
        for s in card.get("steps") or []:
            if s.get("status") == "failed":
                out["failed_steps"].append(f"{card.get('slug')}: {s.get('step')}")
    runtime = doc.get("runtime") or {}
    out["sdk"], out["cli"] = runtime.get("sdk"), runtime.get("cli")
    try:
        out["audit"] = _load(os.path.join(store, "lifecycle", f"{stamp}.json")).get("verdict")
    except Exception:
        out["audit"] = None
    searches = []
    for path in sorted(glob.glob(os.path.join(store, "calls", "*", f"monitor_{stamp}_*.json"))):
        try:
            calls = _load(path).get("calls") or []
        except Exception:
            continue
        for c in calls:
            out["calls"] += 1
            model = c.get("model") or "?"
            out["asked"][model] = out["asked"].get(model, 0) + 1
            if c.get("status") == "ok":
                out["asked_ok"][model] = out["asked_ok"].get(model, 0) + 1
            else:
                out["failed_calls"][model] = out["failed_calls"].get(model, 0) + 1
            # model_usage is what the binary says answered. It also lists the binary's own background
            # model (a Haiku it picks itself), so only "did the model I asked for answer" is read.
            usage = (c.get("result") or {}).get("model_usage") or {}
            if usage and c.get("status") == "ok":
                out["with_usage"][model] = out["with_usage"].get(model, 0) + 1
                if any(_same_model(k, model) for k in usage):
                    out["served_self"][model] = out["served_self"].get(model, 0) + 1
            _tool_inputs(c.get("transcript"), searches)
    out["search_args"] = sorted({k for s in searches for k in s})
    for s in searches:
        mode = str(s.get("mode"))
        out["search_modes"][mode] = out["search_modes"].get(mode, 0) + 1
    return out


def judge_run(move: dict, run: dict, before: dict | None = None) -> dict:
    """What one stored run says about a move. {'problems': [reasons to roll back], 'notes': [things
    to read, no roll back], 'seen': {new id: ok calls}, 'unseen': [new ids the run did not call]}."""
    problems, notes, seen, unseen = [], [], {}, []
    if run["failed_steps"]:
        problems.append(f"{len(run['failed_steps'])} step(s) failed ({'; '.join(run['failed_steps'][:4])})")
    if run["audit"] is None:
        problems.append("the run stored no lifecycle audit")
    elif str(run["audit"]).upper() != "GREEN":
        # 4 of the 60 runs before this was built were RED for reasons no model move caused, so a RED
        # audit is reported and never rolls a move back by itself
        notes.append(f"the lifecycle audit is {run['audit']} (the morning email says which rule)")
    if not run["calls"]:
        problems.append("the run stored no model calls")
    for _family, (old, new) in sorted((move.get("models") or {}).items()):
        if run["asked"].get(old):
            problems.append(f"{run['asked'][old]} call(s) still asked for {label(old)}")
        ok, bad = run["asked_ok"].get(new, 0), run["failed_calls"].get(new, 0)
        if ok:
            seen[new] = ok
            if run["with_usage"].get(new) and not run["served_self"].get(new):
                problems.append(f"{ok} call(s) asked for {label(new)} and none was answered by it")
            if bad:
                notes.append(f"{bad} of {ok + bad} {label(new)} call(s) did not finish")
        elif bad:
            problems.append(f"every {label(new)} call failed ({bad})")
        else:
            unseen.append(new)
    if move.get("sdk"):
        want = move["sdk"][1]
        if not run["sdk"]:
            problems.append("the run did not record which SDK it ran on")
        elif run["sdk"] != want:
            problems.append(f"the run ran on SDK {run['sdk']}, not {want}")
    extra = sorted(set(run["search_args"]) - SEARCH_ARGS)
    if extra:
        notes.append(f"the search tool sent an argument Scout has not seen before ({', '.join(extra)})")
    # The search mode is code's to set (CLAUDE.md, 2026-12-09) and a tool can change under an SDK
    # bump. Judged against the last run BEFORE the move, so a lever Uroš turned is never blamed on it.
    if before and len(before["search_modes"]) == 1:
        mode = next(iter(before["search_modes"]))
        wrong = sum(n for m, n in run["search_modes"].items() if m != mode)
        if wrong:
            problems.append(f"{wrong} search(es) did not go out in {mode} mode, as every search did before the move")
    return {"problems": problems, "notes": notes, "seen": seen, "unseen": unseen}


def _run_before(store: str, at_utc: str) -> dict | None:
    cut = (_when(at_utc) or datetime.now(timezone.utc)).strftime(STAMP)
    stamps = [os.path.basename(p)[:-5] for p in sorted(glob.glob(os.path.join(store, "costs", "*.json")))]
    for stamp in reversed([s for s in stamps if s <= cut]):
        try:
            if _load(os.path.join(store, "costs", f"{stamp}.json")).get("mode") == "live":
                return read_run(store, stamp)
        except Exception:
            continue
    return None


def confirm(move: dict, store: str) -> dict:
    """The verdict on a move from every live run stored after it:
      'waiting'   no run yet;
      'failed'    a run after the move has a reason to roll back (the first such run decides);
      'partly'    the runs are clean, but a new model has not been called yet (a quiet morning);
      'confirmed' the runs are clean and every new model answered at least once."""
    stamps = _runs_after(store, move.get("at") or "")
    if not stamps:
        return {"state": "waiting", "runs": []}
    seen, notes, runs = {}, [], []
    before = _run_before(store, move.get("at") or "")
    pending = {new for _f, (_old, new) in (move.get("models") or {}).items()}
    for stamp in stamps:
        run = read_run(store, stamp)
        verdict = judge_run(move, run, before)
        runs.append({"stamp": stamp, "calls": run["calls"], "sdk": run["sdk"], "cli": run["cli"],
                     "audit": run["audit"], "asked_ok": run["asked_ok"]})
        if verdict["problems"]:
            return {"state": "failed", "stamp": stamp, "problems": verdict["problems"],
                    "notes": verdict["notes"], "runs": runs, "seen": seen}
        notes += [n for n in verdict["notes"] if n not in notes]
        for new, n in verdict["seen"].items():
            seen[new] = seen.get(new, 0) + n
            pending.discard(new)
    state = "partly" if pending else "confirmed"
    return {"state": state, "stamp": stamps[-1], "runs": runs, "seen": seen, "unseen": sorted(pending), "notes": notes}


def run_overdue(move_at: str, now: datetime, grace_hours: float = 4) -> bool:
    """True when a scheduled morning run (4 AM Pacific, Monday to Saturday) started after the move
    and its grace period has passed: by then a run that stored nothing did not finish."""
    from zoneinfo import ZoneInfo
    pt = ZoneInfo("America/Los_Angeles")
    start, end = (_when(move_at) or now).astimezone(pt), now.astimezone(pt)
    day = start.date()
    while day <= end.date():
        slot = datetime(day.year, day.month, day.day, 4, 0, tzinfo=pt)
        if day.weekday() != 6 and slot > start and end >= slot + timedelta(hours=grace_hours):
            return True
        day += timedelta(days=1)
    return False
