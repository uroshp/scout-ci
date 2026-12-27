#!/usr/bin/env python3
"""The model watch's nightly job (Uroš, 2026-12-26: "keep exact names, automatically check for model
recency and sdk recency, update without any gate, notify me when updated, tests only ... the day
after, the run needs to be confirmed as successful with the new models/sdk"; then: "check every
midnight ... once a day is plenty. always update sdk regardless. i dont need sdk update emails").

scout/modelwatch.py holds the rules. This file does the work around them. Once a night (`tick`), in
this order, stopping at the first step that does not hold:

  1. Anthropic's model list and the SDK's release list are read (both free);
  2. a newer model in a family Scout uses, or a newer SDK release, is built in a clean copy of main:
     the pinned files are rewritten, a fresh environment is installed from the pins, the SDK's
     bundled binary must name every model Scout uses, the unit suite must pass;
  3. the commit is pushed to main, the mini's environment is brought to the new pin, the site build
     is watched and the Ask engine is rebuilt;
  4. a model move is emailed. An SDK release alone is not: it is in the log.

Once a morning (`confirm`), after the 4 AM run: the move is confirmed from what that run stored. A
model move gets a second email. A run that did not hold is rolled back the same way the move went
out, the watch stops, and Uroš is told, whatever moved.

Usage (from v2/):
  python scripts/model_watch.py check       what is pinned, what is out, what would move. Changes nothing.
  python scripts/model_watch.py check --list   every model Anthropic lists, as the rules read it.
  python scripts/model_watch.py selftest    every outside dependency, read-only.
  python scripts/model_watch.py tick        the nightly job. It moves something only with SCOUT_MODELWATCH_LIVE=1.
  python scripts/model_watch.py confirm     the morning job: confirm or roll back the move that is waiting.
  python scripts/model_watch.py release     clear a stop and the hold list, on Uroš's word.

A dry tick can prove the build on a made-up model:
  python scripts/model_watch.py tick --build --skip-binary --pretend opus=claude-opus-9-9

When it runs (launchd on the mini): the check at 10:30 PM Pacific, the confirmation at 8:20 AM. The
check sits before the on-device lane (11 PM to about 7 AM) and not at midnight, inside it: the lane
and the 4 AM run then both start on the new setup, and nothing is installed under a running arm. It
moves nothing between 2 and 6 AM Pacific or while the lane holds its lock.

Levers: SCOUT_MODELWATCH_SDK_DAYS (an SDK release with no model move is taken at most this often;
default 0 = every night), SCOUT_MODELWATCH_SDK_SOAK_HOURS (and only once it has been out this long;
default 6, so a release that is replaced the same afternoon is skipped; a model move takes the newest
SDK at once). To stop the job: `launchctl bootout gui/$(id -u)/com.urosh.scout-modelwatch`."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

V2 = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, V2)
from scout import modelwatch as mw  # noqa: E402

PT = ZoneInfo("America/Los_Angeles")


def _path(name: str, default: str) -> str:
    return os.path.expanduser(os.environ.get(name) or default)


HOME = _path("SCOUT_MODELWATCH_HOME", "~/scout-modelwatch")
REPO = _path("SCOUT_MODELWATCH_REPO", "~/code/scout-ci")              # the clone whose origin is pushed to
STORE = _path("SCOUT_MODELWATCH_STORE", "~/code/scout-user-data")     # the private store's local clone
LANE_LOCK = _path("SCOUT_MODELWATCH_LANE_LOCK", "~/scout-replay/lock")
GCLOUD = os.environ.get("SCOUT_GCLOUD") or "/opt/homebrew/bin/gcloud"
REF = os.environ.get("SCOUT_MODELWATCH_REF") or "origin/main"         # a dry proof may build another ref
PROJECT, REGION, ENGINE, SITE_TRIGGER = "scout-monitor", "us-west1", "scout-engine", "agent-scout-deploy"
IMAGE = f"{REGION}-docker.pkg.dev/{PROJECT}/cloud-run-source-deploy/{ENGINE}"
SITE = "https://agent-scout.ai"
PINNED = "v2/scout/models_pinned.py"
PINS = ("v2/requirements.txt", "v2/requirements-engine.txt")
SDK_DAYS = float(os.environ.get("SCOUT_MODELWATCH_SDK_DAYS") or 0)
SDK_SOAK_H = float(os.environ.get("SCOUT_MODELWATCH_SDK_SOAK_HOURS") or 6)
SDK_STUCK_DAYS = 7           # an SDK that could not move for this long is said once
SUITE_SECONDS = 300          # the suite takes about 30 s; minutes mean it reached the network
STATE, LOG = os.path.join(HOME, "state.json"), os.path.join(HOME, "watch.log")
WORK, VENV, LOCK = os.path.join(HOME, "work"), os.path.join(HOME, "venv"), os.path.join(HOME, "lock")


def live() -> bool:
    return os.environ.get("SCOUT_MODELWATCH_LIVE") == "1"


class Stop(Exception):
    """A step did not hold. The message is one plain line for the log and the email."""


# --- plumbing ----------------------------------------------------------------------------------------
def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def pacific(d: datetime | str | None = None) -> str:
    d = mw._when(d) if d is not None and not isinstance(d, datetime) else d
    return (d or now_utc()).astimezone(PT).strftime("%a %m/%d %-I:%M %p")


def log(msg: str) -> None:
    line = f"{now_utc().astimezone(PT).strftime('%Y-%m-%d %H:%M:%S')} PT  {msg}"
    print(line, flush=True)
    try:
        os.makedirs(HOME, exist_ok=True)
        with open(LOG, "a") as f:
            f.write(line + "\n")
    except Exception:
        pass


def sh(cmd: list, cwd: str | None = None, timeout: int = 600, env: dict | None = None,
       stdout_only: bool = False) -> tuple[int, str]:
    """(exit code, output). `stdout_only` when the output is parsed: a warning on stderr must not
    end up inside a version number or a JSON document."""
    try:
        r = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)
        if stdout_only and r.returncode == 0:
            return 0, (r.stdout or "").strip()
        return r.returncode, ((r.stdout or "") + (r.stderr or "")).strip()
    except subprocess.TimeoutExpired:
        return 124, f"timed out after {timeout} s"
    except Exception as e:
        return 1, f"{type(e).__name__}: {e}"


def git(*args, cwd: str | None = None, timeout: int = 180) -> tuple[int, str]:
    return sh(["git", *args], cwd=cwd or REPO, timeout=timeout)


def git_file(ref: str, path: str) -> str | None:
    """A file's exact text at a ref, or None."""
    try:
        r = subprocess.run(["git", "show", f"{ref}:{path}"], cwd=REPO, capture_output=True, text=True, timeout=60)
        return r.stdout if r.returncode == 0 else None
    except Exception:
        return None


