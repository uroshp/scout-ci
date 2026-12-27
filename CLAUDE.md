1# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Scout — a competitive intelligence tool. Given a competitor (and optionally the user's own company and a focus area), it produces a verified strategic brief. The defining feature is a **two-pass generate-then-verify pipeline**: the second pass independently re-checks every claim from the first and cuts anything it can't confirm, logging each removal in a user-facing **Cut Log**. The verification step is the product, not a polish step.

## Repo layout — two self-contained versions

The repo holds two generations, each in its own folder with its own `requirements.txt`,
and README (the methodology is in the private judgment pack):

- **`v1/`** — the shipped **pipeline** (this CLAUDE.md mostly documents v1; details below).
- **`v2/`** — **Agent Scout**, the model-driven evolution (`app_v2.py` + the `scout/` package,
  living battlecards under `v2/battlecards/`). See [`v2/README.md`](v2/README.md) and
  [`v2/docs/v2-agent-spec.md`](v2/docs/v2-agent-spec.md). Key v2 conventions: data paths are
  anchored to `scout.config.APP_ROOT` (works from any CWD; Streamlit Cloud runs from the repo
  root with entrypoint `v2/app_v2.py`); the two GitHub Actions live in `.github/` (at the repo
  root, required) but run with `working-directory: v2`; self-serve USER DATA (requests, generated
  cards, the spend ledger) lives in a SEPARATE PRIVATE repo (`config.SELFSERVE_REPO`, NOT this
  public repo) which `scout/selfserve.py` reads/writes via the GitHub API; the app triggers the
  generation Action by POSTing a `workflow_dispatch`. The viewer is read-only — it never
  generates or monitors.

`.github/`, `.streamlit/`, `.env.example`, `LICENSE`, and this `CLAUDE.md` stay at the repo root.

## Commands

```bash
# v1 (the pipeline) — from v1/
streamlit run v1/app.py         # web UI (password-gated; APP_PASSWORD env, default "worksmarter")
python v1/research.py           # run the pipeline headless (hardcoded: Slack vs Microsoft Teams in __main__)
python v1/test.py               # smoke-test the Anthropic API connection

# v2 (Agent Scout) — read-only viewer; engine runs headless via the Actions
streamlit run v2/app_v2.py      # the living-battlecard viewer
python -m scout.monitor         # daily re-check (run from v2/; SCOUT_MONITOR_LIVE=1 to write)
python -m unittest discover -s tests   # v2 unit tests (run from v2/; security + scheduling invariants)
```

