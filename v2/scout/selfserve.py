"""Self-serve generation: async, gated, git-as-store (v2 launch, Parts 2 + 3).

A visitor requests a report (two companies + optional focus). The DEPLOYED app does NOT
generate inline — it commits a request to `selfserve/requests/<job_id>.json` (via the GitHub
Contents API), which triggers `.github/workflows/selfserve.yml`. That Action runs the SAME
SDK generation pipeline headless and writes the card to `user_reports/<job_id>/` — NOT to
`battlecards/`. So user cards are PRIVATE to the repo owner and never enter the public
showcase (`display.list_battlecards`) or the monitor (`run_all`): the separation is physical
(different directory), not a flag that can leak. The app polls `user_reports/<job_id>/` and
renders the card when it appears. No email/notify — the job id lives in the URL so a visitor
can leave and come back.

Two INDEPENDENT gates (config): a launch WINDOW (first N, then the entry point locks to
"get in touch for access") and a hard SPEND CEILING in dollars, in case per-report cost spikes. Both
live in `selfserve/state.json`. The Action — serialized via the workflow's `concurrency` group
— is the AUTHORITATIVE writer of state (it re-checks the gate before spending and records the
real cost). The app reads state only to lock the button; a stale read
can never overspend because the Action gates again at the point of spend.

BACKEND: when SELFSERVE_GH_TOKEN + SELFSERVE_REPO are set (deployed app), reads/writes go through
the GitHub API on SELFSERVE_BRANCH. Otherwise everything falls back to the local filesystem
(dev/test), so the whole flow is runnable without a token.
"""
import base64
import ipaddress
import json
import os
import random
import re
import sys
import time
from datetime import datetime

import httpx

from scout import config, store

STATE_PATH = "selfserve/state.json"
REQUESTS_DIR = "selfserve/requests"
REQUESTERS_PATH = "selfserve/requesters.json"   # one report per visitor: who already has one, and who is blocked
RESULTS_DIR = "user_reports"
_GH_API = "https://api.github.com"
def _under_test_runner() -> bool:
    """True inside `python -m unittest ...` or pytest. The unit suite must never reach the private store
    (2026-10-10: a test drove the whole run with write=True on the mini, whose shell carries the
    store token; every other write in it was faked, and the lifecycle audit, added 10/4, wrote 40
    fake audits into the production store over a week before anyone looked)."""
    a0 = sys.argv[0] if sys.argv else ""
    return a0.endswith(("unittest", "pytest", "unittest/__main__.py")) or "pytest" in sys.modules


_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _under_test_runner():                      # the local fallback lands in a temp store, never the checkout
    import tempfile as _tempfile
    _REPO_ROOT = _tempfile.mkdtemp(prefix="scout-test-store-")


def _refuse_network_under_tests() -> None:
    """The last line of defence (2026-11-11). `use_github()` is False under the runner, but a test may
    patch it to True to exercise the API path with a faked `_gh_get`, and one that never undid the
    patch (tests/test_rc.py, 9/28 to 11/11) sent every later test in the run to the real store under
    the rc/ prefix. No function that opens a connection runs under the test runner, patched or not."""
    if _under_test_runner():
        raise RuntimeError("unit tests never reach the private store over the network; fake _gh_get/_write")


# --- backend switch ----------------------------------------------------------
def use_github() -> bool:
    """True when the GitHub-API backend is configured (the deployed app) and this is not the unit-test
    runner: under the runner every read and write takes the local fallback (a temp store), whatever
    the shell carries."""
    if _under_test_runner():
        return False
    return bool(config.SELFSERVE_GH_TOKEN and config.SELFSERVE_REPO)