def clean_env() -> dict:
    """The environment for the installs and the tests: no token, no key, nothing from .env."""
    env = {k: os.environ[k] for k in ("HOME", "USER", "LANG", "LC_ALL", "TMPDIR", "SHELL") if k in os.environ}
    env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
    return env


def load_state() -> dict:
    try:
        with open(STATE) as f:
            return json.load(f)
    except Exception:
        return {}


def save_state(state: dict) -> None:
    os.makedirs(HOME, exist_ok=True)
    tmp = STATE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f, indent=2, sort_keys=True)
    os.replace(tmp, STATE)


def _alive(pid_file: str) -> bool:
    try:
        with open(pid_file) as f:
            pid = int(f.read().split()[0])
        os.kill(pid, 0)
        return True
    except Exception:
        return False


def lane_running() -> bool:
    return os.path.exists(LANE_LOCK) and _alive(LANE_LOCK)


def blocked(now: datetime) -> str | None:
    """Why nothing may move right now, or None."""
    if 2 <= now.astimezone(PT).hour < 6:
        return "the morning run's window (2 to 6 AM Pacific)"
    if lane_running():
        return "the on-device lane's run"
    return None


def email(subject: str, lines: list) -> None:
    body = "\n".join(lines)
    log(f"email: {subject}")
    if not live():
        print("--- dry, not sent ---\n" + body + "\n---")
        return
    try:
        from scout import notify
        notify._dispatch(subject, body, dry_run=False)
    except Exception as e:
        log(f"email did not send ({type(e).__name__})")


# --- what is pinned and what is out --------------------------------------------------------------------
def origin_facts() -> tuple[dict, str, str]:
    """(pinned facts, pinned SDK, the pinned file's text) as REF has them."""
    rc, out = git("fetch", "-q", "origin")
    if rc:
        raise Stop(f"could not fetch origin ({out[-200:]})")
    text = git_file(REF, PINNED)
    if text is None:
        raise Stop(f"{REF} has no {PINNED} (the model watch is not on that branch yet)")
    sdk = mw.pinned_sdk(git_file(REF, PINS[0]) or "")
    if not sdk:
        raise Stop(f"{REF}:{PINS[0]} carries no {mw.SDK_PACKAGE} pin")
    return mw.read_pinned(text), sdk, text


def fetch_models() -> list:
    """Anthropic's model list, one dict per model. One free call with the key in the environment."""
    import anthropic
    client = anthropic.Anthropic()
    return [m.model_dump(mode="json") for m in client.models.list(limit=1000)]


def fetch_pypi() -> dict:
    import httpx
    r = httpx.get(f"https://pypi.org/pypi/{mw.SDK_PACKAGE}/json", timeout=30, follow_redirects=True)
    r.raise_for_status()
    return r.json()


def last_sdk_change(state: dict, pinned: dict) -> str | None:
    return state.get("sdk_changed_at") or max((h[0] for h in pinned["history"]), default=None)


# --- the build, in a clean copy --------------------------------------------------------------------------
def fresh_work() -> str:
    if not os.path.exists(os.path.join(WORK, ".git")):
        shutil.rmtree(WORK, ignore_errors=True)
        git("worktree", "prune")
        rc, out = git("worktree", "add", "-f", "--detach", WORK, REF)
        if rc:
            raise Stop(f"could not make the clean copy ({out[-200:]})")
    for args in (("checkout", "-q", "--detach", REF), ("reset", "-q", "--hard", REF), ("clean", "-qfdx")):
        rc, out = git(*args, cwd=WORK)
        if rc:
            raise Stop(f"could not reset the clean copy ({out[-200:]})")
    return WORK