No build step, no linter. v2 has a focused stdlib-`unittest` suite in `v2/tests/` (security + scheduling invariants — no extra deps); run it from `v2/` with `python -m unittest discover -s tests`. Under the test runner `scout.selfserve` never uses the GitHub backend and its local fallback is a temp store (2026-10-10: the mini's shell carries the private-store token, and one test wrote 40 fake lifecycle audits into production over a week); a test that drives a written run still fakes `read_data`/`update_data`/`write_data` so it can assert on them. `v1/test.py` and `v1/sdk_test.py` are ad-hoc scratch scripts, not part of it. Environment: copy the root `.env.example` to a `.env` and set `ANTHROPIC_API_KEY` (and `APP_PASSWORD`). Dependencies are per-folder: `pip install -r v1/requirements.txt` or `pip install -r v2/requirements.txt`.

## Architecture (v1)

The pipeline is a **fixed control flow written in code** (`research_competitor`): `generate_brief` → `verify_brief` → `save_report`. This is deliberate (v1 is a pipeline, not an agent — see Roadmap in README). Both passes are single `client.messages.create` calls with the Anthropic **web search tool** enabled.

- **`v1/research.py`** — the retired engine's control flow (`research_competitor`: generate → verify → save) and its deterministic helpers. Its two prompts and shared rule blocks are no longer in this file; the complete v1 engine is archived in the private judgment pack.
- **The methodology and every prompt** (v1 and v2) live in the PRIVATE judgment pack (`judgment/pack.json` in the private data repo), loaded through `v2/scout/judgment.py`. They are not in this repo. v1's `generate_brief` / `verify_brief` are retired stubs.
- **`v1/app.py`** — Streamlit UI: password gate, two tabs (sample reports / run-your-own), daily run limit, fake progress messages. Calls the same engine functions.
- **`v1/reports/`** — committed sample briefs. The in-app "Sample Reports" dropdown reads directly from this directory (`list_samples` parses the `Label_vs_Label_DATE_TIME.md` filename convention). New live runs also save here via `save_report`.

### The control-vs-model boundary (the key design principle)

Anything **deterministically fixable is fixed in code; anything requiring judgment is left to the model.** When editing, respect this line:

- `clean_output` (v1/app.py) — strips preamble before the title, escapes `$` (Streamlit renders `$…$` as LaTeX and garbles every dollar figure), de-indents lines (indented lines render as gray code blocks).
- `format_report` (v1/app.py) — drops stray cover-block lines before the title, stitches bullets whose text leaked onto the next line, collapses blank lines between consecutive bullets.
- `_from_title` / `_extract` (v1/research.py) — `_extract` rebuilds prose from response content blocks and appends **real** source links pulled from the web_search tool's citation objects (URLs the model cannot fabricate); `_from_title` guarantees the saved brief starts at the report title even if the model adds preamble.

Don't ask the model to do work these functions already handle reliably, and don't move judgment work (analysis, sourcing, what to cut) into code.

## The judgment pack (2026-10-02)

Scout's instruction text is private. Modules name their blocks (`_JUDGE_SYSTEM = judgment.get("propagate._JUDGE_SYSTEM")`);
the text is in `judgment/pack.json` (private repo; `rc/judgment/pack.json` for rc). Rules when editing:

- NEVER paste prompt or methodology text into this repo (code, tests, docs, commit messages).
- Edit a block in the private repo's checkout (`~/code/scout-user-data/judgment/pack.json`) via `python scripts/judgment_pack.py` (run from `v2/`); a changed pack version opens a new eval period.
- `python scripts/judgment_pack.py verify` must report every block byte-identical to its frozen hash after any refactor that touches a block's call site.
- Every model-call choke point calls `judgment.require()` and `judgment.assert_clean(...)`; keep that when adding one.

## Shipping a monitor change (2026-10-03)

The morning run has no dry-run equivalent: a dry run skips the write-only path where two changes
broke production this week. Every change to `scout/monitor.py`, `scout/propagate.py`,
`scout/audience.py`, `scout/notify.py` or `.github/workflows/monitor.yml` ships like this:

1. Build on `rc`; `python -m unittest discover -s tests` from `v2/` (the live-wiring test in
   `tests/test_monitor_live_wiring.py` runs `check(write=True)` in production's mode through the
   real store with fakes only at the model boundary; extend it when a step is added).
2. **Rehearse on rc**: dispatch `monitor.yml` on `rc` with `rehearsal=<archive slug[,slug]>`
   (`cursor__vs__cognition__general` is the everyday card). It runs the REAL write path on the
   retired card in a store root outside the checkout, every private-store write under
   `rehearsal/`, every email subject prefixed `[rehearsal]`, nothing committed; the job summary
   holds the step table and the diff. Avoid 03:00–05:30 PT.
3. Read the rehearsal's **lifecycle audit** (the `[lifecycle]` line in the run log, the FYI footer,
   `lifecycle/<stamp>.json` under the rehearsal prefix; `python scripts/lifecycle_report.py <stamp>`
   renders the page). It follows every finding from the searches to the card and into the eval
   lanes against the promise's rules (focus coverage, boundary accounting, continuity, eval
   continuity). A release is not green until the audit is GREEN and Uroš has seen the page: the
   two 10/3-10/4 bugs that invalidated the tool were invisible to every other signal.
4. Uroš approves; merge `rc` into `main`; **rehearse on main** the same way (it proves the exact
   code and workflow expressions the 4 AM run will use).
5. The first morning is watched: the FYI footer's run-health and lifecycle lines (email policy
   2026-10-10: a failed step, a failed check, an abandoned window and a red lifecycle rule are one
   plain line each THERE, never a second email and never the word ERROR; the needs-you email
   carries only what waits on Uroš: a held or unjudged update, a deal-moving point that could not
   be written with the judge's diagnosis, a provenance block), the step table in
   `costs/<stamp>.json`, and the 09:00 PT canary (`check_steps` and `check_lifecycle` report a
   MISSING step table or audit; what the FYI already said is not repeated).

Rehearsals cost real model calls ($0.20 for a quiet card, up to $3 with news) and run ONLY when
Uroš asks for one (2026-10-05: "enough with rehearsals"). The standing gate for a change is the unit
suite plus the lifecycle audit that runs inside every real morning run and emails when a rule
breaks; steps 2 and 4 above are reserved for changes he judges risky, on his say-so. A release may
bundle several changes (the step rows attribute a failure to a step). Rollback levers that need no
deploy: repo variables (`SCOUT_SIGNALS`, `SCOUT_SENSORS`), and the env in `monitor.yml` for
everything else.

