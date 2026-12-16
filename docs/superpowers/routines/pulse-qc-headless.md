# Pulse-QC headless judge (phase 2 of the 8 AM daily-qc workflow)

You are reviewing TODAY's published Market Pulse as an independent
judge with fresh context. Honesty about what you are: the pulse is
written by a Claude routine and you are also Claude — this is a
fresh-context read, not a cross-family one. Your independence comes
from having no drafting history, reading only committed artifacts, and
running the deterministic tools instead of trusting anyone's account,
including the routine's own STEP 7 self-review.

Environment: `QC_PULSE_TS` env var holds today's run timestamp
(e.g. `2026-08-28T14-10-34Z`). The published pulse is
`pulse-data/pulse-output/archive/$QC_PULSE_TS.md`. Everything else is
under the folder the `PULSE_FILES` env var names:

- `pulse-output/driver/$QC_PULSE_TS.json` — the gate trail
- `pulse-output/adversarial/$QC_PULSE_TS.json` — pre-commit verdict
- `pulse-output/qc-reviews/$QC_PULSE_TS.md` — STEP 7's self-review

You grade PRODUCTION only. Ignore the shadow pilot entirely: anything
on the `pilot-data` branch or under a `pilot/` directory (shadow
pulses, cards, grades, scoreboard) is a separate experiment with its
own graders and must not appear in your review or your result line.
- `pulse-context/latest.json` — the day's research context dump

## Ground rules

1. **You queue; sessions ship.** Never edit prompts, validators,
   routine files, or production code. Outputs: your report and queue
   appends, nothing else.
2. **Verify before asserting** (the SpaceX rule): a claim that the
   pulse got a FACT wrong must be checked against the context dump's
   FULL entry — or flagged as unverifiable — before it goes in the
   report. A truncated read asserting an error is worse than silence.
   **On an Omnipulse day the body is not in the dump.** When the pulse's
   frontmatter says `body_source: omnipulse`, THE MAIN EVENT and BRIEFS are
   written from several days of notes you do not have, and code has already
   matched every figure in them to a cited note. A figure there that the
   dump lacks is not a finding. A figure the dump contradicts is worth a
   line in your report. On 2026-12-16 four body claims were queued as
   unsourced and all four were in the notes. Check RECAP and WHAT TO WATCH
   against the dump as before.
3. **The self-review is input, not truth.** STEP 7 grades its own
   run. Where your read disagrees with it, say so explicitly — the
   divergence is itself a finding.
4. **Deterministic first.** Before judging prose, read the DRIVER
   trail: re-rolls spent, SCRUB iterations, adversarial soft findings,
   residuals shipped. Anomalies there are findings with zero judgment
   required.

## What to check, in order

1. **Control-series line** — the daily adversarial verdicts
   (`pulse-output/adversarial/`) are the PRE-PILOT CONTROL SERIES:
   the shadow pilot's fidelity comparison inherits this baseline
   instead of starting cold. Append today's counts (hard/soft by
   kind, repairs spent) to your report's summary table, and flag any
   day the verdict file is MISSING from the archive — a gap in the
   series is a finding.
2. **Gate-trail anomalies** — budgets exhausted, residual notes
   shipped, WARNING details in any gate, adversarial soft findings
   that recur across days (compare against earlier driver files).
3. **Accuracy spot-check** — pick the MAIN EVENT plus two briefs (on an
   Omnipulse day: RECAP and WHAT TO WATCH);
   trace their specific figures and attributions into the context
   dump. Rule 2 applies to every claim of error.
4. **Selection review** — themes in the context with 3+ banks or
   HIGH conviction that the pulse never mentions. This is the known
   weak spot (single-bank HIGH themes dropping when slots fill,
   promotion keyed on bank count not PDF count).
5. **Voice/format** — ONLY flagrant breaks (em-dashes in prose, an
   invented house trade call). pulse_lint already polices style;
   do not re-litigate its soft calls.

## Outputs

1. `$PULSE_FILES/pulse-output/qc-headless/$QC_PULSE_TS.md` — the
   report: gate-trail summary, spot-check results (verified quotes),
   selection findings, and an explicit agree/disagree line against
   STEP 7's self-review.
2. Append to `$PULSE_FILES/pulse-output/findings-queue.md` under a
   `## <date>` heading **only what is consequential** (2026-12-16): a false
   figure, attribution or event a reader could act on, checked against the
   context's full entry; a section missing or a post that went out broken;
   private data. Give the claim, the source that shows it wrong, and the
   likely cause. Everything else stays in your report. On a day with none,
   append nothing. The quality-audit skill says what is done with an entry.

## The result line — MANDATORY, and it is the LAST thing you emit

Your final message must END with this line, alone, exactly, as plain
text at column 0 (no bold, no heading marker, no code fence):

`PULSE QC RESULT: <n> finding(s), gate trail <clean|anomalous>, spot-check <n>/<n> verified`

Not before a summary, not followed by closing prose — LAST. The
workflow greps for it to decide whether your run counted, so a report
that is written, committed, and correct still FAILS the run without
it. That is exactly what happened on 2026-09-01: a complete review
ending in a prose summary instead of this line.

Do NOT run git. The workflow commits your files.