def install_files(root: str) -> list:
    rc, out = git("ls-files", "v2", cwd=root)
    return [os.path.join(root, f) for f in out.splitlines() if re.search(r"(^|/)requirements[^/]*\.txt$", f)]


def pip_install(python: str, root: str, timeout: int = 1800) -> tuple[int, str]:
    args = [a for f in install_files(root) for a in ("-r", f)]
    return sh([python, "-m", "pip", "install", "-q", "--disable-pip-version-check", *args], timeout=timeout, env=clean_env())


def fresh_venv() -> str:
    shutil.rmtree(VENV, ignore_errors=True)
    base = os.path.join(REPO, "v2", ".venv", "bin", "python")
    rc, out = sh([base, "-m", "venv", VENV], env=clean_env())
    if rc:
        raise Stop(f"could not make a fresh environment ({out[-200:]})")
    python = os.path.join(VENV, "bin", "python")
    rc, out = pip_install(python, WORK)
    if rc:
        raise Stop(f"the pinned requirements did not install ({out[-300:]})")
    return python


def binary_facts(python: str) -> tuple[str, str]:
    """(path, version) of the Claude Code binary the fresh environment's SDK bundles. A binary that was
    unpacked seconds ago can fail its first launch on macOS, so the read is tried three times."""
    code = ("from scout import sdkcheck; p = sdkcheck.bundled_cli_path() or ''; "
            "print('BINARY=' + p); print('VERSION=' + (sdkcheck.cli_version(p) or '') if p else 'VERSION=')")
    rc, out = 1, ""
    for attempt in range(3):
        rc, out = sh([python, "-c", code], cwd=os.path.join(WORK, "v2"), env=clean_env(), timeout=120)
        path = re.search(r"^BINARY=(.+)$", out, re.M)
        version = re.search(r"^VERSION=(\d+\.\d+\.\d+)$", out, re.M)
        if not rc and path and version:
            return path.group(1).strip(), version.group(1)
        time.sleep(5)
    raise Stop(f"the SDK's bundled binary could not be read (exit {rc}: {out[-200:] or 'no output'})")


def names_missing(binary: str, ids: list) -> list:
    """Model ids the binary does not name. A binary that runs a model carries its id."""
    with open(binary, "rb") as f:
        data = f.read()
    return [i for i in ids if i.encode() not in data]


def run_suite(python: str) -> dict:
    rc0, head0 = git("rev-parse", "HEAD", cwd=STORE)
    t0 = time.time()
    rc, out = sh([python, "-m", "unittest", "discover", "-s", "tests"], cwd=os.path.join(WORK, "v2"),
                 timeout=SUITE_SECONDS, env=clean_env())
    secs = time.time() - t0
    rc1, head1 = git("rev-parse", "HEAD", cwd=STORE)
    ran = re.search(r"Ran (\d+) tests? in", out)
    last = out.splitlines()[-1] if out else ""
    res = {"ok": rc == 0 and last.startswith("OK"), "ran": int(ran.group(1)) if ran else 0, "seconds": round(secs),
           "failed": re.findall(r"^(?:FAIL|ERROR): (\S+ \(\S+\))", out, re.M)[:8], "last": last[-160:]}
    if rc == 124:
        res.update(ok=False, last=f"the suite ran past {SUITE_SECONDS} s and was stopped (it takes about 30)")
    if (rc0, head0) != (rc1, head1):
        res.update(ok=False, last="the private store's clone changed while the tests ran")
    return res


def write_edits(pinned_text: str, pinned_after: dict, sdk_to: str | None) -> list:
    files = [PINNED]
    with open(os.path.join(WORK, PINNED), "w") as f:
        f.write(mw.render_pinned(pinned_text, pinned_after))
    if sdk_to:
        for rel in PINS:
            p = os.path.join(WORK, rel)
            with open(p) as f:
                text = f.read()
            with open(p, "w") as f:
                f.write(mw.bump_pin(text, sdk_to))
            files.append(rel)
    return files


def build(p: dict, pinned: dict, pinned_text: str, sdk_pin: str, *, skip_binary: bool = False) -> dict:
    """Steps 3: edit, install, check the binary, test. Returns the facts the email needs. Raises Stop
    with reason 'wait:...' when the SDK does not know a new model yet (no email, tried again when a
    newer SDK is out) and a plain reason when the tests fail."""
    fresh_work()
    at = now_utc().strftime("%Y-%m-%dT%H:%M:%S")
    sdk_to = p["sdk"][1] if p.get("sdk") else None
    after = mw.apply_to_pinned(pinned, p["models"], at=at, sdk=sdk_to or sdk_pin, min_cli=None)
    files = write_edits(pinned_text, after, sdk_to)
    python = fresh_venv()
    binary, cli = binary_facts(python)
    ids = [after[f] for f in mw.FAMILIES]
    missing = [] if skip_binary else names_missing(binary, ids)
    if missing:
        raise Stop("wait:" + ", ".join(missing))
    if p["models"]:
        after = mw.apply_to_pinned(pinned, p["models"], at=at, sdk=sdk_to or sdk_pin, min_cli=cli)
        write_edits(pinned_text, after, None)
    suite = run_suite(python)
    return {"at": at, "files": files, "cli": cli, "suite": suite, "after": after}