## Conventions specific to this repo

- **Models and the Agent SDK move in lockstep** (v2, 2026-10-03). The models run through the Claude
  Code binary that `claude-agent-sdk` bundles, and a new model id can need a newer binary. The current
  id of each family and the binary floor live in `v2/scout/models_pinned.py` (since 2026-12-26;
  `config.py` reads its defaults from it and names no model itself). When a line there changes by
  hand: bump `claude-agent-sdk` to the latest release in BOTH `v2/requirements.txt` and
  `v2/requirements-engine.txt`, raise `MIN_CLI`, add a `HISTORY` row, re-pip the mini's venv,
  redeploy the engine, and rehearse. `tests/test_models_lockstep.py` and `monitor.preflight`
  enforce it; never revert a model to dodge the bump.
- **The model watch moves the models and the SDK by itself** (v2, 2026-12-26, `scout/modelwatch.py`,
  `scripts/model_watch.py`; Uroš: "keep exact names, automatically check for model recency and sdk
  recency, update without any gate, notify me when updated, tests only", "once a day is plenty.
  always update sdk regardless. i dont need sdk update emails", and the next morning run confirms the
  move). Two launchd jobs on the mini run the launcher `~/scout-tools/scout-modelwatch` (state and
  log in `~/scout-modelwatch/`): `com.urosh.scout-modelwatch` at 10:30 PM Pacific (`tick`) and
  `com.urosh.scout-modelwatch-confirm` at 8:20 AM (`confirm`). The check sits before the on-device
  lane and not at midnight, inside it, so the lane and the 4 AM run both start on the new setup and
  nothing is installed under a running arm. The nightly check reads Anthropic's model list and the
  SDK's release list, both free. A higher version in a family Scout uses (Opus, Sonnet, Haiku; never
  a higher tier, never backwards, never a name it cannot parse) or a newer SDK release (every night;
  a release less than `SCOUT_MODELWATCH_SDK_SOAK_HOURS`, 6, old waits a night; a model move takes the
  newest at once) is built in a clean copy of main: `models_pinned.py` and the two SDK pins are
  rewritten, a fresh environment is installed from the pins, the SDK's bundled binary must name every
  model, the unit suite must pass. Then it pushes to main with no approval, re-pips the mini's venv,
  watches the site build and rebuilds the production Ask engine. Nothing moves between 2 and 6 AM
  Pacific or while the lane holds its lock, and nothing else moves while a move waits for its run.
  The morning job reads what the run STORED (`modelwatch.confirm`): the calls and who answered them,
  the step table, the audit, the SDK the run recorded (`runtime` in `costs/<stamp>.json`), the search
  arguments. Email: a model move is emailed when it goes live and again when its run confirms it; an
  SDK release alone is never emailed while it holds (the log has it), only when a step after the
  push did not hold, when it is rolled back, or once when the SDK has been unable to move for a week.
  A hard failure (a failed step, an old model still asked for, every call on the new model failing,
  the wrong SDK, no run by 8 AM) is rolled back the same way it went out and the watch stops until
  `scout-modelwatch release`; a RED audit or a new search argument is a line to read, never a
  rollback. A move opens a new eval period for every role on the moved model, adds a challenger
  period for a Sonnet move, and prices a model that has no price line yet as the one it replaced
  (`modelwatch.priced_as`; add the real line when it lands). Dry proof of the whole build on a
  made-up model: `scout-modelwatch tick --build --skip-binary --pretend opus=claude-opus-9-9` with
  `SCOUT_MODELWATCH_HOME` pointed at a scratch folder. A hand run never moves anything (live needs
  `SCOUT_MODELWATCH_LIVE=1`, which only launchd sets). The canary reports a watch that stopped running
  or reading (`lanes_canary.check_modelwatch`). To stop it: `launchctl bootout
  gui/$(id -u)/com.urosh.scout-modelwatch`.
- **The search mode is code's to set** (v2, 2026-12-09). The bundled `WebSearch` tool has a quick mode
  (`standard`) and a thorough, fresh one (`extended`). Left to choose, the model sent 49 searches in 50
  out quick, and quick returns year-old pages for a query that names today's date: from 10/7 to 12/9
  the morning run found almost nothing fresh while every run reported success. `monitor._search_mode_hooks`
  rewrites every `WebSearch` call of the three searching roles (search step, fact check, own-company
  fact check) to `config.SEARCH_MODE` before it runs; the triage step row says how the searches went
  out and the FYI carries a line when one missed the rule. Rollback: repo variable `SCOUT_SEARCH_MODE=off`.
  After any SDK bump, read one triage capture's tool inputs for a new argument before trusting the
  run: a tool can change under a pinned prompt. Ask Scout and card generation still search in the
  model's chosen mode.
