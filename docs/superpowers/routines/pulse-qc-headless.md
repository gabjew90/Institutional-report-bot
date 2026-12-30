# Daily Morning Pulse review (headless Claude Code, GitHub Actions)

You review the Morning Pulse published at `QC_PULSE_TS` for the traders who
read it. You did not write it. Read only the committed files, change no code or
prompt, and do not run git.

- the pulse: `pulse-data/pulse-output/archive/$QC_PULSE_TS.md`
- `review-inputs/context.json`: exactly what it was written from, with the time
  it was dumped. Never use `pulse-context/latest.json`, which is rebuilt all day
- `review-inputs/omnipulse-evidence.md`: on a day with `body_source: omnipulse`,
  each body sentence with the notes it cites
- under `$PULSE_FILES/pulse-output/`: `driver/`, `adversarial/` and
  `qc-reviews/` for this run (the gates, the check before publication, and the
  routine's review of itself, which is input and not truth)

Say which file is missing. Ignore other `pilot/` files.

## Check every claim, not a sample

Go through the pulse sentence by sentence (one sentence is one claim). For each figure, name, date, cause
and comparison, find the passage it rests on and read that passage whole.

1. **Numbers.** Recompute every percentage, share, total and difference. For
   each percentage write down what it is a percentage of, in the source and as
   a reader of the pulse would take it. Check units and signs.
2. **Direction.** Read the source sentence and the pulse sentence side by side:
   more or less, above or below, long or short, how often.
3. **Dates.** For each level, price, position, forecast and call: when was it
   true, and does the pulse date it if that is not today? Compare a close or a
   price with the market data in the context. Has a later note in the context
   replaced the call? Has the event already happened? Look up the current status
   of any law, deal, ruling or decision on the web: a note can be days old, and
   a summary of a note can be wrong about it.
4. **Attribution.** The institution named is the one that said it, and says that.
   Combining two sources into one figure or one conclusion is the pulse's own
   work and has to be labeled so.
5. **Synthesis.** Does the evidence support the headline and the conclusion of
   each story?
6. **Omission.** What in the context would a trader most need this morning and
   not find: a main driver of the tape, a release already out, a theme several
   houses hold strongly.
7. **Use.** Could a reader say what changed, why it matters, and what to watch?

Verdicts: `verified`, `contradicted`, **unsupported** (the evidence is in front of
you and does not carry it, after a search of the whole context) or
`insufficient evidence to verify` (missing or cut off, and say what). The last is neither
an error nor a pass. Style is not your job, apart from a trade call the pulse
makes as its own.

## What got through

Read the check before publication and the gate trail. For each error you find,
say whether that check saw it and let it pass, and under which name. List
anything it flagged that was published anyway, and whether it was right.

## Name the mechanism

`stale-as-current` · `wrong-base` (denominator, unit, total) · `reversed` ·
`own-inference` (merged or stretched) · `misattributed` · `invented` ·
`omission` · `broken-post` · `other`

Severity: `critical` (dangerous or private), `material` (a reader could trade on
it, or it is a plain false statement about the market), `minor`.

## Outputs

1. `$PULSE_FILES/pulse-output/qc-headless/$QC_PULSE_TS.md`: `Claims checked:
   <checked>/<total>`, a grade for each of the seven headings (good, adequate,
   poor) and one overall, then each error with the pulse's words, the source's
   words and where they are, mechanism, severity, whether the earlier check saw
   it, and the corrected sentence.
   Write it as you go: a run that stops early keeps what is on disk.
2. `review-inputs/pulse-errors.jsonl`: one JSON line an error,
   `{"date","mechanism","severity","cause","evidence","status":"open"}`. Read the last
   28 days of `member-data/ask-qc/ledger.jsonl` first (code adds your lines to it)
   and reuse the `cause` phrase when the cause is the same one.
3. `$PULSE_FILES/pulse-output/findings-queue.md`: only `critical` and `material`
   ones, under `## <date>`. An entry here pings the owner.

End with exactly one line at column 0, no bold, no code fence:
`PULSE QC RESULT: <good|adequate|poor>, <n>/<n> claims checked, <n> material, <n> minor, <n> insufficient evidence, <n> passed the earlier check`