# --- going live -----------------------------------------------------------------------------------------
def push(files: list, message: str) -> str:
    rc, out = git("add", "--", *files, cwd=WORK)
    rc2, out2 = git("commit", "-q", "-m", message, cwd=WORK) if not rc else (rc, out)
    if rc or rc2:
        raise Stop(f"could not commit ({(out2 or out)[-200:]})")
    rc, out = git("push", "-q", "origin", "HEAD:main", cwd=WORK, timeout=300)
    if rc:
        raise Stop(f"the push to main was refused ({out[-200:]})")
    return git("rev-parse", "HEAD", cwd=WORK)[1].strip()


def converge_mini(sdk_want: str) -> tuple[bool, str]:
    """The mini's own checkout and environment: fast-forward when clean, install the pins, read back."""
    git("fetch", "-q", "origin")
    dirty = git("status", "--porcelain")[1].strip()
    branch = git("rev-parse", "--abbrev-ref", "HEAD")[1].strip()
    if not dirty and branch == "main":
        git("merge", "-q", "--ff-only", "origin/main")
    python = os.path.join(REPO, "v2", ".venv", "bin", "python")
    rc, out = pip_install(python, WORK)
    rc2, got = sh([python, "-c", f"from importlib.metadata import version; print(version('{mw.SDK_PACKAGE}'))"],
                  env=clean_env(), timeout=60, stdout_only=True)
    got = got.strip().splitlines()[-1] if got.strip() else "?"
    if rc or rc2 or got != sdk_want:
        return False, f"The mini's environment did NOT update (it has SDK {got}, the pin is {sdk_want}): {out[-160:] or 'see the log'}"
    return True, f"The mini's environment: SDK {got}." + ("" if not dirty else " Its checkout has uncommitted work, so the code there was left as it is.")


def wait_site(sha: str, minutes: int = 20) -> tuple[bool, str]:
    deadline, status = time.time() + minutes * 60, "not seen"
    while time.time() < deadline:
        rc, out = sh([GCLOUD, "builds", "list", "--project", PROJECT, "--filter", f"substitutions.COMMIT_SHA={sha}",
                      "--format=json", "--limit=10"], timeout=120, stdout_only=True)
        try:
            rows = [b for b in json.loads(out) if (b.get("substitutions") or {}).get("TRIGGER_NAME") == SITE_TRIGGER]
        except Exception:
            rows = []
        status = rows[0].get("status") if rows else status
        if status == "SUCCESS":
            break
        if status in ("FAILURE", "TIMEOUT", "CANCELLED", "INTERNAL_ERROR", "EXPIRED"):
            return False, f"Site: the build ended {status}. The site keeps serving the version before it."
        time.sleep(30)
    if status != "SUCCESS":
        return False, f"Site: the build was {status} after {minutes} minutes."
    health = _health(SITE)
    return health == "200", f"Site: built, healthcheck {health}."


def _health(base: str) -> str:
    try:
        import httpx
        return str(httpx.get(base.rstrip("/") + "/healthcheck", timeout=30, follow_redirects=True).status_code)
    except Exception as e:
        return f"unreachable, {type(e).__name__}"


def deploy_engine(sha: str) -> tuple[bool, str]:
    short = sha[:7]
    rc, out = sh([GCLOUD, "builds", "submit", ".", "--project", PROJECT, "--config", "v2/cloudbuild-engine.yaml",
                  "--substitutions", f"_SERVICE={ENGINE},_IMAGE={IMAGE}:{short}", "--quiet"], cwd=WORK, timeout=1800)
    rc2, desc = sh([GCLOUD, "run", "services", "describe", ENGINE, "--project", PROJECT, "--region", REGION,
                    "--format=value(status.latestReadyRevisionName,spec.template.spec.containers[0].image,status.url)"],
                   timeout=120, stdout_only=True)
    parts = desc.split()
    if rc or rc2 or len(parts) < 3 or not parts[1].endswith(f":{short}"):
        return False, f"Ask engine: NOT rebuilt (it keeps running the version before this move): {(out or desc)[-160:]}"
    health = _health(parts[2])
    return health == "200", f"Ask engine: revision {parts[0]}, image :{short}, healthcheck {health}."


def follow_up(sha: str, sdk_want: str) -> tuple[bool, list]:
    """Everything after a push, each step one line, none allowed to stop the others. (all held, lines)."""
    held, lines = True, []
    for name, step in (("The mini's environment", lambda: converge_mini(sdk_want)), ("Site", lambda: wait_site(sha)),
                       ("Ask engine", lambda: deploy_engine(sha))):
        try:
            ok, line = step()
        except Exception as e:
            ok, line = False, f"{name}: could NOT be checked ({type(e).__name__})"
        held = held and ok
        lines.append(line)
        log(line)
    return held, lines


# --- the emails ------------------------------------------------------------------------------------------
def _next_run(after: datetime) -> str:
    from datetime import timedelta
    d = after.astimezone(PT)
    day = d.date()
    for _ in range(8):
        slot = datetime(day.year, day.month, day.day, 4, 0, tzinfo=PT)
        if slot > d and day.weekday() != 6:
            return slot.strftime("%a %m/%d") + " at 4 AM"
        day += timedelta(days=1)
    return "the next 4 AM run"


