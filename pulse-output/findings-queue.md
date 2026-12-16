# Pulse findings queue

Appended by the daily-qc pulse judge (8 AM Pacific), one heading per
graded run. Entries are removed by the work session that ships or
rejects them — never by the judge.

## Seeded 2026-08-28 — open items from the 2026-08-21 QC review

These four sat in a QC review (and a session-memory note) for a week
with no owner, which is the failure mode this queue exists to end.

- **prompt-session / pilot-territory** — HIGH-CONVICTION single-bank
  themes (memory, copper) dropped two runs straight: no escalation
  path when theme slots fill. The claim-card redesign's ledger owns
  the structural fix; a slot-pressure escape hatch in DRAFT is the
  interim option.
- **deterministic-fixable** — thin-2bank promotion keys on bank
  count and is blind to PDF count (Jackson Hole cluster blocked as
  thin on 7 PDFs). The promotion rule is code; a PDF-count OR-term is
  a scripted change with a fixture.
- **deterministic-fixable** — volume gate: 26 PDFs consumed while 51
  were available at 14:31 (restart-on-delta suggestion from the 8/21
  QC). Driver/gate change.
- **observation** — progress events (pulse-output/progress/) dead
  since 8/19; the routine-side PAT for the urllib PUT rotated.
  Observability only; the driver artifacts now cover most of what
  progress events showed.

## 2026-08-31 — headless QC on 2026-08-31T14-07-12Z

Full report: `pulse-output/qc-headless/2026-08-31T14-07-12Z.md`.

- **prompt-session** — DRAFT fabricated a Treasury yield data point in
  the MAIN EVENT: "the 2-year yield jumped 11 basis points to 4.34%"
  (RECAP + MAIN EVENT, both instances). No 2-year yield series exists
  in this pipeline's live market data (only 5Y/10Y/30Y), and the only
  "11 bps" figure anywhere in the run's research corpus is a
  **30-year** yield move tied to a **different event** (Warsh's July
  FOMC presser, not this weekend's Jackson Hole speech). Present in
  DRAFT before EDIT touched it; survived 3 adversarial passes, SCRUB,
  and both validate gates untouched. This is the load-bearing evidence
  for the MAIN EVENT's central claim (yield curve shape = hiking cycle
  not inflation) and neither the adversarial checker nor STEP 7's
  self-review caught it. Needs a DRAFT/AUDIT constraint: any cited
  yield-curve point/change must match a `key_data_points` entry on
  tenor + metric + figure, not just figure.
- **prompt-session** — same EDIT attribution-stripping pattern STEP 7
  already flagged (Bloomberg 4→0, Goldman 13→10) also produced a
  shipped defect, not just internal deletions: "moved from roughly 35%
  to between 58% and 60% (JPMorgan)" credits both numbers to JPMorgan,
  but 58% is JPMorgan's figure and 60% is Bloomberg's independent one.
  Fold into whatever prompt-level fix addresses the attribution-count
  stripping — the fix needs to also cover ranges that splice two
  banks' numbers under one name.