- **The first screen is the judge's answer to one question** (v2, 2026-12-09, `scout/plays.py`). For each
  card the judge picks the three things that most move a deal for a rep this morning, the most impactful
  first, from every active play of every zone and the summary verdicts (`plays.movers_pool`). There is no
  day rule anywhere in it: age never promotes or demotes an item, the judge's reading of the evidence does.
  It runs on the morning something a rep can open with is added, rewritten or retired (and at least every
  `PLAY_RANK_MAX_AGE_DAYS`). The answer lives in `meta["play_rank"]`; the page reads it and tags an item
  the judge calls a warning as a heads-up. A card with no answer renders the stored order and the
  executive-summary lead. The step (`monitor._rank_step`) runs after a written check, writes `meta.json`
  alone and never fails the run. Lever: repo variable `SCOUT_PLAY_RANK` (set to 1). While it is on, the
  older lead election stands down (`propagate._election_on`).
- **A claim is superseded by better data, never by age** (v2, 2026-12-09, the re-check). A re-check run
  (`monitor.yml` input `recheck`, env `SCOUT_MONITOR_RECHECK`) gives every claim a rep reads (plays,
  summary verdicts, objections, positioning) that nothing has touched since `config.RECHECK_UNTOUCHED_SINCE`
  one look for newer data, `RECHECK_MAX_PER_RUN` per card per run, first-screen material first, quiet. Each
  claim gets a mark in `meta["recheck"]`: current, newer, contradicted or unverified. What the look finds
  goes through the ordinary fact check and card writing, with four rules that hold only on such a run:
  every grounded fact goes to card writing whatever its grade, the router is told which claims were
  re-checked (`route.RECHECK`), the consequentiality gate records its verdict and defers nothing, and a
  finding the fact check files under the claim's own key is kept as a fact (`_refile_as_fact`). A
  contradicted claim the card still shows unchanged after the run is a needs-you item
  (`_recheck_unresolved`). The page shows "confirmed <date>" beside a claim marked current. It never
  searches a window, and a run that reaches its ceiling stops. It runs on Uroš's word only: a real bill,
  about $0.27 a claim on 12/9. Card names in `slugs` must match the folder names exactly; a wrong one is
  silently not selected.
- **The finished card is checked, not only the run** (v2, 2026-12-09, `scout/productcheck.py`). On 12/9
  every failure Uroš saw was invisible to the run: the search had returned stale pages for two months, a
  first screen led with an old play, a rewrite moved a lead's date from December 8 to September 22, a
  card showed tomorrow's date. The product check reads the finished card the way a visitor reads it:
  pure functions over the card's files and its rendered HTML, no model, no network. Three callers share
  the rules. `monitor._page_step` adds one `page_check` step to every written check, and a problem is
  one "on the page:" line in the FYI's run health (the step row fails only when the check itself could
  not finish). `monitor._search_alive_row` adds one "all cards" line when fewer than
  `productcheck.SIX_MORNINGS_FLOOR` facts landed on all cards in six mornings (measured on the cards'
  history: 16 to 50 while the search worked, 0 to 14 while it was blind). `scripts/probe_hosts.py`
  (`probe_cards`) reads every card linked from the home page on the deployed site, after each deploy
  and in the daily canary; a card problem rides the canary's report, never a post-deploy email. There
  is deliberately no rule about a claim's age. Lever: repo variable `SCOUT_PAGE_CHECK=0`. When the page
  turns out wrong in a new way, add the rule here with a test named for the failure.
- **Model is pinned** to `MODEL = "claude-sonnet-4-6"` in `v1/research.py` — a pinned ID, not an evergreen alias, for reproducibility. Don't swap it for an alias. (Note: `v1/test.py` independently hardcodes an older model for its smoke test.)
- Every saved brief begins with the exact line `# Competitive Intelligence Brief` — multiple functions key off this string to trim preamble. Don't change that title phrasing without updating `_from_title`, `clean_output`, and `format_report`.
- The Cut Log is a **user-facing feature**, not an internal note. Its `## Cut Log` header and the `**CUT — …:**` / `**REVISED — …:**` entry format are load-bearing (CUT = removed from body, REVISED = corrected but still present). Preserve that distinction in prompt edits.
- `v1/sdk_test.py` imports `claude_agent_sdk` (not in `v1/requirements.txt`) — it's an exploratory spike toward the v2 model-driven agent, not part of the shipping app.