def what_moved(move: dict) -> str:
    parts = [f"{mw.label(new)} where it ran {mw.label(old)}" for _f, (old, new) in sorted((move.get("models") or {}).items())]
    if move.get("sdk"):
        parts.append(f"SDK {move['sdk'][1]} where it ran {move['sdk'][0]}")
    return "Scout now runs " + ", ".join(parts) + "."


def moved_email(move: dict, built: dict, lines: list, held: bool) -> tuple[str, list]:
    subject = f"Scout moved to {mw.target(move)}"
    if not held:
        subject += ": one step needs a look"
    body = [what_moved(move), f"Live since {pacific(move['at'])} Pacific, commit {move['commit'][:7]}.", "",
            "Checked before it went live:",
            f"- The SDK's bundled program (Claude Code {built['cli']}) names every model Scout uses.",
            f"- {built['suite']['ran']:,} unit tests passed in {built['suite']['seconds']} s.", "",
            "What followed:"] + [f"- {line}" for line in lines]
    if move.get("models"):
        olds = " and ".join(mw.label(o) for _f, (o, _n) in sorted(move["models"].items()))
        body += ["", "What this move changes:",
                 "- Every eval that compares against a moved model starts a new period at the next run. The on-device lane does that by itself.",
                 f"- Prices: Scout prices two kinds of calls itself (the screen and the arbiter's ledger). Until the new price is added they use the price of {olds}. The morning run's bill comes from Anthropic's own figures.",
                 "- The Slack bot and the RC Ask engine keep the old setup until their next restart or rebuild."]
    body += ["", f"Next: the first morning run on it is {_next_run(mw._when(move['at']))}. Scout confirms it from what the run stores and writes again."]
    return subject, body


def confirmed_email(move: dict, verdict: dict, *, partly: bool) -> tuple[str, list]:
    what = mw.target(move)
    run = verdict["runs"][-1]
    when = pacific(datetime.strptime(run["stamp"], mw.STAMP).replace(tzinfo=timezone.utc))
    subject = f"Scout's first run on {what}: " + ("clean so far" if partly else "confirmed")
    body = [f"The {when} Pacific run finished on the new setup." if not partly else
            f"The {when} Pacific run finished clean, but it was a quiet morning and not every new model was called."]
    if not move.get("models") and move.get("sdk"):
        body.append(f"The SDK moved {pacific(move['at'])} Pacific (commit {move['commit'][:7]}).")
    for new, n in sorted((verdict.get("seen") or {}).items()):
        body.append(f"- {mw.label(new)} answered {n} call(s). No call asked for the model it replaced.")
    for new in verdict.get("unseen") or []:
        body.append(f"- {mw.label(new)} has not been called yet. Scout keeps watching and writes when it has.")
    body.append(f"- {run['calls']} stored calls, no failed step" + (f", lifecycle audit {run['audit']}." if run.get("audit") else "."))
    if run.get("sdk"):
        body.append(f"- The run recorded SDK {run['sdk']}" + (f" (Claude Code {run['cli']})." if run.get("cli") else "."))
    body += [f"- To read: {n}." for n in verdict.get("notes") or []]
    return subject, body


# --- one tick ----------------------------------------------------------------------------------------------
def roll_back(state: dict, move: dict, problems: list) -> None:
    """A move the morning run did not hold on is reverted the same way it went out, and the watch
    stops until Uroš says go."""
    what = mw.target(move)
    lines, sha = [], None
    try:
        fresh_work()
        rc, out = git("revert", "--no-edit", move["commit"], cwd=WORK)
        if rc:
            raise Stop(f"the revert did not apply cleanly ({out[-160:]})")
        python = fresh_venv()
        suite = run_suite(python)
        if not suite["ok"]:
            raise Stop(f"the tests did not pass on the reverted code ({suite['last']})")
        rc, out = git("push", "-q", "origin", "HEAD:main", cwd=WORK, timeout=300)
        if rc:
            raise Stop(f"the push of the revert was refused ({out[-160:]})")
        sha = git("rev-parse", "HEAD", cwd=WORK)[1].strip()
        with open(os.path.join(WORK, PINS[0])) as f:
            sdk_back = move["sdk"][0] if move.get("sdk") else mw.pinned_sdk(f.read())
        lines = [f"{suite['ran']:,} unit tests passed on the reverted code."] + follow_up(sha, sdk_back)[1]
        done = f"Scout rolled back at {pacific()} Pacific (commit {sha[:7]})."
    except Stop as e:
        done = f"Scout could NOT roll back by itself: {e}. Main still carries the move."
    state["stopped"] = {"at": now_utc().isoformat(timespec="seconds"), "why": f"the morning run did not hold on {what}"}
    state["pending"] = None
    save_state(state)
    email(f"Scout's first run on {what}: not confirmed" + (", rolled back" if sha else ""),
          [f"The morning run after the move to {what} did not hold:"] + [f"- {p[0].upper() + p[1:]}." for p in problems]
          + ["", done] + [f"- {line}" for line in lines]
          + ["", "The model watch has stopped moving anything until you say go."])


