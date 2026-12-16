# Daily Market Pulse Synthesis Routine (with Adjudication)

> **Live source for the Claude.ai scheduled-routine prompt, read from the session's checkout.**
> The production routine prompt on Claude.ai is the small bootstrap in `routine-bootstrap.md`. Every fire clones this repository at the working branch's latest commit, and the bootstrap copies THIS file from that checkout and executes it verbatim. **You do not need to paste anything into Claude.ai when you edit this file**: push to the working branch and the next fire picks it up. (Until 2026-10-01 the bootstrap downloaded this file with `curl`; Claude.ai's auto-mode classifier blocked running code from the download as "Code from External" on 9/30 and 10/1.)
>
> **If you need to change the bootstrap itself**, edit `routine-bootstrap.md` and update the live routine prompt (the RemoteTrigger API `update` with `{"prompt": ...}`). That's the only time you touch the live prompt.
>
> **Secrets:** there are none. The routine reads and writes `pulse-data` with git through the session's own checkouts (`scripts/pulse_push.py`): the pulse's input and every working file are in the private repository, which the routine lists as its second source. No token is read, stored or needed.

**Routine surface assumptions (verified before this prompt was written):**
- Bash + Python 3 available.
- `Agent` tool available with `subagent_type` (general-purpose used here) and parallel dispatch (multiple Agent calls in one tool block).
- File I/O via `/tmp/...` paths persists for the duration of the fire.

---

Daily Market Pulse synthesis using GitHub as the message bus. **PRODUCTION RUN** — commits without `target_channels` filter so the pulse goes to all configured Discord channels.

Pipeline stages in this fire:

0. **Omnipulse gate** (STEP 2.4): on an omnipulse day the Omnipulse supplies MAIN EVENT and BRIEFS, adjudication is skipped, and the steps below write and check RECAP and WHAT TO WATCH around it. On a light day (no usable Omnipulse, `MISS_DAY = "light"`) a one-paragraph note stands in for the body and the same steps apply.
1. **Adjudicate** the top themes via parallel sub-agents. Each sub-agent sees only one theme's evidence and emits structured JSON. Lint rejects any sub-agent output that fabricates evidence quotes, bank attributions, or stance counts.
2. **DRAFT** the analytical pulse from research analyses + the adjudicated themes block.
3. **STITCH + EDIT** the draft (mechanical normalization + AUDIT sub-agent fresh-eyes editorial pass).
4. **LINT + SCRUB** voice rules (deterministic regex scan + lint-driven sub-agent rewrite, max 2 iterations).
5. **Commit** the pulse + adjudication + intermediate artifacts.
6. **QC self-review** — sub-agent reviews this run end-to-end and writes a structured critique. Non-blocking; pulse is already posted by then.

Files committed during the run:
- `pulse-output/pending/<ts>.md` — the pulse markdown (consumed by the bridge worker, posted to Discord)
- `pulse-output/pending-adjudications/<ts>.json` — the adjudication audit/diff artifact (matched to the pulse by base name, archived alongside the pulse markdown by the worker)
- `pulse-output/drafts/<ts>.md`, `pulse-output/stitched/<ts>.md`, `pulse-output/scrubbed/<ts>.md` — intermediate forensics artifacts (see STEP 6)
- `pulse-output/lint/<ts>.json` — lint report (issue count + breakdown)
- `pulse-output/qc-reviews/<ts>.md` — post-run QC self-review (see STEP 7)

**Constants**
```
REPO: gabjew90/institutional-report-bot-private (working files), gabjew90/Institutional-report-bot (the posted pulse)
BRANCH: pulse-data
```

---

## WRITES TO `pulse-data` — one transport, in code (2026-12-02)

Every write this routine makes to the `pulse-data` branch is a driver command. There are four, and nothing else writes:

| When | Command | What it pushes |
|---|---|---|
| STEP 6 | `python3 scripts/pulse_driver.py publish` | the composed pulse, its adjudication, the driver trail, the step log and every artifact the fire produced, in one commit |
| STEP 7.3 | `python3 scripts/pulse_driver.py commit qc` | the QC review |
| STEP 2.1, on a holiday | `python3 scripts/pulse_driver.py commit skip` | the skip marker |
| a step that cannot continue | `python3 scripts/pulse_driver.py commit fail "<stage>" "<reason>"` | a failure marker with the log tail |