def _headers() -> dict:
    return {
        "Authorization": f"Bearer {config.SELFSERVE_GH_TOKEN}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def _repo_path(path: str, prefixed: bool = True) -> str:
    """Path within the DATA repo for the GitHub API. Local store paths are anchored to _REPO_ROOT
    (the v2/ dir); in the private data repo the data sits at the root by default
    (SELFSERVE_DATA_PREFIX=''), so usually a no-op. prefixed=False is the read-through target
    (the unprefixed production path) used ONLY by the read fallback below."""
    return f"{config.SELFSERVE_DATA_PREFIX}/{path}" if (prefixed and config.SELFSERVE_DATA_PREFIX) else path


def _read_fallback_on() -> bool:
    return bool(config.SELFSERVE_DATA_PREFIX and config.SELFSERVE_DATA_READ_FALLBACK)


_TRANSIENT_STATUS = {502, 503, 504}       # momentary GitHub API blips, not a real failure


def _gh_read(url: str) -> httpx.Response:
    """A GET on the GitHub API with a small retry on TRANSIENT failures — 502/503/504 and timeout/
    transport errors. A 504 tripped BOTH the morning approve and the daily canary on 2026-08-17;
    idempotent reads should ride out a momentary blip, not surface it as a hard error. A genuinely
    PERSISTENT outage still raises after the retries exhaust (so the canary can still catch a real
    one). Non-transient statuses (401/403/404/422…) return immediately for the caller to handle."""
    _refuse_network_under_tests()
    last = None
    # 6 attempts, ~60 s total (2/4/8/16/30 s): the unattended lanes must ride out a network blip
    # longer than a few seconds (2026-09-30: four SSL handshake timeouts in a row on the mini killed
    # a replay arm mid-run; the old 3.6 s of backoff was too short for an unattended job).
    for attempt in range(6):
        try:
            r = httpx.get(url, headers=_headers(), params={"ref": config.SELFSERVE_BRANCH}, timeout=20)
            if r.status_code not in _TRANSIENT_STATUS:
                return r
            last = httpx.HTTPStatusError(f"transient {r.status_code}", request=r.request, response=r)
        except (httpx.TimeoutException, httpx.TransportError) as e:
            last = e
        if attempt < 5:
            time.sleep(min(2 ** (attempt + 1), 30))
    if isinstance(last, httpx.HTTPStatusError):
        last.response.raise_for_status()                  # persistent 5xx: surface it (canary catches)
    raise last


def _gh_get(path: str, prefixed: bool = True) -> tuple[str | None, str | None]:
    """Return (text_content, sha) for a repo file, or (None, None) if it 404s."""
    url = f"{_GH_API}/repos/{config.SELFSERVE_REPO}/contents/{_repo_path(path, prefixed)}"
    r = _gh_read(url)
    if r.status_code == 404:
        return None, None
    r.raise_for_status()
    data = r.json()
    if data.get("encoding") == "none" and data.get("git_url"):
        # Files over 1 MB come back with an EMPTY `content` and encoding "none" from the Contents
        # endpoint (GitHub documents the limit); the blob endpoint serves them up to 100 MB. Without
        # this a large capture bundle would read back as an empty string, not as an error.
        b = _gh_read(data["git_url"])
        b.raise_for_status()
        blob = b.json()
        return base64.b64decode(blob["content"]).decode("utf-8"), data["sha"]
    return base64.b64decode(data["content"]).decode("utf-8"), data["sha"]


def _gh_list(path: str, include_dirs: bool = False, prefixed: bool = True) -> list[str]:
    """List a repo directory via the GitHub API; [] if the dir 404s. By default returns FILES only
    (the historical behavior most callers rely on). Pass include_dirs=True to also return
    SUBDIRECTORIES — needed for stores laid out one-subdir-per-key (shadow/<slug>/, propagation/
    <slug>/): without it a listing of the parent looks empty even when full (it has only subdirs)."""
    url = f"{_GH_API}/repos/{config.SELFSERVE_REPO}/contents/{_repo_path(path, prefixed)}"
    r = _gh_read(url)                  # transient-retry (2026-08-17: 504 blips tripped canary/approve)
    if r.status_code == 404:
        return []
    r.raise_for_status()
    data = r.json()
    if not isinstance(data, list):     # a FILE path returns a single object, not a dir listing
        return []
    return [e["name"] for e in data
            if e.get("type") == "file" or (include_dirs and e.get("type") == "dir")]


def _gh_put(path: str, text: str, message: str, sha: str | None = None) -> None:
    """Create or update a repo file. Passing the current sha updates in place; omitting
    it creates. A 409/422 here means someone else moved the file first (optimistic lock)."""
    _refuse_network_under_tests()
    url = f"{_GH_API}/repos/{config.SELFSERVE_REPO}/contents/{_repo_path(path)}"
    body = {
        "message": message,
        "content": base64.b64encode(text.encode("utf-8")).decode("ascii"),
        "branch": config.SELFSERVE_BRANCH,
    }
    if sha:
        body["sha"] = sha
    r = httpx.put(url, headers=_headers(), json=body, timeout=20)
    r.raise_for_status()


def _local(path: str) -> str:
    return os.path.join(_REPO_ROOT, path)


# --- bulk-read mirror (2026-10-19) ----------------------------------------------------------------
# The result and capture directories hold thousands of small files, and reading them one by one over
# the Contents API spent the token's hourly request budget every morning from 10/11 to 10/19: the
# arms persist a few hundred results, the read-out then reads every result file, the arbiter reads
# them all again, and the token answers 403 for the rest of the hour (the arbiter died nine mornings
# running, run.sh logged tail's exit code, and the label tool was 403 in the same hour). With
# SCOUT_STORE_MIRROR set to a git clone of the private store, reads under the BULK directories come
# from disk and everything else stays on the API: label files, state, ledgers, research rulings and
# every write, so nothing a concurrent writer appends is read stale. OPT-IN PER PROCESS: the replay
# arms never set it, because their "already done" listing must see what the same morning persisted
# a minute earlier through the API. The same variable names the judgment pack's mirror
# (scout/judgment.py), so one clone serves both.
MIRROR_DIRS_DEFAULT = ("shadow_models/", "calls/", "shadow_eval/", "propagation/")
_NO_MIRROR = object()


def mirror_root() -> str | None:
    """The configured store mirror, or None when unset or not a directory."""
    m = os.environ.get("SCOUT_STORE_MIRROR")
    if not m:
        return None
    m = os.path.expanduser(m)
    return m if os.path.isdir(m) else None


def _mirror_dirs() -> tuple:
    raw = os.environ.get("SCOUT_STORE_MIRROR_DIRS")
    if not raw:
        return MIRROR_DIRS_DEFAULT
    return tuple(d.strip().strip("/") + "/" for d in raw.split(",") if d.strip())


def _mirror_serves(path: str) -> bool:
    return (path.strip("/") + "/").startswith(_mirror_dirs()) and not path.endswith("labels.jsonl")


def _mirror_candidates(path: str) -> list[str]:
    """Local paths to try for a bulk read: the prefixed one, then (read-through, see _read) the
    production one. Empty when no mirror serves this path."""
    root = mirror_root()
    if root is None or not _mirror_serves(path):
        return []
    out = [os.path.join(root, _repo_path(path))]
    if _read_fallback_on():
        out.append(os.path.join(root, path))
    return out


def _mirror_read(path: str):
    cands = _mirror_candidates(path)
    if not cands:
        return _NO_MIRROR
    for fp in cands:
        if os.path.isfile(fp):
            with open(fp) as f:
                return f.read()
    return None


def _mirror_list(path: str, include_dirs: bool = False):
    """Files only by default, like the GitHub listing the callers were written against."""
    cands = _mirror_candidates(path)
    if not cands:
        return _NO_MIRROR
    for fp in cands:
        if os.path.isdir(fp):
            names = sorted(os.listdir(fp))
            names = names if include_dirs else [n for n in names if os.path.isfile(os.path.join(fp, n))]
            if names:
                return names
    return []


def refresh_mirror(timeout: int = 180) -> dict:
    """`git pull --ff-only` the mirror so the morning's persisted results are on disk before a bulk
    read. Never raises: a failed pull leaves what is on disk, and the caller prints the outcome so a
    stale read-out says so. Returns {ok, head, error}."""
    import subprocess
    root = mirror_root()
    if root is None:
        return {"ok": False, "head": None, "error": "no mirror configured"}
    try:
        r = subprocess.run(["git", "-C", root, "pull", "-q", "--ff-only", "origin", config.SELFSERVE_BRANCH],
                           capture_output=True, text=True, timeout=timeout)
        ok = r.returncode == 0
        err = None if ok else (r.stderr or r.stdout).strip()[:200]
    except Exception as e:
        ok, err = False, f"{type(e).__name__}: {str(e)[:160]}"
    try:
        head = subprocess.run(["git", "-C", root, "log", "-1", "--format=%h %cI"], capture_output=True,
                              text=True, timeout=30).stdout.strip() or None
    except Exception:
        head = None
    return {"ok": ok, "head": head, "error": err}


def mirror_note() -> str:
    """Pull the mirror and say what happened, one line for a script's log."""
    if mirror_root() is None:
        return "[store] no mirror configured (SCOUT_STORE_MIRROR unset): bulk reads go through the API"
    r = refresh_mirror()
    if r["ok"]:
        return f"[store] mirror {r['head']} (pulled; bulk reads from disk)"
    return f"[store] mirror pull failed ({r['error']}); reading what is on disk ({r['head']})"


def _read(path: str) -> str | None:
    """Store read. READ-THROUGH (RC, 2026-09-28): under a data prefix with the read fallback on, a
    miss under the prefix falls through to the unprefixed production path. Reads only: `_write`
    and `update_data` fetch their sha via `_gh_get(path)` directly, so a writer can never pick up
    a production file's sha and PUT it under the prefix."""
    mirrored = _mirror_read(path)
    if mirrored is not _NO_MIRROR:                # a bulk directory served from the local clone
        return mirrored
    if use_github():
        text = _gh_get(path)[0]
        if text is None and _read_fallback_on():
            text = _gh_get(path, prefixed=False)[0]
        return text
    p = _local(path)
    return open(p).read() if os.path.exists(p) else None


_WRITE_RETRIES = 4
_WRITE_RETRY_WAIT = 1.0
_WRITE_BUSY_WAIT = 5.0


def _store_busy(r) -> bool:
    """GitHub answering that it failed or that we are going too fast: worth waiting and trying again."""
    if r.status_code in (429, 500, 502, 503, 504):
        return True
    return r.status_code == 403 and ("retry-after" in r.headers or "rate limit" in (r.text or "").lower())


def _write(path: str, text: str, message: str) -> None:
    if use_github():
        # Re-fetch the sha so an update targets the live file (state.json especially).
        cur, sha = _gh_get(path)
        if cur is not None and cur == text:
            # Identical content: the Contents API would still mint an EMPTY commit. The signals
            # poller re-saved unchanged state every hour = 144 no-op commits a day (2026-09-30).
            return
        # A commit to ANY file on the branch between the read and the PUT answers 409 (2026-11-13:
        # the night lane landed a result inside the sensor pass's three-second window and the pass
        # was thrown away). A whole-file write is last-writer-wins anyway, so read again and retry.
        # GitHub itself failing is the other way a record is lost (2026-11-16: a 500 and then a
        # rate-limit 403 dropped one card's two eval records and turned the audit red). Those and a
        # dropped connection wait longer; a write that did land shows up as identical on the re-read.
        for attempt in range(_WRITE_RETRIES):
            busy = False
            try:
                _gh_put(path, text, message, sha)
                return
            except httpx.HTTPStatusError as e:
                busy = _store_busy(e.response)
                if (e.response.status_code not in (409, 422) and not busy) or attempt == _WRITE_RETRIES - 1:
                    raise
            except (httpx.TimeoutException, httpx.TransportError):
                busy = True
                if attempt == _WRITE_RETRIES - 1:
                    raise
            time.sleep((_WRITE_BUSY_WAIT if busy else _WRITE_RETRY_WAIT) * (attempt + 1))
            cur, sha = _gh_get(path)
            if cur == text:
                return
        return
    p = _local(path)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as f:
        f.write(text)


def _listdir(path: str, include_dirs: bool = False) -> list[str]:
    """Entries in a store directory, backend-aware (GitHub API or local FS). Default = files only on
    the GitHub backend; include_dirs=True also returns subdirectories (local os.listdir already
    returns both, so the flag only changes the GitHub path)."""
    mirrored = _mirror_list(path, include_dirs)
    if mirrored is not _NO_MIRROR:
        return mirrored
    if use_github():
        names = _gh_list(path, include_dirs)
        if not names and _read_fallback_on():
            names = _gh_list(path, include_dirs, prefixed=False)   # read-through, see _read
        return names
    p = _local(path)
    return sorted(os.listdir(p)) if os.path.isdir(p) else []


# --- state / gates -----------------------------------------------------------
def default_state() -> dict:
    return {
        "used": 0,
        "free_limit": config.SELFSERVE_FREE_LIMIT,
        "spend_usd": 0.0,
        "spend_ceiling_usd": config.SELFSERVE_SPEND_CEILING_USD,
    }


def load_state() -> dict:
    raw = _read(STATE_PATH)
    if not raw:
        return default_state()
    try:
        s = json.loads(raw)
    except json.JSONDecodeError:
        return default_state()
    # Tolerate a hand-edited/partial file. The COUNTERS (used, spend_usd) come from the file; the
    # LIMITS come from config, always. 2026-09-15 incident: the file carried spend_ceiling_usd=100
    # from the June default, the Action env said 500, and this line let the file win — so with the
    # Action's $100 per-run reservation every request after the first was rejected as
    # "spend ceiling reached" while $486 of intended headroom sat unused.
    s.setdefault("used", 0)
    s.setdefault("spend_usd", 0.0)
    s["free_limit"] = config.SELFSERVE_FREE_LIMIT
    s["spend_ceiling_usd"] = config.SELFSERVE_SPEND_CEILING_USD
    return s


def gate(state: dict | None = None) -> dict:
    """Decide whether a new generation is allowed. Returns {open, free_left, reason}.
    The TWO gates are independent: the window (count) and the ceiling (dollars)."""
    s = state or load_state()
    free_left = max(0, int(s["free_limit"]) - int(s["used"]))
    # Reserve one run's worth of headroom: since every generation is SDK-capped at
    # GEN_MAX_BUDGET_USD, refusing to START a run that *could* cross the ceiling guarantees
    # total spend never exceeds it — a genuine hard cap, not a best-effort one.
    if s["spend_usd"] + config.GEN_MAX_BUDGET_USD > s["spend_ceiling_usd"]:
        return {"open": False, "free_left": free_left,
                "reason": "spend_ceiling", "contact": config.SELFSERVE_CONTACT}
    if free_left <= 0:
        return {"open": False, "free_left": 0,
                "reason": "window_closed", "contact": config.SELFSERVE_CONTACT}
    return {"open": True, "free_left": free_left, "reason": None}


# --- one report per visitor (2026-11-06) ------------------------------------------------------
# One visitor ran three reports in an hour ($10.88) because the only limits were a shared pool
# and a per-address burst guard that lives in one app instance's memory. A visitor is now known
# by three keys: the exact IPv4, the IPv6 /64 (a home or a phone keeps its /64 while the host
# part rotates), and the viewer's two-year cookie id. The index below lives in the private store,
# so it survives instance restarts and is the same for the app and the Action. The app refuses a
# second request up front; the Action re-checks at the point of spend (authoritative, as with
# the pool gate). A blocked key is refused outright, for a report and for an Ask Scout question
# (is_blocked; the viewer checks it before it issues a question's page token). An earlier request
# that ended in an error or a rejection does not count: that visitor got nothing.
_CID_RE = re.compile(r"[A-Za-z0-9_-]{8,64}")


def requester_keys(ip: str | None, cid: str | None) -> list[str]:
    """The keys one visitor is known by. Order: address first, cookie second."""
    keys = []
    ip = (ip or "").strip()
    if ip:
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            addr = None
        if addr is not None and addr.version == 6:
            keys.append(f"net:{ipaddress.ip_network((addr, 64), strict=False)}")
        elif addr is not None:
            keys.append(f"ip:{addr}")
    cid = (cid or "").strip()
    if cid and _CID_RE.fullmatch(cid):
        keys.append(f"cid:{cid}")
    return keys


def load_requesters() -> dict:
    """{"used": {key: [{"job_id", "at"}, ...]}, "blocked": [key, ...]}; tolerant of an absent or
    hand-edited file."""
    raw = _read(REQUESTERS_PATH)
    d = {}
    if raw:
        try:
            d = json.loads(raw)
        except json.JSONDecodeError:
            d = {}
    if not isinstance(d, dict):
        d = {}
    used = d.get("used") if isinstance(d.get("used"), dict) else {}
    blocked = d.get("blocked") if isinstance(d.get("blocked"), list) else []
    return {"used": used, "blocked": [str(k) for k in blocked]}


def save_requesters(d: dict) -> None:
    _write(REQUESTERS_PATH, json.dumps(d, indent=2, ensure_ascii=False),
           "selfserve: record requester")


def record_requester(keys: list[str], job_id: str, at: str) -> None:
    """Append this job under every key the visitor is known by (read-modify-write; the app
    serves a handful of requests a month, and the Action re-checks regardless)."""
    if not keys:
        return
    d = load_requesters()
    for k in keys:
        lst = d["used"].setdefault(k, [])
        if not any(e.get("job_id") == job_id for e in lst if isinstance(e, dict)):
            lst.append({"job_id": job_id, "at": at})
    save_requesters(d)


def _key_network(key: str):
    """The address range a "net:"/"ip:" key stands for; None for a cookie key or a malformed one."""
    kind, _, rest = str(key).partition(":")
    if kind not in ("net", "ip") or not rest:
        return None
    try:
        return ipaddress.ip_network(rest, strict=False)
    except ValueError:
        return None


def _key_blocked(key: str, blocked: list[str]) -> bool:
    """A key is blocked when it is listed, or when its address sits inside a listed range of any
    size (2026-11-24: a visitor on a carrier that hands out a new /64 each session walked past
    the /64 on the list; a block entry may now be a whole carrier range, e.g. a /32)."""
    if key in blocked:
        return True
    mine = _key_network(key)
    if mine is None:
        return False
    for entry in blocked:
        theirs = _key_network(entry)
        if theirs is not None and theirs.version == mine.version and mine.subnet_of(theirs):
            return True
    return False


def is_blocked(keys: list[str], requesters: dict | None = None) -> bool:
    """Whether any key a visitor is known by is on the block list. The list covers every paid
    action a visitor can start: a report, and an Ask Scout question (2026-12-17: a blocked
    network came back and asked two questions; the list had only ever guarded the report form)."""
    if not keys:
        return False
    d = requesters if requesters is not None else load_requesters()
    return any(_key_blocked(k, d["blocked"]) for k in keys)


def prior_report(keys: list[str], exclude_job_id: str | None = None,
                 requesters: dict | None = None) -> dict | None:
    """What this visitor already has. None when they are new. Otherwise {"job_id": the earliest
    job that is done or still generating (None if the visitor is only blocked), "blocked": bool}.
    Only jobs listed BEFORE exclude_job_id under a key are prior to it, so two requests queued in
    one burst resolve in order: the first runs, the second is refused."""
    if not keys:
        return None
    d = requesters if requesters is not None else load_requesters()
    blocked = is_blocked(keys, d)
    seen = []
    for k in keys:
        lst = [e for e in d["used"].get(k, []) if isinstance(e, dict) and e.get("job_id")]
        if exclude_job_id is not None:
            ids = [e["job_id"] for e in lst]
            if exclude_job_id in ids:
                lst = lst[:ids.index(exclude_job_id)]
        for e in lst:
            if e["job_id"] not in seen:
                seen.append(e["job_id"])
    for job_id in seen:
        raw = _read(f"{RESULTS_DIR}/{job_id}/result.json")
        if not raw:
            return {"job_id": job_id, "blocked": blocked}        # still generating: counts
        try:
            status = json.loads(raw).get("status")
        except (json.JSONDecodeError, AttributeError):
            status = None
        if status == "done":
            return {"job_id": job_id, "blocked": blocked}
        # error / rejected: that request produced nothing for the visitor, so it does not count
    if blocked:
        return {"job_id": None, "blocked": True}
    return None


ONE_PER_VISITOR_MSG = "One report per visitor, and you already have one. For another, get in touch."
BY_REQUEST_MSG = "Reports are by request at the moment. For access, get in touch."
ASK_BY_REQUEST_MSG = "Questions are by request at the moment. For access, get in touch."


# --- jobs --------------------------------------------------------------------
def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def new_job_id(competitor: str, my_company: str | None, focus: str | None) -> str:
    """A request id that is human-legible and collision-resistant: the perspective slug
    plus a timestamp. (Same slug helper the store uses, so the id reads like the card.)"""
    base = store.make_slug(competitor, my_company, focus)
    # valid_job_id caps ids at 120 chars — trim the slug so every issued id validates back
    # (otherwise a long competitor name buys a report whose link is then rejected).
    base = base[:100].rstrip("-_")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return f"{base}__{stamp}"


def submit(competitor: str, my_company: str | None, focus: str | None,
           notify_email: str | None = None, requester: dict | None = None) -> dict:
    """Capture a request (does NOT generate). Writes selfserve/requests/<id>.json, which
    triggers the Action. Returns the request record (incl. job_id) for the app to track.
    notify_email (optional) is carried through so the ACTION can email the result link when the
    job finishes — the app never sends, because the visitor may have closed the tab.
    requester ({"ip", "cid", "keys"}) is who asked: stored on the record (private store) and
    indexed so the one-report-per-visitor rule holds across app instances and in the Action."""
    job_id = new_job_id(competitor, my_company, focus)
    email = (notify_email or "").strip() or None
    req = {
        "job_id": job_id,
        "competitor": (competitor or "").strip(),
        "my_company": (my_company or "").strip() or None,
        "focus": (focus or "").strip() or None,
        "notify_email": email if (email and valid_email(email)) else None,
        "requested_at": _now(),
        "status": "queued",
    }
    if requester:
        req["requester"] = {"ip": requester.get("ip"), "cid": requester.get("cid"),
                            "keys": list(requester.get("keys") or [])}
    _write(f"{REQUESTS_DIR}/{job_id}.json", json.dumps(req, indent=2, ensure_ascii=False),
           f"selfserve: queue request {job_id}")
    if requester and requester.get("keys"):
        record_requester(list(requester["keys"]), job_id, req["requested_at"])
    # A push to the private DATA repo can't trigger the workflow in the CODE repo, so dispatch it
    # explicitly. Best-effort for the VISITOR (their request is safely queued either way), but a
    # failed dispatch is an OUTAGE for the owner — the 6/24-7/18 incident ran silent for weeks
    # because this line failed quietly. Be loud in the server logs; the daily canary alerts on it.
    req["dispatched"] = dispatch_generation()
    if not req["dispatched"]:
        print(f"[selfserve] DISPATCH FAILED for {job_id} — the request is queued but generation "
              f"will NOT start (check the token's Actions:write on "
              f"{config.SELFSERVE_DISPATCH_REPO}); the visitor sees an endless pending page",
              file=sys.stderr)
    return req


def dispatch_generation() -> bool:
    """Trigger the self-serve workflow in the CODE repo (workflow_dispatch). Returns True on the
    GitHub 204, False otherwise. Needs Actions:write on SELFSERVE_DISPATCH_REPO. No-op (False) in
    local/dev mode where there's no token."""
    if not (config.SELFSERVE_GH_TOKEN and config.SELFSERVE_DISPATCH_REPO):
        return False
    _refuse_network_under_tests()
    url = (f"{_GH_API}/repos/{config.SELFSERVE_DISPATCH_REPO}"
           f"/actions/workflows/{config.SELFSERVE_DISPATCH_WORKFLOW}/dispatches")
    try:
        r = httpx.post(url, headers=_headers(),
                       json={"ref": config.SELFSERVE_BRANCH}, timeout=20)
        return r.status_code == 204
    except httpx.HTTPError:
        return False


def list_pending_jobs() -> list[dict]:
    """QUEUED request records with no result yet, oldest first (the filename carries the
    timestamp). Backend-aware — used by the Action runner against the private data repo.

    Only status == "queued" is drainable (2026-07-18): a request the owner marked "cancelled"
    (or anything else) is DEAD and must never be picked up and billed — the incident audit found
    the runner previously selected every request without a result, ignoring status, so a
    cancellation was cosmetic and a stale queued request was a standing spend landmine."""
    out = []
    for fname in sorted(_listdir(REQUESTS_DIR)):
        if not fname.endswith(".json"):
            continue
        job_id = fname[:-5]
        if _read(f"{RESULTS_DIR}/{job_id}/result.json"):
            continue  # already processed
        raw = _read(f"{REQUESTS_DIR}/{fname}")
        if not raw:
            continue
        try:
            req = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if req.get("status") != "queued":
            continue  # cancelled/rejected/unknown: dead, never drained
        out.append(req)
    return out


def update_request(job_id: str, **fields) -> dict | None:
    """Merge fields into an existing request record and re-write it (requests are plain JSON
    files). Used by the runner for attempt counts and by the owner for status flips (cancelled).
    Returns the merged record, or None if the request doesn't exist / can't be parsed."""
    raw = _read(f"{REQUESTS_DIR}/{job_id}.json")
    if not raw:
        return None
    try:
        req = json.loads(raw)
    except json.JSONDecodeError:
        return None
    req.update(fields)
    _write(f"{REQUESTS_DIR}/{job_id}.json", json.dumps(req, indent=2, ensure_ascii=False),
           f"selfserve: update request {job_id}")
    return req


PROGRESS_STAGES = ("preflight_ok", "researching", "verifying", "grounding", "rendering")


def write_progress(job_id: str, stage: str) -> None:
    """Best-effort stage marker for the live progress UI (progress.json beside the job's result).
    NEVER raises: a progress hiccup must not break a paid generation."""
    try:
        _write(f"{RESULTS_DIR}/{job_id}/progress.json",
               json.dumps({"stage": stage, "updated_at": _now()}),
               f"selfserve: progress {job_id} {stage}")
    except Exception as e:
        print(f"[selfserve] progress write skipped ({type(e).__name__}: {e})", file=sys.stderr)


def read_progress(job_id: str) -> dict | None:
    """The job's latest stage marker, or None. Never raises (UI convenience only)."""
    try:
        raw = _read(f"{RESULTS_DIR}/{job_id}/progress.json")
        return json.loads(raw) if raw else None
    except Exception:
        return None


def save_result(job_id: str, record: dict, markdown: str | None = None,
                claims: list | None = None) -> None:
    """Persist a finished job under RESULTS_DIR/<job_id>/ (result.json + optional card.md/claims)."""
    if markdown is not None:
        _write(f"{RESULTS_DIR}/{job_id}/card.md", markdown, f"selfserve: card {job_id}")
    if claims is not None:
        from scout.sources import classify as _classify          # source class on user cards too
        _classify.stamp_all(claims, {"competitor": record.get("competitor"), "my_company": record.get("my_company")})
        _write(f"{RESULTS_DIR}/{job_id}/claims.json",
               json.dumps(claims, indent=2, ensure_ascii=False), f"selfserve: claims {job_id}")
    _write(f"{RESULTS_DIR}/{job_id}/result.json",
           json.dumps(record, indent=2, ensure_ascii=False), f"selfserve: result {job_id}")


def save_state(state: dict) -> None:
    """Persist the gate ledger (counter + spend). Serialized by the workflow's concurrency group."""
    _write(STATE_PATH, json.dumps(state, indent=2, ensure_ascii=False),
           "selfserve: advance gate state")


def write_data(path: str, text: str, message: str) -> None:
    """Public backend-aware write into the DATA store (private GitHub repo when configured,
    else the local-FS fallback). Lets sibling features (e.g. scout/shadow.py) persist to the
    SAME private store as user data — never the public code repo — without re-implementing the
    GitHub-API plumbing or reaching into the private `_write`."""
    _write(path, text, message)


def read_data(path: str) -> str | None:
    """Public backend-aware read from the DATA store (None if absent). Mirror of write_data for
    readers like scout/adjudicate.py that consume what shadow/propagation captured."""
    return _read(path)


def list_data(path: str, include_dirs: bool = False) -> list[str]:
    """Public backend-aware directory listing in the DATA store ([] if absent). Files only by
    default; pass include_dirs=True for stores keyed by subdirectory (shadow/<slug>/, propagation/
    <slug>/) — otherwise the GitHub backend returns [] for a dir that holds only subdirs."""
    return _listdir(path, include_dirs)


def update_data(path: str, transform, message: str, *, retries: int = 8) -> bool:
    """Read-modify-write into the DATA store under OPTIMISTIC CONCURRENCY. `transform(current_text
    or None) -> new_text` (return None to abort with no write). The plain `_write` reads the sha
    then PUTs with NO retry, so two writers that read the same sha race and the loser gets a 409
    and silently drops its change — exactly how the visit log (appended from many sessions at once)
    lost writes. Here a 409/422 sha conflict means a concurrent writer moved the file, so we
    RE-READ and re-apply `transform` to the fresh content and retry — writers serialize instead of
    clobbering. Returns True if a write landed. Local-FS backend has no concurrency, so one pass."""
    if not use_github():
        new = transform(_read(path))
        if new is None:
            return False
        _write(path, new, message)
        return True
    for attempt in range(retries):
        cur, sha = _gh_get(path)
        new = transform(cur)
        if new is None or new == cur:      # unchanged content: no PUT, no empty commit
            return False
        try:
            _gh_put(path, new, message, sha)
            return True
        except httpx.HTTPStatusError as e:
            if e.response.status_code in (409, 422) and attempt < retries - 1:
                # Back off then re-read with a FRESH sha. The jitter is load-bearing: without it
                # two writers that collide both sleep the same interval and collide again — jitter
                # desynchronizes them so each eventually wins a clean slot.
                time.sleep(0.25 * (attempt + 1) + random.uniform(0, 0.25))
                continue
            raise
    return False


def append_data(path: str, line: str, message: str) -> None:
    """Append one line to a DATA-store file, conflict-safe: re-reads + retries so concurrent
    appends serialize instead of the loser 409ing and vanishing (see update_data)."""
    def _append(cur):
        existing = (cur or "").rstrip("\n")
        return (existing + "\n" if existing else "") + line + "\n"
    update_data(path, _append, message)


def get_request(job_id: str) -> dict | None:
    """Return the queued request record for a job, or None if it never existed. Lets the
    app tell 'still generating' apart from a mistyped/bogus ?job= link."""
    raw = _read(f"{REQUESTS_DIR}/{job_id}.json")
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


def get_result(job_id: str) -> dict | None:
    """Return the finished result record for a job, or None if still pending.
    status is one of: done | rejected | error. card.md is fetched alongside on done."""
    raw = _read(f"{RESULTS_DIR}/{job_id}/result.json")
    if not raw:
        return None
    try:
        res = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if res.get("status") == "done" and "markdown" not in res:
        res["markdown"] = _read(f"{RESULTS_DIR}/{job_id}/card.md") or ""
        # Claims back the rich (claim-object) render; absent on very old jobs.
        raw_claims = _read(f"{RESULTS_DIR}/{job_id}/claims.json")
        try:
            res["claims"] = json.loads(raw_claims) if raw_claims else []
        except json.JSONDecodeError:
            res["claims"] = []
    return res


_SAFE_ID = re.compile(r"^[a-z0-9][a-z0-9_\-]{3,120}$")


def valid_job_id(job_id: str) -> bool:
    """Guard a job id coming from a URL query param before using it in a path."""
    return bool(job_id and _SAFE_ID.match(job_id) and ".." not in job_id)


_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def valid_email(addr: str) -> bool:
    """Light sanity check on a user-supplied notification address — not full RFC validation,
    just enough to reject obvious garbage before we store/send to it."""
    return bool(addr and len(addr) <= 254 and _EMAIL_RE.match(addr))