def handle_pending(state: dict, now: datetime) -> None:
    move = state.get("pending")
    if not move:
        return
    rc, out = git("pull", "-q", "--ff-only", cwd=STORE)
    if rc:
        log(f"the store clone did not pull ({out[-120:]}); reading it as it is")
    verdict = mw.confirm(move, STORE)
    log(f"pending {mw.headline(move)}: {verdict['state']}")
    if verdict["state"] == "waiting":
        if mw.run_overdue(move["at"], now) and not blocked(now):
            roll_back(state, move, ["a morning run was due after the move and stored nothing"])
        return
    if verdict["state"] == "failed":
        if blocked(now):
            return                                   # rolled back at the first hour it may move
        roll_back(state, move, verdict["problems"])
        return
    if verdict["state"] == "partly":
        if not move.get("told_partly"):
            email(*confirmed_email(move, verdict, partly=True))
            move["told_partly"] = verdict["stamp"]
            save_state(state)
        return
    if move.get("models"):
        email(*confirmed_email(move, verdict, partly=False))
    else:                                               # "i dont need sdk update emails": the log has it
        log(f"confirmed without an email: {mw.headline(move)}, run {verdict['stamp']}")
    state["done"] = (state.get("done") or [])[-30:] + [{**move, "confirmed": verdict["stamp"]}]
    state["pending"] = None
    save_state(state)


def sdk_stuck(state: dict, p: dict, now: datetime, why: str) -> None:
    """An SDK release alone that could not move is not emailed (Uroš: no SDK update emails), but an
    SDK that has not been able to move for a week is a different thing and is said once."""
    if p.get("models") or not live():
        return
    since = state.get("sdk_behind_since") or now.isoformat(timespec="seconds")
    state["sdk_behind_since"] = since
    days = (now - (mw._when(since) or now)).total_seconds() / 86400
    if days >= SDK_STUCK_DAYS and not state.get("sdk_stuck_told"):
        state["sdk_stuck_told"] = True
        email("Scout's SDK has not been able to move for a week",
              [f"Scout pins SDK {p['sdk'][0]} and newer releases are out, but none has passed since {pacific(since)} Pacific.",
               f"- The latest try, to {p['sdk'][1]}: {why}.", "",
               "Nothing is broken: Scout keeps running on the pinned SDK and tries each new release by itself."])
    save_state(state)


def confirm_cmd() -> int:
    """The morning job: the move that is waiting is confirmed from the run that followed it, or rolled
    back. It never looks for anything new. A hand run reads and prints the verdict and changes nothing."""
    os.makedirs(HOME, exist_ok=True)
    state, now = load_state(), now_utc()
    move = state.get("pending")
    if not move:
        log("confirm: no move is waiting")
        return 0
    if not live():
        git("pull", "-q", "--ff-only", cwd=STORE)
        verdict = mw.confirm(move, STORE)
        print(json.dumps({k: verdict.get(k) for k in ("state", "stamp", "problems", "notes", "seen", "unseen")}, indent=2))
        return 0
    if os.path.exists(LOCK) and _alive(LOCK):
        log("confirm: the nightly job is still running; nothing done")
        return 0
    with open(LOCK, "w") as f:
        f.write(str(os.getpid()))
    try:
        state["last_confirm"] = now.isoformat(timespec="seconds")
        save_state(state)
        handle_pending(state, now)
        return 0
    except Exception as e:
        log(f"confirm: the waiting move could not be read ({type(e).__name__}: {e})")
        return 1
    finally:
        try:
            os.remove(LOCK)
        except Exception:
            pass


def survey(state: dict, now: datetime, pretend: dict | None = None) -> dict:
    pinned, sdk_pin, text = origin_facts()
    models = fetch_models()
    for family, mid in (pretend or {}).items():
        models.append({"id": mid, "line": family, "created_at": now.isoformat()})
    pypi = fetch_pypi()
    p = mw.plan(pinned, sdk_pin, models, pypi, now, last_sdk_change=last_sdk_change(state, pinned),
                every_days=SDK_DAYS, soak_hours=SDK_SOAK_H)
    listed, _unread = mw.newest_listed(models, now)
    releases = mw.sdk_releases(pypi)
    return {"pinned": pinned, "sdk_pin": sdk_pin, "text": text, "plan": p, "listed": listed,
            "n_models": len(models), "sdk_latest": releases[-1][0] if releases else None}


def tick(argv: list) -> int:
    os.makedirs(HOME, exist_ok=True)
    if os.path.exists(LOCK) and _alive(LOCK):
        log("another tick is running; nothing done")
        return 0
    with open(LOCK, "w") as f:
        f.write(str(os.getpid()))
    try:
        return _tick(argv)
    finally:
        try:
            os.remove(LOCK)
        except Exception:
            pass