Each prints `DECISION: PASS -- commit <sha>: <path>` or `DECISION: BLOCK -- <reason>`. They push with `git` through the `origin` remote of the checkout that holds the path (the private repository's, beside this one), send each file's own bytes, and retry when the bridge commits to the branch first.

**Do not write to the repository any other way.** No GitHub tool call, no `gh api`, no `curl` or `urllib` PUT, no `git push` of your own, no script of your own. If a command says BLOCK, do what its text says. If it BLOCKs again, stop and report that text. The worker posts a backup pulse at 10:45 ET on a day this routine does not publish, so a refused push is a reported failure, never a reason to improvise a route.

Why: until 2026-12-02 this routine had no working write of its own. Its Python called GitHub's web API, which this environment refuses, so the model was told to pass every file through a GitHub tool call, and it retyped files on the way. From 2026-11-30 the sessions carry no GitHub tool at all. On 2026-12-01 the model wrote its own push script, the session refused it, and a pulse that had passed every gate was never published.

---

## STEP 1 — Read prompts

```bash
python3 scripts/dump_prompts.py /tmp/prompts 2>&1 | tee -a /tmp/routine.log
```

Then read the files in `/tmp/prompts/`: `ADJUDICATION_SYSTEM.txt`, `ADJUDICATION_USER.txt`, `DRAFT_SYSTEM.txt`, `DRAFT_USER.txt`, `AUDIT_SYSTEM.txt`, `AUDIT_USER.txt`, `SCRUB_SYSTEM.txt`, `SCRUB_USER.txt`, `ADVERSARIAL_SYSTEM.txt`, `ADVERSARIAL_USER.txt`, `QC_SYSTEM.txt`, `QC_USER.txt`.

**If the script exits non-zero, STOP and report.** A non-zero exit means a prompt still contains an unresolved `<<PLACEHOLDER>>` token, which means a required block is not reaching the model.

**Do NOT `cat ai_analysis/prompts.py` and read the triple-quoted strings directly.** That was this step's instruction until 2026-08-11 and it reads the SOURCE text, not the finished prompt. Three prompts are only completed at Python import time and contain placeholder tokens in the file:

| Prompt | Placeholder in the file | Composed from |
|---|---|---|
| `SCRUB_SYSTEM` | `<<SCRUB_REFERENCE_BLOCK>>` | `compose_scrub_reference_block()` |
| `DRAFT_SYSTEM` | `<<VOICE_RULES_BLOCK>>` | `compose_audit_voice_block()` |
| `AUDIT_SYSTEM` | `<<VOICE_RULES_BLOCK>>` | `compose_audit_voice_block()` |

Reading the raw file gives you the literal `<<...>>` token and silently drops the banned-phrase list, the jargon map and the rewrite-over-gloss rule. The voice contract already failed to reach a model once this way (`compose_audit_voice_block()` sat with zero callers for months while pulses drifted toward a definition in every other sentence). The dump script is what makes that failure loud instead of silent.

Follow the prompts verbatim. Particularly important rules to triple-check before commit:

- **Plain English by default.** No 'duration', 'breakevens', 'long-end', 'GICS', 'consensus underweights', 'navigate', 'leverage' (verb), 'robust', 'delve' without immediate translation.
- **No source-prefix story-connectors.** ZERO 'The Market Ear says/noted/adds', 'Mizuho keeps hammering', 'Goldman's mid-day color', 'JPM's morning desk', '[Bank] [verb]s that...' patterns. The bank name only earns ink when paired with a specific number/call. Walk every sentence opener after writing and strip preambles.
- **No subheadings inside insights.** Only the italicized one-line punchline at the top is structure. NO '**The Setup:**', '**Key data:**', '**Bottom line:**', '**Trade Implication:**', '**Hint:**'.
- **No em-dashes (—). No semicolons (;).** Use commas, periods, parentheses, or split into two sentences.
- **No AI-tells.** Strip 'it's worth noting', 'importantly', 'notably', 'meanwhile', 'moreover', 'that said', 'of course', 'overall', 'in summary'.
- **Theme coherence.** Every sentence in a theme body must serve the theme's central thesis.
- **'What drove the tape' = breaking market news only.** Geopolitics with measurable reaction, big earnings already reported, big macro prints already released. NOT scheduled events like Treasury QRA (those go in WHAT TO WATCH).
- **Session-aware framing.** The `session_status` field tells you the mode. At the ~10 AM ET scheduled fire, the market has been OPEN ~30 minutes — ETF %s in the snapshot are TODAY'S young session (frame moves as 'half an hour in', not a day's verdict). A manual pre-market fire flips to yesterday's-close framing. Crypto trades 24/7 — always live.
- **Insight body structure (5 movements, NO labels in output).** Italicized one-line punchline, then 3-5 bullet data points (no header above), then mechanism prose paragraph (2-3 sentences arguing from bullets), then bull/pushback/defense/positioning paragraph with visible transition phrases ('The bull case...', 'The pushback we would anticipate...', 'Even granting that pushback...', 'The cleanest read...'). NO movement labels visible in output.
- **Trade variety across themes.** No two themes use the same primary instrument.
- **Foreign cashtag scrub.** $TSCO/$AD/$CNA/$BA/$BT/$RR/$III/$IMB/$CCL/$ORANGE/$REP/$ORA → names.
- **Cross-bank consensus must lead INSIGHTS** (top 3 by bank count must appear).

## STEP 2 — Fetch context (with retry + failure reporting)

`start` gives the fire a fresh driver trail and its timestamp (`/tmp/pulse_ts.txt`, the `<ts>` every artifact of this fire is named by), then fetches the context the bridge dumped to `/tmp/ctx.json`, retrying a failed read. Note `tee` without `-a` here: it starts `/tmp/routine.log` for this fire.

```bash
python3 scripts/pulse_driver.py start 2>&1 | tee /tmp/routine.log
```

- **`DECISION: CONTINUE`** — the context is in `/tmp/ctx.json`. Go on.
- **`DECISION: BLOCK`** — the fetch failed after its retries, and the driver has already written a failure marker to `pulse-output/qc-reviews/`. STOP and report the output. Do not run any later step.

### STEP 2.1 — Market-holiday gate (mandatory)

The pulse fires on market-open days only (owner call, 2026-07-02). The bridge stamps `us_market_holiday` into the context from the NYSE full-closure calendar in `world_context.py`:

```bash
python3 scripts/pulse_driver.py step holiday_check 2>&1 | tee -a /tmp/routine.log
```

Then consult the driver — read the literal token:

```bash
python3 scripts/pulse_driver.py gate holiday 2>&1 | tee -a /tmp/routine.log
```

**If `DECISION: SKIP_PULSE`: STOP the routine here.** Do exactly two things, then end:

1. Write the skip marker (a missing pulse must explain itself):

   ```bash
   python3 scripts/pulse_driver.py commit skip 2>&1 | tee -a /tmp/routine.log
   ```

2. Report: "Pulse skipped — <holiday name>, US markets closed. Skip marker committed. No pulse posted (by design)." Do NOT run STEP 2.5 or anything after; do NOT post to Discord.

### STEP 2.2 — Corpus-volume gate (mandatory)

A pulse synthesized from a handful of PDFs is thin gruel. 2026-07-16: the upstream research feed ran ~14 hours late, the 10 AM fire found only **4 analyzed PDFs** in its window, and 36 PDFs landed in Dropbox six minutes after the context snapshot. The pulse shipped with pdf_count: 4 while the real corpus sat in the processing queue.

The bridge re-dumps `pulse-context/latest.json` every ~15 minutes, so waiting and re-fetching picks up the corpus as the worker processes it. Gate: **when `pdf_count` < 10, wait and re-fetch (10-minute intervals, up to 9 attempts = ~90 minutes) until `pdf_count` ≥ 10 or the wait budget is exhausted.**

```bash
python3 scripts/pulse_driver.py step volume_wait 2>&1 | tee -a /tmp/routine.log
python3 scripts/pulse_driver.py gate volume 2>&1 | tee -a /tmp/routine.log
python3 scripts/pulse_driver.py progress "STEP_2_2_DONE"
```

The wait can run for up to 90 minutes on a thin morning (it sleeps 10 minutes between fetches). Let it finish.

**If `/tmp/thin_corpus_note.txt` exists, append its full content to the DRAFT prompt input in STEP 4** (alongside the press-time note). STEP 2.5 runs AFTER this gate so its freshness math evaluates the FINAL context — a 60-minute wait makes the original snapshot stale by definition, and the re-fetched dump resets that clock.

### STEP 2.4 — Omnipulse gate (mandatory)

