# The research layer (2026-10-01)

A perpetual layer on top of the evals: whenever the live judge and the local models disagree on a
verdict, a stronger, different model (the arbiter: the current Opus, `models_pinned.OPUS`, Opus 5.6 since 2026-12-24) settles the truth from the facts the
proposer had (web search allowed, capped, only when the facts cannot settle a point), then grades
every side's reasoning, anonymised, on who reasoned best for the tool's goal and why the others
failed, in a fixed failure vocabulary. Uroš reads three things per item (the edit and its decisive
facts, the ruling, the diagnosis) and ratifies or overrules; ratified rulings become labels, unread
ones stay a separate line. Decided with Uroš on 2026-10-01 after a three-item calibration.

- Code: `scout/arbiter.py` (context from the captured judge call, anonymised arms, the call, records,
  ratification), `scripts/run_arbiter.py` (daily caps: per item, $5 and 20 items a day,
  `research/arbiter_state.json`), `scout/research.py` (aggregates), `scripts/research_report.py`.
- Records: `research/arbiter/<YYYY-MM>/<delta_id>.json` in the private store.
- Runs: on the mini at the end of the nightly replay (`~/scout-replay/run.sh`, fires 23:00 PT, "--- arbiter ---").
- Review: `~/scout-tools/scout-labels` queue 0 (Enter = agree; `overrule confirm|reject <why>`).
- One ruling per card place per run (2026-12-26, `arbiter.settle_places`). Every rewrite of the same
  place on a card is its own judge call, and until this date each call a local model disagreed on
  was ruled on and read by Uroš: the 12/25 and 12/26 runs gave him 9 rulings on 4 places, all on
  one source, and in December 68 of 177 rulings ($6.07 of $15.33) were another draft of a place
  already ruled on in the same run. Now a place (run, card, section, key) is settled by one item:
  its latest draft with a human truth, else the latest draft already ruled on, else the latest draft
  anyone disagreed on. The other drafts get a marker row in `shadow_models/labels.jsonl` with no
  truth and `repeat_of` naming the item that stands for them, so they are never ruled on, never
  pending and never counted (`_score_cell` counts a row only when it has a truth). The rule is
  applied to drafts labelled before it existed too: a truth on a draft that no longer stands is
  kept inside its marker (`set_aside`) and stops counting, so one period is never counted two ways.
  `research.report` sets rulings on marked drafts aside in every month and keeps them in the cost
  line. What it does not change: the agreement rate still counts every judge call.
- Digest: `~/scout-tools/scout-research`; the check-in brief carries the short form (card 4).

What is tracked (an AI lab's view): variance (how often each arm disagrees with the live model,
per role), outcomes vs the arbiter (right/wrong per side, the live judge included), causes (the
failure modes and how often, per arm), human review of the arbiter (agreed / overruled / pending;
the overrule rate is the arbiter's own error rate), by period (settings drift), by prompt size
(does the big picture get lost in long prompts), cost.

Failure vocabulary (add, never rename): overreach, invented_contrast, missed_materiality,
wrong_section, misread_rule, right_for_wrong_reason, ignored_fact, fidelity_loss.

Independence: the arbiter is a different and stronger model than the live judge (Opus 4.8), it
never sees which side is which, and it never changes a card. The local models receive the live
judge's exact system and user prompt (byte-identical, verified 2026-10-01); what differs is an
enforced JSON schema on their output, their thinking settings, and capacity.