- **deterministic-fixable** — corroborates STEP 7's find with
  independent verification: `hyperscaler financial impacts` (4
  sources: ZeroHedge, "Tyler Durden (ZeroHedge) / Morgan Stanley",
  Goldman Sachs, The Market Ear) confirmed zero representation in the
  final pulse. The Morgan Stanley presence lives only inside a
  composite source-label string in the adjudication input, consistent
  with STEP 7's diagnosis that the `falsifiable_prediction bank not in
  inputs or agency whitelist` validator can't match it. Widen the bank
  check to the theme's own cluster bank list; degrade discard to
  field-null instead of killing the whole theme.
- **deterministic-fixable** — `pulse-context/latest.json` is not
  scoped per-run; it gets overwritten by whichever pulse invocation
  (scheduled or manual/test) runs last that day. Today's file reflects
  a 20:31 UTC manual run (44 PDFs, last-24h) instead of the 14:07
  scheduled run's actual 64-PDF context. This makes it unsafe as a
  verification artifact for any headless QC run later in the day, and
  it produced a false lead on this run (a quote that looked
  unsourced in `latest.json` was fully sourced in the run-scoped
  `agent-io/$TS/edit-prompt.txt`). Either stop overwriting `latest.json`
  intraday, or point QC instructions at the per-run-timestamped
  artifacts (`qc-inputs/$TS.adjudication-inputs.json`,
  `agent-io/$TS/*.txt`) instead.
- **deterministic-fixable** — the adversarial-verdict control-series
  directory (`pulse-output/adversarial/`) isn't written to
  consistently: 2026-08-28's verdict landed at
  `qc-inputs/2026-08-28T14-10-34Z.adversarial-verdict.json` instead,
  and would be silently missed by anything that only reads
  `pulse-output/adversarial/`. Separately, today's stored verdict file
  is the post-repair recheck (`{"findings": []}`) — the original 2
  hard findings that triggered the two repair rounds aren't preserved
  as their own artifact anywhere. If the shadow-pilot fidelity
  comparison needs "did the checker catch anything pre-repair" as a
  signal, that data point currently only survives inside the driver
  JSON's `detail` strings, not as structured data.
- **observation** — STEP 7's self-review calls `ai deflationary
  impact` a "(6 banks)" theme with zero final representation, ranking
  it alongside the confirmed `hyperscaler financial impacts` miss. Per
  the same `qc-inputs` adjudication file STEP 7 used, this theme's
  `theme_stances` show exactly one named bank (Apollo) plus eight
  generic `"multiple desks (unattributed)"` entries — not six distinct
  named banks. Couldn't reproduce STEP 7's count. Not filing as a
  correctness bug since it's possibly just a miscount in prose, but
  worth someone checking where the "6 banks" figure came from before
  it's used to justify a fix — the severity ordering between this
  theme and the hyperscaler miss may be backwards.

## 2026-09-01 — headless QC on 2026-09-01T14-09-32Z

Full report: `pulse-output/qc-headless/2026-09-01T14-09-32Z.md`. STEP 7's
self-review this fire was unusually thorough (`qc-reviews/2026-09-01T14-09-32Z.md`)
and I independently verified its central claims from `pending-adjudications.json`
and the drafts/pre-scrub diff rather than taking them on faith; no disagreements
on substance. Below are the items that are new or that cross a confirmation
threshold today.

- **deterministic-fixable** — `pulse-context/latest.json` overwritten-by-later-run
  staleness bug, now confirmed **2/2** (first flagged 2026-08-31, recurs today:
  `dumped_at_utc` in `latest.json` is 2026-09-01T18:12:28Z / 59 PDFs / last-24h,
  while this run's actual scheduled dump was 13:37:33Z / 57 PDFs, per the archive
  frontmatter). Two confirmed occurrences is enough to stop treating this as
  "worth tracking" — it's systemic. Either stop overwriting `latest.json`
  intraday, or repoint QC/verification tooling at the run-scoped
  `pulse-output/pending-adjudications/$TS.json` / `drafts/$TS.md` /
  `pre-scrub/$TS.md` (which is what today's headless QC used instead, and it
  worked fine as a substitute).
- **deterministic-fixable** — `slot-stat-overlap` lint false positive, now
  confirmed **5/5** sampled days (2026-08-27 "15%", 08-28 "3%", 08-31 "4%"/"34%",
  09-01 "40%"). Today's instance verified by hand: the two citing sentences
  ("OpenAI and Anthropic could absorb 40% to 50% of all incremental computing
  power" vs. "roughly 40% of the S&P 500 enters the... buyback blackout window")
  share nothing but a round number. STEP 7's proposed fix (key on `(value, unit,
  nearest subject noun)` instead of the bare numeral, in
  `scripts/pulse_lint.py :: _check_slot_stat_overlap`) is already written up with
  scope in today's qc-reviews file — promoting from "worth tracking" to "should
  ship" given the every-single-day recurrence.
- **deterministic-fixable** — duplicate "highest since January 2025" superlative
  attached to two different 10-year Treasury yield figures in the same pulse:
  RECAP says 4.78% is "its highest since January 2025," the MAIN EVENT bullet
  says 4.75% (Monday's close) is "its highest since January 2025." Both survived
  all four adversarial repair rounds untouched — the repairs fixed the *date*
  attribution on the 4.75% figure (Friday→Monday) but nobody checked the two
  superlatives against each other. Needs either a deterministic check (two
  distinct figures for the same series+metric both claiming the same superlative
  in one document is always a contradiction) or folding into the adversarial
  checker's remit, since it's exactly the kind of cross-reference error that
  checker already catches for dates/attributions.
- **observation** — the Jackson Hole discard (composite source-string bug,
  `_is_valid_source` at `synthesis-routine.md:1212`, already fully written up by
  STEP 7 with scope/fix) and the "Jackson Hole never named in the final despite
  being the MAIN EVENT's entire basis" reader-comprehension defect are the same
  failure surfacing twice, confirmed via `pending-adjudications.json`'s
  `discarded_themes` reason string matching the theme's own `banks_for` list.
  Not filing as a separate item — STEP 7's queued fix for the source-string bug
  should be understood as also fixing the naming gap, since the discarded
  theme's `facts_agreed` block is where "Jackson Hole" as a proper noun lives in
  the pipeline. Worth confirming next run that a fix restores the name, not just
  the theme's validation status.

## 2026-09-02 — headless QC on 2026-09-02T14-08-29Z

Full report: `pulse-output/qc-headless/2026-09-02T14-08-29Z.md`. STEP 7's
self-review this run was again unusually thorough
(`qc-reviews/2026-09-02T14-08-29Z.md`); I independently verified its core
claims against `pulse-context/latest.json`'s `analyses_json` by direct grep
rather than trusting the self-review, and found no disagreement on substance.
Items below are new, or cross a confirmation threshold today.

- **prompt-session** — "highest since January 2025" is a recurring wrong
  anchor for the 10-year Treasury yield, now confirmed **2/2 consecutive
  scheduled pulses** (2026-09-01, 2026-09-02) with a known-correct answer.
  Today's corpus is unambiguous and internally consistent across two
  independent PDFs that the correct anchor is **October 2023**
  (`"US 10yr Treasury yield reached 4.80%, the highest level since October
  2023"` — Deutsche Bank; corroborated by a second PDF referencing "the
  October 2023 yield peak of 4.99%"). Nothing in either day's corpus contains
  "January 2025" for this figure. 2026-08-31's pulse discusses the same yield
  curve without this phrase at all, so it isn't a standing error — it started
  2026-09-01 and repeated 2026-09-02 with a different yield reading each time
  (4.78%/4.75% then 4.80%/4.79%). STEP 7's 2026-09-01 entry on this (filed as
  "duplicate superlative attached to two different figures," proposing a
  same-document cross-reference check) treated it as an unresolved two-way
  conflict with no known-correct value. Having checked the corpus directly,
  it isn't ambiguous — October 2023 is right, January 2025 is wrong, and the
  fact it's the same wrong phrase two days running with different underlying
  figures suggests EDIT/RECAP-authoring may be carrying phrasing from the
  previous day's own published pulse rather than deriving it fresh from the
  current corpus each run. Needs a DRAFT/AUDIT-side fix, not just a
  same-document consistency check.
- **deterministic-fixable** — `pulse-context/latest.json`
  overwritten-by-later-run staleness bug, now confirmed **3/3** occurrences
  (2026-08-31, 2026-09-01, 2026-09-02). Today's instance: `latest.json`'s
  `dumped_at_utc` is `2026-09-02T18:14:32Z` / 55 PDFs / last-24h window, while
  the archived pulse's own frontmatter shows `dumped_at_utc
  2026-09-02T13:55:21Z` / 29 PDFs / since-last-pulse window — a ~4.5 hour-later,
  differently-windowed dump. Practical cost today: RECAP's live price
  percentages were unverifiable against this artifact (the stale snapshot's
  numbers differ from the published ones by normal intraday drift, not error,
  but I can't prove that without a timestamp-matched snapshot). Three
  confirmed occurrences across three different sessions' QC reviews is past
  "worth tracking" — either stop overwriting `latest.json` intraday, or point
  QC tooling at the run-scoped `pulse-output/drafts/$TS.md` /
  `pre-scrub/$TS.md` artifacts the way 2026-09-01's QC did as a workaround.
- **observation** — `pulse-output/adversarial/2026-08-28T14-10-34Z.json` is
  missing from disk even though that day's driver trail proves the gate ran
  and recorded a result inline (`"0 hard findings, 4 soft (recorded)"` at
  2026-08-28T14:33:28Z). Distinct from 2026-08-24 through 2026-08-26, where
  `gates.adversarial` is `null` because the gate didn't exist in the routine
  yet — 08-28 is a case where the result existed and the standalone verdict
  file wasn't persisted. Low priority (one historical day, control-series
  completeness only) but worth a one-line check in whatever writes that file
  to confirm it isn't silently dropping writes on other days too.
  **Correction (2026-09-04 QC):** the file isn't missing — it's at
  `pulse-output/qc-inputs/2026-08-28T14-10-34Z.adversarial-verdict.json`,
  a different directory and filename suffix than every other day's
  `pulse-output/adversarial/$TS.json`. Not a dropped write, just an
  inconsistent path convention on that one day. Downgrading this item's
  urgency accordingly — still worth a one-line consistency fix, but there's
  no data-loss risk to chase.

## 2026-09-04 — headless QC on 2026-09-04T14-07-25Z

Full report: `pulse-output/qc-headless/2026-09-04T14-07-25Z.md`. STEP 7's
self-review (`qc-reviews/2026-09-04T14-07-25Z.md`) was again very thorough;
I independently reproduced its two headline accuracy findings against
primary sources (not just its paraphrase) and both hold up, one of them
more severely than scored. Also found one new sourcing-boundary defect and
escalated the standing `pulse-context/latest.json` staleness item.

- **prompt-session** — fabricated CEO-succession claim in the $ADBE WATCH
  bullet: published pulse says "The succession question is now settled,
  with Anil Chakravarthy named Thursday to replace Shantanu Narayen."
  Verified against the full context dump (`pulse-context/latest.json`, all
  keys, not just `analyses_json`): zero occurrences of "Chakravarthy" or
  "Narayen" anywhere, and the one source on this topic (Deutsche Bank's
  Adobe F3Q preview) says the opposite — "a lack of CEO succession
  clarity." `pulse-output/drafts/2026-09-04T14-07-25Z.md:62` (DRAFT) has
  the correct version ("no clarity on CEO succession"); the fabrication
  first appears in `pulse-output/agent-io/2026-09-04T14-07-25Z/
  adversarial-prompt.txt:90`, meaning EDIT introduced it, and it is
  byte-identical in `adversarial-prompt-2.txt:90` and
  `adversarial-prompt-3.txt:90` — the adversarial checker had three
  chances to catch a direct source inversion with two invented named
  individuals and a specific day, and missed it every round. STEP 7 filed
  this under the same heading as the numeric-provenance-checker gap
  (`_edit_introduced_numbers` in `synthesis-routine.md:2184` is
  numbers-only); that fix (widening the allowed-strings blob) does not
  address this class at all, since nothing here is a number. Needs a
  separate check: named-entity / dated-corporate-action claims introduced
  at EDIT that don't appear in any context source should hard-fail the
  same way an unverified number does. Scope estimate: extract
  proper-noun-plus-date spans from EDIT's diff against DRAFT (a much
  narrower net than full NER — corporate actions read as "named person
  verb'd to/from role, dated"), check each against the context blob the
  numeric checker already uses, flag misses the same way.
- **deterministic-fixable** — RECAP-only sourcing boundary crossed into a
  BRIEF. "Diesel hit a record price as Ukrainian strikes knocked Russian
  refineries offline and Moscow banned exports in response" appears in
  both the RECAP and the diesel BRIEF. The claim is genuinely grounded —
  verbatim in `news_snapshot` (CNBC via Finnhub, 2026-09-04 08:40 EDT) —
  so this is not a hallucination, and STEP 7's grouping of it with the
  ADBE fabrication as "two ungrounded non-numeric assertions" overstates
  it: it's grounded, just in the wrong section. `CLAUDE.md` states "Live
  news... used in RECAP only" as a hard layering rule; the BRIEFS section
  is supposed to derive from research PDFs. A deterministic check
  (BRIEFS-section sentences shouldn't token-match `news_snapshot`-only
  content that has no corresponding PDF source) would catch this class
  without needing a model judgment call.
- **deterministic-fixable, escalated** — `pulse-context/latest.json`
  overwritten-by-later-run staleness, now confirmed for a 4th day
  (08-31, 09-01, 09-02, 09-04; 09-03 unchecked — no `qc-headless` report
  exists for that day, a gap in the review series worth noting on its
  own). Today's dump: `dumped_at_utc 2026-09-04T17:43:47Z`, 23 PDFs,
  `last-24h` window, versus the actual run's `pdf_count: 53` and
  14:07–14:45Z window. Escalating past "RECAP prices unverifiable"
  (2026-09-02's framing): today it also blocked verification of the
  `discovery_audit.promoted` bank/PDF counts STEP 7's selection-review
  section is built on — the dump I read shows only 2 promoted Phase-B
  themes (`treasury bond buybacks` 4 banks/4 PDFs, matching STEP 7
  exactly, and `hormuz strait disruptions` 3 banks/3 PDFs, not the 5
  banks/7 PDFs STEP 7 cites), which is consistent with this being a
  smaller, later, differently-windowed run rather than STEP 7 being
  wrong — but it means a same-day-later QC pass literally cannot check
  the coverage-audit layer against this artifact. Repeating the standing
  recommendation with more urgency: either stop overwriting `latest.json`
  intraday, or write a run-scoped copy (`pulse-context/$QC_PULSE_TS.json`)
  at commit time the way every other artifact in this pipeline is already
  timestamped.
- **observation** — `draft_validate` shipped hard residuals for the first
  time in the 08-27→09-04 sample (`"hard residuals after 2 re-rolls --
  shipping with residuals recorded (budget spent)"`), and no file
  anywhere in `pulse-output/` enumerates what those residuals were — the
  gate trail records that they shipped, not what they are.  Separately,
  today's `lint` gate returned `SKIP_SCRUB` (clean) for the first time in
  the same sample, but STEP 7 already established (and I reproduced) that
  `_check_section_lengths` never executes on this artifact's `## 2.
  INSIGHTS & ALPHA` seam — so part of "clean" is "the check didn't run,"
  not purely "nothing was wrong." And because SCRUB was skipped, there is
  no `pre-scrub/` or `scrubbed/` snapshot for today; the only reason the
  EDIT-stage `_LEANS` rewrite (`$XLE, $SHEL` → `$USO`) was verifiable at
  all is that the adversarial gate happens to log its full prompt
  (including the internal `_LEANS` block) to
  `pulse-output/agent-io/$TS/adversarial-prompt.txt`. That's an
  incidental side effect of one gate's logging, not a designed audit
  trail — if adversarial logging ever changes, a SCRUB-skip day loses all
  visibility into what EDIT produced. Not filing a fix, since I don't
  know which of "persist EDIT output always" vs "persist residual notes
  only when non-empty" is the right shape — flagging so a session with
  routine context can pick one.
- **observation** — three consecutive days now (09-02, 09-03, 09-04)
  fully exhausting the adversarial repair budget (2/2), versus 0-of-2
  spent on 08-27 and 08-28. Not enough data to call this a trend with a
  cause, but worth tracking alongside STEP 7's per-run adversarial notes:
  if the rate of hard findings reaching the adversarial stage keeps
  climbing, the fix belongs upstream of adversarial (DRAFT/EDIT prompt),
  not in adding a third repair round.

## 2026-09-07 — no findings

No pulse ran today (`QC_PULSE_TS` unset, no new `archive/`, `driver/`,
or `adversarial/` file). 2026-09-07 is Labor Day, a full NYSE closure —
independently confirmed (`date.strftime('%A')` = Monday,
`world_context.US_MARKET_HOLIDAYS["2026-09-07"] = "Labor Day"`, and
Labor Day is genuinely the first Monday in September), not just taken
on STEP 7's word. The archive has no gap: last pulse 2026-09-04
(Friday) was already reviewed; 09-05/09-06 are the weekend. Full
report: `pulse-output/qc-headless/2026-09-07T14-06-56Z.md`.

## 2026-09-08

Full report: `pulse-output/qc-headless/2026-09-08T14-07-39Z.md`. Today
shipped one hard misattribution (Goldman/ACA midterm call, correctly
identified by the adversarial checker with a fix already written, and
shipped anyway on budget exhaustion) — self-review's account of this
is independently confirmed against `qc-inputs/2026-09-08…adjudication-inputs.json`
and its own suggested fix (auto-apply a hard finding's populated
`fix` field instead of spending a repair round) is good; not
re-filing it separately, seconding it.

- **deterministic-fixable** — the adversarial repair pass rewrites
  sentences it was never dispatched to fix, as a side effect of fixing
  something else. Verified by diffing each round's
  `agent-io/2026-09-08T14-07-39Z/adversarial-prompt*.txt` snapshot
  against the next: between round 1's input and round 1's output, two
  sentences changed that appear in no finding or residual file — the
  AI brief's "beat AI semiconductors by 5.4 percentage points" became
  "rose 5.4% on the day… about twice its normal daily swing" (a
  relative spread restated as an absolute return, which STEP 7's
  self-review caught but mis-attributed to SCRUB), and the Nasdaq
  close's "a fourth straight year of international lagging" became
  "another leg of geopolitical escalation or more pressure from rising
  bond yields" (a concrete falsifiable cost replaced with unsourced
  narrative). SCRUB ran earlier in the pipeline and left both sentences
  untouched (confirmed by diffing `pre-scrub/` against `scrubbed/`
  directly) — this is a repair-pass defect, not a SCRUB defect.
  - Fix: scope the repair agent's diff to the sentences containing the
    dispatched findings' quoted text; reject or flag the repair output
    if it changes lines that don't overlap any finding's `quote`.
  - Scope: the repair-dispatch step in the synthesis routine (STEP
    5.85's repair branch) plus a diff-check function, ~30-40 lines.
  - Information or capability lost: a repair agent that needs to
    adjust surrounding sentence structure to make a targeted fix read
    naturally (e.g. re-flowing a sentence after removing a clause)
    would be blocked or flagged unnecessarily; the check may need a
    fuzzy overlap window (same sentence) rather than exact substring
    containment.
  - When this would be the wrong call: if the repair agent is
    intentionally allowed house-keeping edits near a fix (e.g.
    tightening a sentence it just shortened) — in which case the fix
    is a stricter dispatch prompt ("touch only the quoted text and
    nothing else"), not a post-hoc diff gate.

- **deterministic-fixable** — the internal `## _LEANS` block's header
  comment (`"internal — TRADE BOARD source, stripped before publish"`)
  misdescribes the architecture and plausibly caused a wrong claim in
  today's self-review. Verified: the published TRADE BOARD (`$VOD,
  $SHEL, $CCJ, $SNOW, $FICO, $RWE`) contains no content that appears
  anywhere in `drafts/` or `stitched/` for this run — it's rendered by
  the bridge from desk-call data at post time, per CLAUDE.md's own
  documented architecture, and `_LEANS` "feeds `pulse_leans` tracking…
  it just no longer reaches the reader." STEP 7's self-review states
  today's Goldman/ACA misattribution "propagated into `_LEANS` and
  therefore into the TRADE BOARD" — the published board never carried
  it (no $XLV line at all).
  - Fix: reword the header to `## _LEANS (internal — pulse_leans
    tracking source, stripped before publish)` or similar, so it no
    longer implies a direct pipe to the rendered TRADE BOARD.
  - Scope: one string, wherever DRAFT_USER/the STITCH template emits
    the `_LEANS` header.
  - Information or capability lost: none — this is a label correction.
  - When this would be the wrong call: if there is a code path (not
    found in `drafts/`, `stitched/`, or CLAUDE.md) where `_LEANS`
    content genuinely does feed the rendered TRADE BOARD under some
    condition this run didn't hit — worth a `grep -rn` for `_LEANS` in
    `report/pulse_sections.py`/the bridge before renaming, to confirm
    it's purely descriptive text and not read programmatically.

- **observation** — `pulse-context/latest.json` staleness, now
  tracked across 08-31, 09-01, 09-02, 09-04, and today (09-08) — a 5th+
  occurrence, 09-03 and 09-07 unchecked/not-applicable. Today's dump:
  `dumped_at_utc 2026-09-08T18:39:36Z`, `pdf_count: 50`,
  `window_cutoff: 2026-09-07T18:39`, versus the actual run's
  `pdf_count: 103` and 14:07–14:48Z window. Worse than previous
  occurrences in one respect: the stale dump's `theme_map` contains
  *none* of the eight themes this run's adjudication actually ran on
  (no `us software ai moat`, `fed credibility rate hike`, `hormuz
  strait disruptions`, etc.) — not a smaller version of the same
  corpus, a visibly different run's output. Worked around today via
  `qc-inputs/$TS.adjudication-inputs.json`, which is correctly
  timestamped and was sufficient for the spot-check in this run, but a
  future QC day where that particular file happens to lack the needed
  theme will hit the same wall the 09-04 QC hit. Repeating the standing
  ask: either stop overwriting `latest.json` intraday, or write a
  run-scoped copy at commit time.

- **observation** — the coverage-audit / Phase A-B clustering section
  of STEP 7's self-review (73-theme ranking, `discovery_audit`,
  near-miss cluster similarity scores) rests on intermediate state
  that is not persisted anywhere under `pulse-output/` for this
  timestamp. `pending-adjudications/2026-09-08…json` only has the 6
  validated/selected themes, not the ranked candidate pool they came
  from. This means no later, artifacts-only QC pass can independently
  verify or dispute that section of any day's self-review — it can
  only be checked by a session with access to the live run's memory.
  Not filing a specific fix since I don't know the right persistence
  shape (the full 73-theme list is a lot of volume for every run) —
  flagging for a session with routine context to size.

## 2026-09-09 — headless QC on 2026-09-09T14-07-56Z

Full report: `pulse-output/qc-headless/2026-09-09T14-07-56Z.md`. STEP
7's self-review was again deep and mostly held up on independent
verification; today's items are two corrections to its accuracy
section (both change the "Trust" framing for the better) plus one
escalation of the standing `latest.json` staleness bug with a concrete
example of it nearly producing a wrong QC conclusion.

- **observation** — STEP 7 scored "A quarter-point increase to 2.65%
  is fully priced" (WHAT TO WATCH) as "the run's one hard accuracy
  failure... a fabricated policy rate," reasoning it's arithmetically
  impossible from the corpus and not a live-data field. Checked
  against the run-scoped `agent-io/2026-09-09T14-07-56Z/
  adversarial-prompt.txt:167`: the economic calendar block carries
  `ECB Interest Rate Decision | est=2.65% | prev=2.4%` verbatim — a
  real Finnhub consensus estimate, injected exactly the way CLAUDE.md
  documents calendar data feeding WHAT TO WATCH. It's also not
  arithmetically impossible: `2.40% + 25bp = 2.65%` lines up with the
  bank-research figures (2.25% → 2.50%) under a standard ~15bp
  ECB deposit/refi corridor spread — plausibly the same hike on two
  differently-named ECB rates, not a contradiction. The real,
  smaller issue: the published bullet never says which rate it means,
  so a reader who saw yesterday's "2.50%" has no way to know today's
  "2.65%" isn't a walk-back. STEP 7's proposed fix (extend
  `consensus-amnesia` to hard-fail a contradicting policy-rate level
  vs. the previous pulse) **should not be built as specified** — it
  would flag this exact case, two independently correct figures for
  different rate benchmarks, as a fabrication. If someone builds this,
  it needs a rate-series identifier (deposit vs. refi vs. whatever
  Finnhub tracks) before it can safely hard-fail.
- **observation** — STEP 7 also flagged the RECAP's "Iran and the US
  hit tankers overnight and into this morning" as a "garbled
  attribution... a reader cannot tell from this sentence who attacked
  whom," reading it against yesterday's Houthi-vs-Saudi framing as if
  today's pulse confused the two events. It didn't: the run's own
  `news_snapshot` carries two live Reuters wires from this morning —
  09:21 EDT "Iran and US hit tankers in biggest wave of attacks on
  shipping since war began" and 09:35 EDT "Oil tanker hit in Iraqi
  waters, as vessels get caught in US-Iran attacks." The RECAP
  sentence is a near-verbatim rendering of the first headline,
  reflecting a genuine overnight escalation beyond yesterday's
  framing. Not a defect — no fix needed, filing so the "Trust" framing
  in STEP 7's report isn't taken at face value by a later session.
- **deterministic-fixable, escalated** — `pulse-context/latest.json`
  staleness (08-31, 09-01, 09-02, 09-04, 09-08, now 09-09: `dumped_at_utc
  2026-09-09T18:08:17Z`, 102 PDFs, `last-24h`, vs. the scheduled run's
  actual 14:07:13Z / 125 PDFs). This is the 6th documented occurrence
  and it just crossed from "inconvenient" to "actively wrong": an
  initial pass against `latest.json` showed `yen carry-trade unwind`
  as a 2-bank (JPMorgan, The Market Ear) cluster correctly suppressed
  by `thin-2bank` — which would have made STEP 7's claim (3 banks:
  Goldman Sachs, JPMorgan, The Market Ear, promoted and absent from
  the final) look like a self-review error. Cross-checking against
  the run-scoped `agent-io/2026-09-09T14-07-56Z/adversarial-prompt.txt`
  showed STEP 7 was right and `latest.json` was stale. I caught this
  one before filing it as a correction; a faster or less careful pass
  would not have. Six occurrences with a demonstrated false-positive
  is past "worth tracking" — either stop overwriting `latest.json`
  intraday, or write a run-scoped copy at commit time (repeating the
  standing ask from every prior occurrence of this item).

## 2026-09-10 — headless QC on 2026-09-10T14-06-50Z

Full report: `pulse-output/qc-headless/2026-09-10T14-06-50Z.md`.
`latest.json` staleness recurred (7th occurrence, dumped 3+ hours
after commit, 120 vs 107 PDFs) and produced two false-positive draft
findings before I switched to the run-scoped `agent-io/` files —
logging the correct-tool lesson here rather than as a queue item
since it's the same standing ask as every prior occurrence.

- **deterministic-fixable** — the theme-coverage builder does not
  canonicalize bank names before computing distinct-bank counts per
  theme. Today's `gold market drivers` theme lists its "2 banks" as
  `(Societe Generale, Société Générale)` — one bank, two spellings,
  double-counted. Same pattern present on `ai infrastructure and
  demand` (both spellings listed among its named banks). Didn't flip
  any promotion decision today (both themes clear/miss the bar either
  way), but this is the mechanism the "highest-count themes MUST
  appear" rule and the SOURCE-CONCENTRATED percentage both key off,
  so a future borderline theme could promote or get flagged
  incorrectly on a miscounted bank total. Fix: normalize/strip
  diacritics (or map through a bank-alias table) before building the
  distinct-bank set in whatever assembles the THEME COVERAGE block.
  Scope: likely a handful of lines wherever that set is built.
- **deterministic-fixable** — `pulse-output/agent-io/<ts>/
  adversarial-prompt.txt` and `adversarial-prompt-2.txt` are capped
  at ~200,000 characters and truncate mid-line on higher-volume days
  (confirmed today, plus 09-02 and 09-04 and 09-09; 09-08's files are
  naturally short, presumably a lower-PDF day). Today's truncation
  cuts off before any Société Générale PDF section is reached, so the
  adversarial fact-checking gate had zero raw-text grounding for a
  bank cited in the MAIN EVENT's own scenario tree and in the
  `overstated-attribution` finding the checker itself raised (that
  verdict had to be built from theme-coverage metadata earlier in the
  same file, not from SocGen's actual report text, because the report
  text is never in the window). Not previously in this queue. Fix:
  raise the cap, or replace positional truncation with a
  theme-relevance-ordered selection so the banks actually cited in
  DRAFT are guaranteed to be in the checker's window.
- **observation** — STEP 7's self-review overstated risk in three
  places, all corrected in the full report with primary-source
  citations from the run-scoped `agent-io/` files (not `latest.json`):
  the three "attribution reassignment" findings it called
  unauditable are in fact verifiably correct repairs (Goldman's own
  "Demography, Debt & Defense" note is the real source of the
  hyperscaler-FCF claim; The Market Ear's per-PDF `data_points`
  explicitly names "Ramp" as the source for the 9.7% figure; Goldman's
  Pasquariello note explicitly gives Iranian exports at "2/3 of
  pre-war levels"); the "$SPY −0.70% / $QQQ −1.15%" RECAP figures it
  called unverified are verbatim in the run's own market-snapshot
  block; and the "PPI reading covers July" line is faithful to this
  run's calendar data (`ACTUAL=-0.03% (for 2026-07)`) rather than an
  EDIT-stage miss — the real (smaller) issue is that yesterday's
  calendar snapshot called the same event "August producer prices,"
  a day-over-day reference-month drift in the data layer, not
  something DRAFT/EDIT got wrong today. No fix filed under this entry;
  the PPI reference-month drift should be tracked against
  `report/news_data.py` if it recurs.
- **prompt-session** — two of today's three adversarial soft findings
  are confirmed real and shipped to the published pulse unfixed:
  "Goldman sits above consensus at +0.39% headline and +0.23% core"
  overstates Goldman's headline CPI forecast (corpus: 0.39% "vs 0.4%
  consensus," i.e. a touch below, only core is above consensus), and
  "US stocks opened lower for a third straight session" undercounts
  by one day against Deutsche Bank's own Sept 9 note ("a third
  consecutive day" through Wednesday's close, making today's
  continuation the fourth). Both were on record in
  `pulse-output/adversarial/2026-09-10T14-06-50Z.json` before commit
  and never got fixed. Bucketed as prompt-session rather than
  deterministic-fixable because the actual gap is that SCRUB is
  dispatched on soft findings with no requirement to act on them —
  same root cause as STEP 7's own "SCRUB dispatch gate" suggestion in
  today's self-review; these two lines are concrete evidence for it
  rather than a new ask.

## 2026-09-11 — headless QC on 2026-09-11T14-06-54Z

Full report: `pulse-output/qc-headless/2026-09-11T14-06-54Z.md`.
`latest.json` staleness recurred (8th occurrence, dumped 17:59:15Z vs
the run's actual 13:54:50Z commit, 101 vs 114 PDFs) but did not
produce a false positive this time — the one figure I couldn't find
in `latest.json` (the MAIN EVENT's "$500 billion of AI-related bonds"
line) checked out against the run-scoped `agent-io/.../qc-prompt.txt`
instead, present verbatim across all three DRAFT reroll attempts.
Not filing a fresh queue item for the staleness itself, per the
09-10 precedent (same standing ask, no new information).

- **prompt-session** — the ECB brief attributes ING's stated
  objection ("the ECB is unlikely to risk a recession to combat a
  supply-side shock amid public finance woes and rising bond yields")
  to UBS, whose own PDF gives a different objection entirely (policy
  error, erodes borrower resilience, no mention of public finances or
  bond yields). Confirmed by direct lookup of the `"source"` field in
  `analyses_json` immediately preceding each anchor quote — not
  inferred from the adversarial checker's residual, independently
  re-derived. This was flagged hard by the adversarial checker before
  commit, survived two repair passes, and shipped
  (`CONTINUE_WITH_RESIDUAL`, owner call B). This is the same
  "bank attribution silently reassigned between DRAFT and final"
  signature STEP 7 has now called out on at least two consecutive
  runs (09-08's Goldman/JPMorgan ACA-beneficiary swap, today's
  ING/UBS swap) — worth treating as a pattern rather than two
  isolated incidents. Scope: EDIT-stage prompt discipline on
  SPLIT-marked debate themes (the ECB theme was explicitly marked
  SPLIT with named sides in the coverage block DRAFT received), not a
  new validator — the validator already caught this one.
- **prompt-session** — the Fed-credibility brief prints "Market-
  implied odds of a September hike sit near 60%, up from about 30%
  before Jackson Hole." The corpus has at least three more recent,
  more current figures for the identical metric: Goldman's own
  2026-09-11 note (70%), Deutsche Bank (72%, explicit "from 60% on
  Wednesday to 72% by last night's close"), and BTIG (70%, per the
  adversarial checker's residual). DRAFT/synthesis has no apparent
  rule for preferring the most-recently-dated `data_point` when
  multiple PDFs report different values for the same metric across a
  publication window — it looks like the oldest (Wednesday) reading
  won by whatever ordering the per-PDF inputs happened to arrive in.
  Suggest: when the theme-coverage or per-PDF input layer detects
  multiple `data_points` sharing a `metric` name, surface the most
  recent one (or all of them with dates) to DRAFT explicitly, rather
  than leaving DRAFT to pick one implicitly.
- **deterministic-fixable** — the WATCH section's `### This Week`
  subsection has no date-window check. Today's midterm-election
  bullet (seasonality argument, JPMorgan) rendered undated under
  `### This Week` next to three items all inside five days, even
  though the corpus dates the midterms to 3 November 2026, roughly
  eight weeks out. Fix: at whatever layer assembles the WATCH bullets
  (`report/` — the WHAT TO WATCH renderer), require every `### This
  Week` item to either carry an explicit date inside the current
  week or get bucketed elsewhere (a longer-horizon WATCH bucket, or
  dropped). Scope: likely a single conditional at the WATCH-bullet
  assembly site plus a fixture case for a multi-week-out item with no
  explicit date field.
- **observation** — the adversarial hard-finding count moved the
  wrong direction across repair rounds today (round 1: 2 hard → after
  repair 1: 1 hard → after repair 2: 3 hard, per STEP 7's round-by-
  round read; I could only independently confirm round 1 and the
  final round from files retained on disk). `driver/<ts>.json` only
  keeps the latest state per gate key, not a per-round findings
  history, so there's no way to tell from artifacts alone whether
  repair 2 introduced a new defect (plausible: the ING/UBS swap is
  consistent with a gas-storage re-attribution repair bleeding into
  the adjacent sentence) or the checker is non-deterministic across
  dispatches on the same text. Suggest retaining each round's raw
  findings JSON (not just the final gate state) so this is answerable
  the next time the count regresses instead of staying an open
  question every time.
- **observation** — STEP 7's self-review flagged "no TRADE BOARD
  section in the final" as an open question needing Discord
  verification. Resolved from artifacts alone: both
  `pulse-output/stitched/` and `pulse-output/drafts/` for this run
  carry only the internal `## _LEANS` block (six macro/ETF reads,
  none matching the TRADE BOARD's eventual $FIGR/$TRGP/$INVH analyst
  PT calls), confirming TRADE BOARD is rendered by the bridge at post
  time from a separate analyst-call pool, per the documented
  architecture — not a regression. Noting this so a later session
  doesn't re-flag it as a defect from a stale self-review snapshot.

## 2026-09-14 — headless QC on 2026-09-14T14-06-29Z

- **deterministic-fixable** — `pulse-context/latest.json` is a single
  overwritten pointer rather than an archive keyed by pulse
  timestamp. It updates every time ANY pulse runs (scheduled or
  manual). By the time this QC session ran, `latest.json` held a
  later manual `/pulse` (`dumped_at_utc: 2026-09-14T19:33:34Z`,
  `pdf_count: 92`, `window_label: "last-24h"`), not the 13:58Z /
  140-PDF context that actually produced the 14:06Z pulse under
  review. Spot-checking the MAIN EVENT's core figures against
  `latest.json` first produced three apparent fabrications (a $230B
  Goldman bond-supply figure, a JPMorgan 68%-of-Treasury-borrowing
  figure, a $320B JPMorgan issuance figure — none present in that
  file's `analyses_json`). All three are real and correctly
  attributed; they just live in
  `pulse-output/agent-io/<ts>/adj-prompt-ai_infrastructure_and_demand.txt`
  (lines ~1313-1330), which is the actual generation-time evidence
  and was unaffected by the later run. Fix: archive the context dump
  per run (e.g. `pulse-context/archive/<ts>.json`) alongside
  `latest.json`, or point the QC skill's own instructions at
  `pulse-output/agent-io/<ts>/` as the authoritative fallback when a
  same-day second pulse is suspected (check `dumped_at_utc` /
  `pdf_count` in `latest.json` against the archived `.md`'s
  frontmatter before trusting it). Scope: small — a copy-on-write of
  the existing dump plus one sentence in the QC skill's own
  instructions. Left unfixed, the failure mode is silent: a future QC
  pass has no signal that its ground truth has rotated out from under
  it unless it happens to compare `dumped_at_utc`/`pdf_count` against
  the pulse frontmatter first.
- **observation** — hard-residual-ships-anyway rate: 3 of the last 5
  graded runs (09-08, 09-11, today) exhausted the 2-repair adversarial
  budget and shipped to production via owner call B with 1-3 hard
  findings still live. This is now the modal outcome on a normal day,
  not an exception. Individual defects behind each residual are
  already logged elsewhere in this queue and in STEP 7's reviews;
  flagging the aggregate rate itself in case it's the more useful
  signal — either the 2-repair budget is undersized for current
  DRAFT/EDIT/SCRUB output quality, or upstream drift (SCRUB's
  unmandated factual rewrites, EDIT's unflagged section deletions) is
  generating more late-stage defects than two repair passes can close.
- **observation** — `pulse-output/adversarial/2026-08-28T14-10-34Z.json`
  is missing even though the archive and `qc-reviews` both have a
  2026-08-28 entry and adversarial checking was already active the
  day before (08-27) and after (08-31). One gap in an otherwise
  continuous control series since the adversarial gate went live;
  not actionable now (too old to investigate from artifacts alone),
  logged so the series' one known hole is documented.

## 2026-09-17 — headless QC on 2026-09-17T14-06-07Z

- **deterministic-fixable** — `pulse-context/latest.json` mismatch
  (queued 2026-09-14, still unfixed) recurred unchanged: dumped at
  18:35 UTC as a 22-PDF/last-24h snapshot (`window_cutoff:
  2026-09-16T18:35`), while the actual run's volume gate logged
  `pdf_count=265` over the real "since last scheduled pulse" window
  (back to 2026-09-14). This blocked independent verification of
  every Bank of America-sourced figure in today's pulse (two BRIEFS
  built on BofA calls) and of a UK-10-year figure attributed to
  Deutsche Bank — the corpus sample simply doesn't contain that
  material. The 2026-09-14 entry already specifies the fix (archive
  per-run dumps, or fall back to `pulse-output/agent-io/<ts>/`);
  flagging recurrence rather than re-specifying. One usable partial
  mitigation found this run and worth noting in that fix's scope:
  `pulse-output/agent-io/<ts>/edit-prompt.txt` retains DRAFT's full
  output verbatim, so it can confirm a disputed figure predates EDIT
  (rules out EDIT-stage invention) even though it can't resolve
  whether the figure is true against source — a narrower but real use
  case than the agent-io fallback the 09-14 entry already proposed.
- **prompt-session** — independently reproduced the consensus-amnesia
  pattern STEP 7 flagged, via a direct archive diff rather than a
  corpus lookup (so unaffected by the context-mismatch item above):
  2026-09-14's pulse published August retail sales consensus as
  "+0.8% on the headline and +0.5% excluding autos"; 2026-09-17's
  RECAP reports the same release against "1.24% against the 0.8%
  expected" (headline, matches) and "1.39% against the 0.6%
  economists wanted" (ex-autos, silently revised from the prior
  edition's own +0.5%). This is the same underlying gap STEP 7 already
  spec'd a fix for (extend `released-actual-missing`'s Tier-1 series
  to foreign central-bank decisions and make the consensus-ledger
  check compare per-figure rather than per-release) — no new fix
  needed, just weight: it reproduced on the very next graded run after
  being newly named.
- **observation** — RECAP's "the UK 10-year already at a post-2007
  high of 5.37% (Deutsche Bank)" could not be verified or refuted:
  the only "post-2007 high" data point in the sampled context is
  Deutsche Bank's, and it's on the US 10-year (5.02%), not the UK
  gilt. Two explanations are equally consistent with what's
  available — a genuine separate DB call on UK gilts sitting outside
  the (mismatched, see above) context sample, or a conflation where
  DB's US framing got re-applied to a different market at a different
  value. Worth a targeted check against the actual generation-time
  corpus next time; not confirmed as an error.
- **observation** — today's adversarial gate closed genuinely clean
  (1 hard/1 soft → 0 hard, no residual shipped, 1 of 2 repair budget
  used) after discarding a 5-finding false-positive round recorded on
  disk as `adversarial/2026-09-17T14-06-07Z.run1-precontext-fix.json`
  (non-standard filename; driver trail never logged this round's
  count, only the real round's "1 hard/1 soft" that followed a corpus
  rebuild). STEP 7 traced the false positives to a truncated checker
  payload (tracked as its Signal 4, "adversarial checker precision as
  a function of context assembly"); I independently confirmed two of
  the five flagged figures (Goldman's 16-of-18 dot count, the third
  2028 rate cut) are accurate and correctly attributed, which
  corroborates the truncated-context read. Net result: today breaks
  the "hard residual ships anyway" streak the 2026-09-14 entry named
  in 3 of the prior 5 graded runs. No action needed beyond STEP 7's
  already-tracked signal; logging the independent confirmation and
  the streak-break as a positive data point.

## 2026-09-18 — headless QC on 2026-09-18T14-06-50Z

- **prompt-session** — reproduced the shipped "Nomura ... buying
  October options rather than chasing the price" misattribution with
  a more precise trace than the adversarial checker's own note. A
  genuine Nomura-authored document is in today's corpus (`"source":
  "Nomura", "title": "STAY WEIRD 17 Sep 2026"`) and does support half
  the sentence — its "High Sharpe" trade really is long energy
  equities + long commodities — but that same document's actual
  October position is `"Long Equities Downside Hedges (October
  Vol/Convexity)"`, nothing about oil call spreads. The
  "buy-calls-over-chasing-spot" idea belongs to a separate The Market
  Ear document in the same corpus. So this isn't "TME's idea got
  attributed to the nearest named desk because TME is unnameable" in
  the abstract — Nomura's own, different October call was sitting
  right next to the borrowed one and got overwritten by it. STEP 7
  already queued the underlying mechanism fix (split
  `voice_rules.py:494`'s banned-publication rule by content type: data
  point runs bare, trade idea gets dropped, never re-attributed to a
  different named desk) — this entry adds the sharper repro, not a
  new fix.
- **observation** — `pulse-context/latest.json`'s `pdf_count` now
  matches the run's own volume-gate count exactly (64 vs. 64), an
  improvement over the 22-vs-265 mismatch flagged 2026-09-14/17. But
  matching `pdf_count` turned out not to guarantee the *coverage*
  numbers underneath it match: the re-dumped `theme_coverage` block
  gives "ai infrastructure investment: 4 banks" (with "ai dispersion"
  as its 7-bank parent, inverted from how STEP 7 describes the same
  pairing), while the actual generation-time artifact
  (`pulse-output/agent-io/2026-09-18T14-06-50Z/edit-prompt.txt:709`,
  the ADJUDICATED THEMES block literally fed to EDIT) says "ai
  infrastructure investment (10 banks: 3 supportive, 0 skeptical, 7
  neutral)" — a third number, none of the three reconciled. Likely
  benign (the two-tier merge folds cap-blocked siblings' rosters
  together between Phase A and adjudication, so 4 pre-merge growing to
  10 post-merge is plausible), but it means a future QC citing
  `theme_coverage` bank-counts for anything more precise than "which
  themes got adjudicated" should prefer `edit-prompt.txt`'s
  ADJUDICATED THEMES block as the citation, not the re-dumped
  `latest.json`. Not urgent enough to spec a fix — logging so the next
  session doesn't have to re-discover which artifact is authoritative
  for bank-count claims.
- **observation** — the `adversarial` gate's `detail` string ("repair
  1/2") reflects budget state at first dispatch, not final spend; the
  trail's `history` array shows a second `adversarial_recheck`
  dispatch before the clean recheck, and `budgets.adversarial_repairs:
  2` (not 1) is the true final count. Cosmetic — `budgets` is correct
  and authoritative — but a reader skimming only `detail` strings would
  undercount repairs spent by one. Worth a one-line detail-string fix
  if `scripts/pulse_driver.py`'s gate-detail formatter is ever touched
  for another reason; not worth a dedicated session on its own.

## 2026-09-21 — headless QC on 2026-09-21T14-06-17Z

- **deterministic-fixable** — `pulse-context/latest.json` is not frozen
  at pulse-generation time; it gets overwritten by later same-day
  ingestion cycles, so a same-day QC pass reads a mismatched snapshot.
  Today's mismatch was severe: dumped at 19:46:59 UTC (~6h after the
  pulse's own 13:57:58 UTC dump) with `pdf_count: 59` against the
  pulse's actual 198, and an entirely different `theme_coverage` roster
  than the themes the pulse was actually built from (confirmed against
  `edit-prompt.txt`'s `ADJUDICATED THEMES` block and
  `qc-inputs/*.adjudication-inputs.json`, which do match). The 09-18
  entry logged a milder version of this as "benign" (pdf_count 64 vs 64
  that day, only the deeper `theme_coverage` numbers diverged) — today's
  gap shows that was luck of the draw on ingestion timing, not a fixed
  state. Fix: freeze/copy the dump at pulse-generation time, or version
  it by run timestamp like every other `pulse-output/` artifact, so a
  same-day QC run (headless or STEP 7) has a context snapshot that
  actually matches the corpus. Until fixed, any same-day QC doing
  accuracy verification must use `edit-prompt.txt` +
  `qc-inputs/*.adjudication-inputs.json` + `archive-adjudications/*.json`
  instead of `latest.json`.
- **observation** — the published pulse states "Diesel is at a record
  $6.31 a gallon... (JPMorgan)" in the MAIN EVENT. The only diesel
  price figure in the generation-time adjudication input
  (`qc-inputs/2026-09-21T14-06-17Z.adjudication-inputs.json`, theme
  `energy driven policy tightening`) is `{'source_bank': 'BofA',
  'figure': '$6.40', 'metric': 'Diesel price', 'context': 'September
  2026 level.'}` — different bank, different number, same order of
  magnitude. Not asserting an error: `key_data_points` is a curated
  extraction and may not be exhaustive of the full per-PDF corpus, so
  this could legitimately be a different (unextracted) JPMorgan figure.
  But the shape — right magnitude, wrong specific number, wrong bank —
  matches the `numeric-scope-drift` class this same run's own
  `final_validation.json` flagged twice elsewhere (the `35%` and
  `4.744%` soft findings). Worth a follow-up session check against the
  full per-PDF JSON before treating it as confirmed either way.

## 2026-09-22 — headless QC on 2026-09-22T14-06-05Z

- **deterministic-fixable** — the adversarial soft-repair budget is one
  pass per run regardless of round, so a soft finding that first
  appears after the soft pass is spent (or that recurs after being
  "fixed") is recorded but never repaired. Today's `overstated-claim`
  on "No desk is calling a top" was raised in R2, R3 and R4 and shipped
  unfixed for exactly this reason (`scripts/pulse_driver.py:508`), the
  third occurrence of this soft-finding kind in the trailing window
  (09-18, 09-21, 09-22). Independently confirmed false against the
  corpus: two HIGH-CONVICTION 1-bank skeptical themes (`market breadth
  deterioration` — The Bear Traps Report, `ai catastrophe risk` — One
  River) plus a third source not previously logged — BTIG's "Deep in
  the Tranches" explicitly compares current NYSE downside-volume
  breadth to March 2000/November 2007/November 2021 cycle tops. Fix
  (STEP 7's shape, independently endorsed): fingerprint softs by kind +
  quote prefix in `gate_adversarial`, allow a second soft-repair pass
  when a fingerprint recurs across rounds, no change to the hard path.
- **deterministic-fixable** — `_deadline_ok` in
  `docs/superpowers/routines/synthesis-routine.md:1316` reads
  `pred.get('deadline')`, but the adjudication schema
  (`ai_analysis/prompts.py:376`) emits the field as `by_when`. Verified
  directly in both files (not just STEP 7's account): `.get('deadline')`
  returns `None` on every entry, so 100% of `falsifiable_predictions`
  are filtered on every run. This run: all 17 entries across 4 themes
  dropped, and one theme (`energy supply shock`) was separately
  discarded by an earlier rule reading a bank name off a prediction
  Rule 6 was about to delete unread. Fix: `pred.get('by_when') or
  pred.get('deadline')`, plus reordering so Rule 6 runs before the
  bank-whitelist rule.
- **prompt-session** — RECAP staleness: `pulse-context/latest.json` was
  dumped once at 07:31 UTC and never refreshed; the pulse posted at
  ~14:06–14:41 UTC (396 min later) with every live level still
  timestamped "as of roughly 3:30 AM ET" and the RECAP written in
  pre-market voice for a pulse that posts an hour after the open.
  Confirmed via `latest.json`'s own `dumped_at_utc` and `now_label`
  fields against the archive filename's UTC timestamp. STEP 7's
  proposed fix: re-fetch context at STEP 2.5 when `age_min > 75`
  (reusing STEP 2.2's fetch code), only emit the stale-snapshot note if
  the refreshed dump is still stale, plus an `ops_alert_sync()` page
  from the dump-job watchdog timeout path
  (`github_bridge/jobs.py:135`) since ~26 consecutive ticks produced no
  commit and nobody was paged.
- **prompt-session** — EDIT's bank-citation cap
  (`ai_analysis/prompts.py:1523`, "at most 3 distinct bank names per
  theme body") is deleting single-bank-attached-to-one-figure citations,
  not just roll-call meta-narration. This run: 6 named houses (HSBC,
  One River, Northern Trust, RBC, Société Générale, The Bear Traps
  Report) went from present in DRAFT to zero citations in the final,
  each attached to a distinct data point (the Warsh yield-driver bullet,
  term premium vs. investment-grade spreads, the 66GW construction
  figure, 60% of debt maturing inside four years, the source-
  concentration disclosure on the energy brief, and the $KWEB call).
  Independently confirmed the Warsh bullet's corpus basis — it is the
  only place in the corpus where the Fed itself, not a bank, names
  hyperscaler capital competition as a yield driver, and it is now
  absent from the MAIN EVENT's causal claim. Two consecutive runs
  (09-21, 09-22) show this same EDIT-deletes-DRAFT's-compliance
  pattern; STEP 7's diagnosis (EDIT's prompt carries zero
  theme-coverage-contract annotations, so it has no way to know a
  citation is contractual) is independently plausible and unrefuted.
- **observation** — `theme_coverage` in `pulse-context/latest.json`
  gives `ai infrastructure cycle: 14 banks`; the generation-time
  `edit-prompt.txt`'s ADJUDICATED THEMES block gives the same theme as
  `18 banks` (same 6/0/12 support split). Unlike the 09-21 entry (a
  genuinely stale re-dump 6h after generation with a mismatched theme
  roster), today's `dumped_at_utc` matches the press-time note exactly,
  so this is very likely the same single dump, not a later overwrite —
  plausibly a pre- vs. post-adjudication bank-count difference
  (cross-bank-reference reconciliation adding banks after
  `theme_coverage` is computed) rather than a data-integrity bug. Not
  traced to a specific code path today; worth a follow-up before citing
  `theme_coverage` bank-counts for anything more precise than roster
  membership.

## 2026-09-23 — headless QC on 2026-09-23T14-08-33Z

- **deterministic-fixable** — `FINAL_GATE_HARD_KINDS`
  (`scripts/pulse_driver.py:74`) cannot block on release-figure errors
  at all: it whitelists a kind literally named `"released-figure-mismatch"`,
  which `scripts/pulse_draft_validate.py` does not emit and has never
  emitted under that name (`grep -rn "released-figure-mismatch"` across
  `scripts/`, `docs/`, `ai_analysis/` returns exactly the one whitelist
  line). The validator instead emits `"released-actual-missing"` and
  `"unreconciled-release-figure"` — neither is in the whitelist.
  Verified today's concrete cost: `pulse-output/lint/2026-09-23T14-08-33Z.final-validation.json`
  (committed, produced by the live STEP 5.75 run) records `hard_count:
  1, exit_code: 3` — a real `released-actual-missing` hard violation
  (the PPI-substring bug: "Shipping through the Strait of Hormuz"
  matches `"PPI" in "SHIPPING"`) plus a second hard
  `unreconciled-release-figure` instance on the PCE 2.5% figure — yet
  the driver trail logged `final_validate: CONTINUE — "no
  EDIT/SCRUB-introduced hard violations"` at 14:33:43 and the pulse
  proceeded to commit. Independently reproduced: running
  `pulse_draft_validate.py` directly on the committed DRAFT against the
  committed context reproduces `exit_code=4` (soft-only), matching the
  live `draft_validate` gate's logged decision exactly, confirming the
  divergence is specifically at the STEP 5.75 gate and not a
  context-mismatch artifact of re-running after the fact. STEP 7's
  self-review (same date) independently diagnosed the PPI-substring
  false positive and proposed a word-boundary regex fix for
  `_EVENT_KEYWORDS` — correct, but insufficient on its own: fixing the
  false-positive trigger does nothing for the gate's inability to act
  on a *true* release-figure error introduced by EDIT, which is the
  exact failure mode STEP 5.75 was built to close
  (`docs/superpowers/routines/synthesis-routine.md:1655-1657` calls
  EDIT "the highest fact-risk operation in the pipeline"). No other
  stage backstops this: `pulse_lint.py` (STEP 5.7/SCRUB) checks a
  disjoint kind set (`section-length`, `slot-lean-overlap`,
  `slot-stat-overlap`, theme-coverage kinds) and never touches
  release-figure claims. Fix: apply STEP 7's word-boundary fix in
  `pulse_draft_validate.py`, AND separately replace
  `"released-figure-mismatch"` with `"released-actual-missing"` and
  `"unreconciled-release-figure"` in `FINAL_GATE_HARD_KINDS`
  (`scripts/pulse_driver.py:74`). The two fixes are independent; either
  alone leaves a gap. Also worth a one-time full audit of
  `FINAL_GATE_HARD_KINDS` against every kind `pulse_draft_validate.py`
  currently emits — this review only checked the release-figure
  category because it's what fired today, and the same drift could
  exist elsewhere in that hardcoded set.
- **prompt-session (escalating — third consecutive run, unactioned)**
  — the EDIT bank-citation-cap mechanism first flagged in the 09-21 and
  09-22 entries above recurred today: DRAFT→final named-house mentions
  dropped 42→30, nine houses removed entirely, and the MAIN EVENT's
  named bank-vs-bank debate (Goldman/UBS/Morgan Stanley vs. TS
  Lombard/WisdomTree in DRAFT) shipped with exactly one named house.
  Independently confirmed the cap is still live and unchanged at
  `ai_analysis/prompts.py:1523` and `:1805` ("at most 3 distinct bank
  names per theme body... Pick the 2-3 banks"). Sharper than the prior
  two entries on one point: the cap's own text specifies a floor of 2
  as well as a ceiling of 3 ("pick the 2-3"), so a theme shipping with
  exactly one named house is EDIT under-complying with its own
  instruction, not the cap working as designed — cutting to 1 was
  never licensed by this rule. STEP 7's self-review for today did not
  reference the 09-21/09-22 diagnosis and re-derived the symptom from
  scratch, proposing a new attribution-delta detection gate instead of
  noting the root cause was already queued. This is now three straight
  occurrences (09-21, 09-22, 09-23) with no session action recorded.
  Recommend prioritizing this over newer, lower-frequency queue entries.

## 2026-09-24 — headless QC on 2026-09-24T14-08-08Z

- **deterministic-fixable (recurring, escalating — 2nd instance, unactioned)**
  — `_EVENT_KEYWORDS` substring matching in `_released_event_rows`
  (`scripts/pulse_draft_validate.py:571-575`, matched at lines 612-613
  and 648-667 via bare `if kw in name`) fired again today, this time on
  `"GDP"`. Today's corpus carries a JPMorgan data point `metric:
  "Median OECD sovereign net-debt to GDP"`, `figure_status:
  "released"`, `figure: "55.5%"` (confirmed directly in
  `pulse-context/latest.json`'s `analyses_json`) — an unrelated
  debt-to-GDP ratio, not the GDP growth release the economic calendar
  still lists `STILL UPCOMING`. The validator records GDP as already
  printed with `actual=55.5`, which would hard-fail
  `released-actual-missing` on any draft mention of "GDP" lacking that
  number. Reader-facing cost, directly diffed: yesterday's pulse
  (2026-09-23) wrote "the GDP report" plainly; today's writes around
  the collision with "the quarterly growth reading" / "The growth and
  inflation reports" — a named metric CLAUDE.md says to keep and gloss,
  paraphrased away instead. This is the same bug class the 2026-09-23
  QC entry already flagged for `"PPI"` matching inside `"SHIPPING"` and
  proposed a word-boundary regex fix for — confirmed via `git log -p`
  on `scripts/pulse_draft_validate.py` that no commit since has touched
  `_EVENT_KEYWORDS`, so the fix was never applied and a second, different
  keyword has now hit the same bug. Recommend applying the word-boundary
  fix immediately (it already generalizes across both instances) rather
  than patching keyword-by-keyword as each one fires.
- **deterministic-fixable** — the corpus-volume gate has no early-exit
  on a stable count: today it re-dumped 6 times (14:14/29/44/59,
  15:14/29Z) with `pdf_count` static at 6 throughout, per the gate's own
  handoff, before conceding at 15:40Z (full ~90-minute budget spent) and
  pushing earliest possible publish to ~11:39 ET against a 10:00 ET
  slot. Independently checked whether the wait bought corpus depth: the
  post-publish context dump (`pulse-context/latest.json`, dumped
  2026-09-24T18:44Z) shows the corpus for the same publish date grew
  from 6 to 29 PDFs — the extra 23 (7 more Goldman notes, 6 more Market
  Ear pieces, Bloomberg, BTIG, Apollo, Rabobank) hadn't landed yet even
  at the gate's 15:40Z giveup point, so no feasible wait-budget extension
  would have captured them. The 90-minute spend was pure latency cost on
  a pre-open product with zero corpus upside available in that window.
  Recommend an early-exit rule (e.g., N consecutive identical re-dumps
  ends the wait) rather than a fixed timer.
- **observation** — STEP 7's self-review (same date) asserted "Both
  JPMorgan desks flag it" (the WATCH-section Trump-Xi summit bullet) is
  "contradicted by the discovery audit," which puts Deutsche Bank on the
  `US-China trade truce extension` near-miss cluster. Checked directly
  against both underlying JPMorgan PDFs' JSON: *JPM US Market
  Intelligence Afternoon Briefing Sep 23* and *JPM International Market
  Intelligence Morning Briefing* each independently carry a
  `geopolitical` entry reading "Trump-Xi Summit scheduled...Sept 24" —
  two JPMorgan desks, both flagging the summit. STEP 7 audited the wrong
  clause of a two-fact bullet (the summit-attendance claim vs. the
  separately-stated, unattributed truce-extension claim next to it). The
  pulse's claim is accurate; no pulse-side fix needed. Worth a note for
  future self-review runs to isolate which specific clause of a compound
  bullet a cited audit entry actually supports before calling a
  contradiction.
- **observation** — STEP 7 also frames the dropped `monetarist revival`
  (TS Lombard) theme as costing the MAIN EVENT its only counter-case
  against the hawkish hike-pricing narrative. Read against TS Lombard's
  own insights, its skepticism is specifically about whether
  monetary-aggregate targeting and aggressive QT will govern Fed policy —
  orthogonal to the MAIN EVENT's actual claim (strong PMI data forcing
  near-term hikes). TS Lombard doesn't take a position on that repricing
  at all, so "lost counter-case" overstates what was actually lost, even
  though the underlying corpus-diversity point (dropping the one
  non-JPMorgan/DB voice in a 3-house day) stands independently.

## 2026-09-25 — headless QC on 2026-09-25T14-10-17Z

- **prompt-session** — EDIT is converting internal `## _LEANS` entries
  into published imperative trade commands, and did so twice in this
  single run, not once. Round 1 of the adversarial check caught "Long
  $TSM." closing the agentic-AI brief and it was repaired; Round 3
  caught "Short $TLT into that level." closing the MAIN EVENT and the
  2-round repair budget was exhausted, so it shipped as a residual hard
  finding. Checked `drafts/2026-09-25T14-10-17Z.md` directly: DRAFT's
  own body prose for both themes is purely conditional/descriptive, no
  imperative sentence — but DRAFT's `## _LEANS` block (internal-only by
  design, feeds `pulse_leans` tracking, meant to be stripped before
  publish) already contains `short | $TLT | 10-year targets 5.2% then
  5.5%...` and `long | $TSM | Goldman's one-delta desk calls the
  breakout...` in near-identical phrasing to what shipped. This is one
  mechanism firing on two separate themes in one run: EDIT is reading
  `_LEANS` and rendering it as body-text commands. The adversarial
  check is the only backstop and caught both instances; which one ships
  is a coin flip on repair-budget timing. Recommend an explicit
  EDIT_SYSTEM/EDIT_USER instruction that `_LEANS` content must never be
  rendered as an imperative sentence in the body — DRAFT already knows
  how to write the falsifiable-level closes the voice contract wants,
  EDIT shouldn't be overriding that with the internal lean's raw
  direction.
- **deterministic-fixable (recurring — repair-budget exhaustion keeps
  shipping caught hard findings)** — this is the 4th
  `CONTINUE_WITH_RESIDUAL` in the last 13 daily runs (09-08, 09-11,
  09-14, 09-25; ~31% of runs), each one a hard finding the adversarial
  check caught, named a fix for, and then shipped anyway because the
  2-round repair budget ran out first. Today's residual's own `fix`
  field named a trivial, no-fabrication-risk option (drop the imperative
  sentence, keep the falsifiable-level close). STEP 7's self-review
  independently proposed the same fallback for today's instance; queuing
  it here as a recurring pattern rather than a one-off since the same
  gap has now cost 3 prior runs different defect kinds (misattribution,
  unsupported-figure + misattribution + fabricated-event, fabricated-
  event) and today a 4th (invented-call). Recommend a fallback branch in
  the adversarial-check dispatcher: when the repair budget is exhausted
  on a residual whose `fix` field offers a safe, scoped deletion (not a
  rewrite requiring new facts), apply that deletion as a last-resort
  strip before falling back to `CONTINUE_WITH_RESIDUAL`, targeting only
  the flagged quote rather than the surrounding sentence/paragraph.
- **deterministic-fixable (confirmed, upgrades STEP 7's speculative
  flag to verified)** — the `qc-prompt.txt` assembly's block labeled
  "FINAL POSTED MARKDOWN (post-SCRUB if SCRUB ran)" is not the
  actually-published artifact. Read both directly and confirmed: the
  qc-prompt block carries the unsplit `## 2. INSIGHTS & ALPHA` header
  (3 top-level sections), while `pulse-output/archive/2026-09-25T14-10-17Z.md`
  — the file actually posted/archived — has the correct post-split
  4-header structure (`RECAP` / `THE MAIN EVENT` / `BRIEFS` / `WHAT TO
  WATCH`). The RECAP/MAIN EVENT/BRIEFS split is downstream-tooling's
  job per CLAUDE.md, run after whatever stage produces the block
  qc-prompt.txt labels "final." Any QC review — STEP 7's or the headless
  judge's — that grades brief length/shape/structure against the
  literal "FINAL POSTED MARKDOWN" block is grading a pre-split
  intermediate, not what a reader saw. Recommend the QC-prompt assembly
  either source the true archived post-split file for this block, or
  relabel it "POST-EDIT/SCRUB, PRE-SPLIT" so it can't be mistaken for
  the published artifact. STEP 7 flagged this with `[inferred]`/
  `[speculative]` hedges in its own review; this entry upgrades it to
  confirmed since both files were compared directly this run.
- **observation** — STEP 7's finding on the "December 1999 and July
  1929" breadth-stat attribution names the wrong correction target.
  Checked `pulse-context/latest.json` directly: the figure is a verbatim
  quote from **The Market Ear** ("a technical setup not seen since
  December 1999 and July 1929"), not a fabrication, and the Round-2
  adversarial repair correctly swapped it in to replace a genuine
  misattribution (the draft had wrongly credited BTIG's unrelated
  "January 2000" BKX/SPX-divergence comparison to this different
  breadth statistic). Dropping the attribution entirely rather than
  naming a bank was the safe fallback, not a defect — BTIG never made
  this specific claim, so restoring a "BTIG says" citation (STEP 7's
  implied fix) would reintroduce the misattribution it replaces. If a
  future session acts on STEP 7's "re-verify and re-attach the correct
  citation" suggestion, the citation to attach here is The Market Ear,
  not BTIG.

## 2026-09-28 (headless QC, 2026-09-28T14-11-39Z)

- **deterministic-fixable** — `pulse-context/latest.json` at QC time is not the
  pulse's context: dumped 20:50Z with pdf_count 57 and a 09-27T20:49 window,
  versus 217 PDFs at pulse time. The headless judge cannot verify most MAIN
  EVENT figures (Goldman 3-5bp, Saudi exports, Rubio meeting, NFP 98,000,
  Brent $108). Archive the pulse-time context dump next to the pulse (or stop
  overwriting latest.json) so rule 2 verification is possible.
- **prompt-session** — Rotation brief closes "Long $RSP over $SPY, paired
  with puts on Goldman's own momentum index". The RSP/SPY leg has no named
  desk; the source idea exists in a PDF but is unattributed in the prose.
  Same class as the unattributed USO/TLT imperatives EDIT introduced earlier
  this run and later removed.
- **deterministic-fixable** — Adversarial trail mismatch: the verdict file
  quotes text no longer in the published pulse, and an out-of-loop direct
  edit to the committed pulse is recorded only as a free-text note, while
  budgets show adversarial_repairs=1. Record such edits in the driver trail
  and re-run the checker on the shipped text.
- **observation** — WATCH says NFP consensus 98,000. The calendar feed was the
  ForexFactory fallback with no NFP row, and research figures ranged from
  +45k to +100k. Source of 98,000 not found in the dump.
- **observation** — Draft re-roll budget spent 2/2 and the omnipulse waited
  the full 1200s and fell back to classic. Track recurrence.

## 2026-09-29
- **deterministic-fixable** — No adversarial verdict file for 2026-09-29T15-09-35Z in `pulse-output/adversarial/` (driver trail shows the adversarial gate ran, 16 findings). Gap in the control series. The routine's failure-marker write got 403 and raw.githubusercontent reads got 404 x3 that day; commit the verdict file through the same MCP path or fail preflight when it is absent.
- **deterministic-fixable** — `pulse-context/latest.json` again overwritten after the pulse (dumped 19:36Z, 61 PDFs, vs 94 at pulse time). Second consecutive report of this. Archive the pulse-time dump next to the pulse.
- **prompt-session** — Omnipulse body shipped with 15 unrepaired adversarial findings, including a `fabricated-event` (White House 90-day diesel export ban; the dump says only "potential" bans). The locked body exempts it from repair. Needs a rule: soft-downgrade or drop claims the checker flags as fabricated-event, since the body is not otherwise reviewed.
- **pilot-territory** — Omnipulse body cites figures (Barry attribution, $6.52 diesel, 152% backlog, $920B) not traceable to the production context. Check against `pilot/shadow/2026-09-29.clean.md` citations; the body's source material may differ from the pulse's context.
- **observation** — RECAP removed "$22.7B" as unsupported while the last BRIEF still states it. Also the driver trail is condensed with no full state file, so re-rolls and SCRUB detail are not auditable.
- **observation** — Selection: US fiscal sustainability (7 banks) not in the pulse. Low confidence, dump is a later 61-PDF snapshot.

## 2026-09-30
- **deterministic-fixable** — Adversarial verdict file quotes text not in the published pulse (Brent $95 "which assumes the strait reopens", RBA line). A post-recheck manual edit is recorded only in the driver `note`. Second consecutive day. Re-run the adversarial checker on the final shipped text, or record the edit as a gate entry.
- **deterministic-fixable** — 2026-09-29 adversarial verdict file is still missing from the archive (control-series gap, carried from 09-29).
- **prompt-session** — MAIN EVENT states "October hike odds above 70% (Goldman)". Dump has "near 70%" from PNC and 64% from UBS, no Goldman source. The figure recurs in WATCH. Also "Goldman's desk points to seven straight months of rising 10-year yields" has no matching text in the dump. Attribution of market-implied probabilities to a bank needs a check against the named desk's own entry.
- **observation** — Discovered themes `us diesel export restrictions` (5 banks) and `meta muse agent` (4 banks) dropped with no DRAFT/EDIT note. An open $BNO long premise (diesel inventories) and an open $META read are left unaddressed.
- **observation** — `rba tightening cycle` rank #2 is 3 Scotiabank PDFs only (bank count from mentions inside one author's PDFs). Lint `top-3-theme-missing` fired as a residual on it and shipped anyway.
- **observation** — Brent shown as $106 to $108 in RECAP and about $106 in the Hormuz brief after SCRUB.

## 2026-10-01
- **deterministic-fixable** — 2026-09-29 adversarial verdict file still missing (control-series gap, third day carried).
- **deterministic-fixable** — `pulse-context/latest.json` dumped 3h after the pulse (19:58Z vs 16:54Z) and already holds this pulse's text in `prev_consensus_block`; live prices in it no longer match the pulse. Archive the pulse-time dump next to the pulse.
- **deterministic-fixable** — No STEP 7 self-review file for 2026-10-01T16-54-43Z in `qc-reviews/`.
- **observation** — Driver trail is a 388-byte gate summary. The 3 hard lint kinds and "5 false-positive release-figure/scope flags" are not itemized, so they cannot be audited.
- **observation** — ISM Manufacturing actual not ingested ~3h after the 10:00 print, so RECAP carries only consensus. print_watch does not cover ISM.
- **observation** — France brief: Goldman "near 1.20" spread and the Euro Stoxx 6,200 "line" not traceable to a bank entry in the dump (6,200 appears only in the open-reads block).
- **observation** — Omnipulse fell back to classic: "4 source files unread at edit". Track recurrence.

## 2026-10-02
- **deterministic-fixable** — September payrolls shipped without the actual (dump calendar: ACTUAL=29K vs est 89K, unemployment 4.2%). The calendar fallback feed text ("PRINTED — actual not ingested yet") makes the writer emit "first desk reads are still coming in" and a WATCH item for a past print. `released-actual-missing` did not hard-fail. Cover payrolls in print_watch and feed its actual into the context, or fail the gate when a high-impact print has no actual.
- **deterministic-fixable** — Lint has no pattern for data-gap meta-narration ("no actual number in our data yet", "first desk reads are still coming in").
- **deterministic-fixable** — 2026-09-29 adversarial verdict file still missing (control-series gap, fourth day carried). Also no 2026-10-01 STEP 7 self-review file.
- **deterministic-fixable** — `pulse-context/latest.json` dumped 19:41Z, 5.5h after the pulse, with 102 PDFs vs 18. Figures cannot be audited against the pulse-time context (second day).
- **observation** — Adversarial file records only the post-repair verdict (0 findings) after a 2-soft DISPATCH_SOFT_REPAIR. The pre-repair findings are lost; driver trail is a one-line abridged summary.
- **observation** — SCRUB reversed a yield claim ("all maturities rising" to "long-dated rising while 2-year fell"). Re-check SCRUB fact preservation.
- **observation** — Omnipulse fell back to classic for the second day running (10-01, 10-02).
- **observation** — Headline "Bonds ignore soft PCE" and the lead theme repeat 10-01.

## 2026-10-05
- **deterministic-fixable** — No STEP 7 self-review file for 2026-10-05T14-07-40Z in `qc-reviews/` (latest is 10-02; 10-01 also missing earlier).
- **deterministic-fixable** — Residual hard `released-actual-missing` shipped (ISM 54.5/77.9 lack a % sign, so the validator cannot match them) and the `source-prefix` "Goldman says" hard sits in the locked Omnipulse body, so SCRUB cannot fix it. Both were waived. Validator should accept index values; the Omnipulse body should be linted before lock.
- **pilot-territory** — Omnipulse-body figures (bid-to-cover, tail, 23% above 50-day, forward P/E 23x to 19x, France 4.92-4.95%, Twilio, 2-year 4.83%) cannot be traced to the production context dump, and the 50-day share conflicts with a dump entry (25%). The citation verifier should cover this.
- **observation** — "$1.3 trillion of authorized buybacks" has no support in the dump (only a Morgan Stanley balance-sheet figure carries that number). Check the card source.
- **observation** — Driver trail is again a condensed summary ("original not committed verbatim").
- **observation** — Omnipulse returned (body_source omnipulse) after two classic fallback days.

## 2026-10-07
- **deterministic-fixable** — No driver file for 2026-10-06 (driver/ lists 10-05 then 10-07), and the driver trail is again a condensed one-line summary, so the 6 hard lint kinds on 10-07 are not auditable.
- **deterministic-fixable** — `pulse-context/latest.json` dumped 16:17 EDT, about 6h after the pulse, so RECAP live figures cannot be audited (third day running).
- **prompt-session** — The MAIN EVENT deck ("Stocks are holding while bonds break") contradicts the edited headline and RECAP (stocks lower). EDIT rewrote the headline but not the deck.
- **prompt-session** — SCRUB source-prefix fix turned "Goldman and UBS push the next Fed hike to December" into the passive "The next Fed hike is pushed to December", which reads as a Fed decision. EDIT also dropped desk names from the SPLIT AI theme (per STEP 7).
- **observation** — Omnipulse fell back to classic again (no shadow file after 600s).
- **observation** — Per STEP 7, Spanish snap election, French presidential election and BOJ never appear. Counts not independently re-derived. Single-PDF compilations inflate bank counts.
- **observation** — Meta $628B figure traces to a ZeroHedge summary of Needham, shipped as "(Needham)".

## 2026-10-08
- **prompt-session** — Brief 1 ("10-year is stuck at 5.3%") calls the 10-year and 30-year auctions "coming"; the 10-year auction already happened (dump news: CNBC 10:11 EDT, "after strong sales of 10-y"), and WATCH says "No major catalysts still to come today" while the 30-year auction is that afternoon. EDIT should re-check auction/event timing against the news and calendar.
- **deterministic-fixable** — Adjudication validator discarded 2 of 4 themes with "falsifiable_prediction bank not in inputs: 'Goldman Sachs'" although Goldman is in the coverage block's banks for the hyperscaler theme (per STEP 7). Compare the validator's input source set with theme_stances banks.
- **deterministic-fixable** — `driver/2026-10-06T14-08-09Z.json` still missing, and the driver trail is again a condensed summary. Adversarial verdict is `findings: []` although one soft repair was spent, so the pre-repair findings are not preserved.
- **deterministic-fixable** — `pulse-context/latest.json` dumped 16:20 EDT, 6h after the pulse, so RECAP live figures are unauditable (fourth day running).
- **deterministic-fixable** — TRADE BOARD renders `$AVBP · Neutral · Down 46% on a clinical miss`, a price move with no desk trade. `render_trade_board` should require an actionable call (buy/sell/long/short or a stated PT change), not negative_catalyst_watch.
- **prompt-session** — Gold brief headline "Central banks keep a floor under gold" with a $4,070 figure that is Goldman's downside scenario; `_LEANS` labels it a floor. WATCH lists $UNH under "big-bank earnings".
- **observation** — Omnipulse fell back to classic again (no pilot-data file after 600s plus backup route).
- **observation** — Waller's "more hikes needed" (in dump news) is absent from the RECAP; France and the Hormuz/Fed-odds near-miss clusters were not themes (per STEP 7).

## 2026-10-13
- **deterministic-fixable** — No driver file for 2026-10-13T14-08-29Z (also missing for 10-09 and 10-12), so re-rolls, SCRUB iterations and residuals are unauditable. Adversarial verdict also missing for 10-12 (series gap).
- **deterministic-fixable** — `pulse-context/latest.json` dumped 20:18 UTC (6h after the pulse, after-hours snapshot); RECAP live figures unauditable, fifth day running.
- **deterministic-fixable** — TRADE BOARD shows `$HII Buy, PT $406`. The only HII entry in the dump (Goldman Novak) has blank rating, PT N/A, and "named among names the desk likes". `render_trade_board` should require the rating/PT to be in a source row.
- **deterministic-fixable** — A body cut left a dangling "Pennsylvania's order is the template" after the driver removed the Pennsylvania sentence. Add a dangling-reference check after `omnipulse_body_cut`.
- **prompt-session** — EDIT wrote "$JPM and $WFC landed a few cents under theirs"; JPM was 17 cents under ($5.75 vs $5.92). RECAP also says oil "barely moved" while $USO was +1.36%, and ends with corpus meta-narration.
- **pilot-territory** — 21 adversarial findings on the Omnipulse body (16 unsupported-figure, 3 fabricated-event, 2 overstated-claim); none of the Morgan Stanley power/storage/neutral-rate figures are in the production dump. The pilot citation verifier should cover them before the body locks.
- **observation** — Omnipulse day with a 16-PDF day count; Middle East/oil risk and sovereign-debt themes absent per STEP 7 (counts not re-derived).

## 2026-10-15
- **deterministic-fixable** — RECAP and Hot-core brief say producer prices "printed at 8:30" with only the estimates, and "the reaction matters more than the number". The (later) dump's calendar has `PPI m/m ACTUAL=1.34% vs est 0.6%`. Run `released-actual-missing` on post-EDIT text, and if the actual was not in the feed at run time the wording must say it is not yet in, never that the number is secondary. Confirm which case with the feed timestamp.
- **deterministic-fixable** — "$JPM and $WFC landed a few cents under their estimates" repeats from the 10-13 pulse through `prev_consensus_block`. JPM was $5.57 vs $5.92 (Goldman note) or $5.75 vs $5.92 (10-13 pulse), not a few cents. Ledger lines that the pulse itself published should keep the numbers, and a check should compare "few cents" claims with the ledger gap.
- **prompt-session** — Goldman derivatives brief says the desk favors $RSP "through the October 30 options expiry". The dump has the RSP idea and the Oct 30 call expiry as separate statements. The adversarial soft finding was recorded and shipped. A soft `overstated-claim` on a quoted trade attribution should get the repair pass.
- **deterministic-fixable** — Series gaps: no pulse archive and no adversarial verdict for 2026-10-14; adversarial verdict missing for 10-12; `driver/` files missing for 10-06, 10-09, 10-12, 10-13.
- **deterministic-fixable** — `pulse-context/latest.json` dumped 18:38Z, 4.5h after the pulse (sixth day running), so live RECAP figures cannot be audited.
- **deterministic-fixable** — Coverage block counts banks named inside roundups as banks ("21 banks / 2 PDFs"), which ranked a ZeroHedge-sourced theme first and made it the lead. Count authoring sources separately.
- **prompt-session** — Data-center power demand dropped although the coverage block says it must pair with AI capex when that is the primary slot. DRAFT NOTES do not explain the omission.
- **prompt-session** — "Banks split on October" brief lost its named camps in EDIT. The headline promises a split and the body names SEB against "two desks".
- **observation** — Omnipulse fell back to classic again (no file after 600s).

## 2026-10-16
- **observation** — Light-pulse day (no new bank research, 96h window). No STEP 7 self-review file exists for this run.
- **deterministic-fixable** — First adversarial pass raised 4 hard findings because "checker lacked research context"; the raw first-pass verdict is not archived, so the series only keeps the recheck. Archive the first-pass file and give the checker the research context on light days.
- **prompt-session** — RECAP says core retail sales rose 0.9% "after +1.2% the month before"; 1.2% is the headline prior, core prior was 1.4%. Also "about twenty minutes into the session" at 14:09Z (39 minutes after the open).
- **prompt-session** — Goldman RSP idea fused with the separate "favors October 30 expiry for upside calls" statement ("favors owning $RSP ... through the October 30 options expiry"). Second consecutive day (see 10-15). Soft overstated-claim should trigger repair.
- **prompt-session** — RECAP omits the CoreWeave sell-off that the Finnhub/CNBC/Reuters feed names as the morning's tech driver, and the Iran strike headline.
- **deterministic-fixable** — Context dump written 15:29Z, 80 minutes after the pulse with a later market snapshot; live RECAP figures unauditable (seventh day running). Series gaps: no pulse or verdict for 10-14, no verdict for 10-12.

## 2026-10-19
- **pilot-territory** — Omnipulse body shipped with 15 adversarial findings (the committed copy shows 6: 5 unsupported-figure, 1 misattribution), 0 repaired. Unsupported items: Oracle "43 bps to 320", IG "2 bps" (Goldman says ~3), MS 30x coverage, Academy 10-20bp/3-5pt sizing, $1.1T lease commitments, MS Nvidia reinstatement at 15x. The pilot citation verifier should block these before the body locks.
- **deterministic-fixable** — Adversarial verdict is committed abridged (6 of 15); the rest stay in /tmp. Archive the full verdict so the control series is complete.
- **deterministic-fixable** — No STEP 7 self-review file for 10-19. Make preflight require qc-reviews/<ts>.md.
- **deterministic-fixable** — `pulse-context/latest.json` dumped 20:18Z, 6h after the pulse (eighth day running); live RECAP figures unauditable and the dump's `prev_consensus_block` already quotes the published pulse. Dump the context at run time, not after.
- **observation** — "78% of 2027 earnings growth" (MS) is not in the dump; the only 78% there is investment advisors' share of AI datacenter bond float. Possible figure mix-up, unverified.
- **observation** — Series gaps persist: no pulse or verdict for 10-14, no verdict for 10-12, driver files missing for 10-06/09/12/13.

## 2026-10-20
- **prompt-session** — Breadth brief says Snider expects S&P earnings growth to slow "from 36% this year to 11% in 2027, or 18% once one-off accounting effects are stripped out". The dump has only 29% (2026) and 18% (2027), both adjusted. The 36% and 11% are unsupported and the adversarial pass did not flag them.
- **deterministic-fixable** — The adversarial pass flagged "Health Care was the best sector at 5.3%" (unsupported-figure) and the soft finding shipped with 0 repairs. A soft unsupported-figure should trigger a repair or strip, as with the 10-16 and 10-19 shipments.
- **deterministic-fixable** — No STEP 7 self-review file for 10-20 (second day running). Preflight should require `qc-reviews/<ts>.md`.
- **deterministic-fixable** — `pulse-context/latest.json` dumped at 18:38Z, over 4 hours after the pulse, with pdf_count 54 against 93 in the pulse header (ninth day running). Live RECAP figures and selection are unauditable. Dump at run time.
- **observation** — The "seven of 20 AI data-center bonds / ~$14B behind CoreWeave" claim comes from ZeroHedge commentary explicitly marked "not Goldman", stated unattributed in the MAIN EVENT.
- **observation** — The TRADE BOARD carries a One River Asset Management "OW" Google line. The board is meant to carry desk calls only. SpaceX earnings in WHAT TO WATCH has no date detail or estimate.
- **observation** — Series gaps persist: no verdict for 10-12 and 10-14. Driver file is a condensed note with empty budgets.

## 2026-10-21
- **observation** — Light pulse (`body_source: light`, no new bank research). The context dump's `no_new_research` is true, the window is a 96h fallback, and the newest note is dated 10-19, so the call is consistent with the data. STEP 7's claim that a full corpus was mislabelled looks wrong. Still unexplained: nothing dated 10-20 on a Tuesday. Check Dropbox ingestion for the 10-20 folder.
- **prompt-session** — The TRADE BOARD on a light day shows desk calls from notes up to four days old with no dates, next to a "no new research" note. Consider dating them or dropping the board on light days.
- **deterministic-fixable** — Lint `top-3-theme-missing` / `discovered-theme-missing` fire on a light edition (6 soft issues). Skip them when `body_source: light`. EDIT also spent an 82K-char prompt on a 2.3K-char document.
- **observation** — WATCH "No other tier-one data releases ... this week" and no Oct 28 FOMC, because the economic calendar fell back to a feed with no high-impact rows. Verify whether the FOMC was dropped by the fallback.
- **deterministic-fixable** — `pulse-context/latest.json` dumped 15:32Z, 80+ minutes after the pulse, with a later market snapshot; live RECAP figures unauditable (tenth day running). Dump at run time.
- **observation** — Series gaps persist: no verdict for 10-12 and 10-14.

## 2026-10-22
- **deterministic-fixable** — Economic calendar fell back to the blended feed (Finnhub down) and WATCH has no FOMC for 10/28 (second day running). Add the FOMC date to the fallback from `world_context`/official calendar, and ping ops when the fallback drops a known FOMC week.
- **deterministic-fixable** — `released-actual-missing` false-positives on GDP (draft, cost a re-roll) and PCE (final, carried as residual) for events dated 10/29 that are listed as upcoming. Restrict the check to events whose release time has passed.
- **deterministic-fixable** — Lint `top-3-theme-missing` / `discovered-theme-missing` fire on `body_source: light` (6 soft issues). Skip them on light days.
- **deterministic-fixable** — `pulse-context/latest.json` dumped 15:28Z, about 80 minutes after the pulse, with a later market snapshot (eleventh day running). Live RECAP figures unauditable. Dump at run time.
- **prompt-session** — TRADE BOARD on a light day lists undated desk calls beside "no new research" (repeat of 10/21). Date the lines or drop the board on light days.
- **observation** — Light-day call with pdf_count 255 and a 96h window cutoff of 10/18. Log the new-research count and lookback in the gate detail so the call is auditable.
- **observation** — Series gaps persist: no verdict for 10-12 and 10-14.

## 2026-10-23
- **observation** — Third consecutive light edition (10-21, 10-22, 10-23). Context newest note is 10-19, window is the 96h fallback, nothing dated 10-20 to 10-22 in the dump. Check Dropbox ingestion for those folders; the Houthi/oil and AI-credit themes are live.
- **deterministic-fixable** — `pulse-context/latest.json` dumped 15:24Z, about 74 minutes after the pulse, with a later market snapshot (twelfth day running). RECAP figures and the "Brent five-month high / UAE oil spill" line are unauditable. Dump at run time.
- **prompt-session** — TRADE BOARD on a light day again lists undated desk calls (10-19 notes) beside "no new research". The One River GOOGL line comes from a fund manager's weekend letter (medium priority), not a desk call. Date the lines, restrict to desk sources, or drop the board on light days.
- **deterministic-fixable** — Lint `top-3-theme-missing` / `discovered-theme-missing` still fire on light editions (5 soft issues today). Skip them on `body_source: light`.
- **observation** — Driver file is an abridged note: a first adversarial pass with 2 hard `_LEANS` findings is described but not recorded, and the checker "saw a partial corpus". Record both passes in the trail.
- **observation** — No STEP 7 self-review file for today in `qc-reviews/`.
- **observation** — Series gaps persist: no verdict for 10-12 and 10-14.

## 2026-10-26
- **deterministic-fixable** — The Monday 10-26 pulse used the Friday 10-23 context: `latest.json` has `today: 2026-10-23`, `now_label: 11:22 EDT`, dumped 10-23T15:24Z. RECAP is Friday's tape (hedged as such), WATCH "Today" is Friday's calendar. Gate on `context.today == run date` (and a dump timestamp near run time) before DRAFT, and fail loudly or rebuild the context.
- **observation** — Fifth consecutive light edition with newest note dated 10-19 and a 96h/10-19 window cutoff. Check Dropbox ingestion and the light-day gate; the AI-credit themes (15, 10, 10, 8 banks) are live and the pulse never mentions them.
- **deterministic-fixable** — WATCH has no FOMC for 10/28 (third day running) on the fallback economic feed (Finnhub down). Add the FOMC date to the fallback from `world_context`/official calendar and ping ops.
- **deterministic-fixable** — Lint `top-3-theme-missing` / `discovered-theme-missing` still fire on `body_source: light` (5 soft issues). Skip them on light days.
- **prompt-session** — TRADE BOARD on a light day lists undated desk calls (and a fund manager's letter, One River GOOGL) beside "no new research" (repeat of 10-21 to 10-23). Date the lines, restrict to desk sources, or drop the board on light days.
- **observation** — RECAP line "Airlines reported fewer passengers in the third quarter as fuel costs pushed fares higher" has no match in the dump. Unverifiable, not proven wrong.
- **observation** — No STEP 7 self-review file for today in `qc-reviews/` (last is 10-22).
- **observation** — Series gaps persist: no verdict for 10-12 and 10-14.

## 2026-10-27
- **deterministic-fixable** — Stale context again: frontmatter `dumped_at_utc 2026-10-23T15:24Z`, `pdf_count 93`, RECAP is Friday 10-23's tape, and the body is a near copy of 10-26's. Gate on `context.today == run date` and dump age before DRAFT, fail loudly or rebuild. Repeat of the 10-26 finding. The repo's `latest.json` shows 349 notes dated 10-27 and `no_new_research: false`, so the light-day gate is likely wrong too.
- **deterministic-fixable** — WATCH omits the FOMC decision on 10-28 14:00 EDT (est 4.0%), plus statement and 14:30 press conference. All are in the fallback calendar as impact=high. Fourth day running. Add the FOMC date from `world_context` to the fallback and ping ops about the Finnhub outage.
- **deterministic-fixable** — Lint `top-3-theme-missing` / `discovered-theme-missing` fire on light editions (5 soft issues). Skip them on `body_source: light`.
- **prompt-session** — TRADE BOARD on a light day re-posts undated desk calls identical to 10-26 (and a fund manager's letter, One River GOOGL). Date the lines, restrict to desk sources, or drop the board on light days.
- **observation** — Sixth consecutive light edition. The corpus holds a live AI infrastructure theme (36 banks / 73 PDFs, 8 HIGH-conviction stances) that the pulse never mentions. Check Dropbox ingestion and the light-day gate.
- **observation** — No STEP 7 self-review for today in `qc-reviews/`. Series gaps persist: no adversarial verdict for 10-12 and 10-14.
- **observation** — RECAP airline passengers sentence not traced to a source note (unverified, carried from 10-26).

## 2026-10-28
- **deterministic-fixable** — Omnipulse body is stale relative to the run date: "Thursday delivered", "the 10-year fell about 15bp Thursday", "Next week decides it ... options pricing 1.80% through October 30" on a Wednesday 10-28 pulse whose WATCH has GOOGL/MSFT reporting that night. Gate on the omnipulse body's date against the run date (the body is locked, so the check must precede lock) and fall back to classic or light when older than 1 trading day.
- **deterministic-fixable** — Checker findings on locked omnipulse text ($61bn CoreWeave, WDC move, 313bp, 4.85% trigger, Brent +$7 on the week, Lynam attribution) shipped unrepaired. Either unlock the body for repairs or block publish on unresolved adversarial findings.
- **deterministic-fixable** — `pulse-context/latest.json` in the archive is a later rebuild (16:49Z, 21 PDFs) than the context the pulse ran on (525 PDFs, 14:04Z), so QC cannot verify figures. Archive the dump the pulse was written from, keyed by `QC_PULSE_TS`.
- **prompt-session** — TRADE BOARD last line truncated mid-sentence ("JPM applies an in-line multiple to Mag7 and…"), undated desk calls, and $SMR attributed to "TriDot Research" while the text cites Barclays. Truncate at a sentence boundary and attribute to the named desk.
- **observation** — No STEP 7 self-review file in `qc-reviews/` since 10-22 (six runs). Adversarial verdict gaps persist for 10-12 and 10-14.
- **observation** — Driver trail is a condensed hand note (full driver_state.json not pushed, progress commits 403). Gate counts cannot be audited.

## 2026-10-29
- **deterministic-fixable** — Driver trail missing for the 10-29 run (`driver/2026-10-29T14-28-55Z.json` not archived; latest is 10-28) and no lint file. Gate counts cannot be audited. Make publish fail or ping ops when the driver file is not pushed.
- **deterministic-fixable** — `pulse-context/latest.json` is a later rebuild (15:51 EDT, 505 PDFs) than the one the pulse ran on (dumped 14:24Z, 338 PDFs). QC cannot verify figures. Archive the dump keyed by `QC_PULSE_TS` (repeat of 10-28).
- **observation** — SK Hynix "104 trillion won against 98 trillion expected" and "defensive stocks up 8.2%, growth down 4.5% quarter to date" not found in the available dump. Unverified, not proven wrong.
- **prompt-session** — TRADE BOARD lines are undated and several are model notes, not calls ($AWI price-target raise on estimates, $VALE "UP" worded as an earnings downgrade).
- **observation** — No STEP 7 self-review since 10-22. Adversarial verdict gaps persist for 10-12 and 10-14.

## 2026-10-30
- **deterministic-fixable** — `pulse-context/latest.json` is a post-publish rebuild (market snapshot 11:21 EDT, prev_consensus_block already holds today's pulse), so RECAP prices cannot be verified. Archive the dump keyed by `QC_PULSE_TS` (repeat of 10-28, 10-29).
- **deterministic-fixable** — TRADE BOARD on a light day carries stale, undated calls: $NCK "Plunged 15.57%" comes from a 22 Oct GS Asia midday note. Add a max age for board lines.
- **prompt-session** — TRADE BOARD $TLN "PT $499 / Highest Talen target in the series" and $SMR "PT $5 / burn $139m a quarter / cut from $11" not found in the dump ($499 appears only as a 2026 EBITDA forecast); $SMR credited to "TriDot Research" while the text cites Barclays. Possible mis-read figures.
- **observation** — Adversarial verdict file shows zero findings while the driver trail reports 2 soft findings repaired; the file is not the record of what was checked. 
- **observation** — Light edition again with no_new_research=true over a 96h window while the corpus has 1030 PDFs and live themes (midterms 53 banks, AI capex 44 banks / 145 PDFs). Re-check the no-new-research gate.
- **observation** — No STEP 7 self-review since 10-22; adversarial verdict gaps for 10-12 and 10-14 persist.

## 2026-11-02
- **deterministic-fixable** — Light-day TRADE BOARD carries undated calls from 10-29 notes and repeats $RRC verbatim from the 10-30 board. Add a max age and a no-repeat rule for board lines.
- **observation** — Third consecutive light edition (10-30, 11-02) with no_new_research=true over a 96h window containing 163 PDFs, all published 10-29. Re-check the no-new-research gate against the pulse anchor.
- **observation** — Board includes results commentary (GEV, VRT, ASM, AVGO) that is not an explicit trade call, and the ASM Buy comes from a sales-desk blurb.
- **observation** — No STEP 7 self-review since 10-22; adversarial verdict gaps for 10-12 and 10-14 persist. Today's context dump was archived correctly, so earlier archive-keying findings did not recur.

## 2026-11-03
- **deterministic-fixable** — Published "FOMC held at 3.45%-4%"; the context says 3.75%-4.00%. The adversarial pass flagged it (plus `$12.4B` shares / `$28.7B` bonds, and Wilson "7100 to 7300 / 8000") and the pulse shipped anyway with the driver reporting "0 hard findings". Make unsupported-figure findings block publish or force a repair, and record them in the driver trail.
- **deterministic-fixable** — Omnipulse body figures with no source in the context dump: Alphabet `$12.4B`/`$28.7B` issuance, `7544.2`, "Jason Hunter", Alphabet `$1,059 billion`. Add a figure-provenance check on the Omnipulse body.
- **deterministic-fixable** — `pulse-context/latest.json` is again a later rebuild (15:33 EST, session-to-date prices) than the dump the pulse ran on, so RECAP prices cannot be checked. Archive the dump keyed by `QC_PULSE_TS` (it was correct on 11-02).
- **observation** — No STEP 7 self-review since 10-22; adversarial verdict gaps for 10-12 and 10-14 persist.

## 2026-11-04
- **deterministic-fixable** — `pulse-context/latest.json` is a post-publish rebuild (15:18Z, session OPEN) of a pulse that ran 14:05Z, so RECAP prices (SPY, QQQ, BTC) cannot be checked. Archive the dump keyed by `QC_PULSE_TS` (repeat of 10-28, 10-29, 10-30, 11-03).
- **deterministic-fixable** — Light-day TRADE BOARD again carries undated calls from 10-31 notes (UBS weekly, GS company notes) and mostly post-earnings price-target reiterations or raises (AMZN, LLY, SHEL, MSFT), not explicit trade calls. Add a max age and a date on each board line (repeat of 10-30, 11-02).
- **observation** — KYCCF board line ("2Q beat with no production or procurement constraints, same-day delivery model reconfirmed") not fully located in the dump; the GS entry reads "initiate (Buy)". Unverified, not proven wrong.
- **observation** — Lint reported 5 soft issues and SCRUB was skipped on a light day; the driver trail does not say which.
- **observation** — No STEP 7 self-review file for 11-04; adversarial verdict gaps for 10-12 and 10-14 persist.

## 2026-11-05
- **deterministic-fixable** — Light-day TRADE BOARD again carries six undated calls from 11-02 notes (3 days old). The EQIX line repeats the 11-03 board verbatim, and four of six are PT reiterations rather than explicit trade calls. Add a max age, a no-repeat rule and a date per line (repeat of 10-30, 11-02, 11-04).
- **deterministic-fixable** — `pulse-context/latest.json` is a post-publish rebuild (15:18Z, session OPEN) of a pulse that ran 14:05Z, so RECAP prices (SPY, QQQ, BNO, GLD, VIXY, BTC) cannot be checked. Archive the dump keyed by `QC_PULSE_TS` (repeat of 11-03, 11-04).
- **observation** — Light edition with `no_new_research=true` over a 96h window holding 177 PDFs. Re-check the gate against the pulse anchor (repeat of 11-02).
- **observation** — RECAP 10Y "4.90%" vs 4.87% in the dump, unverifiable given the post-publish dump.
- **observation** — Lint reported 4 soft issues and SCRUB was skipped on a light day; the driver trail does not name them.
- **observation** — No STEP 7 self-review since 10-22; adversarial verdict gaps for 10-12 and 10-14 persist.

## 2026-11-06
- **deterministic-fixable** — Published pulse still contains all 4 passages in the adversarial verdict file (Polymarket blockade 71%/64%, "UBS's Keith Parker" 30%/18 GW, payrolls "consensus 63,000 ... out this morning", dispersion 3.8% median decline), while the driver reports 1 hard finding and "0 hard findings" on recheck. Make the verdict file and driver agree, and make unsupported-figure findings force a repair of the Omnipulse body (repeat of 11-03).
- **deterministic-fixable** — Payrolls brief says consensus 63,000 and "out this morning" with unemployment "expected" at 4.2%, while the RECAP in the same pulse states 165,000 vs 65,000 and 4.1%. Add a check that a released print in the RECAP is not described as pending in a brief.
- **deterministic-fixable** — draft_validate shipped with hard residuals after the budget was spent and the trail does not name them; lint "5 soft issues" also unnamed. Record names in the driver file.
- **deterministic-fixable** — `pulse-context/latest.json` is a post-publish rebuild (pdf_count 603 vs 408 published). Archive the dump keyed by `QC_PULSE_TS` (repeat of 11-03, 11-04, 11-05).
- **observation** — The adversarial pass flagged Nomura's 13.2% vs 1.1% dispersion as unsupported, but it is in the dump. Only the 3.8% median decline is unlocated. The judge's false positives need tracking too.
- **observation** — Texas data-center share: pulse says 27%, Goldman in the dump says roughly 25%. Unverified.
- **observation** — No STEP 7 self-review since 10-22; adversarial verdict gaps for 10-12 and 10-14 persist.

## 2026-11-09
- **deterministic-fixable** — The adversarial repair replaced named McElligott attributions with "one desk-note author" in the MAIN EVENT, a corpus meta-narration the voice contract bans. Add "desk-note author", "the author" and similar to the lint patterns, and make the repair keep the named desk or drop the claim.
- **deterministic-fixable** — The adversarial verdict file holds only the post-repair state (`{"findings": []}`) while the driver reports 2 hard findings pre-repair. The kinds of the original two are not in the archive. Keep the first verdict as `<ts>.pre-repair.json` (repeat of 11-03 and 11-06, where the verdict file and driver disagreed).
- **deterministic-fixable** — The driver trail does not name the lint soft issue, and `lint` is timestamped after `scrub_relint`. Record issue names and fix the stamp order (repeat of 11-04, 11-05, 11-06).
- **prompt-session** — Single-bank HIGH-CONVICTION lead (hedge unwind) was never adjudicated and bank counting treats two ZeroHedge variants as 2 banks. Count independent houses, not source strings (repeat of the 11-06 selection concern).
- **observation** — Unverified: "30-year yields highest since 2002 in early October" and "Goldman does not expect trims through 2028" are not located in the dump.
- **observation** — Adversarial verdict gaps for 10-12 and 10-14 persist. No finding on today's STEP 7 beyond the divergence on the Nov 4 staleness claim, which is unverified.

## 2026-11-10
- **deterministic-fixable** — The adversarial verdict file holds only the post-repair `{"findings": []}` while the driver reports 2 hard findings (Goldman dip-buy call, Natixis range). Keep the first verdict as `<ts>.pre-repair.json` (repeat of 11-03, 11-06, 11-09).
- **deterministic-fixable** — Lint reported 5 hard findings before SCRUB and the archived lint file lists only 3 soft `slot-stat-overlap` items. The driver file is "abridged for transport". Record hard issue names and the final relint in the archive.
- **deterministic-fixable** — `pulse-context/latest.json` is a post-publish rebuild (pdf_count 331 vs 288 published, stamped 16:06 EST). Archive the dump keyed by `QC_PULSE_TS` (repeat of 11-03 through 11-06).
- **observation** — "Texas holds 26.7% of planned capacity (Goldman)" does not match the dump (26% of 2026-30 net additions, 25% of risk). This repeats the 11-06 Texas share mismatch (27% vs 25%). "$125B in 2028" is not located.
- **observation** — "Many desks flag the deal headlines" in WHAT TO WATCH is mild corpus meta-narration.
- **observation** — No STEP 7 self-review for today (none since 10-22). Adversarial verdict gaps for 10-12 and 10-14 persist.

## 2026-11-11
- **deterministic-fixable** — Stale framing in a locked Omnipulse body: MAIN EVENT presents Tuesday's CPI as pending while the RECAP reports it. Add a gate that checks the locked body for forecasts of releases the calendar marks PRINTED (or run it before the post).
- **deterministic-fixable** — The archived adversarial verdict has about 27 findings while the driver says 2 hard and the recheck 0, and the published text still carries most quoted passages. Record the hard/soft class per finding and what the repair changed, so the trail reconciles.
- **deterministic-fixable** — `pulse-context/latest.json` is a post-publish rebuild (pdf_count 490 vs 202 published, stamped 15:21Z). Archive the dump keyed by `QC_PULSE_TS` (repeat of 11-03 through 11-10).
- **observation** — Adversarial false positives: Nomura $47bn/$61bn, UBS $95-125B split, Goldman 2.2bp and $296B, Citadel 350 projects, Quinn/Ellis and Lynam are all in the dump. Track checker precision, since it likely read a narrower context.
- **observation** — Likely real errors: "0.5 standard deviation" single-stock selling (dump's 0.5 SD is the pace of de-grossing, adversarial cites -2.1 SD for single stocks), "423 names" (dump says 420+), Monday semis +6.8% and prior unemployment rate 4.18% (neither located).
- **observation** — Unconfirmed Morgan Stanley attribution on the payroll figures and December call (figures are in the dump under other banks). Goldman core CPI 0.16% not located as Goldman's.
- **observation** — Selection: CPI gets no brief and the 5.00% 10-year/fiscal angle has no theme. The semis SPLIT shows only the bull side.
- **observation** — Verdict gaps for 10-12 and 10-14 persist.

## 2026-11-12
- **deterministic-fixable** — Stale framing in the locked Omnipulse body, second day running: headline and MAIN EVENT treat Tuesday's CPI reaction as current while the RECAP reports Wednesday's rally (SPY +1.32%, VIXY -6.77%), and the Nvidia brief says the board "stated confidence" under a RECAP lead that the board is preparing to fire the CEO. Add a gate that compares the locked body's market claims and entity states with the RECAP/live block (repeat of 11-11).
- **pilot-territory** — Selection: no CPI/Fed-hike brief (second day), no 10-year-at-5% duration brief on a 30-year auction day, and CoreWeave/Nebius results (flagged due in yesterday's WATCH) absent although the coverage block surfaced them four times. The Omnipulse editor does not appear to read the coverage block.
- **observation** — Not located in the dump: Goldman thresholds 7,685 and 7,550 (7550 is Wednesday's close in another note), $5B/day buybacks, $76B IG supply, CDX IG +3.5bp Thursday, JPMorgan $1.7T capex vs $1.3T consensus, hedge-fund net leverage "5% to 42%, fifth largest since 2010" (dump says about 4%). 14 of 19 traced claims verified.
- **observation** — ERCOT audit timing conflicts in the dump (one note says December, another Q1/27). The pulse states December without a source.
- **observation** — WATCH consensus lines (HD, NVDA, TGT, WMT) carry numbers from earlier pulses that differ slightly from the dump's calendar. The dump is a later rebuild, so unverified.
- **deterministic-fixable** — `pulse-context/latest.json` market snapshot is a post-publish rebuild (stamped 16:30 EST after-hours, dumped 21:30Z) even though `pdf_count` matches. RECAP prices cannot be audited. Archive the dump keyed by `QC_PULSE_TS` (repeat of 11-03 through 11-11).
- **observation** — Driver trail still does not name the lint hard issue that triggered SCRUB. Adversarial verdict gaps for 10-12 and 10-14 persist.

## 2026-11-13 (headless QC)
- **deterministic-fixable** — `pulse-context/latest.json` is a post-publish rebuild again (10:20 EST, SPY -1.08% vs published +0.15%). RECAP prices cannot be audited. Archive the dump keyed by `QC_PULSE_TS` (repeat of 11-03 through 11-12).
- **deterministic-fixable** — RECAP claim "$CSCO ... AI infrastructure revenue will double this fiscal year" has no source in the news snapshot or analyses. Extend the fact-provenance check so an unsourced company-result claim in the RECAP is a hard issue (adversarial gave 0 findings).
- **deterministic-fixable** — On a LIGHT day the TRADE BOARD draws on a week-wide window (calls from notes published 11-10) beneath "No new bank research came in". Restrict the board to the since-last-pulse window on a light day, or label it.
- **observation** — Dropped thread: Nvidia governance story (Lutnick testimony, 6 banks) absent from the NVDA WATCH line after yesterday's lead. 30-year auction result not closed out. Gold LONG read absent third day.
- **observation** — Soft PPI with higher yields: no cause given for the bond selloff.
- **observation** — Clusterer window is about a week on a no-research day; 90 promoted topics vs 30 yesterday. BoE hike cluster (21 banks) suppressed as "covered" by a Fed theme at 0.7571.

## 2026-11-16 (headless QC)
- **deterministic-fixable** — `pulse-context/latest.json` is again a post-publish rebuild (320 PDFs vs 169 published, 18:21 EST after-hours, SPY -1.91% vs published -0.36% Friday close). RECAP prices cannot be audited. Archive the dump keyed by `QC_PULSE_TS` (repeat of 11-03 through 11-13).
- **prompt-session** — EDIT dropped Bernstein's NVDA downgrade from the MAIN EVENT although the coverage block mandates citing it, and the Megaspeed/DOJ investigation (6 banks) never appears, so the lead gives no reason for the resignation. Make the mandatory-citation check run after EDIT.
- **observation** — Driver trail still does not name the 3 lint hard issues and the 1 final_validate violation that triggered SCRUB and FIXUP.
- **observation** — Unverified in the dump: Goldman's cut "all valuation, none from profit forecasts", Wells Fargo Wednesday briefing, JPM 8% China share.
- **observation** — Cover test suppresses a non-Fed December-hike cluster (BoJ, RBI, ECB) under the Fed theme at 0.804 and a dollar breakout under 'spx breakout' at 0.7882; matches on head nouns, not instrument.

## 2026-11-17 (headless QC)
- **deterministic-fixable** — The `omnipulse_body_voice` rewrite ("Goldman added" -> "In Goldman's view,") produced a verbless sentence in Brief 3 of the locked body. Make the voice pass check that the sentence still has a finite verb, or skip rewrites that start a clause the rest of the sentence does not continue.
- **deterministic-fixable** — `pulse-context/latest.json` is again a post-publish rebuild (17:37 EST, 171 PDFs vs 241 published). RECAP prices and many body figures cannot be audited. Archive the dump keyed by `QC_PULSE_TS` (repeat of 11-03 through 11-16).
- **prompt-session** — The Nvidia WATCH bullet carries an S&P 500 implied move (1.93% through Friday, Goldman) but no Nvidia implied move. Require the stock's own straddle for a named earnings print.
- **observation** — Microsoft service outage (5 banks / 13 PDFs) dropped by the writer's 6-bank cutoff for discovered themes; the two debt-ceiling clusters (3+4 banks) would pass if merged.
- **observation** — Nvidia lead states Huang resigned with no reason although the context has an investigation cluster. Second day running.
- **observation** — TRADE BOARD is six Morgan Stanley longs unrelated to the day's themes. Driver trail still does not name the final_validate violation behind FIXUP.

## 2026-11-18 (headless QC)
- **deterministic-fixable** — The locked Omnipulse body shipped future-tense Nvidia ("reports Tuesday", "heads into Tuesday's report") beside a RECAP reporting the beat (earnings calendar had NVDA actuals). Add a check that flags any body sentence naming a company in the calendar's "already reported" list with a future-tense report verb, and drop or hold the body if it fires.
- **deterministic-fixable** — Soft repair removed a whole brief from the locked body and the driver restored it at preflight (`omnipulse_body_restored`). Record in the driver trail what the repair changed and whether the restore overrode the repair's fix. The final adversarial file is empty while STEP 7 reports six findings, and no residuals file exists for the day.
- **prompt-session** — "per JPMorgan" on October core CPI +0.30%: the dump ties it to Deutsche Bank. Attribution check on the Omnipulse body against the dump's source_bank fields.
- **prompt-session** — Warsh (8 banks over two clusters) and Brent (5 banks, 17% drop) absent; body locked so the coverage block cannot reach it. Same 6-bank cutoff as 11-17.
- **observation** — Unverified in the dump: Goldman 36% to 11% 2027 EPS growth, multi-manager worst month since March 2020, 20 points underweight tech, 2nd-percentile net leverage (dump has 3rd percentile on 1 year), Morgan Stanley diffusion-index figures.
- **observation** — Today's dump is pre-publish (171 PDFs, 12:22 EST), unlike 11-03 through 11-17. Check whether the archive fix landed.
- **observation** — TRADE BOARD Citi DELL and HPE lines end in a truncated "…".

## 2026-11-19 (headless QC)
- **deterministic-fixable** — `pulse-context/latest.json` is again a post-publish rebuild (22:22 UTC, 108 PDFs vs 581 published). RECAP prices and TRADE BOARD sources cannot be audited. Archive the dump keyed by `QC_PULSE_TS`.
- **deterministic-fixable** — Driver trail records a draft_validate REROLL_DRAFT with no violation name, so a zero-judgment anomaly cannot be read from the trail.
- **observation** — TRADE BOARD Morgan Stanley $SPX "OW, PT 8,700, 15% upside": the dump carries the 8,700 SPX target on Goldman notes (+17%), none on Morgan Stanley. Check the attribution against the full corpus.
- **observation** — Unverified: Dell "Citi Buy, $550" in WATCH, Oppenheimer/Bernstein NVDA, Goldman SCA and AMAT, Morgan Stanley FOXA board lines.
- **observation** — Self-review's claim that the Trump/Xi/Putin APEC meeting was dropped by EDIT is unverified here; check on the next archived dump.

## 2026-11-20 (headless QC)
- **deterministic-fixable** — TRADE BOARD shipped "Natixis $VLVLY · UP" from a Moody's credit downgrade of Volvo Cars (dump HIGH_CONVICTION "VLVLY: downgrade"). A credit rating action is not an equity underperform call. Confirm whether `report/credited_calls.py` covers the Omnipulse-day board path.
- **deterministic-fixable** — Driver trail names no violation for draft_validate REROLL_DRAFT, final_validate DISPATCH_FIXUP, the hard adversarial finding (second recheck, preflight BLOCK) or the lint hard issue. Four preflight outcomes in one run with no record of what was repaired, and the final adversarial file is `{"findings": []}`. Record each finding and the diff the repair made. Gate timestamps are also out of order (final_validate_recheck 14:09:18 listed after 14:13 entries).
- **deterministic-fixable** — `pulse-context/latest.json` is post-publish again (20:50Z, 15:50 EST, SPY -3.09% vs the pulse's -1.96%). Third day running. RECAP prices cannot be audited. Archive the dump keyed by `QC_PULSE_TS`.
- **observation** — Unverifiable in the dump: Anthropic offering (1,127,000,000 shares at $83, $93.5B), Waller's December quarter-point-plus-guidance statement, TS Lombard Blitz's ~50/50 half-point odds, Nvidia +4.9% after hours and Nasdaq -0.7%, UBS "1 to 2 gigawatts".
- **observation** — MAIN EVENT's only Nvidia price reaction is a Tuesday after-hours move; Thursday's session reaction is missing from a Friday pulse.
- **prompt-session** — Locked body omits the staged positioning split (JPMorgan/Goldman buy-the-washout vs BTIG/Citi sell-the-rally), US consumer resilience (11 banks) and a second bank on 2027 outlook (UBS). Same 6-bank cutoff as 11-17 and 11-18.

## 2026-11-24 (headless QC)
- **deterministic-fixable** — `pulse-context/latest.json` is a post-publish rebuild again (15:18Z, 10:18 EST, SPY -0.61% vs the pulse's +4.71%). RECAP prices, the Zscaler $44B deal and the Friday "1 PM" close cannot be audited. Archive the dump keyed by `QC_PULSE_TS`.
- **deterministic-fixable** — A soft adversarial finding the checker and the self-review both call correct ("built on short covering") shipped on a light day. Consider repairing soft overstated-claim findings when the budget is unspent (1 of 2 repairs used).
- **deterministic-fixable** — Driver trail names no violation for REROLL_DRAFT or DISPATCH_FIXUP, and no repair diff. Same gap as 11-19 and 11-20.
- **prompt-session** — RECAP says hedge fund net exposure "adjusted for market sensitivity sat in the 1st percentile of the past three years". The dump has 1st percentile 1-year for unadjusted net leverage and a 5-year low for beta-adjusted. Two stats merged and the window changed.
- **deterministic-fixable** — `released-actual-missing` fired on October PCE (releases Wednesday) because the validator read September component figures as the print, and the draft passed by adding another month's figure. Decide "released" from the calendar date.
- **deterministic-fixable** — `consensus-amnesia` forced a week-old Nvidia beat sentence into the RECAP although the prior pulse already reported it. Limit the rule to prints not yet reported in any prior edition.
- **observation** — Light-day RECAP omits Treasury yields, the 5-year auction and the dollar while open reads ($TLT, $IEI, $UUP, $GLD) turn on them. A new $UUP lean was recorded in `_LEANS` with no published text.
- **observation** — WATCH lists Best Buy, Dick's, Burlington, Dollar Tree and others as "reporting today" in a 10 AM post. Several normally report before the open, and the session field was not visible here.

## 2026-11-25 (headless QC)
- **deterministic-fixable** — RECAP reports Q3 GDP as 3.4% vs 3.5% expected and the price index as 3.4% vs 2.3% ("growth a touch soft"). The dump's calendar has ACTUAL 4.3% for both (released 08:30 EST), prev 3.4%/2.3%, and Reuters headlined growth "revised sharply higher". The 3.4% is the previous reading. Add a validator check that a released calendar row's ACTUAL appears in the RECAP when the row is named, and that the RECAP does not print `prev` as the actual.
- **deterministic-fixable** — `pulse-context/latest.json` is a post-publish rebuild again (23:16Z, 18:16 EST, SPY -0.29% vs the pulse's -0.49%). Fifth day running. Archive the dump keyed by `QC_PULSE_TS`.
- **deterministic-fixable** — Driver trail names no violation for the lint hard issue or the final_validate DISPATCH_FIXUP, `budgets` is empty, and no repair diff is kept. Same gap as 11-19, 11-20, 11-24.
- **prompt-session** — EDIT removed bank attributions DRAFT had (Fed brief 7 desks to 3; support side of the MAIN EVENT debate now "Supporters of the trade"; 62bp and 109bp unsourced). Per the self-review; confirmed in the published text.
- **prompt-session** — Anthropic IPO overhang (6 banks, Goldman names it a cause) and the Nvidia SEC probe (3 sources, third day) are absent while the MAIN EVENT explains the Nvidia drop as good numbers not lifting stocks.
- **observation** — Unverifiable: Hormuz mines / Ras Tanura claim, Dell estimates $6.745 and $50.30B, Nasdaq futures -2%, Friday "1 PM" close.

## 2026-11-27 (headless QC)
- **deterministic-fixable** — Six soft adversarial findings shipped unrepaired and the driver reported "0 hard findings". Four are verified against the dump: "since 2000" (source says 2003), "18 the week before" (source says 24), the "29.6% average for every other segment" (no such figure, the only 29.6 is an unrelated stock move), "Goldman's Lynam" (name not in the dump). Same class as 11-24. On an Omnipulse day the body is locked, so soft unsupported-figure and unsupported-attribution findings need either a body-drop or a repair path, because the citation check evidently did not catch them.
- **deterministic-fixable** — Misattribution shipped: "Nomura's own authors ... positioning squeeze" is the unnamed author of a note that also cites JPMorgan, not Nomura. The citation verifier checks that a named bank appears in the cited cards but not that the stance belongs to it.
- **deterministic-fixable** — MAIN EVENT pairs "closed up 31.48%" with "$1.1 trillion ... in a single morning". The source has $1.1T at the +34% intraday high and $952bn at the close. Mixed intraday and close figures in one sentence.
- **deterministic-fixable** — `final_validate` shipped with "1 residual(s) after FIXUP" and the trail does not name the violation or keep a repair diff. `budgets` is empty. Same gap as 11-19, 11-20, 11-24, 11-25.
- **deterministic-fixable** — `pulse-context/latest.json` is a post-publish rebuild again (16:47 EST, 114 PDFs against 328). Sixth day running. RECAP oil and OPEC claims cannot be audited. Archive the dump keyed by `QC_PULSE_TS`.
- **prompt-session** — SCRUB's `discovered-theme-missing` instruction ("<N>-plus desks flag it; no consensus on direction") is the corpus meta-narration the pulse voice bans, and SCRUB made unflagged RECAP edits (dropped the Goldman attribution, changed "Nasdaq futures"). Per the self-review, confirmed in the published RECAP.
- **observation** — Nvidia SEC probe (29 banks) missing for the third run and Anthropic IPO overhang for the second, both per the self-review. The two-tier merge counts a bearish risk cluster as covered by a bullish event. Not re-verified here, since the dump is a different day's.

## 2026-12-03 (headless QC)
- **deterministic-fixable** — `pulse-context/latest.json` is a post-publish rebuild again (15:20Z, 10:20 EST, vs compose at 14:07Z; its prev_consensus_block already holds today's pulse). RECAP prices, including the 10.9% BTC move, cannot be audited. Archive the dump keyed by `QC_PULSE_TS`.
- **deterministic-fixable** — Driver trail names no violation for REROLL_DRAFT or DISPATCH_FIXUP and keeps no repair diff (`budgets` shows draft_rerolls 1, omnipulse_body_cuts 1). Same gap as 11-19 to 11-27.
- **deterministic-fixable** — `released-actual-missing` fires on November payrolls (prints Friday 12-04) on a light day, and the draft clears it by inserting the TS Lombard 45% line, the same flag, figure and remedy as 12-02. Decide "released" from the calendar date, not from the text.
- **deterministic-fixable** — `consensus-amnesia` after EDIT was cleared by moving the Fed sentence into its own paragraph with no wording change, leaving an orphan one-line paragraph. A check satisfied by layout is not testing content.
- **prompt-session** — RECAP "technology shares fell again" is wrong: the 12-02 pulse had $QQQ +1.80%. Verified against the archive. Light-day DRAFT and EDIT should not use "again" for a move unless the previous edition is checked.
- **prompt-session** — Light-day WATCH drops the desk figures yesterday's pulse carried on the same events (ISM prices-paid 73.0, Goldman and Barclays payroll estimates, Cleveland Fed CPI tracking), so it is thinner than a light edition needs to be.
- **observation** — Rabobank's 96% hike probability comes from a Thanksgiving-week note, printed the week of the decision.
- **observation** — Phase A two-tier augment lands its borrowed bank list on a different one-PDF theme each run on a fixed corpus (per the self-review, not re-verified here).

## 2026-12-04 (headless QC)
- **deterministic-fixable** — `pulse-context/latest.json` is a post-publish rebuild again (15:29Z vs compose 14:08Z, SPY -1.22% in the dump against +0.04% in the pulse). RECAP prices cannot be audited. Archive the dump keyed by `QC_PULSE_TS`. Seventh day running.
- **deterministic-fixable** — Driver trail names no violation for REROLL_DRAFT or DISPATCH_SOFT_REPAIR and keeps neither the pre-repair adversarial soft finding nor a diff. The final verdict is empty, so what was repaired is invisible.
- **prompt-session** — RECAP paragraph says "$BTC sits near $52,000" while the bullet header says "Bitcoin is close to $50,000 after record selling". Contradictory within three lines; EDIT should reconcile to the live figure.
- **prompt-session** — "96% priced" Fed hike (Rabobank, a Thanksgiving-week note) is printed twice on the morning of a -6K payroll print, while the corpus holds a 92% read and "odds slipping" notes. Use the freshest read or state the date. "Senators say they see a path to a deal" is not in the context I could read.
- **prompt-session** — ISM services sentence ("has printed, and its result is not in this edition") is pipeline narration that exists to pass `released-actual-missing`. Same family as 12-02 and 12-03.
- **deterministic-fixable** — TRADE BOARD prints BTIG $AAPL "Not Rated" with no direction as a call line. A rating of Not Rated with a negative_catalyst_watch action is a watch note, not a trade.
- **observation** — WATCH has no ECB (Dec 17) or BoJ decision although both are on the calendar whitelist. Third day of a feed with no new research (since 11-30 per the dump window): check the Dropbox poll and context dump.

## 2026-12-07 (headless QC)
- **deterministic-fixable** — `pulse-context/latest.json` is a post-publish rebuild again (15:19Z vs compose 14:07Z). RECAP prices cannot be audited. Archive the dump keyed by `QC_PULSE_TS`. Eighth day running.
- **deterministic-fixable** — REROLL_DRAFT in the driver trail has no violation named and no diff kept. Same gap as earlier days.
- **prompt-session** — RECAP "$BTC is holding near $46,700" after the 12-04 pulse said $52,000 and $50,000. EDIT should compare against the previous pulse's level and say what moved. Verified against the 12-04 archive.
- **prompt-session** — The Rabobank 96% hike read is printed twice, predates the -6,000 payrolls print, and "a hold would be the surprise" is built on it. Use the freshest read in the corpus (92% and "odds slipping" reads exist per the self-review) or state the date. Dump entry verified for figure and source, not for date.
- **observation** — Third consecutive light edition (no new research since 11-30 per earlier QC). Check the Dropbox feed and the `research_feed_down` flag. "QQQ nearly twice as much as SPY" is 1.76x.

## 2026-12-08 (headless QC)
- **deterministic-fixable** — The adversarial soft finding `imprecise-timing` ("one session before the Fed decision" for a Monday move before a Wednesday decision) was recorded and shipped. A sequence, date or weekday finding should be applied before compose, even when soft. The trail also keeps no pre-repair text.
- **deterministic-fixable** — `pulse-context/latest.json` is a post-publish rebuild again (00:54Z 12-09, 551 PDFs vs 479 in the frontmatter). RECAP prices, the IATA claim and the funding-bill claim cannot be audited. Archive the dump keyed by `QC_PULSE_TS`. Ninth day running.
- **prompt-session** — The Rabobank 96% Fed hike read (a note written before December) is printed twice for the fourth run, with "a hold would be the surprise" built on it. Use the freshest read or state its date.
- **observation** — Light-day reason "no new bank research" with a frontmatter `pdf_count` of 479 unchanged since 12-04. The rebuilt dump shows HIGH notes published 12-08 (BTIG, Goldman AMZN). Check whether the light-day gate reads the right window.
- **observation** — "Standard Chartered expected a stopgap" and "House and Senate split" could not be found in the dump. The dump's later Reuters headline says the House tees up a Wednesday vote.
- **observation** — TRADE BOARD BTIG $AAPL "Not Rated" with no direction. Same as 12-04.

## 2026-12-09 (headless QC)
- **deterministic-fixable** — `pulse-context/latest.json` is a post-publish rebuild again (17:26Z, 173 PDFs against 551 in the frontmatter). Goldman, Cembalest and gigawatt figures cannot be traced. Archive the dump keyed by `QC_PULSE_TS`. Tenth day running.
- **deterministic-fixable** — scrub_relint shipped with 2 residual hard lint issues that sit in the locked Omnipulse body. SCRUB was dispatched twice for a 3-character change. Subtract locked-body issues before dispatching, and feed body defects back to the Omnipulse editor.
- **prompt-session** — EDIT spliced a 10-year yield level onto a 2-year move in the RECAP ("10-year ... 4.97% ... nearly 135 basis points on the 2-year"), and added "Options are pricing a historically large move" to the Oracle bullet with no figure or source.
- **observation** — Monday's S&P 500 is -1.47% in this body and the 12-08 pulse said $SPY -0.95%. Check which feed was right. "Leaving the week flat" is unchecked.
- **observation** — The rsa-2048 rumor (7 banks) is never named in briefs 4 and 5, and the contrarian/rotate-out theme (28 banks / 44 PDFs) has no slot.
- **observation** — Bank-count credit puts single-PDF themes ahead of "fed rate hike cycle" (42 banks / 83 PDFs) on FOMC day, as on 12-08.

## 2026-12-10 (headless QC)
- **deterministic-fixable** — The pulse says the Fed decision "came out Wednesday afternoon" and gives only the forecast (4.25%), never the decision, vote or projections. The calendar row is "actual not ingested yet" while the worker's FOMC print-alert ledger already had them. Copy the ledger row (range, vote, medians) into the context dump, and have `released-actual-missing` hard-fail a RECAP that mentions the decision without the range (light days included).
- **deterministic-fixable** — `pulse-context/latest.json` is a post-publish rebuild again (15:19Z, market snapshot 10:19 EST). RECAP prices cannot be audited. Archive the dump keyed by `QC_PULSE_TS`. Eleventh day running.
- **deterministic-fixable** — The 1 draft re-roll and 1 adversarial repair (2 hard findings) leave no record of what failed or what changed. Store the violation list and the pre-repair text in the driver trail.
- **prompt-session** — RECAP: `$BTC` down 4.62% with no cause or "no cause reported", and no link to yesterday's "recovering from a two-year low". Nvidia bullet carries no filing content and no hearing date.
- **observation** — Light reason "no new bank research" with `pdf_count` 551 (479 on 12-04 to 12-08). Check whether the light gate reads the right window.
- **observation** — The consensus figures for AVGO and ADBE come only from the prior pulses' ledger and are not in the day's earnings calendar. Fine under the ledger rule, but note the dependence.

## 2026-12-11 (headless QC)
- **deterministic-fixable** — `pulse-context/latest.json` is a post-publish rebuild again (15:24Z, market snapshot 10:21 EST). The RECAP index, fund and BTC figures cannot be traced. Archive the dump keyed by `QC_PULSE_TS`. Twelfth day running.
- **deterministic-fixable** — The Fed decision of 12-09 is again missing from RECAP (second run), while the Waller bullet refers to "the signal the Fed gave". Copy the print-alert ledger row into the context dump and hard-fail a RECAP that mentions the Fed or Waller without the decision.
- **deterministic-fixable** — The draft re-roll leaves no record of what failed. Store the violation list in the driver trail.
- **prompt-session** — WHAT TO WATCH uses a bank-sourced line for the funding deadline while a newer Reuters headline in the context ("Senate poised to pass spending bill") is not used. The quarterly options expiry on Dec 18 is not listed. "This Week" holds next week's dates.
- **observation** — The lead gives SPY -2.93% while the CNBC line says the S&P 500 fell more than 3%. Check the feed's basis. "Seventh straight weekly gain" for the dollar has no trace in the dump.
- **observation** — The Waller wording ("half-point hike needed unless January hike signaled") differs from the dump's GS line ("should be considered if core CPI 0.3% or higher"). Verify against the source note.

## 2026-12-14 (headless QC)
- **deterministic-fixable** — `pulse-context/latest.json` is a post-publish rebuild again (snapshot 12-15 06:42 EST). RECAP prices cannot be audited. Archive the dump keyed by `QC_PULSE_TS`. Thirteenth day running.
- **deterministic-fixable** — The Fed decision of 12-09 is missing from RECAP for the third run. Copy the print-alert ledger row into the context dump and hard-fail a RECAP that speaks of rate hikes with no Fed baseline.
- **deterministic-fixable** — The draft re-roll and the FIXUP dispatch (1 hard violation) leave no record of the violation or the change. Store both in the driver trail.
- **prompt-session** — WHAT TO WATCH dropped Friday's funding-deadline and Waller items with no outcome, and lists PPI and retail sales as scheduled. The Dec 18 quarterly options expiry is absent. The oil lead has no size for the move and no desk.
- **observation** — PPI headline forecast: pulse says a 0.2% fall, the later dump says -0.1%. Check which calendar value the pulse read at publish time.

## 2026-12-15 (headless QC)
- **deterministic-fixable** — `pulse-context/latest.json` is a post-publish rebuild again (dumped 12-16 07:09Z). RECAP prices cannot be traced. Archive the dump keyed by `QC_PULSE_TS`. Fourteenth day running.
- **deterministic-fixable** — The Fed decision of 12-09 is missing from the pulse for the fourth run, while WATCH carries pre-meeting Fed forecasts as current. Copy the print-alert ledger row into the context dump and hard-fail a pulse that discusses the Fed path without the decision.
- **deterministic-fixable** — The draft re-roll and the SCRUB pass (2 hard lint issues) leave no record of the violations or the edits. Store both in the driver trail.
- **observation** — The Bitcoin brief's NSA/quantum figures (6.5M exposed coins, 2M in old wallets) and "Congress may pull the MATCH Act" were not found in the dump. Verify against the source notes.
- **observation** — Omnipulse was not ready by the 600s wait, so a classic pulse ran.