def _tick(argv: list) -> int:
    pretend = dict(a.split("=", 1) for i, a in enumerate(argv) if i and argv[i - 1] == "--pretend")
    do_build, skip_binary = "--build" in argv, "--skip-binary" in argv
    if live() and (pretend or skip_binary or REF != "origin/main"):
        log("a live tick takes no --pretend, no --skip-binary and no other ref; nothing done")
        return 2
    state, now = load_state(), now_utc()
    state["last_tick"] = now.isoformat(timespec="seconds")
    save_state(state)
    if live():
        try:
            handle_pending(state, now)
        except Exception as e:
            log(f"the pending move could not be read ({type(e).__name__}: {e})")
    if state.get("stopped"):
        log(f"stopped since {pacific(state['stopped']['at'])}: {state['stopped']['why']} (release to restart)")
        return 0
    if state.get("pending"):
        log(f"{mw.headline(state['pending'])} is waiting for its morning run; nothing else moves until it is confirmed")
        return 0
    try:
        s = survey(state, now, pretend)
    except Stop as e:
        log(f"could not check: {e}")
        return 1
    except Exception as e:
        log(f"could not check ({type(e).__name__}: {str(e)[:160]})")
        return 1
    state["last_ok_check"] = now.isoformat(timespec="seconds")
    p = s["plan"]
    told = set(state.get("unread_told") or [])
    fresh_unread = [u for u in p["unread"] if u not in told]
    if fresh_unread and live():
        email("A newer Claude model may be out under a name Scout cannot read",
              ["Anthropic lists these, newer than what Scout runs, under names the model watch does not parse:"]
              + [f"- {u}" for u in fresh_unread] + ["", "Nothing was changed."])
        state["unread_told"] = sorted(told | set(fresh_unread))
    save_state(state)
    if not p["models"] and not p["sdk"]:
        log(f"nothing newer: {', '.join(mw.label(s['pinned'][f]) for f in mw.FAMILIES)}, SDK {s['sdk_pin']} "
            f"(newest release {s['sdk_latest']}; {s['n_models']} models listed)")
        return 0
    what, key = mw.headline(p), mw.target_key(p)
    if key in (state.get("held") or {}):
        log(f"held: {what} ({state['held'][key]['why']})")
        sdk_stuck(state, p, now, state["held"][key]["why"])
        return 0
    if state.get("lacks") == key:
        log(f"waiting: the newest SDK does not name every model yet ({what})")
        sdk_stuck(state, p, now, "its bundled binary does not name every model Scout uses")
        return 0
    why = blocked(now)
    if why and not (do_build and not live()):
        log(f"due: {what}; nothing moves during {why}")
        return 0
    if not live() and not do_build:
        log(f"dry: would move {what}")
        return 0
    log(f"building {what}")
    try:
        built = build(p, s["pinned"], s["text"], s["sdk_pin"], skip_binary=skip_binary)
    except Stop as e:
        if str(e).startswith("wait:"):
            if live():                                  # a dry proof leaves no hold behind
                state["lacks"] = key
                save_state(state)
                sdk_stuck(state, p, now, f"its bundled binary does not name {str(e)[5:]}")
            log(f"waiting: the newest SDK does not name {str(e)[5:]} yet; tried again when a newer SDK is out")
            return 0
        log(f"the build did not finish: {e}")
        return 1
    suite = built["suite"]
    log(f"tests: {'OK' if suite['ok'] else 'NOT OK'}, {suite['ran']} ran in {suite['seconds']} s, Claude Code {built['cli']}")
    if not suite["ok"]:
        if live():                                      # a dry proof leaves no hold behind
            state.setdefault("held", {})[key] = {"at": now.isoformat(timespec="seconds"), "why": f"tests failed: {suite['last']}"}
            save_state(state)
        if p["models"] or not live():
            email(f"Scout did not move to {mw.target(p)}: its tests failed",
                  [f"The move ({what}) was built and tested at {pacific()} Pacific. Nothing was pushed.",
                   f"- {suite['ran']:,} tests ran in {suite['seconds']} s: {suite['last']}"]
                  + [f"- {name}" for name in suite["failed"]]
                  + ["", "Scout tries again by itself when a newer model or SDK is out. This exact move stays on hold."])
        else:                                           # an SDK release alone: no email, the next release is tried by itself
            log(f"held without an email: {what} ({', '.join(suite['failed'][:3]) or suite['last']})")
            sdk_stuck(state, p, now, f"its tests failed ({suite['last']})")
        return 0
    if not live():
        log(f"dry: the build of {what} passed; nothing pushed")
        return 0
    sdk_want = p["sdk"][1] if p.get("sdk") else s["sdk_pin"]
    message = f"models: {what} (model watch)\n\n{suite['ran']} unit tests passed; the SDK's bundled binary is Claude Code {built['cli']}."
    try:
        sha = push(built["files"], message)
    except Stop as e:
        log(f"did not go live: {e}")
        if state.get("push_failed") != key:
            state["push_failed"] = key
            save_state(state)
            email(f"Scout did not move to {mw.target(p)}: the push did not go through",
                  [f"The move ({what}) passed its tests, then: {e}.", "Nothing changed. Scout tries again tomorrow night."])
        return 1
    log(f"pushed {sha[:7]}: {what}")
    move = {"at": built["at"], "commit": sha, "models": {f: list(v) for f, v in p["models"].items()},
            "sdk": list(p["sdk"]) if p.get("sdk") else None, "cli": built["cli"]}
    state.update(pending=move, lacks=None, push_failed=None)
    if p.get("sdk"):
        state.update(sdk_changed_at=built["at"], sdk_behind_since=None, sdk_stuck_told=None)
    save_state(state)                                   # on record before anything else can fail
    held, lines = follow_up(sha, sdk_want)
    if p["models"] or not held:
        email(*moved_email(move, built, lines, held))   # an SDK release alone is emailed only when a step did not hold
    return 0