Spec: `docs/superpowers/specs/2026-09-26-omnipulse-body-in-production.md`.
On an **omnipulse** day the pulse's headline, THE MAIN EVENT and BRIEFS come
from the Omnipulse (the claim-card pilot's editor output on `pilot-data`);
this routine still writes RECAP, WHAT TO WATCH and `## _LEANS`. On a
**classic** day nothing below changes. The switch is `ENABLED` in
`scripts/omnipulse_body.py`; the driver decides, not you.

```bash
python3 scripts/pulse_driver.py gate omnipulse 2>&1 | tee -a /tmp/routine.log
```

The gate waits up to 10 minutes for today's Omnipulse. It runs before STEP 2.5 so the press-time check measures freshness after any wait. Act on the token:

- **`DECISION: OMNIPULSE`** — `/tmp/pulse_mode.txt` says `omnipulse`;
  `/tmp/omnipulse_body.md` and `/tmp/omnipulse_headline.txt` hold the body.
  Follow every "omnipulse day" instruction below.
- **`DECISION: LIGHT`** — a miss day with `MISS_DAY = "light"` in
  `scripts/omnipulse_body.py`, or a morning with no new bank research
  since the last pulse (detail `no new bank research since the last
  pulse`, or `no new bank research: the research feed is down` when the
  context's `research_feed_down` is true and Dropbox polls are failing;
  the context's `no_new_research` is true and its research is the
  previous days', so do not present any of it as new): no usable Omnipulse after the wait, so
  `/tmp/omnipulse_body.md` holds a one-paragraph note and
  `/tmp/omnipulse_headline.txt` is empty. Follow every "omnipulse day"
  instruction below exactly as for OMNIPULSE, with two differences: write
  the H1 yourself from the live tape (there is no supplied headline), and
  write `## _LEANS` from desk calls in the research as on a classic day.
  The driver already did the waiting and the fetching: there is no
  backup route to try. `/tmp/light_reason.txt` says why.
- **`DECISION: CLASSIC` with detail `switch off` or `not usable`** — run
  the routine exactly as written, ignoring the omnipulse-day instructions.
- **`DECISION: CLASSIC` with detail `not published` or `fetch error`** —
  the Omnipulse could not be read. Run the routine exactly as written,
  ignoring the omnipulse-day instructions.

```bash
python3 scripts/pulse_driver.py progress "STEP_2_4_OMNIPULSE_GATE_DONE"
```

### STEP 2.5 — Press-time freshness check (mandatory)

The context is a SNAPSHOT from `dumped_at_utc`; the pulse posts at fire time. Anything that happened in between — most importantly an 8:30 AM ET data print before a ~10:05 post — is invisible to the snapshot, and the calendar inside it still says "upcoming" for events that have since occurred. (2026-07-02 failure: the dump job froze at 09:25 UTC, the pulse consumed 4-hour-stale context and told readers to WATCH the 8:30 payrolls print at 9:06 AM.) Reconcile at press time:

```bash
python3 scripts/pulse_driver.py step press_time 2>&1 | tee -a /tmp/routine.log
```

**If `/tmp/press_time_note.txt` exists, append its full content to the DRAFT prompt input in STEP 4** (after the adjudication block, before the analyses). The note is binding on DRAFT's framing.

## STEP 3 — Inspect theme coverage

```bash
python3 -c 'import json; print(json.load(open("/tmp/ctx.json"))["theme_coverage"])'
python3 scripts/pulse_driver.py progress "STEP_3_DONE"
```

## STEP 3.5 — Adjudicate selected themes (parallel sub-agents)

**Omnipulse day: skip STEP 3.5 entirely.** The themes are the Omnipulse's.
Write an empty adjudication file and go straight to STEP 4:

```bash
echo '{"themes": [], "skipped": "omnipulse day"}' > /tmp/adjudication.json
```

### Step 3.5.1 — Prepare per-theme inputs

```bash
python3 scripts/pulse_driver.py step adjudication_inputs 2>&1 | tee -a /tmp/routine.log
```

### Step 3.5.2 — Dispatch parallel sub-agents (one per theme)

For each theme key in `/tmp/adjudication_inputs.json`, dispatch a `general-purpose` Agent in parallel. Build the sub-agent prompt by combining `ADJUDICATION_SYSTEM` + `ADJUDICATION_USER` (after substitution) from `ai_analysis/prompts.py`.

Substitution into `ADJUDICATION_USER`:
- `{theme_label}` ← theme name
- `{stance_counts_json}` ← `json.dumps(inputs_per_theme[theme]['stance_counts'])`
- `{theme_inputs_json}` ← `json.dumps({k: inputs_per_theme[theme][k] for k in ('theme_stances','tension_points','key_data_points')}, indent=1)`

Dispatch all selected themes' Agent calls in **one tool block** so they run in parallel. Each sub-agent receives the assembled prompt and returns ONLY the JSON adjudication object. Save each sub-agent's text response to `/tmp/adj_raw_<theme_slug>.json` (slug = theme lowercased, spaces→`_`, non-alphanumeric stripped).

### Step 3.5.3 — Lint and assemble

```bash
python3 scripts/pulse_driver.py step adjudication_assemble 2>&1 | tee -a /tmp/routine.log
```

If `validated` is empty, log a warning and continue — DRAFT will fall back to its existing per-PDF JSON inputs. The pulse still ships.

```bash
python3 scripts/pulse_driver.py progress "STEP_3_5_DONE"
```

## STEP 4 — Generate DRAFT (Stage 1)

Apply `DRAFT_USER` substitutions and `DRAFT_SYSTEM`. **If `/tmp/press_time_note.txt` exists (STEP 2.5), append its full content to the DRAFT input** — it is binding on how straddled data prints and stale live prices are framed. **If `/tmp/thin_corpus_note.txt` exists (STEP 2.2), append it too** — it is binding on theme count and attribution discipline when the corpus is unusually thin. **If `/tmp/adjudication.json` exists and its `themes` array is non-empty**, inject the adjudicated themes block as added structured input that the prose can use to ground its claims. **If it doesn't exist, or its `themes` array is empty** (e.g., adjudication was skipped due to missing `theme_map`, or every theme failed lint), skip the injection entirely and run DRAFT against the existing per-PDF JSON inputs only — the pulse still ships with no degradation in surface output, just without the structured adjudication grounding.

```
ADJUDICATED THEMES (use these consensus_view, facts_agreed, and falsifiable_predictions
to ground the prose; do not contradict them; do not invent stronger claims than the
evidence supports):

<contents of /tmp/adjudication.json's `themes` array, pretty-printed>
```

**Omnipulse or light day:** append this block, with the contents of
`/tmp/omnipulse_body.md` where marked, to the DRAFT input:

```
OMNIPULSE DAY. The INSIGHTS body is already written and appears below (on
an omnipulse day it is THE MAIN EVENT and BRIEFS, on a light day it is a
single note). Do not write themes of your own and do not edit these.
- Under `## 2. INSIGHTS & ALPHA` write exactly one line: <<OMNIPULSE_BODY>>
- Write `## 1. RECAP` and `## 3. WHAT TO WATCH` as usual. Do not repeat
  the supplied themes' analysis there.
- Write `## _LEANS` from trades a named desk explicitly calls in the
  supplied themes (the first theme is THE MAIN EVENT; its desk call, if
  any, comes first). If the supplied themes call no trade, use desk
  calls from the research as on any other day.
- LIGHT DAY (the supplied body below is a single note, no themes): write
  the H1 from RECAP's tape as on a classic day. Write `## _LEANS` from
  desk calls in the research. Do not write themes of your own.

SUPPLIED THEMES:
<contents of /tmp/omnipulse_body.md>
```

The driver splices the body in at STEP 4.5 whatever DRAFT wrote there.

Save to `/tmp/draft.md` via Python.

```bash
python3 scripts/pulse_driver.py progress "STEP_4_DONE"
```

## STEP 4.5 — Structural validate DRAFT (deterministic check, mandatory)

Run `scripts/pulse_draft_validate.py` against `/tmp/draft.md` + `/tmp/ctx.json`. The validator checks for seven classes of structural violation that the DRAFT prompt is supposed to prevent but historically hasn't reliably honored:

- **HARD `duplicate-sibling-sections`**: cap-blocked sibling theme pair shipped as two separate INSIGHTS sections instead of folded into one. The 2026-05-29 pulse shipped this; the 2026-06-01 fix held but the fold instruction is advisory at the prompt level — this is the code-level enforcement.
- **HARD `contrarian-buried-in-appendix`**: a `contrarian_to_lead` theme exists in theme_map but wasn't given its own INSIGHTS section or WATCH bullet. The 2026-06-01 corpus had 5 contrarian titles all folded into the AI bear-case appendix; the contrarian detector ships them as a distinct category but DRAFT can still bury them.
- **HARD `main-event-lean-missing`**: the MAIN EVENT (lead `###` theme) proposes a trade whose instruments are absent from the `## _LEANS` block, so the board (built mechanically from _LEANS) silently drops the pulse's headline call. The 2026-06-26 pulse shipped a lead "Long $RSP/$IWM, $GLD" rotation that never reached the TRADE BOARD because _LEANS listed only the briefs' trades.
- **HARD `leans-block-missing`**: no usable `## _LEANS` block (absent or zero lean lines). The board is built ONLY from this block — the prose-scrape fallback was removed 2026-06-30 after it shipped truncated / wrong-ticker rationales ("Long $TLT — Until then the bias is") — so without the block the board is empty. Emit `## _LEANS` with one line per trade, MAIN EVENT first.
- **SOFT `underweighted-all-dropped`**: zero underweighted_candidate themes appear anywhere in the pulse.
- **SOFT `stance-split-no-named-debate`**: theme with ≥2 support AND ≥2 skeptical didn't name Bank-A-vs-Bank-B in its section.
- **SOFT `numeric-scope-drift`**: an INSIGHTS figure (e.g. `119%`) is attached to a subject the source never used for that number — a segment stat re-scoped to a broader subject (a memory figure called "industry sales"). The number is real and present in the corpus, so it's not a fabrication; only its scope drifted. Fuzzy semantic check, so it's soft: it can false-positive on a legitimately-grounded figure that the source really did scope broadly, which is why it never blocks. See the Exit 4 handling — flagged figures get re-verified in the EDIT pass, not silently shipped.

```bash
python3 scripts/pulse_driver.py gate draft_validate 2>&1 | tee -a /tmp/routine.log
```

The driver runs the validator itself, applies the exit-code decision
table below, tracks the max-2 re-roll budget, and prints a literal
`DECISION:` token. Act on the TOKEN, not on your reading of the prose:

- **`DECISION: REROLL_DRAFT`** — re-dispatch DRAFT with the contents of
  `/tmp/draft_reroll_feedback.txt` (written by the driver) appended to
  the DRAFT prompt. Then run `gate draft_validate` again.
- **`DECISION: CONTINUE`** — proceed to STEP 5. If the driver wrote
  `/tmp/edit_verify_items.txt` (exit-4 numeric-scope-drift carry),
  append its contents to the EDIT prompt in STEP 5b.

Background on what the validator checks and why (the decision itself is
the driver's now):

- **Exit 0** — clean. Proceed to STEP 5.
- **Exit 3** — HARD violations. Re-dispatch DRAFT with the violations surfaced as fix-this feedback. Read the violation messages from `/tmp/draft_validation.json` and append them to the DRAFT prompt as:

  ```
  STRUCTURAL-VIOLATIONS — your previous DRAFT failed validation. Each violation
  describes what you need to change:

  - [duplicate-sibling-sections] Theme 'X' and its cap-blocked sibling 'Y'
    shipped as separate sections. Fold them into ONE section.
  - [contrarian-buried-in-appendix] Contrarian theme 'consensus-contrarian'
    is not given its own section. Promote it to a dedicated INSIGHTS slot.
    Sample titles: Nobody Wants NVDA / Sell in May / What To Buy If Not AI.

  Re-roll the DRAFT addressing these violations and rerun validation.
  ```

  Maximum 2 re-rolls. If validation still fails after the second re-roll, log a WARNING and proceed to STEP 5 with the residual violations recorded in the QC artifact. Don't loop forever — the pulse must ship even if DRAFT can't get structural compliance perfect.

- **Exit 4** — SOFT violations only. Log them and proceed to STEP 5. Soft violations land in the QC review as advisory items but don't block the publish. **One exception in how they're carried:** if any violation is `numeric-scope-drift`, copy its `figure` + `source_subject` into the EDIT pass (STEP 5b) as a verify-this item — "Confirm `<figure>` is scoped the way the source scopes it (source subject: `<source_subject>`). If the source really did attach it to a broader subject, leave it; if the draft widened a narrow segment stat, re-scope the sentence to the source's subject or drop the number." This keeps a fuzzy semantic flag from either silently shipping a real drift OR hard-blocking on a false positive — the EDIT sub-agent adjudicates it with the source in hand. (A misread here is cheap to fix and expensive to ship: the 2026-07-07 `119%` figure looked like a drift on a truncated read but the source genuinely said "semiconductor industry sales growth accelerated to +119%", so the correct action was to leave it. Verify against the FULL source sentence, not a snippet.)

- **Exit 1 or 2** — validator error (missing file, bad ctx.json). Log and proceed to STEP 5 with no violations recorded.

```bash
python3 scripts/pulse_driver.py progress "STEP_4_5_VALIDATE_DONE"
```

## STEP 5 — Stitch + Edit (Stage 2, two sub-passes)

The post-DRAFT pass is split into a deterministic STITCH (Python, no LLM) followed by a judgment-based EDIT dispatched as a separate sub-agent for fresh-eyes review. Splitting these forces each pass to do one job well: STITCH cannot accidentally drop a theme; EDIT cannot accidentally miss a foreign cashtag.

### Step 5a — STITCH (mechanical fixes, no LLM)

```bash
python3 scripts/pulse_stitch.py /tmp/draft.md /tmp/stitched.md
python3 scripts/pulse_driver.py progress "STEP_5A_STITCH_DONE"
```

Foreign cashtag scrub (`$TSCO` → "Tesco", `$CNA` → "Centrica", etc.) and ETF normalization (`$SPX` → `$SPY`, `$NDX` → `$QQQ`, `$RUT` → `$IWM`). Single source of truth: `scripts/pulse_stitch.py` constants. The script prints what it changed; review the log briefly to confirm nothing surprising got rewritten.

### Step 5b — EDIT (judgment-based, dispatched as a single sub-agent)

EDIT runs in a fresh `general-purpose` Agent session — NOT in the orchestrator's accumulated context. The sub-agent has no DRAFT history, no adjudication memory, just the stitched pulse + live data. That fresh-eyes property is the entire reason for the dispatch: an in-context AUDIT re-reads its own work; an out-of-context EDIT actually reviews.

Build the sub-agent prompt by combining `AUDIT_SYSTEM` + `AUDIT_USER` (with substitutions) from `ai_analysis/prompts.py`. Substitute `{draft_markdown}` with the contents of `/tmp/stitched.md` (post-STITCH, NOT the raw `/tmp/draft.md`). All other substitutions (`{today}`, `{now}`, `{session_status}`, `{market_snapshot}`, `{news_snapshot}`, `{earnings_calendar}`, `{economic_calendar}`, `{prev_consensus_block}`) come from `/tmp/ctx.json`. `{prev_consensus_block}` is the CONSENSUS LEDGER — earnings consensus figures the previous pulse published; the RECAP rewrite must settle these as beat/miss when the name reports and must never claim "no consensus" for a listed name (the `consensus-amnesia` hard validator enforces this at STEP 5.75).

Also substitute `{adjudicated_themes_list}` with a human-readable list of every validated theme from `/tmp/adjudication.json`. Format: one bullet per theme, including the canonical name and bank count. This is what powers the AUDIT prompt's DROPPED-THEME AUDIT (anti-DRAFT-compression) section — without this substitution, EDIT can't audit dropped themes.

```python
# Build the adjudicated_themes_list substitution from /tmp/adjudication.json.
# Format: one bullet per validated theme with name + bank count, so EDIT can
# walk the list and check each present in the draft.
adj_themes_list_text = ""
try:
    adj_file = json.load(open('/tmp/adjudication.json'))
    validated = adj_file.get('themes', []) or []
    if validated:
        lines = []
        for t in validated:
            theme_name = t.get('theme', '(unnamed)')
            sc = t.get('stance_counts', {}) or {}
            total_banks = (sc.get('supportive', 0) + sc.get('skeptical', 0) + sc.get('neutral', 0))
            lines.append(f"- **{theme_name}** ({total_banks} banks: {sc.get('supportive',0)} supportive, {sc.get('skeptical',0)} skeptical, {sc.get('neutral',0)} neutral)")
        adj_themes_list_text = "\n".join(lines)
    else:
        adj_themes_list_text = "(none — adjudication produced no validated themes this run)"
except (FileNotFoundError, json.JSONDecodeError):
    adj_themes_list_text = "(adjudication file unavailable — DROPPED-THEME AUDIT can't run this fire)"
```

Save the assembled prompt (SYSTEM + USER concatenated) to `/tmp/agent_io/edit-prompt.txt` BEFORE dispatching, so the QC review can verify substitutions resolved correctly:

```bash
mkdir -p /tmp/agent_io
# (write the assembled prompt to /tmp/agent_io/edit-prompt.txt via Python)
```

**Omnipulse day:** add to the EDIT prompt: "`## 2. INSIGHTS & ALPHA` is
locked and will be restored verbatim after you return; edit RECAP and WHAT
TO WATCH only." The STEP 5.5 lint gate restores the body before linting.

Dispatch ONE Agent call with the assembled prompt. The sub-agent applies the full AUDIT pipeline (RECAP rebuild, Pass A cull, Pass A.5 density, Pass B close, voice scrub) and returns the revised markdown. Save the response to `/tmp/final.md`.

Do not pass any tools to the sub-agent — it doesn't need file access; the prompt is fully self-contained.

```bash
python3 scripts/pulse_driver.py progress "STEP_5B_EDIT_DONE"
```

## STEP 5.5 — Lint final markdown (deterministic regex scan)

Mechanical check before commit. Single source of truth: `ai_analysis/voice_rules.py` defines the banned-phrase / banned-punctuation / source-prefix lists; both the AUDIT prompt and this linter import from there. Updating a banned pattern in voice_rules.py propagates to both — no drift.

The repo is already cloned in the routine sandbox via `session_context.sources`, so `scripts/pulse_lint.py` runs directly with `python3` and resolves its `from ai_analysis.voice_rules import ...` against the cloned tree.

```bash
python3 scripts/pulse_driver.py gate lint 2>&1 | tee -a /tmp/routine.log
python3 scripts/pulse_driver.py progress "STEP_5_5_LINT_DONE"
```

The driver runs the linter, reads the `.decision` sidecar (the SINGLE
authority on hard vs soft), and prints the literal token:

- **`DECISION: SKIP_SCRUB`** — skip STEP 5.7 entirely. Do NOT dispatch
  SCRUB. Proceed to the end-of-5.7 progress event, then STEP 5.75.
- **`DECISION: DISPATCH_SCRUB`** — continue to Step 5.7.2.

The script prints a human-readable summary inline (issue count, breakdown by kind, first 20 examples with line + snippet). Full structured issues are written to `/tmp/lint_report.json` for STEP 6 to commit alongside the pulse.

## STEP 5.7 — Voice scrub (sub-agent dispatch, lint-driven)

If STEP 5.5's lint decided SCRUB is needed (per the `.decision` sidecar pulse_lint writes — the SINGLE authority on hard vs soft), dispatch a SCRUB sub-agent whose ONLY job is to rewrite the flagged sentences. SCRUB does not add or remove themes, change facts, or restructure paragraphs — it walks the hard-issue report and rewrites the specific flagged sentences in place.

This is the layer that closes the voice-enforcement gap: the EDIT sub-agent handles editorial judgment but doesn't reliably iterate over every sentence to enforce voice rules; SCRUB has no other concerns competing for attention and is driven by structured lint output rather than self-supervision.

### Step 5.7.1 — Decide whether to dispatch (BINDING GATE)

Read the decision sidecar `/tmp/lint_report.json.decision` — pulse_lint's own hard/soft classification. Do NOT re-derive the classification here: the old inline filter (which treated only the top-3-coverage kind as soft) disagreed with pulse_lint's five SOFT_ISSUE_KINDS (`jargon-bare`, `top-3-theme-missing`, `discovered-theme-missing`, `slot-stat-overlap`, `slot-lean-overlap`) and dispatched SCRUB on soft-only lint — including slot overlaps SCRUB structurally cannot fix, reproducing the 2026-05-29 cosmetic-regression class. Also filter the report SCRUB will consume down to hard issues:

```bash
python3 scripts/pulse_driver.py step scrub_decision 2>&1 | tee -a /tmp/routine.log
```

**HARD GATE — read the output literally:**

- If the output ends with `SCRUB_DECISION: skip`, you MUST skip STEP 5.7 entirely. Do NOT dispatch the SCRUB sub-agent. Do NOT run STEP 5.7.2 or 5.7.3. Proceed directly to the end-of-STEP-5.7 progress event and then STEP 6. Dispatching SCRUB when there are zero hard lint issues wastes a sub-agent call and produces net-zero quality delta — the 2026-05-14T20-01-08Z test fire did exactly this (SCRUB ran on 0 issues, returned ~70 chars of cosmetic edits). Don't repeat.

- If the output ends with `SCRUB_DECISION: dispatch`, continue to 5.7.2.

This gate is intentionally redundant with the bash output AND a `/tmp/scrub_decision.txt` file because earlier runs interpreted the prose "If hard issues == 0, SKIP" as advisory rather than mandatory. Read the literal token; do not infer.

### Step 5.7.2 — Dispatch SCRUB sub-agent

**BEFORE invoking the SCRUB sub-agent**, save the current `/tmp/final.md` (which is the EDIT output, the artifact SCRUB is about to receive) to `/tmp/pre_scrub_final.md`. This preserves the pre-SCRUB state so the QC review at STEP 7 can diff "what SCRUB received" vs "what SCRUB returned" — without that copy, the EDIT output is lost the moment SCRUB overwrites `/tmp/final.md`.

```bash
cp /tmp/final.md /tmp/pre_scrub_final.md
```

Also save the SCRUB sub-agent's full prompt to `/tmp/agent_io/scrub-prompt.txt` (mkdir -p the dir first) so the QC review can verify the prompt was constructed correctly. Pre-SCRUB final.md and the SCRUB prompt together give QC complete handoff visibility.

```bash
mkdir -p /tmp/agent_io
```

Build the SCRUB prompt by combining `SCRUB_SYSTEM` + `SCRUB_USER` (with substitutions) from `ai_analysis/prompts.py`. Substitutions into `SCRUB_USER`:

- `{issue_count}` ← number of hard issues (computed in 5.7.1)
- `{lint_report_json}` ← contents of `/tmp/lint_hard.json` (hard issues only, filtered in 5.7.1 using the sidecar's soft_kinds — the full report inflated `{issue_count}` with soft warnings and defeated SCRUB's no-op gate)
- `{pulse_markdown}` ← contents of `/tmp/final.md`

Save the assembled prompt (SYSTEM + USER concatenated) to `/tmp/agent_io/scrub-prompt.txt` BEFORE dispatching.

Dispatch ONE `general-purpose` Agent with the assembled prompt. The sub-agent runs in fresh context (no DRAFT/EDIT history), sees only the pulse markdown + the structured lint report, and returns the rewritten markdown.

Save the sub-agent's response to `/tmp/scrubbed.md` first (so we keep a copy of the SCRUB output for forensics), then overwrite `/tmp/final.md` with the same content (so STEP 6's commit picks up the scrubbed version).

### Step 5.7.3 — Post-hoc skip enforcement + re-lint

**FIRST: deterministic post-hoc skip enforcement.** The SCRUB_DECISION gate in 5.7.1 has been ignored on at least three runs (2026-06-02 / 2026-06-03 / 2026-06-04 QC reviews all flagged a SCRUB run on 0-lint input producing cosmetic delta). Belt-and-suspenders: if the decision was `skip` but `/tmp/final.md` no longer matches the EDIT output (i.e., SCRUB was dispatched against the gate), revert. This guarantees the skip is enforced regardless of whether the routine-runner honored the instruction.

```bash
if [[ "$(cat /tmp/scrub_decision.txt 2>/dev/null)" == "skip" ]] && [[ -f /tmp/pre_scrub_final.md ]]; then
    if ! cmp -s /tmp/final.md /tmp/pre_scrub_final.md; then
        echo "STEP 5.7.3: SCRUB was dispatched against SCRUB_DECISION=skip; reverting /tmp/final.md to pre-SCRUB state"
        cp /tmp/pre_scrub_final.md /tmp/final.md
    fi
fi
```

This is intentionally redundant with the 5.7.1 gate AND the 5.7.2 conditional dispatch — three layers of enforcement because each previous layer has been bypassed at least once.

Re-run the lint through the driver, which compares hard counts against the pre-SCRUB run, tracks the max-2 SCRUB budget, and prints the literal token:

```bash
python3 scripts/pulse_driver.py gate scrub_relint 2>&1 | tee -a /tmp/routine.log
```

- **`DECISION: REDISPATCH_SCRUB`** — SCRUB made progress but hard issues remain and budget allows one more pass. Dispatch ONE more SCRUB (same prompt, fresh UUID, with the new `/tmp/lint_report.json`), then run `gate scrub_relint` again.
- **`DECISION: CONTINUE`** — proceed to STEP 5.75 (either clean, or residuals ship with the lint report; the driver's detail line says which).

After SCRUB completes (or if SCRUB was skipped), commit a progress event:

```bash
python3 scripts/pulse_driver.py progress "STEP_5_7_SCRUB_DONE"
```

**Maximum 2 SCRUB iterations.** If lint still has hard issues after the second pass, commit the pulse with the residual lint report; don't block delivery on perfect voice compliance.

If validated SCRUB output is materially different from the EDIT output, that's good — the system is doing its job. If SCRUB returns nearly the same markdown, that's a sign the sub-agent didn't engage with the lint report; flag it in STEP 7's report so we can debug.

If lint reports issues, the SCRUB pass (above) is supposed to handle them automatically — manual rewriting of `/tmp/final.md` is no longer the workflow. The lint report is mechanical and trusted; SCRUB is the agent that acts on it.

## STEP 5.75 — Final structural re-validation (deterministic, mandatory)

STEP 4.5 validated the DRAFT — but EDIT (a full-document rewrite that injects live market data, the highest fact-risk operation in the pipeline) and SCRUB (a second full rewrite) both mutate the document AFTER that check, and until 2026-08-04 only the voice regexes re-ran on the result. Anything they introduced — a wrong weekday, an estimate shipped as the print, a deleted `## _LEANS` block, a dropped MAIN EVENT lean — shipped unchecked. This step closes that gap. It MUST run before STEP 5.8 (the strip removes `## _LEANS`, which the validator's leans checks need).

```bash
python3 scripts/pulse_driver.py gate final_validate 2>&1 | tee -a /tmp/routine.log
```

The driver re-runs the validator on `/tmp/final.md`, computes the EDIT/SCRUB-introduced hard delta against the DRAFT run, deterministically restores a deleted `## _LEANS` block from `/tmp/draft.md` (an empty trade board is a silent product failure and needs no LLM to fix), writes `/tmp/final_new_hard.json`, and prints the literal token:

- **`DECISION: CONTINUE`** → proceed to STEP 5.8.
- **`DECISION: DISPATCH_FIXUP`** → dispatch ONE FIXUP sub-agent (same contract as SCRUB: rewrite ONLY the flagged lines, change nothing else) with the violations from `/tmp/final_fixup_violations.json`, then run `python3 scripts/pulse_driver.py gate final_validate --recheck` ONCE. The recheck prints `CONTINUE` either way (clean, or residuals recorded for QC) — but it MUST run: the commit preflight refuses if FIXUP was dispatched and the recheck never happened.
- Violations the DRAFT run already carried (waived at 4.5 after its re-roll budget) do not re-block here — this gate exists to catch what EDIT/SCRUB *introduced*.

```bash
python3 scripts/pulse_driver.py progress "STEP_5_75_FINAL_VALIDATE_DONE"
```

## STEP 5.8 — Strip internal-notes sections (mechanical, mandatory)

EDIT and DRAFT prompts emit `## _DRAFT NOTES` and `## _EDIT NOTES` sections containing editorial-decision metadata. These are useful for the QC reviewer in STEP 7 to see editorial intent — but they MUST be removed before the pulse ships. They were leaking through to publish because no routine step actually stripped them.

This step is mechanical: a regex-based scan that removes any H2 header beginning with `## _` and its body up to the next non-internal H2 (or EOF). Idempotent — safe to run multiple times.

```bash
python3 scripts/pulse_driver.py gate strip 2>&1 | tee -a /tmp/routine.log
```

(The driver runs `scripts/pulse_strip_internal_notes.py` and then verifies no `## _` header other than `## _LEANS` survived.)

The script prints either `stripped N chars from /tmp/final.md` or `no internal-notes sections found in /tmp/final.md`. The latter is fine — the EDIT/DRAFT prompts may not have emitted notes on a clean run.

**Do not skip this step.** Even if your eyeball pass of `/tmp/final.md` shows no obvious internal blocks, run it. It's deterministic and cheap, and the consequence of skipping is the same failure mode that happened on 2026-05-15T13-11-32Z (published pulse shipped with a verbatim `## _EDIT NOTES (internal, strip before publish)` block at the bottom).

After the strip, the QC review can still see the editorial intent because EDIT/DRAFT NOTES are emitted to `/tmp/pre_scrub_final.md` and `/tmp/draft.md` respectively, which are committed to `pulse-output/pre-scrub/` and `pulse-output/drafts/` in STEP 6 — only the **archive** copy (the published pulse) gets the strip. QC artifacts retain the editorial trail.

Commit a progress event:

```bash
python3 scripts/pulse_driver.py progress "STEP_5_8_STRIP_DONE"
```

## STEP 5.85 — Adversarial pre-commit check (BLOCKING — redesign step 3)

A fresh sub-agent with NO drafting history checks `/tmp/final.md` against the day's research context. This is the accuracy gate the spec's §6 describes, scoped to the current pipeline: it catches unsupported figures, misattributions, invented calls, and fabricated events BEFORE Discord instead of documenting them after.

1. Dispatch ONE checker sub-agent with `ADVERSARIAL_SYSTEM` as its system prompt and `ADVERSARIAL_USER` as its user message (both in `/tmp/prompts/` from STEP 1), filling `{final_md}` with `/tmp/final.md` and `{context}` with the same research context block DRAFT received. The agent's entire output is strict JSON; write it VERBATIM to `/tmp/adversarial_verdict.json`.
2. Run the gate:

```bash
python3 scripts/pulse_driver.py gate adversarial 2>&1 | tee -a /tmp/routine.log
```

- **`DECISION: CONTINUE`** → proceed to STEP 6. Any soft findings are recorded for QC and change nothing here.
- **`DECISION: DISPATCH_SOFT_REPAIR`** → zero hard findings, soft findings present, repair budget untouched. THE SOFT RULE (owner call 2026-08-28): softs are applied when the hard-repair budget is untouched, recorded only otherwise. Dispatch ONE repair sub-agent (SCRUB contract) with `/tmp/adversarial_soft_items.json`, RE-DISPATCH the checker fresh, then run `gate adversarial --recheck`. The soft pass happens at most once per run; the recheck concludes with CONTINUE either way.

Severity is GATE-ASSIGNED from each finding's `kind` (the four contract kinds map hard, everything else soft); the checker no longer emits a severity and any it does emit is ignored. On 2026-08-28 the checker had marked two misattributions soft and they shipped — that vote is gone.
- **`DECISION: DISPATCH_REPAIR`** → dispatch ONE repair sub-agent (SCRUB contract: rewrite ONLY the lines quoted in `/tmp/adversarial_repair_items.json`, change nothing else, apply the `fix` field of each item), then RE-DISPATCH the checker fresh (step 1 again — a new agent, a new verdict file), then run `gate adversarial --recheck`. The recheck can dispatch a second repair (budget 2) or conclude.
- **`DECISION: CONTINUE_WITH_RESIDUAL`** → the repair budget is spent with hard findings remaining. OWNER CALL 2026-08-28 (option B): the pulse ships CLEAN — no reader-facing note. The driver wrote `/tmp/adversarial_residuals.json`; STEP 6 commits it and stamps `adversarial_residuals: N` into the frontmatter, and the bridge pages the owner on the ops-alert channel at post time. Proceed to STEP 6.
- **`DECISION: BLOCK`** → the verdict file is missing or unreadable. The checker was not dispatched, or emitted something other than the JSON contract. Fix that (re-dispatch, verify the file parses), then re-run the gate. There is no path to STEP 6 through a BLOCK — the preflight refuses an unfinished adversarial loop.

The checker's hard findings are quote-grounded: the gate verifies each quoted passage actually appears in `/tmp/final.md` and demotes any that don't to soft. A checker that hallucinates cannot block a commit or burn a repair round.

```bash
python3 scripts/pulse_driver.py progress "STEP_5_85_ADVERSARIAL_DONE"
```

## STEP 6 — Compose with frontmatter and commit BOTH files (PRODUCTION — ALL CHANNELS)

**MANDATORY PREFLIGHT — the commit choke point.** Before composing anything, run:

```bash
python3 scripts/pulse_driver.py preflight 2>&1 | tee -a /tmp/routine.log
```

- **`DECISION: PASS`** — proceed to compose below.
- **`DECISION: BLOCK`** — do NOT commit. The output names each problem (a gate that was never consulted, a FIXUP without its recheck, a SCRUB dispatch without its relint, a missing or leaking artifact). Fix exactly what it names — usually by running the named `gate` command — then re-run preflight. There is no legitimate path to STEP 6's commit while preflight says BLOCK; a BLOCK override is not a judgment call available to this routine.

**Then code builds the published file. You do not write it.**

```bash
python3 scripts/pulse_driver.py compose 2>&1 | tee -a /tmp/routine.log
```

- **compose `DECISION: PASS`** — `/tmp/final_with_frontmatter.md` now holds the frontmatter (pdf count, token estimates, `body_source`, the light-day reason, the residual count, the test channel when `/tmp/target_channels.txt` names one) and a `gate_seal` line. Do not edit that file and do not build it yourself. The bridge recomputes the seal over the file that reaches the branch: a pulse with no seal, or one whose text differs by a word from what compose wrote, fails the bridge's check and pages the owner.
- **compose `DECISION: BLOCK`** — it names the reason: the last preflight was not a PASS, or `/tmp/final.md` changed after the PASS. Run the gates the change needs, re-run preflight, then compose. Never write `/tmp/final_with_frontmatter.md` by hand to get past a BLOCK.

**Then code publishes it. You do not push anything yourself.**

```bash
python3 scripts/pulse_driver.py publish 2>&1 | tee -a /tmp/routine.log
```

- **`DECISION: PASS`** — one commit on `pulse-data` now holds the pulse at `pulse-output/pending/<ts>.md`, its adjudication, the driver trail, the step log and every artifact this fire produced. The bridge posts what lands in `pending/`. Note the commit sha in the output for STEP 8.
- **`DECISION: BLOCK`** — the output says why. `compose is ... not PASS` or `not the file compose wrote`: run preflight and compose again, then publish. `required file(s) missing`: produce that file, then publish. `the push failed`: run `publish` once more. If it says `the push failed` a second time, STOP and report the full text. Do not push the files any other way (see WRITES TO `pulse-data` at the top): the worker's backup pulse covers the day.

## STEP 7 — QC self-review (sub-agent dispatch)

After the pulse + adjudication + intermediate artifacts are committed in STEP 6, dispatch a QC sub-agent to review this run end-to-end and produce a structured critique. The critique is committed to `pulse-output/qc-reviews/<ts>.md` so a human reviewer can read it later and decide what to change for the next run.

This step is **non-blocking and must not be skipped on errors**. The pulse has already been committed and the bridge worker will post it to Discord regardless. If QC fails, log the failure and proceed to STEP 8 — never block delivery on a failed QC.

### Step 7.1 — Build QC inputs

```bash
python3 scripts/pulse_driver.py step qc_inputs 2>&1 | tee -a /tmp/routine.log
```

### Step 7.2 — Dispatch QC sub-agent

Build the QC prompt by combining `QC_SYSTEM` + `QC_USER` (with substitutions from `/tmp/qc_inputs.json`) from `ai_analysis/prompts.py`. Substitute every placeholder in `QC_USER`:

- `{timestamp}`
- `{theme_coverage}`
- `{discovery_audit_json}`
- `{n_validated}`, `{n_discarded}`, `{discard_reasons}`
- `{lint_summary_json}`
- `{handoffs_summary}` — sub-agent dispatch + I/O sizes
- `{draft_md}`, `{stitched_md}`, `{pre_scrub_md}`, `{final_md}` — pre_scrub_md equals final if SCRUB skipped
- `{open_reads_block}` — the open directional reads DRAFT saw, for grading the settlement rule
- `{prev_pulse_ts}`, `{prev_pulse_md}`, `{prev_qc_review}` — the previous scheduled pulse's final markdown + its QC review, for the day-over-day comparison section. Both default to a "(none)" placeholder string when there's no prior scheduled pulse (first run, or only test fires preceding) — the QC review then just notes the comparison is N/A.

Dispatch ONE `general-purpose` Agent with the assembled prompt. The sub-agent runs in fresh context — no DRAFT/EDIT/SCRUB history, just the artifacts the prompt provides. It returns the QC review markdown (no preamble, no JSON wrapper).

Save the sub-agent's response to `/tmp/qc_review.md`.

If the sub-agent errors out OR returns empty content, log a warning and proceed to STEP 7.3 (which will skip the commit cleanly). Do NOT retry — the pulse is already posted and a missing QC review is recoverable; a stuck QC retry blocking STEP 8 confirmation is not.

### Step 7.3 — Commit QC review

```bash
python3 scripts/pulse_driver.py commit qc 2>&1 | tee -a /tmp/routine.log
```

It pushes `/tmp/qc_review.md` to `pulse-output/qc-reviews/<ts>.md`. When the file is missing or empty it pushes a marker saying the reviewer returned nothing. Either way, go on to STEP 8. On `DECISION: BLOCK`, report the text and go on: the pulse is already published.

## STEP 8 — Confirm

Report:
- Pulse filename + the commit sha `publish` printed
- pdf_count and final word count
- Top 3 INSIGHT theme headers
- Adjudication summary: `<N> validated, <N> discarded` (and the discard reasons if any — those are signals worth surfacing)
- QC review filename + the commit sha `commit qc` printed (or "QC review not written" with the BLOCK text)
- Any command that said BLOCK or FAILED during the fire, with its text

## Critical rules

- Synthesis happens in YOUR reasoning. No external LLM calls except the parallel adjudication sub-agents in Step 3.5.2, which use the `Agent` tool.
- Use Python for ALL file I/O.
- Follow ALL the rules above.
- If any step fails, report what failed and stop. `publish` at the end is the gate — don't publish a pulse you weren't able to fully verify.
- Every write to the repository is one of the four driver commands in WRITES TO `pulse-data`. Nothing else.