# --- the read-only commands ---------------------------------------------------------------------------------
def check(argv: list | None = None) -> int:
    state, now = load_state(), now_utc()
    if "--list" in (argv or []):
        models = fetch_models()                      # every model Anthropic lists, with the fields the rules read
        print("fields:", ", ".join(sorted({k for m in models for k in m})))
        for m in models:
            extra = {k: m[k] for k in ("line", "lifecycle", "deprecated_at", "retires_at") if m.get(k)}
            read = "" if mw.parse(m.get("id")) else "  (name not read)"
            print(f"  {m.get('id'):34} {str(m.get('created_at'))[:10]} {json.dumps(extra) if extra else ''}{read}")
        return 0
    try:
        s = survey(state, now)
    except Exception as e:
        print(f"could not check: {type(e).__name__}: {str(e)[:200]}")
        return 1
    p = s["plan"]
    print(f"pinned on {REF}: " + ", ".join(s["pinned"][f] for f in mw.FAMILIES) + f"; SDK {s['sdk_pin']}; floor Claude Code {s['pinned']['min_cli']}")
    for f in mw.FAMILIES:
        n = s["listed"].get(f)
        print(f"  newest {f} Anthropic lists: {n['id'] if n else 'none read'}" + (f" (listed {n['created_at'][:10]})" if n and n["created_at"] else ""))
    print(f"  newest SDK release: {s['sdk_latest']}; models listed: {s['n_models']}")
    print("would move: " + (mw.headline(p) or "nothing"))
    if p["unread"]:
        print("names not read, newer than the pins: " + ", ".join(p["unread"]))
    print("blocked now: " + (blocked(now) or "no"))
    for k in ("pending", "stopped", "held", "lacks"):
        if state.get(k):
            print(f"{k}: {json.dumps(state[k])[:300]}")
    return 0


def selftest() -> int:
    """Every outside dependency the job needs, touched read-only, one PASS or FAIL line each."""
    results = []

    def step(name, fn):
        try:
            detail = fn()
            results.append(True)
            log(f"selftest PASS {name}: {detail}")
        except Exception as e:
            results.append(False)
            log(f"selftest FAIL {name}: {type(e).__name__}: {str(e)[:200]}")

    def _origin():
        pinned, sdk, _t = origin_facts()
        return f"{', '.join(pinned[f] for f in mw.FAMILIES)}; SDK {sdk}"

    def _models():
        listed, _u = mw.newest_listed(fetch_models())
        return ", ".join(f"{f}: {listed[f]['id']}" for f in mw.FAMILIES if f in listed)

    def _push():
        fresh_work()
        rc, out = git("push", "--dry-run", "origin", "HEAD:main", cwd=WORK, timeout=120)
        if rc:
            raise RuntimeError(out[-200:])
        return "dry run accepted"

    def _gcloud():
        rc, out = sh([GCLOUD, "run", "services", "describe", ENGINE, "--project", PROJECT, "--region", REGION,
                      "--format=value(status.latestReadyRevisionName)"], timeout=120, stdout_only=True)
        if rc or not out.strip():
            raise RuntimeError(out[-200:])
        rc, builds = sh([GCLOUD, "builds", "list", "--project", PROJECT, "--limit=1", "--format=value(status)"], timeout=120,
                        stdout_only=True)
        if rc:
            raise RuntimeError(builds[-200:])
        return f"engine {out.strip()}, last build {builds.strip()}"

    def _store():
        rc, out = git("pull", "-q", "--ff-only", cwd=STORE)
        if rc:
            raise RuntimeError(out[-200:])
        return "pulled"

    def _pip():
        rc, out = sh([os.path.join(REPO, "v2", ".venv", "bin", "python"), "-m", "pip", "--version"], env=clean_env(), timeout=60)
        if rc:
            raise RuntimeError(out[-200:])
        return out.split(" from ")[0]

    def _mail():
        from scout import config
        if not config.ALERT_EMAIL_TO:
            raise RuntimeError("no recipient configured")
        return "a recipient is configured"

    step("origin and the pinned files", _origin)
    step("Anthropic's model list", _models)
    step("the SDK's release list", lambda: mw.sdk_releases(fetch_pypi())[-1][0])
    def _identity():
        if not git("config", "user.email")[1].strip() or not git("config", "user.name")[1].strip():
            raise RuntimeError("git has no user.name or user.email here")
        return "set"

    step("git identity for the commit", _identity)
    step("push to main (dry run)", _push)
    step("gcloud", _gcloud)
    step("the store clone", _store)
    step("the mini's environment", _pip)
    step("email", _mail)
    log(f"selftest: {sum(results)} of {len(results)} passed; lane lock {'held' if lane_running() else 'free'}")
    return 0 if all(results) else 1


def release() -> int:
    state = load_state()
    cleared = [k for k in ("stopped", "held", "lacks", "push_failed", "sdk_behind_since", "sdk_stuck_told") if state.get(k)]
    for k in cleared:
        state[k] = None
    save_state(state)
    log("released: " + (", ".join(cleared) or "nothing was held"))
    return 0


def main(argv: list | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    cmd = argv[0] if argv else "check"
    if cmd == "check":
        return check(argv[1:])
    if cmd == "selftest":
        return selftest()
    if cmd == "tick":
        return tick(argv[1:])
    if cmd == "confirm":
        return confirm_cmd()
    if cmd == "release":
        return release()
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
