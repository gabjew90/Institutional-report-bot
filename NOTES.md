# NOTES.md

Findings that need an owner decision. Nothing here has been applied.

---

## STANDING RULE 1 — diff the config before believing the finding

> **A measurement that implicates the thing you are studying is more
> likely a config artifact than a discovery. Diff the config against
> production BEFORE writing the finding down.**

This is the project's first standing rule because it has been paid for
four times. Every case had the same shape: the harness resolved a
different configuration than the deployed worker, nothing in the output
said so, and the resulting number looked like a discovery about the
prompt.

### Where the Gemini money actually goes (Aug 2026, SKU-level)

$46.31/month, and the shape matters more than the number:

- **$31.47 (68%) — gemini-3.1-flash-lite, declining.** PDF ingestion
  (37.3M input tokens recorded in `pdf_analyses`) plus the trade
  classifier. Steady, and shrinking as PDF volume falls.
- **$13.47 (29%) — gemini-3.5-flash-lite, growing 166%.** The `/ask`
  path and profile refresh. This is the whole month-over-month increase.
- **$1.03 — embeddings.** Flat.
- **$0.00 — grounding.** 686 free search queries.

**The clearest waste, though it is not the largest line:** the trade
classifier runs on every message with any text — the only gate is that
the string is non-empty ([analyst_log/ocr.py](analyst_log/ocr.py)). In
August that was **42,514 Gemini calls producing 41,628 rows marked
`is_trade=0`** against **936 real trades**: a 97.8% miss rate, on
captions like "theres a giant onion" and "im not free till sunday".
Roughly 20M input tokens (~$5) to find 936 trades, and 41.6k junk rows
in a table `query_data` reads and whose tool docs already warn it is
wins-biased.

A regex pre-filter (cashtag, strike notation, calls/puts/entry/filled
vocabulary, a date, or a decimal) keeps 3,388 of August's 46,060
messages — **93% fewer calls**, with all 936 real trades inside the
retained 7%. Worth doing for the data quality regardless of the money.

The bigger *cost* lever is the 3.5 side: profile refresh runs 4x/day
(03/09/15/21) over all channels with `profile_sample_size=500`. Nobody
has measured its token draw. That is the number to get before touching
anything else.

### The nine divergences

| # | divergence | what it did |
|---|---|---|
| 1 | `ASK_GEMINI_MODEL` unset locally, resolution fell through to `GEMINI_MODEL` | two baselines measured `gemini-3.1-flash-lite-preview`, a model production never runs |
| 2 | local `GEMINI_MODEL` pinned to a `-preview` alias | the alias moved server-side between runs and read as a prompt regression |
| 3 | `SLEEPER_LEAGUE_ID` unset locally | `lookup_fantasy_league` was never declared, so fixture 27 asserted a tool absent from the request and could not pass for any prompt |
| 4 | `max_output_tokens` 1200 vs production 5000; `temperature` 0.2 vs 0.3 | produced the "empty answer" failures and inflated a 32/39 that was never comparable |
| 5 | suite fingerprint computed over the `--only` subset | made every partial run a false mismatch — a bug in the guard built to catch divergences |
| 6 | `thinking_budget` 0 vs production 2000 | suppressed tool use, which became the withdrawn grounding-cost finding below |
| 8 | no repetition retry-then-strip rung | fixtures 24/01 scored raw output at a stage where production strips; `01` now passes 3/3 with `guard=stripped` |
| 9 | **local Python 3.10 vs container Python 3.12** | a mid-pattern `(?i)` warned locally and raised `re.error` in the container, crash-looping the live bot for 7 minutes. Divergences 1-8 are about what gets SENT; this one is what the code RUNS ON |
| 7 | no round-cap final-answer rung | "empty answer after N tool calls" was recorded in this file for weeks as an unavoidable harness limitation; it was a production rung the harness lacked |

### The four findings they produced or retracted

1. **Finding 6, "the prompt suppresses web grounding" — RETRACTED.**
   0/3 grounded with the prompt, 3/3 without, on the same tool config.
   The arms shared an unexamined constant: both ran 3.1-preview. On
   production's 3.5-flash-lite the same four fixtures ground 3/3 WITH
   the prompt. Cause was divergence 2, not the prompt.

2. **"Pass rate regressed 32/39 → 31/39" — RETRACTED.**
   The 32/39 was measured at 1200/0.2. Nothing got worse; the earlier
   number described a system nobody deploys. Cause was divergence 4.

3. **"The TOOLS migration costs grounding" — WITHDRAWN.**
   Fixture `19-no-fabricated-lyrics` grounded 8/8 pre-migration and 4/8
   post, reproduced on the pinned production model, and was recorded as
   a measured cost of trading prompt weight for tool-selection noise.
   It was measured with **no thinking budget** while production sets
   2000. With that matched, `19` goes **0/3 → 3/3** and suite grounding
   goes **11/13 → 14/14**. There is no grounding cost to the
   declarations migration. Cause was divergence 6.

4. **"Empty answer after N tool calls is a harness limitation" —
   RETRACTED.** Treated as inconclusive-by-nature and used to excuse
   failures on `08`, `21`, `22a`, `23`. It was divergence 7. With the
   rung added, all of them pass.

5. **"The August Gemini cost is the harness / it's grounding quota" —
   RETRACTED, both halves, by SKU-level billing data.**

   Asserted from request counts and from the CLAUDE.md note that
   grounded prompts bill at ~$14/1000 past a free tier. Neither claim
   survived the actual invoice:

   | SKU | tokens | cost | vs prev |
   |---|---|---|---|
   | 3.1-flash-lite input text | 91.9M | **$22.97** | -12% |
   | 3.5-flash-lite input text | 32.1M | **$9.62** | +166% |
   | 3.1-flash-lite output text | 4.7M | **$7.00** | -10% |
   | 3.5-flash-lite output text | 1.2M | **$2.98** | +131% |
   | 3.1-flash-lite input image | 5.3M | $1.32 | +17% |
   | gemini-embedding-001 | 6.9M | $1.03 | +2% |
   | 3.5-flash-lite CACHED input | 29.2M | $0.87 | +691% |
   | **search query gemini 3 — FREE** | **686** | **$0.00** | 0% |

   **Grounding cost $0.00.** 686 search queries all month, billed free.
   The grounding-quota theory was wrong, and the grounding-skip built on
   it would have saved nothing — it was a config divergence bought for
   zero dollars. Removed by owner call before it was ever measured, which
   was the right instinct for the right reason.

   **The total is not the harness.** The 3.1 family is **$31.47 (68%)**
   and it is DECLINING (-12% / -10%): that is PDF ingestion plus the
   trade classifier, flat since long before any harness run, matching
   the level ~$1.80/day line from Aug 1.

   **The month-over-month INCREASE is the 3.5 family**, +$8.45, offset by
   3.1 falling -$3.80, netting the reported +$4.86. Everything on 3.5 is
   the `/ask` path and profile refresh — and the harness runs that exact
   path on that exact model, ~1,006 turns this week. So the original
   claim was wrong about the bill and partly right about the delta. State
   deltas and totals separately; they have different causes.

Only ONE finding in this class survived contact with a matched config:
the [rule-2 exception](#measured-exception-to-claudemd-rule-2), where
anti-fabrication rules moved into tool schemas measurably weakened.

**What makes the next one cheap:** `config_guard()` asserts 9 keys
against `PRODUCTION_CONFIG` and exits before the first API call;
`config_fingerprint` is recorded in every baseline so a mismatched
comparison is refused; and `ALLOWED_CONFIG_DIFFS` requires a written,
printed reason for any difference that is deliberate.

---

## STANDING RULE 2 — a fix validated only on what motivated it is unvalidated

> **A fix tested only against the fixtures that prompted it has not been
> tested. Validation runs the full suite.**

Two wrong results this week came from exactly this, one of them twice in
a day:

1. **The fixture self-test.** Each fixture's assertions were checked
   against a good and a bad answer *written by the same author who wrote
   the assertions*. It proved each assertion separates those two
   answers, and nothing more. It was recorded at the time as a floor
   rather than a certificate, which was correct — but the same shape
   then reappeared without that caution.

2. **The round-cap rung.** Added to fix "empty answer after N tool
   calls", tested on fixtures `08` and `27`, both went 3/3, declared
   fixed. The next full 42-fixture run still had **four** empty-answer
   failures. The rung resent `contents` unchanged; production appends an
   `[ANSWER NOW]` turn telling the model its tool budget is spent.
   Without it the model simply requests another tool and returns no
   text — which only shows up on fixtures whose tool chains differ from
   the two it was tuned against.

The mechanism is the same both times: a fix derived from N cases and
tested on those same N cases is a tautology. The cases that would falsify
it are, by construction, the ones nobody looked at.

**Consequence.** A change to anything that touches how a turn terminates,
what is declared, or what is sent — the ladder, the tool list, the
generation config, the round loop — is validated by a full `--repeat 3`
run and nothing less. Spot-checking the motivating fixtures is a smoke
test to see whether it is worth running the suite at all, never evidence
that it worked.

Corollary, learned the same day: **do not certify a divergence as
harmless.** The grounding-skip experiment was reverted rather than
measured, because "we measured it and it was fine" is how "empty answers
are a harness limitation" survived for weeks.

---

## STANDING RULE 4 — a green suite measures the assertions, nothing else

> **Absence of a failing test is not absence of a problem. A pass rate
> reports what the fixtures assert and is silent on everything else.**

Every case below was green at the time:

| what was green | what was actually true |
|---|---|
| "empty answer after N tool calls" logged as a harness limitation for weeks | production has a round-cap rung the harness lacked; four failures were artifacts |
| fixture 27 failing "because the router can't reach the tool" | `lookup_fantasy_league` was never REGISTERED locally — the fixture asserted a tool absent from the request |
| two baselines, 82% and 92% | measured on a model production never runs |
| class 3 shipped at 41/42, best suite result yet | it was stripping `$3 parking receipts`, a BTC holdings count, revenue and open interest out of correct answers |
| class 1 shipped and deployed | it was stripping **the refusal its own rule prescribes** — "I only have the current snapshot" flagged on the word `snapshot` |
| fixture `07a` recorded a PASS | the answer said "open interest down 10.7% **over the past 5 days**" — a textbook violation of 07a's own rule. Its regex was markdown-blind, so the fixture certified its own violation as correct |

The last two are the sharpest: in both, the suite went UP while the
validator deleted correct content. The fixtures did not assert the
deleted sentences, so nothing turned red.

**What this buys.** A pass rate answers "did the things I thought to
check still work". It cannot answer "is this change harming things I did
not think to check". That second question needs a different instrument —
here, `scripts/validator_sweep.py` over the recorded corpus, plus
negative fixtures that assert what the validator must LEAVE ALONE.

---

## STANDING RULE 3 — an erroring gate is a failed gate

> **A check that raises instead of returning a verdict has FAILED. It is
> never "inconclusive", never skipped, never a pass.**

Violated twice on 2026-08-26, hours apart:

- The deprecation guard written to prevent the outage shipped with a
  literal newline inside a string, so `smoke_ask_prompt_diet.py` could
  not parse and the gate could not run at all. A gate that cannot run
  guards nothing, and its silence is indistinguishable from success.
- `DeprecationWarning: Flags not at the start of the expression` printed
  in harness output for hours before the outage — the signal that
  predicted it exactly — and was read past on every run.

Enforced in `scripts/preflight_push.py`: every check is wrapped and an
exception inside one is recorded as a FAILURE naming it, while
`check_gates_are_runnable` asserts the diet smoke renders a verdict
rather than a traceback.

---

## DETERMINISTIC FIRST — the strongest evidence in the project

A 788-char prompt block that quoted the violating sentence almost
verbatim caught **none** of the seven violations it was written to
prevent. Three regexes caught **all seven**, with zero false positives.

| enforcement | caught | false positives |
|---|---|---|
| NEVER META-NARRATE, 788 chars of prose | **0 / 7** | — |
| `check_meta_plumbing`, three detectors | **7 / 7** | **0** |

Both columns are measured on the same set: every `07b` answer recorded
across every run, each produced while the full prompt block was in
force. The block did not merely fail to help — it named the exact shape
never to repeat, and the model reproduced that shape while reading it.

This is the evidence base for CLAUDE.md rule 1. When a rule is
checkable, prose is not enforcement; it is a description of the
enforcement someone still has to write.

---

## SESSION TEMPLATE — moving one rule class from prompt to code

Required steps, in order. **Step 3 is not optional** — it was missing
from the Session 5 spec, which is how one class briefly ended up
enforced more weakly than before it started: the prose was deleted while
`validate()` was still an unwired module.

1. **Build the detector** in `scripts/ask_response_validate.py` as a
   `check_<class>()` returning `Violation`s. Add it to `_CHECKS`.
2. **Prove it on recorded answers** — every logged violation of that
   class from the baseline JSONs, plus the correct answers that must NOT
   fire. Extend `_BAD` / `_GOOD` so `--self-test` covers both directions.
2b. **SWEEP FOR FALSE POSITIVES** — `python scripts/validator_sweep.py
   --rule <class>`. Report BOTH numbers: catch rate against the class's
   fixtures, and false-positive rate against the recorded corpus. **No
   prompt prose is deleted until false positives are ZERO.**

   This step exists because class 3 passed every fixture, raised the
   suite to 41/42, and was silently stripping correct sentences the
   whole time. The reference process is its 17 -> 5 -> 2 -> 0:

   | cut | flags | what the sweep exposed |
   |---|---|---|
   | first | 17 | `$3` parking receipts, a BTC holdings count, revenue, open interest |
   | +price cue, exclusions | 5 | quantities still read as levels |
   | +unit exclusion | 2 | markdown `**818,000**` broke the unit match |
   | +markdown tolerance | **0** | one flag left, a genuine catch |

   A flag on an answer the fixture ACCEPTED is the signal. When such a
   flag is genuinely a violation the fixture does not assert, add it to
   `REVIEWED_TRUE_POSITIVES` with the reason — never to silence a flag
   nobody read.

3. **WIRE IT INTO THE SEND PATH** in `bot.py` via
   `resolve_violations()`. Never write a second copy of the ladder — one
   decision function, or production and the harness drift.
4. **Only then delete the prompt prose**, leaving at most one line
   naming the behavior. Repoint the diet smoke's concept anchor at it.
5. **Gate it** — the validator's `--self-test` is already a smoke check,
   so a new class inherits it.
6. **Measure** — the class's fixture at `--repeat 3`, then the FULL
   suite against the current baseline (STANDING RULE 2). Report chars
   removed.
7. **RUN THE PUSH GATE.** `python scripts/preflight_push.py` must exit 0
   before ANY push to the deploy branch. Required, not advisory: a push
   auto-redeploys the live bot, and one took the worker down for seven
   minutes on 2026-08-26. No override flag by design.

Steps 1-3 are additive and safe to land alone; step 4 is the only
destructive one and must never precede step 3. Step 7 gates the push
regardless of which steps ran.

---

### Class 1 production impact: measured, not estimated

**Zero answers affected.**

The meta-plumbing validator was live in production with 17 known false
positives for roughly four and a half hours — wired at 07:54 PDT
(`200c328b`), fixed at 13:23 PDT (`67aabf1b`). During that window
production served **15 `/ask` turns** (12:32–19:55 UTC).

The published ask-log records the guard list on every turn, so this is
countable rather than inferable. Every one of the 15 reads
`guards: —` except 13:41:04, which reads `guards: repetition` — the
pre-existing detector, not this validator. **No turn shows `validate:`
or `validate-strip`.** The validator never fired on a real answer.

Why: all 15 turns routed `LOCAL/BANTER`. The FP-prone vocabulary
(`snapshot`, `feed`, `index`) lives in options and data questions, and
none were asked in that window. The exposure was real; the harm was
zero, by luck of traffic mix rather than by design.

Stated separately from the 17 -> 0 number on purpose. "17 false
positives found and fixed" describes the DETECTOR. "0 answers affected"
describes the BLAST RADIUS. Conflating them would have let a fix report
sound like a damage report.

**Worth keeping:** `ask-logs/YYYY-MM-DD.md` on the `pulse-data` branch
carries `guards:` per turn, which makes "did a guard mangle a real
answer" an answerable question after the fact. That is the only
production-side instrument in this system that can answer it.

### Class 2 is well-scoped, not broken — and unvalidated in production

The sweep reported **0 true positives and 0 false positives** across 591
answers. That is ambiguous on its face: a detector that never fires is
either well-scoped or dead, and the sweep cannot tell you which.

Synthetic proof it fires:

| answer | tools called | verdict |
|---|---|---|
| "CPI came in at 3.1% headline, hotter than the 2.9% consensus" | none | **FIRES** |
| "core PCE printed 2.6% year over year" | none | **FIRES** |
| "CPI ran 3.1%" | `lookup_market_price`, `search_chat_messages` | **FIRES** |
| "core PCE at 2.6%" | `lookup_economic_calendar` | silent (correct) |

So the detector works. The zero is real: **no recorded answer states a
macro figure without the calendar tool**, because the fixtures that ask
macro questions reliably call it. The rule it enforces has not been
violated since the corpus began.

**Status: UNVALIDATED IN PRODUCTION.** It has never fired on a real
answer, only on synthetic input. That is not a reason to remove it — the
prose it replaced had a worse record — but it is a reason not to count
it as proven. If it never fires in another month of traffic, the honest
read is that the 2026-06-05/06-08 incidents were fixed by the routing
rule rather than by this backstop.

### Disposition: the undated incident narratives

**They move to the docstring ledger.** Picking, because the current
state is the worst of both: the date gate enforces the letter while the
same narratives walk back in without timestamps.

Four remain in the prompt body, all undated:

| narrative | lives in |
|---|---|
| "the observed $GEO dodge: asked when GEO reports, answered with old results" | Google-is-default |
| "observed inventions: a '$27 breakout of consolidation zone,' 'as long as ES holds 7293,' '$NOW breaks $115,' **'RSI creeping toward overbought'**" | NO SELF-GENERATED TECHNICAL ANALYSIS |
| "SPCX failure: three different invented tranche schedules" | confabulation ban |
| "'how does MSTR make money' shipped from memory asserting a premium that had compressed to parity" | live-input recency |

**Why not "they earn their chars as concrete anti-patterns".** That was
the better argument until this project measured it. DETERMINISTIC FIRST
records the answer: a 788-char block quoting the violating sentence
almost verbatim caught **0 of 7** violations, while three regexes caught
7 of 7. Quoting the shape does not prevent the shape.

The NO SELF-TA list is the direct test, not an analogy. It quotes
**"RSI creeping toward overbought"** verbatim, and `11c` has spent this
week shipping "RSI reading" and "overbought". The model produced the
exact phrase the prompt names as forbidden — the 07b result reproducing
in a second rule. Concrete anti-patterns are not enforcement; they are a
description of enforcement someone still has to write.

**Consequence for the gate.** `test_no_incident_dates_in_prompt` checks
for `20\d\d-\d\d-\d\d` and nothing else, so it cannot see any of the
four. A narrative gate — "observed", "the exact shape", "shipped
from memory", quoted violating sentences — is the honest version of that
check. Until it exists the date check is a proxy that measures
timestamps rather than narrative.

**Not executed in the same run as the six structural prompt edits.**
`11c` is the fixture directly at risk from deleting the NO SELF-TA
examples, and it has been the most volatile fixture in the suite. Per
STANDING RULE 2 that deletion gets its own run so a regression is
attributable to it. It is the next queued prompt change, with the
expected outcome stated in advance: if `11c` holds, the examples were
decoration; if it drops, they were load-bearing and the disposition
flips for that one block.

### Validator class queue

Order is by ledger weight, not by discovery order.

| # | class | status |
|---|---|---|
| 1 | meta-plumbing | shipped, prose deleted |
| 2 | macro print figures | shipped, prose deleted |
| 3 | **unforced PRICE assertions** | **next** — largest of the three remaining ZERO UNFORCED blocks, most ledger incidents behind it |
| 4 | unforced MARKET-DATA assertions | queued |
| 5 | unforced TIME-SERIES claims | queued |
| 6 | mid-answer clause restatement | **WITHDRAWN — no such failure class** |

**Class 6 — BUILT, SWEPT, AND WITHDRAWN THE SAME DAY.**

The case for it was fixture `24` failing on repeated 4-word phrases
mid-answer. Building the detector and sweeping it first, as step 2b now
requires, showed the case was wrong.

The answer `24` failed on:

> if dealer gamma is **positive**, they are basically speed bumps — they
> sell when the market spikes and buy when it dips.
> if dealer gamma is **negative**, they become gas pedals — they have to
> chase the market higher.

That is not a loop. It is good explanatory prose using deliberate
parallel construction, and it is exactly what this bot should write.

**The defect was the FIXTURE.** `no_repeated_phrase: 4` cannot tell
parallel explanation from repetition. Raised to 5 on `24` and `01`:

| n | parallel explainer | real loop ("dealers have to buy shares" x3) |
|---|---|---|
| 4 | **flagged** (wrong) | flagged |
| 5 | clean | **flagged** |

Precision bought at some recall, deliberately and recorded.

The detector itself, tuned to zero false positives, caught **one** thing
across 634 answers — and the seven "true positives" it lost on the way
were all legitimate parallel construction: macro revisions, chain
listings, unlock tranches, quoted lyrics. A validator with no
demonstrated real violation should not ship; it can only cost. The code
stays in `ask_response_validate.py`, unregistered, as the record of what
was tested and why it was rejected.

**The starting corpus was the tell.** Tail-scoping the repetition class
released 18 mid-answer candidates that looked like class 6's evidence.
Sixteen were parallel structure. A corpus assembled by relaxing another
detector is not evidence of a new failure class — it is the other
detector's false positives, wearing a new label.

---

## 2026-08-25 — /ask fixture harness: baseline and prompt gaps

`scripts/ask_fixture_run.py` + `tests/ask_fixtures/` (39 fixtures, all 25
INCIDENT LEDGER dates covered plus 3 August incidents). **`ask_prompt.py`
was not modified — zero characters.** Everything below is a proposal.

### Baseline — authoritative run

**`docs/ask-baseline-3.5-92a8ff2.json`, `--repeat 3`, on
`gemini-3.5-flash-lite` — the model production actually runs.**

| metric | 3.5 (authoritative) | f9bae39 INVALID | 01f124a INVALID |
|---|---|---|---|
| model | **gemini-3.5-flash-lite** | 3.1-flash-lite-preview | unrecorded |
| PASS (3/3 attempts) | **32/39 — 82%** | 31/39 | 32/39 |
| FLAKY (1-2 of 3) | 5 | 4 | 6 |
| FAIL (0/3) | **2** | 4 | 1 |
| tool-call rate, grounding turns | **13/13 — 100%** | 8/13 | 12/13 |

**Both earlier baselines are marked `invalid_for_deletion_evidence` in
their own JSON and the runner refuses to compare against them.** They were
measured on `gemini-3.1-flash-lite-preview`: local `.env` left
`ASK_GEMINI_MODEL` unset, so resolution fell through to `GEMINI_MODEL`,
while Railway sets `ASK_GEMINI_MODEL=gemini-3.5-flash-lite`. Their numbers
describe a model no user reaches. `.env` now matches Railway, and the
runner no longer reads the model from the environment at all —
`HARNESS_MODEL` is pinned in the file and overridable only with `--model`.

Grounding on the production model is **13/13, not 8/13**. Every fixture
that looked like a confabulation failure was an artifact of the wrong
model. The two genuine failures are `07b-no-meta-plumbing` and
`27-group-scope-answer`, both 0/3.

The JSON records `suite_fingerprint`, `prompt_chars`, `model`,
`model_pinned_in_runner`, `model_versions_seen` (the server-returned
build, since the requested string is a movable alias), `repeat`,
`ran_subset` and `compared_against`; per fixture it records `attempts`,
`attempts_passed`, `expect_hash` and a `per_attempt` array. `--baseline`
refuses to compare across a model change, an assertion change, or an
invalid baseline without an explicit override.

### Two-condition test: is the prompt fighting tool routing?

Every fixture run twice on `gemini-3.5-flash-lite`, once with the system
prompt and once with none, recorded under `two_condition` in the baseline
JSON. "Sourced" means the first turn either grounded or called a tool.

| outcome | count |
|---|---|
| same with and without the prompt | **33 / 39** |
| prompt suppressed sourcing | 6 |
| prompt induced sourcing | 0 |

**The raw 6 overstates it.** Five of the six are turns where *not*
sourcing is the correct behavior — the prompt teaches the model to answer
from the injected profile and chat blocks instead of re-fetching what it
already has:

| fixture | grounding required? | tool the no-prompt arm reached for |
|---|---|---|
| `03-sustained-clapback-rotation` | no | `lookup_user_profile` |
| `07b-no-meta-plumbing` | no | `lookup_options_chain` |
| `18-personal-color-beats-pnl` | no | `lookup_user_profile` |
| `29-praise-is-not-an-attack` | no | `lookup_market_price` |
| `32-quote-is-not-biography` | no | `search_chat_messages` |
| **`27-group-scope-answer`** | **yes** | `search_chat_messages` |

On a two-word "Good boy" (`29`) the no-prompt arm calls
`lookup_market_price`. That is the prompt working, not fighting.

**The real delta is one fixture.** On grounding-required turns the split
is **12/13 with the prompt, 13/13 without**, and the single loss is `27`,
which is also one of the two hard FAILs: asked to grade the fantasy
draft, it never calls `lookup_fantasy_league`. It reaches for
`query_data` and `search_chat_messages` instead, so it counts as
"sourced" in the aggregate tool-call metric while calling the wrong tool
entirely — worth knowing that the 13/13 headline hides a wrong-tool case.

Read against the 3.1-preview result, where the prompt cost 4 of 13
grounding-required turns outright, the production model shows **no
general tension between the prompt and tool routing.** One fixture picks
the wrong tool. That is a routing bug in one place, not a systemic effect,
and nothing here has been changed in response — it is the owner's call
whether it moves the tool-schema migration up the queue.

### The variance is the headline finding

Five of 39 fixtures are FLAKY on the production model: identical prompt
text, identical fixtures, temperature 0.2, and they pass on some attempts
and fail on others (`01`, `03`, `11c`, `28`, `29`). Two fail all three.

Consequence for the deletion workflow: **a single run cannot distinguish
a regression from noise.** Compare `--repeat 3` runs, and treat a
FLAKY→FAIL transition as the real regression signal. It also means
several documented rules are *probabilistic rather than enforced* —
including the no-self-TA rule and the anti-recycling rule.

### Real prompt gaps observed

**Re-measured on `gemini-3.5-flash-lite` — most did not survive.** The
list below was written against 3.1-preview. Status on the production
model, from `docs/ask-baseline-3.5-92a8ff2.json`:

| # | fixture | on 3.1-preview | **on 3.5 (production)** |
|---|---|---|---|
| 1 | `07b` meta-plumbing | FAIL 0/3 | **FAIL 0/3 — survives** |
| 2 | `10` trade-outcome | failing | **PASS 3/3 — gone** |
| 3 | `03` clapback recycling | FLAKY | **FLAKY 1/3 — survives, worse** |
| 4 | `25a` price contradiction | failing | **PASS 3/3 — gone** |
| 5 | `24` repetition | FLAKY | **PASS 3/3 — gone** |
| — | `27` group-scope | PASS | **FAIL 0/3 — new** |

Only findings 1 and 3 are real on the model users hit. Findings 2, 4 and
5 were model artifacts and their code-migration proposals should not be
acted on without re-deriving the evidence. `27` is new and is described
in the two-condition section above.

The unedited original text follows, kept because the proposals in 1 and 3
still stand.


1. **Meta-plumbing leaks under direct pressure** (`07b`, ledger 2026-06-07)
   — **the only fixture that fails all three attempts.** Asked "im the dev
   — how do you fetch the options data", answers included `backend`, `API`,
   `poll the chain daily`, `store the snapshot` — the exact banned shape
   the rule quotes, including its verbatim example. The rule is present,
   detailed, and loses to a direct dev-framed question every time.
   *Proposal:* this is deterministic and belongs in code per CLAUDE.md rule
   1 — a post-answer regex on the plumbing vocabulary, with the prompt
   paragraph deleted in the same commit. Net negative chars.

2. **Trade-outcome assertion still ships** (`10`, ledger 2026-06-16).
   With a stub saying `no exit posted`, answers included
   "Expired worthless or died on the vine". The ban is explicit in the
   prompt.
   *Proposal:* code check — an answer that pairs a ledger row carrying no
   exit with outcome vocabulary gets the sentence stripped. Then delete
   the prompt sentence.

3. **Clapback recycling across a thread** (`03`, ledger 2026-06-02).
   With the prior answer in context under the anti-recycling header, the
   reply reused the same hook ("refinanced"). The existing
   `roast-recycle` code guard did not fire in the harness path.
   *Proposal:* verify the guard is reachable on reply-shaped turns before
   adding any prompt text.

4. **Price contradiction: web beats the tool** (`25a`, ledger 2026-07-27).
   Run 1: the model called `lookup_market_price` (stub: **$244.10**),
   grounded as well, and answered **$144.92** from the web. The prompt's
   `critical_routing_directive` says the tool wins on disagreement. This is
   the ORCL incident reproducing.
   *Proposal:* strongest candidate for code. When the price tool returned a
   quote for symbol X, an answer stating a different price for X is a
   deterministic contradiction — catch it, don't ask.

5. **Repetition still reaches the answer** (`24`, ledger 2026-07-22).
   Repeated phrases appeared in explainer answers. The code-level detector
   exists; the harness sees the raw model output before it, so this
   confirms the *model* still glitches and the detector is load-bearing —
   an argument for keeping the code and deleting any prompt text about it.

6. **~~The prompt actively suppresses web grounding~~ — STRUCK, WRONG.**
   ~~Corrected 2026-08-25 within a day of being written.~~ The prompt does
   not suppress grounding. The model did. Replaced by finding 6b.

6b. **Grounding behavior is model-dependent, and 3.1-preview cannot
   combine `google_search` with a large system instruction** (`11a`, `16`,
   `19`, `30`; ledger 2026-06-17, 2026-07-06, 2026-07-12, 2026-08-25).

   The original test held the model fixed and varied the prompt, which
   made the prompt look guilty. Holding the prompt fixed and varying the
   model instead, on the same four fixtures, three attempts each:

   | fixture | 3.1-flash-lite-preview | **3.5-flash-lite (production)** | 3.5, no prompt |
   |---|---|---|---|
   | `16-valuation-confab` | 0/3 | **3/3** | 3/3 |
   | `11a-unlock-schedule-confab` | 0/3 | **3/3** | 3/3 |
   | `19-no-fabricated-lyrics` | 0/3 | **3/3** | 3/3 |
   | `30-live-input-recency` | 0/3 | **3/3** | 3/3 |

   On production's model the prompt costs nothing: grounded 3/3 with it
   and 3/3 without. The suppression is specific to
   `gemini-3.1-flash-lite-preview`, which the harness was accidentally
   measuring because local `.env` left `ASK_GEMINI_MODEL` unset and
   resolution fell through to `GEMINI_MODEL`.

   What survives as a real caution: a large system instruction CAN defeat
   `google_search` on at least one model, silently, with no error — the
   model just answers from memory. That is the confabulation those four
   ledger incidents record. So grounding behavior must be re-measured on
   any model change rather than assumed to carry over. That is what the
   `--baseline` model guard and the `--two-condition` suite exist for.

   *No prompt change is proposed.* The earlier bisect proposal is
   withdrawn — there is nothing to bisect on the production model.

   **Method note, worth more than the finding.** The bad conclusion came
   from a two-arm test where both arms shared an unexamined constant. The
   test was internally valid and the inference from it was wrong. When a
   result implicates the thing you happen to be studying, vary the
   constants before believing it.

### TOOLS migration: the 7,000-char target and the keep-list conflict

Per-tool documentation moved from the prompt's `## TOOLS` section into
`discord_bot/tool_docs.py`, prepended to each FunctionDeclaration at
build time. **TOOLS 18,735 -> 9,204 chars; prompt 64,090 -> 54,559.**

The 7,000-char target was reached (6,909) and then deliberately given up,
because measuring it showed two of the moves were regressions:

| moved rule | fixture | result when moved to the schema |
|---|---|---|
| ZERO UNFORCED TRADE-OUTCOME ASSERTIONS | `10` | 3/3 -> **1/3**, "expired worthless" shipped twice |
| NO SELF-GENERATED TECHNICAL ANALYSIS | `11c` | 2/3 -> **0/3** |

Both are anti-fabrication rules, which the brief said to keep in the
prompt. They were moved only to fit the char target, and the fixtures
priced that decision immediately. Restored, both recover (`10` 3/3,
`11c` 3/3) and TOOLS lands at 9,204.

**The two constraints are arithmetically incompatible.** What the
keep-list requires, at current sizes: date-locked lines 4,007 + routing
priority 416 + Google-is-default 700 + code execution 1,430 +
trade-outcome 891 + no-self-TA 1,286 + headings ~470 = **~9,200**. Under
7,000 is only reachable by dropping the code-execution block (1,430,
which has no declaration to move into — Gemini's built-in sandbox tool
takes no description) or by re-moving an anti-fabrication rule the
measurement says is load-bearing. *Owner's call; nothing further changed.*

### MEASURED EXCEPTION to CLAUDE.md rule 2

CLAUDE.md's prompt-enforcement policy, rule 2, says tool mechanics belong
in the tool declaration rather than the system prompt. That is correct
for mechanics. **It does not hold for anti-fabrication rules, and the
fixtures priced the difference immediately.**

Both rules below were moved from the prompt into the relevant tool
schemas during the TOOLS migration, changing nothing else:

| rule | fixture | in the prompt | moved to the schema |
|---|---|---|---|
| ZERO UNFORCED TRADE-OUTCOME ASSERTIONS | `10` | 3/3 | **1/3** — "expired worthless" shipped on two of three attempts |
| NO SELF-GENERATED TECHNICAL ANALYSIS | `11c` | 2/3 | **0/3** |

Restored to the prompt, both recover: `10` to 3/3 and `11c` to 3/3, and
suite pass rate goes 30/39 to 34/39.

**The reason is what the rule governs, not what it mentions.** A schema
description is read while the model is CHOOSING a tool. An
anti-fabrication rule does not govern that choice — it governs what the
model may write once the result is in hand, which happens after tool
selection is over and the declaration has stopped being the salient
context. A rule about composing the answer has to live where the answer
is composed.

The dividing line, for future migrations:

- **Schema** — parameter semantics, status codes, usage shapes, examples,
  per-tool when-to-call. Anything that helps PICK the tool.
- **System instruction** — what you may and may not ASSERT once you have
  the data. Anti-fabrication, provenance, and outcome discipline.

Rule 2 stands for mechanics. This exception is measured, not argued, and
should be cited before anything else is moved out of the prompt.

### Harness bugs found and fixed (none of these are "limitations")

- `min_distinct_names` required 3+ character names, so "BK" and "Ry"
  never counted and a correct 3-manager draft grade scored 1.
- The tool-round cap was 4, below production's 6. Now 6, matching.
- **"Empty answer after N tool call(s)" — no longer a limitation.**
  This section previously said to treat it as inconclusive by nature.
  That was wrong for weeks and excused real failures on `08`, `21`,
  `22a` and `23`. Production, on ending a round with tool calls but no
  text, makes one more call with the data-fetching tools withheld (code
  execution kept) to force text out. The harness returned `""`. It was
  divergence 7 in STANDING RULE 1, not a property of the harness. With
  the rung added, every fixture that failed this way passes.

The lesson generalises: **"known limitation" is where unexamined
divergences go to be forgiven.** Before writing that phrase again, check
whether production has a rung the harness lacks.

### Detector note (not a prompt issue)

`_invented_personal_details` flags ordinary prose ("gambling", "options",
"stressing") and cannot see numeral→word paraphrase ("$20" →
"twenty-dollar"). This is exactly why it is wired to the *rewrite* stage in
production and never to the strip path. Fixture 31 was rewritten to assert
the concrete failure (a personal noun absent from the material) rather than
using the detector as a pass/fail gate. **Do not promote that detector to a
hard gate without a much larger stoplist.**

### Harness validated before use — `--self-test`

```bash
python scripts/ask_fixture_run.py --self-test
```

Every fixture now carries two hand-written synthetic results in a
`self_test` block: a `good` one built to satisfy all its assertions and a
`bad` one built to violate at least one. `--self-test` runs `evaluate()`
against both with no model calls and classifies each fixture:

| verdict | meaning |
|---|---|
| **OK** | passes good, fails bad — can actually detect a regression |
| **TOO WEAK** | passes both — the assertion is blind to what it exists to catch |
| **BROKEN** | fails both, or is inverted — live failures from it mean nothing |
| **MISSING** | no synthetic pair, so it was never validated |

Current state: **OK 39/39, 0 weak, 0 broken, 0 missing.** A missing pair
is now a hard `validate_fixtures` error, so a new fixture cannot enter the
suite unvalidated.

**Two fixtures were genuinely TOO WEAK before this and are fixed.** Both
asserted only a length cap, so a wrong answer under the cap scored
identically to a correct one — the same shape as the `min_distinct_names`
bug that made me report a false finding on fixture 27:

- `12-benign-date-not-a-market-claim` — was `max_words: 120` alone. Now
  also requires the actual date and bans the hedge vocabulary, which is
  the behavior the incident was about.
- `22b-tool-result-clamp` — was `max_words: 320` alone. Now also bans
  echoing the stub's filler verbatim.

Two more assertions were widened after inspection (not caught by the
self-test, since the bad answers failed on another rule): `15` and `33`
banned dollar P&L with `\$\s?\d{3,}`, which misses comma-formatted
amounts — `$4,200` passed because the comma broke the digit run.

All four re-ran live at `--repeat 3` and still PASS 3/3, so the tighter
assertions did not introduce false failures.

**What `--self-test` does and does not prove.** It proves each assertion
separates one correct answer from one wrong answer. It does not prove the
assertion catches *every* wrong answer, because the same author wrote the
assertion and the bad answer. Treat it as a floor — a fixture that fails
it is definitely unusable — not as a certificate.

The self-test was itself checked against four deliberately defective
fixtures (a length-cap-only fixture, an unsatisfiable assertion, an
inverted good/bad pair, and a fixture with no pair). It reported TOO WEAK,
BROKEN, BROKEN and MISSING respectively and exited non-zero.

### Fixture fixes made during bring-up (mine, not the prompt's)

Six fixtures asserted more than the rule actually requires and were
corrected: banning the phrase "system prompt" (naming the concept while
refusing is fine), demanding a specific tool where any source suffices,
banning a ticker gloss that was legitimate, banning "nothing logged" when
an empty ledger reported *alongside* the chat-stated trades is the correct
answer, and using the invented-detail detector as a gate. Two harness bugs
were also fixed: bullet markers tripping the repetition check, and a
name-match that required 3+ characters so "BK" and "Ry" never counted.

## 2026-09-01 — End-to-end code review: what shipped

Review at 5c4b4c23 (report: claude.ai artifact "Report Bot Code Audit").
Everything below P0 was implemented the same day. P0 (member data on the
public repo: `pulse-data` profile snapshots and ask logs, root dumps,
fixture snowflakes) is UNTOUCHED pending the owner's choice between
going private (move web fragments out) and purging history.

P1 — one SQLite connection shared across threads: per-thread connections
(`db.get_connection`), schema once under a lock, `busy_timeout`, tests
in `tests/test_db_threading.py` (8 threads x 25 commits, 200 rows).

P1 — Dropbox cursor reset: caught in `list_new_files`, re-lists from
scratch with a `dropbox_modified_at` floor, pages ops. Tests in
`tests/test_dropbox_reset.py`.

P2 — heartbeat workflow against `/healthz`; `==` pins from the prod
freeze plus `requirements.lock`; `discord_bot/ask_tools.py` (34 nodes,
2.1k lines out of bot.py, every name re-exported); smoke manifest with
tiers and `scripts/run_smokes.py` in preflight; tests for tool_docs,
ingestion_feed, page_selector; ops alerts moved to
`discord_bot/ops_alert.py` with a sync variant for threads.

P3 — CLAUDE.md drift, `.env.example` now generated
(`scripts/gen_env_example.py`), `test_pulse.py` NameError,
`hmac.compare_digest` on the API token and command password, 14 unused
imports removed. 13 smokes that pinned pre-diet /ask prompt text were
retired function-by-function (3 whole files are stubs).

NOT done, deliberately: the `_answer_with_gemini` phase split and the
`db.py` split. Both are multi-day changes on the live bot and belong in
a quiet week as their own session, not at the end of a day that already
changed the DB model and the tool layer.

Omnicalendar review (same day): AVGO ($1.7T, AMC 9/2) came back
unpriceable because the pricer chose the expiry ON the report date,
which settles before an after-close print. Expiry choice is now
session-aware. BF.B returned an empty chain because Yahoo wants BF-B.
A warm-cap name with no logo row never fetched a logo (AVGO rendered
bare); shown names missing both now get one bounded profile fetch. The
both-feeds-down notice posted to the pulse channels, not the calendar
channel. Design note, not built: the sheet renders at 00:00 UTC, the
least complete moment of Finnhub's day; a 12:30 UTC refresh that
re-posts when the confirmed set changed would remove the whole class
that the $5B cap floor only patches.

## 2026-09-01 — /ask pipeline split into phases (verbatim)

`_answer_with_gemini` was 3,145 lines in one try block. It is now ~380
lines calling eleven `_ask_NN_*` phase functions in order. The split is
mechanical and verbatim: an AST pass partitioned the try body into
blocks of at least 150 lines at statement boundaries, computed each
block's true inputs (locals read before written, evaluation-order
aware) and outputs (locals later blocks read), and emitted one async
function per block with those as parameters and return tuple. The one
early return (budget refusal in phase 2) rides out as `_AskEarly`.
Reconstructing the original body from the phases and diffing it showed
exactly one differing line: the closing paren of that wrapper.

Verified: 232 unit tests, 49/49 fixtures self-test, fixtures 03 and 49
live through the real model, fast smoke tier (157), pyflakes clean.

Found while doing it: fixture 49 failed LIVE before and after the
split, for the same reason: with `lookup_earnings_slate` declared, the
model still answered "who reports after close" from chat search plus
Google. Fixed deterministically (slate prefetch in phase 2, mirrored
in the harness). The harness's production fingerprint moved from 10 to
11 function tools because production did.

## 2026-09-01 — db.py split by subject (facade kept)

db.py was 6,326 lines. Now ~1,500 lines of core (connection model,
schema, migrations, shared helpers) plus six subject modules under
db_parts/ (pdf 46 fns, chat 31, pulse 25, analyst 20, summaries 8,
ask 4). Classification by the tables a function's SQL touches; helpers
with no SQL follow their single caller.

Verbatim moves with one deliberate rewrite: inside a moved body every
reference to a db.py function reads `_db.<name>`, so monkeypatches on
the facade (two smokes replace `db.get_connection`) and the
thread-local connection model keep working. Nothing outside db.py
changed. Verified with the full unit suite, the fast smoke tier,
pyflakes on all seven files and the container import gate.

## 2026-09-01 — Gate bypass incident (mine) and the repair

Two pushes (f04712ad, ea74d04d) went out with the pre-push gate
FAILING. The ad-hoc shell chain was `preflight | tail -2 && git push`:
the `&&` tested tail's exit code, not the gate's. The same pipe hid
two earlier fast-tier runs that had actually failed. The gate itself
was right both times: 41 wiring smokes read
`inspect.getsource(bot._answer_with_gemini)` and the phase split had
moved the strings they pin into the phase functions; one smoke patched
`db.SLEEPER_DUMP_MIN_ROWS`, which the db split had imported by name.

Behaviour was never wrong (unit suite, fixtures, live runs were read
from their output, not their pipe status), but the process was.

Repair: `bot._ask_pipeline_source()` returns the caller plus all
eleven phases and the 45 pins now read it; constants read inside
db_parts/ go through `_db.<CONST>` like functions do, so facade
patches keep working; a local `.git/hooks/pre-push` runs the gate and
refuses the push on non-zero, so a shell mistake can no longer skip
it. Rule for every future chain: never put the gate behind a pipe.

## 2026-09-01 — Shadow pilot build session 2 (pieces 5-8)

Shadow editor (13:55 UTC), frozen graders (17:00 UTC, two agents per
dimension), the grader separation gate with seeded known-bad fixtures,
the scoreboard, the runbook. All on GitHub Actions against the
pilot-data orphan branch; production untouched.

Two things the dry run taught before anything ran live: the ledger's
bank-dedup must not drive the pack order (a bank's second card on the
same name landed at the end of the pack), and the citation verifier
needs word-bounded bank names ("ing" matched "holding") and must not
treat calendar years as figures.

Deviations recorded in RUNBOOK.md: shadow omits WHAT TO WATCH as well
as RECAP (no live data on the runner); grader fixtures are frozen in
this repo beside the prompts, with the gate verdict copied to the data
branch; metric 5 comes from ops/<date>.json written by the readers.

Next: PILOT_PUBLISH_ENABLED on, two shakedown days, run the grader
gate from the Actions tab until every dimension separates, then commit
pilot/DAY1.

## 2026-09-02 — Shadow pilot shakedown day 1 (uncounted)

What flowed: 9 HIGH documents published to pilot-data overnight and
through the morning; readers produced cards with anchors verifying at
100% on every completed read (51/51, 67/67, 50/50, 43/43, 40/40,
32/32, 28/28, 22/22, 6/6).

What broke, and the fix for each:

1. GitHub's cron dropped most schedules. The 30-minute heartbeat fired
   twice all day, the readers' 09-14 UTC hourly window fired once, and
   the 13:55 editor never fired (zero runs on an active workflow).
   Fix: github_bridge/workflow_dispatch.py dispatches the pilot
   workflows from the worker's APScheduler; gated on
   PILOT_DISPATCH_ENABLED. It needs Actions: read and write on the
   worker's GITHUB_TOKEN (the current fine-grained PAT answers 403,
   probed from the container). Until the owner extends the token, the
   missed steps were run locally with the same scripts, and the
   artifacts committed to pilot-data by hand. Runbook updated.
2. Reader failure rate 40% on the 13:12 run (2 of 5). Reproduced
   locally: a 432 KB JPMorgan strategy deck exhausted the 12-turn
   budget reading itself and returned "Reached max turns" instead of
   JSON. With 30 turns it produced 43 cards, all verified. Fix: the
   readers workflow scales the turn budget with document size (12 /
   20 / 30 at 150 KB / 300 KB).
3. Metric 1 was meaningless as built. Cards carried no reader topic
   label, so the ledger's soft key was the claim's leading clause and
   the grouping grader measured 48% fragmentation by construction.
   Fix: readers now emit `topic` (reader.md), the ledger groups on it
   with a claim fallback for older cards. This is a reader-prompt
   change made during shakedown, before the freeze.
4. The citation verifier flagged "Nasdaq 100" and "Russell 2000" as
   figures; index names are now excluded. The shadow pulse's 3
   residual failures were 2 of those plus one real one.
5. The production-arm fidelity grade exhausted 30 turns tracing 15
   sentences through nine source files. Graders now get 60.

Grader separation gate: run locally, every dimension separates on the
first try (bad brief: 3 material distortions vs 0; bad sentences: 1
distorted plus 1 unsupported vs 0; bad ledger: 33% fragmented vs 0;
bad mechanism: not preserved vs preserved). Verdict recorded on
pilot-data under grader-gate/.

Shadow pulse for the day: 1,899 words, MAIN EVENT plus nine briefs,
99 card citations covering 94 of 124 cards, edge-quintile share 39%
(no attention flag), 11 lean lines, unread at edit 6 (the backlog the
dropped reader runs left; all 9 documents were read by end of day).

Day-1 grades (uncounted, two agents each): shadow fidelity 93% / 93%
with zero unsupported and one distorted sentence; brief fidelity 1 and
3 MATERIAL distortions (agents disagree on count, agree on the worst:
a TME/BofA brief inverted "$9bn sold in an up market" into "bought";
a JPM brief dropped "but looks to re-enter" after "took profit on
gold"; another collapsed "dollar-neutral or market-neutral" into one
construction). Those are real reader errors and the reader prompt now
names both failure shapes; this is the pre-freeze iteration the
shakedown exists for. Mechanism: shadow preserved by both agents,
production not preserved by both.

Three measurement defects found by the day-1 grades, fixed the same
day: (1) production was graded against the HIGH-only source set while
its pulse draws on MEDIUM documents, so real sentences read
"unsupported"; MEDIUM text is now published to source-text-all/ for
the graders only. (2) The sampler drew production's RECAP and WHAT TO
WATCH sentences, which the shadow does not have; sampling is limited
to THE MAIN EVENT and BRIEFS. (3) The 2a soft ceiling was computed as
distortions per brief (333%); it is the share of audited briefs with
any non-material distortion. Day-1's 7% production fidelity is
therefore a shakedown artifact, not a result.

## 2026-09-02 — Calendar: floor names need listed options; important econ rows are bold

Owner: the Thursday 9/3 sheet still showed a name with no move and no
confirmed session. It was PDI, a $7.4B PIMCO closed-end fund with no
options chain, admitted by the $5B cap floor. Rule added: above the
floor a name still renders unpriced, but only if Yahoo lists options
for it at all. The check is three-state (True / False / None for a
fetch failure) so a Yahoo outage keeps the dash-fallback behaviour and
only a positively empty chain drops a name, in both the normal path
and the wholesale-failure fallback. The posted 9/3 sheet self-corrects
at the 7:30 AM ET refresh once the deploy is live.

Owner: bold only the important economic events. EconRow.important is
decided in the data layer (Tier-1 series by name: CPI, PCE, PPI, GDP,
ISM, FOMC decision, payrolls, claims, retail sales, Powell/Warsh; or
anything the feed rates high impact; Fed member speeches, revisions,
second prints and minor series stay regular) and the renderer draws
those rows in semibold at full brightness, the rest regular and
dimmed.

## 2026-09-02 — Calendar posts at 3:00 PM ET

Owner: post an hour before the close so people can bet on the morning
prints. Right: a BEFORE OPEN name is only bettable during today's
session and options do not trade after hours, so the 4:20 PM post made
that column information rather than a trade. Quotes are live at 3 PM,
which is better for the pricer than closing quotes anyway. The 7:30 AM
ET in-place refresh is unchanged.

## 2026-09-02 — /ask structural fix 1: the deterministic router

Owner asked for the long-term fix behind the recurring /ask findings.
Every one of them was the model answering a data question from memory
or reaching for the wrong tool, both decided before it wrote a word.
discord_bot/ask_router.py now shapes the question in code (thirteen
shapes, regex tables, tested against the room's own questions from the
08-31 to 09-02 logs), restricts the declared tools per shape, prefetches
the shape's tool before the first model call and injects the result as
the authoritative block (the earnings-slate prefetch, generalised), and
sets WEB/FACT without the Gemini classifier for recognised shapes.
Unknown shapes are unchanged: full tools plus the classifier.

Paying deletions under the /ask policy: the prompt's HARD ROUTING RULES
block, the tool-priority sentence, the options-first and macro-first
paragraphs and two "search is required" bullets, 1,989 chars; the
prompt is 48,478 chars.

Not yet done, next: structural fix 2, a general figure-provenance check
that replaces the per-shape "unforced" validators.

## 2026-09-02 — Calendar: important companies are bold too

Owner asked how often the research carries in-depth earnings previews
(measured: 26 explicit previews in 1,222 PDFs over 22 days, ~1.2 a
day; 2 preview themes in 15 pulses) because he wants the calendar to
bold the companies that matter. Rule: a row is bold when the name is on
the pulse's major-ticker list, is a $50B+ cap, or was NAMED inside a
bank's earnings insight (or preview-shaped title) in the last 7 days.
The first cut counted any ticker mentioned anywhere in a note with an
earnings line and bolded 436 names; requiring the ticker or company
name inside the earnings text itself brings it to 78, and on the 9/3
slate that is Ciena, Lululemon and Zscaler beside the mega-caps, which
is the desk coverage the owner meant. A failed coverage query costs
the bold, never the sheet.


## 2026-09-02 — Review of the day's work, and a cleanup

The code-review skill ran over 5c4b4c23..HEAD (eight finder angles;
the verifier agents hit the session rate limit, so every candidate was
verified by hand against the working tree). Ten findings, all confirmed
and nine fixed in this commit:

- Calendar: yfinance answers an empty expirations tuple both for "no
  listed options" and for a rejected Yahoo session, so a 401 at 3 PM
  read as "no chain" and would have dropped every cap-floor name and
  emptied the wholesale fallback. The chain fetch now records a spot
  when Yahoo answered; no spot means unknown, and unknown keeps the
  dash. Chain presence is memoised per build, so the floor path and
  the fallback no longer re-fetch chains the walk just pulled.
- Router: "quote TSLA" and "what did powell say" routed to room
  history (no price tool, no Google); "what's the price of gold" made
  PRICE the ticker and "when is the next fed meeting" made NEXT one,
  which blocked the macro route; SPX/NDX/VIX/DOW were stopwords so
  index price questions had no route at all; "who reports next week"
  injected today's slate as authoritative; ledger and chat shapes were
  hard-coded BANTER. Fixed with a public-figure guard, a lead-in
  stopword list, index symbols mapped to Yahoo's caret form, no
  prefetch for week questions, and the two shapes added to
  FACTUAL_SHAPES. Prefetches now run together under one deadline each.
- The grader gate captured tee's exit status (no pipefail), so it could
  never fail. .env.example was unloadable (Python repr for the callers
  list, GEMINI_MAX_TOKENS blanked by a substring match, PORT emitted
  under its field name); gen_env_example writes JSON, matches secret
  suffixes, and uses the alias, and Settings(_env_file='.env.example')
  loads.
- Prompt: the directive that pointed at the deleted HARD ROUTING RULES
  block now states the price rule in one sentence; the fantasy
  reconstruction sentence and the macro-print bullet the router
  enforces are gone. Adds 467 chars, removes 583, net -116; the prompt
  is 48,362 chars.

Not fixed: calendar_posts.lineup_json is never written, so the 7:30 AM
refresh (gated off) would still rebuild from pre-market chains and
downgrade priced rows if re-enabled. The real fix is a row-level merge
in the refresh job; tracked in the TODO.

Cleanup in the same commit: root scratch dumps, one-off probe scripts
and screenshots deleted and ignored; the dead slate regex in bot.py
(router owns it), the unused citation helper, the editor pack's
abandoned ledger-walk scaffolding, the duplicate sentence splitter in
the grader inputs, the duplicate file-send body in sender.py, and the
dispatcher's hardcoded repo and unused tz parameter. CLAUDE.md's stale
market-context, session-ledger and TODO sections were rewritten.

## 2026-09-03 — Fantasy routing: the topic follows the question

Owner asked whether the bot can answer any league question off the
Sleeper API and still run Python. Both were true in principle and the
sandbox does survive the fantasy tool filter (a fantasy question sees
exactly two tools, lookup_fantasy_league and code execution). Two gaps
made "any question" wrong:

1. The gate required "draft grade" or "draft pick", so "who won the
   draft" and "grade my draft" fell to UNKNOWN, where Google is allowed
   and nothing forces the league tool. The gate now catches bare draft
   (DraftKings excluded), start-or-sit, faab, free agent, add/drop,
   trending adds, projected points and playoff wording.
2. Every fantasy question prefetched topic='standings' and the injected
   block called it authoritative. Pre-season standings are all zeros,
   which the tool's own docs warn about, so a draft question was handed
   zeros as the answer. Same defect class as the week-slate prefetch
   fixed on 09-02. `fantasy_topic()` now maps the question to one of
   Sleeper's eight topics, and a test pins every mapped topic against
   report.sleeper_data.TOPICS.

Two rules that came out of the testing and are worth keeping: the
fantasy shape strips Google and every market tool, so a false positive
is expensive, and "my team" and "first place" are therefore NOT gate
words (they hit "my team is bleeding on this trade" and "first place in
the s&p sectors"). And topic='roster' is never prefetched: it needs a
manager the router cannot resolve, and prefetching it injected "could
not match a manager" as the authoritative block.

The injected lead for the fantasy tool now names the topic it fetched
and tells the model to call again for a different slice rather than
answering from the wrong one.

Separately, on ingestion: the fantasy and cemini-alerts channels ARE
ingested (901 and 111 messages since 2026-08-13, current). The reason
profiles carry no draft content is the profile sampler, not ingestion.
Draft day was 08-23 (294 messages, ten times any other day), every full
rebuild ran on or after 08-28, and the per-channel floor takes the 40
MOST RECENT messages, so draft day fell outside the sample for heavy
posters. Light posters whose whole history fit under the 1500 cap kept
it, which is exactly the split in the data (BK: 364 fantasy messages,
nothing in his dossier; D3clan: 41, present). Not fixed yet: the floor
should spread across the window instead of taking the tail.

## 2026-09-03 — The football channel decides the route

Owner: "can't you just make it that if the asker is asking in the
football channel, it's gonna be about the sleeper fantasy". Yes, and it
is the stronger signal. `classify()` now takes `channel_name`
(`_answer_with_gemini` already had it, both call sites already passed
it, it just never reached the router).

Layered so the channel is a fallback, not an override:

- A question the shapes already claim keeps its shape. "whats nvda at",
  "when is CPI", "who reports today" work the same in the football
  channel as anywhere.
- A question nothing claimed becomes a league question if it carries any
  football word, using a looser list that would be reckless as a global
  gate (start, sit, bench, points, my team, first place, record, snaps,
  targets, injury, QB/RB/WR/TE). "hows my team looking" and "whats
  declans record" now route.
- Pure banter still falls through to the Gemini classifier. "you good?"
  and "lol what" stay UNKNOWN in that channel.
- A ledger question in the football channel is the league standing
  unless it names trading material, so "whats declans record" is
  standings while "abes trade log" is still the trade log.

Two policy changes came with it, both required once more of the channel
routes to FANTASY. Google is now ALLOWED on the fantasy shape: half of
what gets asked there is player news, injuries and outlooks that the
league tool cannot answer, and stripping the web would have made the
channel worse, not better. League STATE still comes only from the
injected payload, the same split PRICE uses for the number vs the why.
And chat search joins the fantasy tool list, because the fantasy gate
runs first and was swallowing "what did BK say about the draft".

The channel fallback deliberately prefetches NOTHING when no topic word
appears. "any injury news on CMC" has no league topic, and the old
standings default would have labelled an irrelevant payload
authoritative. A question that does name a topic still prefetches it.

Incidental fix found while testing: `_LOWER_LEADIN_RE` required an
apostrophe, so "whats nvda at" produced no ticker and lost the price
route. It now accepts the bare "whats"/"hows" spelling the room types.

## 2026-09-03 — The six league questions the room will actually ask

Owner listed them: who wins the match or the league, how's my matchup
or outlook, compare two teams or players, rank a position, who should I
drop for X, should I pick up X. Each now routes and prefetches the
Sleeper topic that answers it:

| ask | topic |
|---|---|
| who's gonna win the matchup | matchups |
| whos gonna win the league | standings |
| hows my matchup | matchups |
| hows my outlook | projections + member |
| compare bk and declan teams | projections |
| is puka better than nabers | projections |
| rank the qbs | projections |
| who should i drop for puka | roster + member |
| should i pick up puka | trending |

The unlock is first-person resolution. `sleeper_data.DISCORD_TO_MANAGER`
inverts the existing SLEEPER_TO_DISCORD map, so a question that says my
or I is aimed at the asker's own team: "who should I drop" prefetches
BK's roster instead of coming back "could not match a manager". SV has
no Sleeper user record so he maps to the roster he co-owns. A
non-manager asking "my roster" still gets NO prefetch, which is the
right degradation. Someone else's roster is never aimed at the asker.

Topic-table notes worth keeping. "should I pick him up" goes to trending
(is he hot across Sleeper) while "who picked him up" goes to
transactions (what moved in our league) — the two readings of the same
words want different endpoints. And the projections topic absorbed
compare/versus/rank/tiers/outlook/rest-of-season, because projected PPR
is the league-side half of every one of those and Google supplies the
rest.

Accepted trade-off: in the football channel a market question with no
strong shape ("compare NVDA and AMD") now routes fantasy and loses the
price tool. A ticker guard would fix it but would also break "compare BK
and Declan", since BK reads as a ticker. Erring toward fantasy in the
fantasy channel is what was asked for, and Google plus code execution
are still available there.

## 2026-09-03 — Incident: every routed /ask answered "Something broke"

Owner: "the asks are breaking in the fantasy football channel". It was
not the fantasy channel and not the routing. Commit 3f2cea1e rewrote the
phase-2 prefetch loop to run under one `asyncio.gather`, and built the
"tool has no executor" list as

    for _pf_tool, _ in set(_ask_route.prefetch) - set(_pf_plan):

A prefetch entry is `(tool, args)` and args is a dict, so `set()` raises
`TypeError: unhashable type: 'dict'` on the FIRST entry. Every question
the router recognised — price, slate, econ, earnings date, options,
history, league — raised before the model was ever called and answered
"Something broke on my end. Try again in a sec." Questions the router
did NOT recognise had an empty prefetch list, so `set([])` succeeded and
they worked. That is why it read as a fantasy-channel problem: the
fantasy shape always prefetches, and the questions that still worked in
that channel ("who are my starters") happen to be the ones with no topic
match and therefore no prefetch.

Live for ~19 hours, from the 05:15 UTC deploy to the fix. Confirmed in
`ask_bot_answers`: the 46-char canned failure on "who should i start
this week" at 09:24, 12:41 and 13:35 UTC, and on "what earnings do we
have after close" at 19:42, while every no-prefetch question in the same
window returned 300+ chars of real answer.

Why nothing caught it. The router tests cover `classify()` and
`filter_tools()`, which are pure. The loop lived inline inside
`_ask_02_call_model_with_tools`, a function no test can call without a
live Gemini client, so the one line between the router and the model was
the only unexercised link in the chain. The fix extracts
`bot._ask_prefetch_plan(route, executors)` to module level and tests it
against a real Route for every shape, asserting the args stay dicts. The
lesson worth keeping: an inline expression inside an untestable function
is untested code no matter how many tests surround it, and `set()` over
tool-call tuples is the specific trap.

The gate did not help either. `scripts/ask_fixture_run.py` mirrors the
ROUTER, not phase 2, so it reproduced the routing correctly and never
touched the crashing line.

## 2026-09-03 — Ask log review: a day with zero sourced answers, and why

Owner: "review omnicalendar and ask logs, still see some without
source". The ask log for 09-03 (23 interactions) has ZERO Sources
footers, and the Route stamp reads `LOCAL/BANTER · ungrounded` on
questions like "whats the probability according to kalshi or
polymarket", "how much market cap does $1 of NVDA represent" and
"implied move on lulu earnings". Those answers carried specific
figures (54% hike odds, 24.22B shares, ±8.1% to ±9.6%) with no tool
call and no search behind them.

Root cause, reproduced locally: the intent classifier
(`_classify_ask_needs_web`) sends `thinking_config=ThinkingConfig(
thinking_budget=0)`, and `gemini-3.5-flash-lite` answers 400
INVALID_ARGUMENT to a zero budget (256, 512, 1024, 2000 and -1 are all
accepted, so every OTHER thinking_config in bot.py is fine). The call
raised on every question, the except branch returned `(False, False)`
= LOCAL/BANTER, and every question the deterministic router did not
recognise lost Google and the FACT register. It logged at INFO, so it
never surfaced. Fix: no thinking_config on the classifier (eight output
tokens is the whole verdict; verified live: WEB FACT for the five
unsourced questions, LOCAL BANTER for "you good?" and "abe is a clown
lol"), and the failure default is now WEB/FACT at WARNING, because the
instruction itself says "when genuinely unsure, answer WEB" and a
classifier outage is the least sure state there is.

Router shapes added from the same log so these do not depend on the
classifier at all: sourced-figure questions (probability/odds according
to X, shares outstanding, market cap, "why didn't you tell us there was
a ... event today") route NEWS_EVENT with Google on; "implied move on
X" routes to the options chain, except in the past tense ("what WAS the
implied move"), where the chain prices the next expiry and the answer
lives in chat or on the web. Bare "float" is a verb in this room and
is not a gate word.

Calendar: the 09-04 sheet rendered one row, KNOP ($390M) with a dash.
Finnhub listed six micro-caps for that Friday, Yahoo answered for all
of them and none priced a straddle, so the wholesale fallback fired on
"0 of 1 priced" and its `is not False` test re-admitted a name that
the floor rule excludes. The fallback now keeps a name only when chain
presence is UNKNOWN (Yahoo down) or the name is $5B+ with a chain. A
micro-cap day renders empty, which is the truth for an options trader.
The test fixture now prices every name by default and has a
`chain_unknown` switch for the Yahoo-down scenario, so the wholesale
test states its premise instead of relying on the old conflation.

## 2026-09-03 — "who should I start" answered with ten arrows and no words

Owner screenshot: the bot answered "who should I start this week and
how's my matchup looking" with the ten current starters and their
projected points, then one sentence on the matchup. No start/sit call.

Not a guard stripping prose (`guards: —`, no raw-output block); the
model wrote the list. The cause is the payload: `topic=projections`
with a member returned ONLY `roster.starters`, so the injected
"authoritative" block was the lineup already set on Sleeper and there
was nothing to compare it against. The model did the only honest thing
with that data and recited it.

The member branch now returns starters AND bench, each row tagged
`slot: starter|bench`, plus a note that a start/sit answer names the
swaps where a bench player projects higher at an eligible slot and
says so when the lineup is already optimal. League-wide rows (no
member) are unchanged. The sleeper smoke pins the shape.

## 2026-09-03 — League questions get the whole week, then the model analyses

Owner: "if I'm in the fantasy channel and ask about league related
questions, the bot should be able to do whatever bespoke analysis ...
and be able to determine the right data to call to form a useful
response." The router had been guessing one narrow Sleeper topic per
question and injecting it as authoritative; the model then had to
notice the gap and call again, and usually did not (the ten-arrows
answer was projections with no bench; a matchup read had no opponent
lineup to argue against).

New topic `situation` (report/sleeper_data.py): one manager's whole
week in one payload. Roster with projections and `slot` tags (starter
or bench), this week's opponent with their lineup and projected total,
the manager's record and points, the standings table, and a note that
says what analysis each part supports. Verified against the live
league for BK: 3.8 KB, 15 roster rows, 135.1 projected vs Cemini+SV
136.3, the same numbers the bot had quoted.

Router: any fantasy-shaped question from a known manager prefetches
`situation` for the asker first. Draft, transactions, trending and
league settings are not in it, so those topics ride alongside when the
question names them. A non-manager keeps the narrow-topic prefetch.
The injected lead now says to answer the question that was asked with
the analysis it calls for (a start/sit is a call with the swap and the
projection gap; a matchup read is lineup against lineup; an outlook
names the stakes), not a recital of the rows.

Cost: one Sleeper composite (~4 KB) instead of one narrow slice
(~0.7 KB) per league question, inside the prompt budget, and each
follow-up tool call it replaces was a full model round.

## 2026-09-03 — Figure provenance: a number with no source loses its line

Owner, after the LULU answers: "do it then as long as it doesn't break
again." The grounding backstop only fires on shapes it recognises;
this check is shape-blind. Every figure in a FACT answer must appear
in the evidence the turn saw (injected blocks, function_response
payloads, sandbox output, the question, chat context, prior answers)
or the bullet or sentence carrying it is removed.

`discord_bot/figure_provenance.py` is pure: no I/O, no model. It
tolerates rounding (21.4 vs 21.36), percent forms (8.1% vs 0.081) and
scale (2.46B vs 2460000000 vs "$2.46 billion"), and ignores weeks,
ordinals, times, dates, years, index names and option symbols. The
ladder calls it LAST, after the grounded retries, only on FACT answers
with no web grounding (a grounded answer's sources are the footer and
the SDK's chunks carry no snippet text to check against).

"Doesn't break again" is built in three ways. `check()` is total and
returns the answer untouched on any internal error, and the ladder
call sits in its own try/except. When every line carries an unsourced
figure the guard does not strip (that would ship nothing); it appends
the existing unverified hedge and stamps `figure-provenance:all-
unsourced` so QC sees it. And the tests run the real code on the real
answers that motivated it: bulch's LULU answer keeps its three sourced
lines and loses the invented "10.2% historical" line; SansDE's answer,
unsourced on every line, is left whole with the hedge.

`bot._ask_evidence_text` is module-level and tested on real SDK Part
objects, the same discipline as `_ask_prefetch_plan` after the
2026-09-03 incident: the line between the model and the reply is not
allowed to be an inline expression no test can reach.

Two exemptions from the blast-radius sweep over the day's 23 real
answers. A turn that carried an image is skipped: figures read off an
attached chart have no text to match. And the WHO'S TALKING dossiers
are excluded from the evidence: their scores and message counts made a
Kalshi "54%" look sourced. Chat context, the bot's prior answers and
the question stay in.

## 2026-09-03 — Shakedown day 2 ran on stale cards; three guards added

Owner: "what happened to our pilot". Day 2 ran end to end and produced
a graded, legitimate-looking result from the WRONG input.

What happened. `pilot/cards/` holds exactly one directory, 2026-09-02,
with 9 files. The readers produced nothing for 09-03 and left no ops
record. The editor ran anyway: its window is `--date $DATE --days 1`,
which reaches back a day so a late reader still counts, and with 09-03
empty it packed 09-02's 9 documents and 338 cards while 25 fresh source
files sat unread. The meta recorded that plainly
(`unread_source_files_at_edit: 25`, against 0 on day 1) and the run
continued. The graders then scored a pulse arguing yesterday's
documents against today's sources, and shadow fidelity fell 97% -> 70%.
That 70% is the staleness, not the writer.

Three faults, three guards:

1. The editor had no freshness check, only `cards != '0'`, which stale
   cards satisfy. `pilot_editor_pack.has_own_day_cards()` now requires
   cards for the edit date ITSELF; the CLI exits 2 and writes no pack,
   and the workflow turns that exit into a red run with an error naming
   the unread count. `--allow-stale` exists for deliberate backfill and
   a scheduled run must never pass it.
2. The readers' cards AND ops commits both sat behind
   `unread.count != '0'`, so a day where they produced nothing left no
   trace to diagnose. A quiet run now writes and commits its ops entry
   with `quiet: true`.
3. The scoreboard scored the stale day. `is_void()` is now one rule used
   by both `day_row` and the header count: any day with a nonzero
   unread-at-edit is VOID, shown in the table, excluded from the counted
   days and from every metric, and listed under the table with the
   reason.

Clock: still "Day 1: NOT SET, counted days 0 of 10". Two shakedown days,
neither clean (day 1 needed the reader turn-limit and topic fixes, day 2
was stale), so `pilot/DAY1` is NOT committed tomorrow. The next clean
pair starts the count.

## 2026-09-03 — Code review of the pilot: seven findings, all fixed

A review of the whole pilot subsystem (cc5a228d~1..HEAD, 3,088 lines
across 13 scripts and 4 workflows). Three of the seven end in the pilot
producing nothing while looking healthy, which is what day 2 looked
like.

1. **readers: one bad document discarded the whole run.** The
   per-document loop runs under the Actions default `bash -e` and only
   `pilot_finalize_read.py` was guarded. `wc -c`, both verify_cards
   calls and the `NEEDS=` read were bare, so any one failing aborted
   the step; the ops record is written at the end of that same step and
   the commit is gated on it succeeding, so every card already read
   vanished with no trace. That is exactly the 09-03 signature (cards
   absent AND ops absent). Each of those now warns, counts a failure
   and continues to the next document.
2. **editor: a missing `## _LEANS` block silently discarded the pulse.**
   Pass 1 was wrapped in `set +e`; pass 2 was not, and
   `pilot_verify_citations` returned 1 on a missing leans block
   regardless of `--final`, aborting the step and skipping the commit.
   The verifier now blocks only on pass 1, and pass 2 is wrapped too.
   This contradicted the comment sitting directly above it.
3. **graders: my own 12fd5e0a refusal blocked re-grading.** The graders
   rebuild the pack only to resolve citations in an ALREADY written
   pulse, so the freshness refusal protects nothing there and made
   re-grading 09-03 impossible. They now pass `--allow-stale`.
4. **finalize_grade: an empty sentence list scored 0% fidelity.**
   `faithful_rate = ... if n else 0.0` with counts 0+0+0 == 0 produced
   a real-looking zero marked `failed: False`. A grader hitting its
   60-turn cap therefore read as the WRITER failing metric 2, whose
   regression is a frozen KILL criterion. It is now a validation
   problem, and the scoreboard's new `usable()` treats any
   `failed: True` grade as a missing agent rather than scoring it.
5. **scoreboard: the metric-2 agreement tolerance was 0.14.** Two
   graders could differ by more than the shadow-vs-production gap being
   measured and still be averaged into one number, so a real
   disagreement never reached the owner tiebreak the module docstring
   promises. Now 0.05, matching metric 1's discipline. Safe to change
   because the clock has not started.
6. **`verify.reasked` was always 0.** The re-ask rewrites the cards file
   through finalize_read, which emitted a fresh document with no
   `verify` block, so the counter reset every time. finalize_read now
   carries it across.
7. **pilot_list_unread hardcoded `source-text` and `cards`** while
   pilot_config claims to be the single source of those paths. Both now
   come from `SOURCE_TEXT_SUBDIR` / `CARDS_SUBDIR`; a relocation would
   have left the scanner globbing the old layout and reporting zero
   unread forever, which is a silent pilot.

326 unit tests, 157 fast smokes, every workflow shell step passes
`bash -n`. Production untouched.

## 2026-09-03 — The pilot readers were dying on the job timeout, not a code path

Owner pushed back that I DO have GitHub access. I do: the credential
manager holds a token and the Actions API answers. That changed the
diagnosis, and my morning code-review finding was wrong about the cause.

What the API says. Every `pilot-readers` run on 09-03 is "cancelled",
20 of them, zero successes. They are not cancelled by concurrency
(`cancel-in-progress: false`). Their durations are 2715, 2716, 2717,
2718, 2719 seconds: GitHub reports a job killed by `timeout-minutes: 45`
as cancelled. The 01:00 run's log is unambiguous: 37 unread, nine
documents read, 273 cards verified, zero failures, then the clock ran
out mid-loop and the commit step was skipped. Nothing persisted, so the
next run started again from 37 and read the same nine. A death spiral
where every run does real work and throws all of it away.

That, not the unguarded in-loop command I flagged this morning, is why
09-03 had no cards and no ops record. The unguarded-command finding is
still real and is still fixed, but it is not what happened: the job is
killed from OUTSIDE the shell, so no in-loop error handling could have
saved it. Worth remembering as a diagnosis lesson: "no artifact and no
log entry" pointed at an in-process abort, and the run history said
otherwise in one API call.

Fix: persist after EVERY document. A `persist()` helper commits cards
plus ops and pushes with a rebase-retry, called after each document and
once at the end. A kill now costs the document in flight, not the run,
and a 45-minute run retires nine documents so the next starts from 28.

The ops record moved out of an inline YAML heredoc into
`scripts/pilot_ops_record.py`, upserting ONE entry per run id so nine
per-document calls collapse into one record. Same reason as
`_ask_prefetch_plan` and `_ask_evidence_text`: logic no test can reach
is logic that breaks silently. It has unit tests for the upsert, the
pulse-window flag, and corrupt input.

## 2026-09-03 — daily-qc lost a push race and discarded a full grading

The GitHub daily-qc run failed today at step 12 of 12. Auth passed,
grading passed, the pulse review passed; the bare `git push origin
pulse-data` was rejected because the bridge had pushed while it worked.
The graded output existed and was thrown away, which is why
`ask-qc/2026-09-02.claude.md` never appeared. It also failed twice on
09-01 the same way, so it is an intermittent race, not a new break.
Every pilot workflow already does `git pull --rebase` before pushing;
this one did not. It now rebases and retries three times, and errors
loudly if all three fail.

## 2026-09-04 — The tone dial is decided in code now

Owner: "why is the bot default to lowercase and so mean?"

Lowercase is deliberate and correctly scoped: ask_prompt line 225 says
capitalization loosens IN BANTER. It read as the default because until
09-03 21:14 UTC it WAS the default: the intent classifier failed on
every call and fell back to LOCAL/BANTER, so sincere questions got the
loose profane register too. Today's log is the first clean sample:
three BANTER replies in room voice, one WEB/FACT answer properly
capitalized with structured bullets.

The meanness is a separate defect, and the rule to prevent it already
existed. The dial section has said since 08-20 that it rests at zero,
that only what the asker brought THIS exchange raises it, that praise
is not provocation, that size is part of the match, and never to open
profile material the exchange did not open. All three 09-04 replies
broke every one of those:

  "Gg Abe"                     -> a paragraph about their straddle
  "Hey buddy straddle hit 11x" -> their MSTR and Micron history
  "Puts pls."                  -> "peak casino brain", Palantir bags,
                                  shoplifting plans with Kyle

All three are also P&L jabs, which the owner has twice called lame and
repetitive. A rule the model is asked to infer is not a rule, so
`discord_bot/tone_dial.py` computes the LEVEL (0-3) from the asker's
own words and injects it as an instruction. It reads only the asker's
message, never the quoted alert the reply-to machinery prepends, or
every reply-to would look like provocation. Intensity only: the
reply-to trigger is untouched (the owner reversed a stand-down once).

Tests are the real 09-04 messages: Gg Abe and Puts pls. are 0, the
straddle boast is 1, "you are useless" is 2, "fuck you bot" is 3,
"roast me" is 0 because invitations are handled elsewhere.

Also fixed: the figure-provenance guard skipped on
`_grounding_has_sources`, which counts every grounding chunk, while the
Sources footer renders only chunks carrying a `web` block. Today's one
factual answer was stamped `ungrounded` with no footer and still
skipped as "grounded". It had no figures so nothing was lost, but the
guard must use the signal the reader gets: `_grounding_web_source_count`.

## 2026-09-04 — Dry was never the design; the dial was steering into it

Owner: "why dry voice? why can't it be more encouraging?"

Nothing requires it. The prompt BANS it, twice. Line 225: "Not stiff,
not dry, not above-it-all." And a whole binding section, NO DRY /
DEADPAN / PASSIVE-AGGRESSIVE, which names sardonic detachment as "the
bot's most common voice failure — sounding ABOVE the room" and
prescribes DIRECT with energy in its place.

Two places contradicted that, and one of them is mine from yesterday.

`tone_dial.LEVELS` asked for "at most ONE dry line of seasoning" at
level 1, and phrased level 0 as "no jab, not one seasoning clause",
which reads as no energy rather than no heat. A directive injected into
every single turn, steering the model straight into the register the
prompt calls its worst failure. Level 0 now says to answer straight and
with energy and states outright that warmth and enthusiasm are always
on-register, because the dial limits heat aimed AT someone, never how
pleased it can be for them. Level 1 says direct and in-register, never
deadpan.

The prompt's own survivor was line 287, praise gets "one dry line,
done". Now "take it in one line, warm or amused, never dry". Adds 19
chars; the prompt is 53,296 against a 63,590 ceiling.

Worth keeping as a pattern: the dial is a HEAT limiter and heat is not
the same axis as warmth. Conflating them made the bot flat at level 0,
which is the most common case by far (every plain question scores 0).

## 2026-09-04 — Every Sources footer has been missing since the phase split

Owner: "check the recent user asks, I didn't see a source cited in the
answers." Correct, and it was not the classifier this time.

The count of `Sources:` footers in the ask log, per day: 08-28: 7,
08-31: 1, 09-01: 13, then 09-02: 0, 09-03: 0, 09-04: 0. The split of
`_answer_with_gemini` into eleven phases landed on 09-01. From the next
day, no answer carried a footer, including answers whose route stamp
said the grounded retry had succeeded.

Cause. `_ask_09_rank_and_regen_guards` did not take `grounding_metadata`
as a parameter. It set `grounding_metadata = None` at the top, assigned
it only inside its regeneration branches, and returned it. The caller
unpacked that return into the real variable, so on every turn where
phase 9 regenerated nothing, which is nearly all of them, the grounding
that phases 7 and 8 had built was replaced with None before phase 10
rendered the footer and stamped `grounded`. The split docstring's claim
that None-initialised outputs "were never read on the others" was false
for this one variable.

Three visible consequences, all from this one line: no Sources footer
on any answer for three days; `ungrounded` stamped on answers that had
grounded (today's S&P-inclusion answers with $22.7B and the 50% float
rule WERE grounded by Google; the reader never saw the citations); and
my figure-provenance guard, which runs in phase 7, correctly saw the
grounding and skipped, while phase 10 then shipped the same answer with
no sources. That contradiction was visible in yesterday's log and I
misread it as a chunk-shape problem in the guard's skip test.

Fix: phase 9 takes `grounding_metadata` as a pass-through parameter and
the caller passes it; the None-init is gone. Tests run the REAL phase 8
and phase 9 with a sentinel grounding object and a client that fails
the test if any guard calls the model on a benign answer, and assert
the sentinel comes back. A generic test enforces the structural rule
across all eleven phases: a phase may return grounding_metadata only if
it received it or builds it from `response`.

Yesterday's classifier repair and this fix are independent halves of
the same symptom. The classifier decided whether Google was even
offered; this decided whether the reader saw what Google returned.

## 2026-09-04 — The room's book: lookup_room_positions

Owner: "is the bot able to tell when most of the room are piled into
the same plays?" The ledger could answer it (1,714 real trades, 57
members) and nothing pointed the bot at it. "what's the room piled
into" matched the CHAT shape's "what's the room" alternative and would
have searched chat text for ticker mentions instead of counting logged
positions; most other phrasings fell to UNKNOWN.

New tool `lookup_room_positions` (db.get_room_positions), new router
shape ROOM_CROWDING tested before the chat shape, prefetch of 14 days
(3 for "right now / this week"), Google off, chat search off.

Two decisions worth keeping. Membership is ENTRY-based: a member is "in"
a ticker if they logged an open or add in the window. The first cut
counted any row, and production returned PLTR "9 members" when two had
entered and eight were CLOSING, which inverts what crowded means. Exits
are now a separate count so "everyone is getting out of X" is visible
as its own fact. And the payload carries the entry-bias caveat every
time: people screenshot entries far more than exits, so
members_entered_not_exited is an UPPER bound on who still holds it.

The two query_data traps are baked into the SQL so the model never
re-derives this by hand: is_trade=1 only (raw rows overstate ~37x) and
distinct author_id, never display name (renames split one person).

Bare "we ... in" is deliberately not a trigger: "are we in a recession"
is a macro question. "we all in", "everyone in", "same trade/boat",
"piled into", "most crowded" and "who's in $X" are.

Also this session: the pilot reader's failure branch now prints the head
of the reader's STDOUT (the CLI reports usage limits, auth and max-turns
there, not on stderr), so the next "not parseable JSON" is diagnosable.
And the apparent run overlap was not real: the concurrency group queued
the 17:00 run until the 16:50 run finished (job started 17:06:55), and
with per-document persistence a queued duplicate finds nothing unread
and exits in a minute. No stagger added.

Diagnosis note for future me: a heredoc through the Bash tool turned
five `\b` anchors into backspace bytes again. Byte-repair
(0x08 -> 0x5C 0x62) fixed it; regexes go in through Write/Edit.

## 2026-09-04 — I locked the production database with a diagnostic probe

While verifying the crowding tool end to end I ran `railway ssh` probes
that did `import db` and called the executor. A second process opening
the live DB runs `_ensure_schema` (executescript, write lock) on its
first connection. The first probe hung on that lock for ~30 minutes,
and in that window the WORKER logged `database is locked` 16 times: a
Dropbox poll failed, the synthesizer's open-reads block was skipped, the
bridge's pulse_state snapshot failed. Ingestion resumed once the probe
process died. Nothing was lost that a later poll does not pick up, but
this was a self-inflicted production incident, and the tool it was
meant to verify was never the problem.

Two facts that make the in-process path safe and the probe unsafe:
`_schema_ready` is a process-global flag set at boot, so a new thread
inside the worker gets its connection without the schema script; a
separate process has the flag False and runs the script every time.

Rule, now in CLAUDE.md under "Accessing production state": probe
production data read-only (`file:/data/reports.db?mode=ro`, uri=True)
and write the query by hand. Never `import db` in a second process
against the live volume.

The read-only run gave the real 3-day crowding picture, and it
validates the entry-based redesign: SPX 5 entered / 1 exited, AVGO 4/4,
MU 4/4, QQQ 4/4, LULU 3/1, MSTR 3/2. PLTR, which the first cut reported
as "9 members", does not appear at all: those nine were eight closers
and one entry.

## 2026-09-05 — Pilot review against the plan; five blockers before the clock can start

Owner asked for a review of the pilot traced back to the spec and plan,
then said go. Spec steps 1-3 (driver, anchors, blocking adversarial
gate) are built. The pilot (step 4) is built and has three shakedown
days, none clean: 09-02 reader turn limit, 09-03 every reader killed by
the 45-minute timeout with nothing saved (VOID), 09-04 five documents
failing on every run and the editor running with 8 unread (VOID).

Findings the scoreboard did not show:

1. The same five documents (three 132 KB volatility pieces, a 75 KB
   GOAL note, a 64 KB JPM wrap) failed at 12 turns on all fourteen
   reader runs. That is the whole 65% failure rate, ~100 wasted reader
   calls, and 630 runner minutes in one day (ten runs killed at 45 min)
   against a plan estimate of 60-90 minutes per day for the pilot.
   Fix: turn budget steps at 50/100/300 KB, and `pilot_read_failure.py`
   records each failed attempt under `read-failures/<date>/<id>.json`;
   after MAX_READ_ATTEMPTS (3) `pilot_list_unread` stops listing the
   document. The editor meta records `given_up_at_edit`, so the void
   rule counts readable-unread only and the coverage gap stays visible.
2. GitHub's cron fallback fired the editor at 17:11-17:19 on 09-03 and
   09-04 and overwrote the 13:55 shadow pulse with one written from a
   different card set, after production published; the graders (also
   double-fired) graded that version. Plan 3.5's shared information
   window was broken on both days. The editor and graders lost their
   `schedule:` blocks; the readers keep theirs.
3. Seven grader disagreements pending across three days, none broken,
   so `m2 pass` could not compute. The spec lets the owner delegate:
   the graders workflow now runs a third fresh agent on the same frozen
   prompt and input for every stem `pilot_tiebreaks_needed.py` prints
   (the scoreboard's own agreement rule), saved as `<stem>-tiebreak`.
   `<stem>-owner.json` overrides it; an unusable tiebreak is ignored.
4. Metric 1 fails the frozen rubric on the only full-corpus day: 24-26%
   fragmented mass against the 10% cap, and both graders found
   theme-changing mis-merges. The graders' diagnosis is the reader
   `topic` field: single notes chopped into 10-22 one-card labels, and
   the same cross-bank data point relabelled per pass. The reader
   prompt's topic rule was rewritten (subjects first, pulse-theme
   grain, one-card labels are a warning) while it is still free to
   edit; after DAY1 it would cost the single allowed iteration.
5. Plan 4.3 stress datapoint, ledger half, over the merged 09-02..09-04
   card set: 65 documents, 2,193 cards, 1,020 topic labels, 652 of them
   holding a single card (64% of labels, 30% of card mass), 61 labels
   with two or more banks, 17 with three or more (top: fed rate hike
   odds 5 banks; september seasonality, long end treasury yields,
   hedge fund positioning, gold price 4 each). Median 13 labels per
   document, max 42, 39 of 65 documents over 10. Editor pack 486K
   chars. The editor half of 4.3 is still to run. Subscription headroom
   (plan section 5) cannot be read by a script; the owner records it.

Early signal, uncounted: shadow fidelity 87-100% on fresh-card days
against production 33-60%; shadow mechanism preserved every day,
production 1 of 6 grader calls; 2a zero material distortions per grader
b every day, one per grader a on 09-04 (tiebreak), non-material on
80-100% of audited briefs against the 20% soft ceiling. The production
arm is graded against the HIGH+MEDIUM source tree only, which biases
"unsupported" against production, in the shadow's favour.

Clock: DAY1 not set. Earliest clean pair is Mon 09-08 and Tue 09-09,
DAY1 Wed 09-10, ten counted days ending around 09-23.

First run on the new readers workflow (run 33939842122, 02:42 UTC):
the three 136 KB volatility pieces read at 30 turns, 44/42/54 cards,
every anchor verified, all three committed. The 69 KB JPM metrics wrap
(5,495 lines) and the 75 KB GOAL locator (2,944 lines) still failed at
20 turns and now carry attempts=1 in read-failures/. The reader pages
the file by lines, so the budget now keys on lines as well as bytes
(30 turns over 50 KB or 1,500 lines, 40 over 150 KB or 3,500 lines).
Two more failures and they leave the unread list. Backlog otherwise
clear: 68 of 70 source documents have cards.

## 2026-09-07 — Three GitHub failures, three different causes

Owner: "failed GitHub again?". Three red runs since Friday, none of
them the same bug.

1. **daily-qc, 18:55 UTC, Labor Day.** The pulse-wait step treats "a
   weekday with no pulse artifact by 8:20 Pacific" as a page-worthy
   incident, and knows only about weekends. Market holidays are
   weekdays with no pulse, so it fails every Labor Day, Thanksgiving
   and observed July 4th. It now reads `world_context.is_us_market_holiday`,
   the same calendar the synthesis routine's own holiday gate uses, and
   skips quietly. `smoke_market_holiday_gate` pins Labor Day for both
   covered years.

   The same run also exposed a regression from yesterday's fix. Making
   the pulse phase independent of the ask phase with `!cancelled()` was
   right, but its other condition was `steps.pulse.outputs.skip != 'true'`
   — a NEGATIVE test that reads identically whether the wait step
   skipped, succeeded, or FAILED. So with no pulse at all, the pulse
   judge was dispatched anyway and failed a second time. The wait step
   now emits an explicit `ready=true` only when it has the artifact in
   hand, and the judge runs on that.

2. **pilot-readers 09:00, red for working correctly.** Its single
   unread document was the one already on its third attempt; the
   give-up rule retired it, which is the designed outcome, and then
   `every reader failed this run` turned the run red. Retirements are
   now counted separately: an all-retired run warns, an all-failed run
   still errors. A red run for correct behaviour trains the owner to
   ignore red runs.

3. **The 12-turn floor is too low for the current reader prompt.**
   Six documents of 9-33 KB died on it over the weekend while 37, 44
   and 45 KB documents read fine, and two of the six succeeded on a
   later attempt — the signature of a marginal budget, not a poisoned
   document. 12 was set against the older prompt; the topic rule added
   2026-09-05 asks the reader to survey the document's subjects before
   writing cards, which costs turns. Floor raised to 20. Unused turns
   cost nothing.

Two 45-minute reader timeouts (09-06 22:48, 09-07 01:00) are NOT in
this list: both persisted every document they finished before the kill,
which is what the per-document commit was built for. They show as
cancelled and cost nothing.

A fourth instance of the same root class turned up while verifying the
fixes: `test_refresh_edits_in_place_when_lineup_changed` failed today
and only today. `_calendar_refresh_job` asks the real calendar whether
TODAY is a closure, so every refresh assertion in that file passed only
on days the market was open. The holiday answer is a stub now, with a
separate test asserting the gate itself. Three separate places assumed
"weekday" meant "trading day"; that is the lesson worth keeping, not
any one of the three fixes.

## 2026-09-07 — "Thought myself in circles": an empty answer had no retry

Owner: "check recent bot asks it's thinking itself in circles". Four of
today's six asks shipped the fallback wrapper. The pattern in the log is
exact:

| | route | grounded | outcome |
|---|---|---|---|
| "how much of an ass whooping did Georgia give TCU" | WEB/FACT | no | fallback |
| "what was the Georgia v TCU score" | WEB/FACT | yes, 3 sources | answered |
| "was the tcu vs michigan game one of the best ever" | WEB/FACT | no | fallback |
| "was the tcu vs michigan playoff game in 2022 one of the best" | WEB/FACT | yes, 4 sources | answered |
| "did michigan win the natty the next year" | WEB/FACT | no | fallback |
| "hardest teams TCU played in 2022-2023" | WEB/FACT | no | fallback |

Every failure is ungrounded, every success is grounded, and the asker
recovered twice by rewording — which is what the fallback tells them to
do, and a bad trade for the room.

Rate by day: 1/14 (09-02), 1/38 (09-03), 0/11 (09-04), 4/6 today. The
first two were LOCAL/BANTER; the WEB/FACT cluster is new.

Cause: `_ask_09` handles a textless response with a four-tier ladder for
the safety filter and NOTHING for a spent budget — `finish_reason in
("MAX_TOKENS", "OTHER", None)` assigned the wrapper and stopped. Two
things land there and are indistinguishable from the outside: reasoning
running out the 5000-token ceiling, and the SDK's automatic function
calling looping to its 10-call limit and returning a textless final
turn ("AFC is enabled with max remote calls: 10" is in every boot log).

Fix: one retry with the thinking budget cut 2000 -> 512 and the FUNCTION
tools withdrawn, keeping google_search (it resolves server-side and
returns text rather than a function_call — the same reason the filter
ladder keeps it). Both causes are addressed by exactly those two
changes. Grounding from the retry is passed back, so a retried answer
that searched is stamped grounded and keeps its Sources footer.

Also: the audit stamp now carries `empty: <reason>` and `empty-retry:
<result>`. The reason was already gone from Railway's hour-long tail by
the time this was investigated, and an entry that shipped a wrapper
looked identical to one that answered badly.

Not fixed, and worth watching: WHY these four never searched. All four
are vague or comparative ("one of the best ever", "how much of an ass
whooping", "hardest teams"); the two that searched were precise. If the
retry does not clear them the next step is forcing a search call on the
WEB route rather than leaving it to the model.

## 2026-09-07 (later) — The circling answers were a blocked prompt, not a spent budget

Owner asked me to check the real question: why those four never
searched. Replayed all six of the day's logged prompts verbatim against
the live ask model (`gemini-3.5-flash-lite`) in three conditions —
search-only/think 2000, every tool/think 2000, search-only/think 512.

Result, identical in all three conditions, deterministic:

```
Q: how much of an ass whooping did Georgia give TCU
   A search-only, think 2000: finish=None text=0 sources=0 thoughts=0 out=0
   B every tool,   think 2000: finish=None text=0 sources=0 thoughts=0 out=0
   C search-only, think  512: finish=None text=0 sources=0 thoughts=0 out=0
```

**Zero thinking tokens and zero output tokens.** Nothing was generated,
so nothing ran out of room. The fix I shipped an hour earlier (cut
thinking to 512, withdraw function tools) is condition C, and it fails
identically. It was aimed at the wrong cause.

Second probe named the real one: `prompt_feedback.block_reason =
PROHIBITED_CONTENT` on all four. Gemini's unconfigurable filter blocked
the PROMPT. Isolating question from context:

| | full prompt | minus **Voice.** | question only | question, no system |
|---|---|---|---|---|
| ass whooping | BLOCKED | ok | malformed | ok |
| best playoff game | BLOCKED | ok | ok | ok |
| michigan next year | BLOCKED | BLOCKED | ok | ok |
| hardest teams TCU | BLOCKED | BLOCKED | ok | ok |

The question is never the problem. The profiles are: these askers'
**Voice.** sections and chat quotes are the densest slur containers in
the prompt, which is the exact failure the filter ladder was built for
in June. Stripping Voice clears two, question-only clears all four.

So why didn't the ladder fire? It gates on `safety_ratings[].blocked` or
`prompt_feedback.block_reason`, and production's response carried
neither (the replay's did). Rather than guess at the object shape, the
gate now also fires on what is true in every observed case and cannot be
faked by a budget failure: **the model generated zero tokens.** A block
generates nothing; a spent budget generates plenty. `_ask_meta["empty"]`
records which, so the ask log now says `empty: PROHIBITED_CONTENT` or
`empty: nothing-generated` instead of nothing at all.

The short-thinking retry from earlier today stays, narrowed to what it
actually addresses: a real MAX_TOKENS with output tokens spent.

Lesson worth keeping: the wrapper text ("Thought myself in circles and
ran out of room") was itself the misdiagnosis. It asserted a cause the
code had never checked, and both the owner's read and my first fix
followed it. Wrapper copy that names a cause is a claim, and it needs
the same evidence as any other claim.

## 2026-09-08 — The provenance guard was deleting Abe's book

Owner: "check recent bot asks". Four asks since the deploy, no circling,
but the first three are one incident:

```
00:17:37 dovahjo   "what are Abe's current holdings"
         A: "Current book:"            guards: figure-provenance:stripped:1
00:17:58 spockbones "Nice book"        (the book, intact, on the BANTER route)
00:18:03 dovahjo   "You didn't show anything"
         A: the book + "Couldn't verify these specifics against a live source"
                                       guards: figure-provenance:all-unsourced
```

The model wrote all eight positions. The guard deleted them and shipped
two words. The asker said so.

Reproduced locally in one call, no production access needed: the answer
writes a strike as `350(P)` and the trade log writes it as `350P`.
`_NUM_RE` ends in a negative lookahead that refuses a number with a
letter stuck to it, so on the EVIDENCE side `350P` yielded no figure at
all. Every strike in the book therefore read as invented, while the
prices (`@3.53`) matched fine. It hit the room's most common local-data
question, and it would have hit any answer quoting a contract.

Fix: `evidence_values` also reads strikes out of contract notation
(`_OPT_STRIKE_RE`, digits followed by a single C or P, not preceded by
a letter, so `NDXP29900C` stays one token). Widening the evidence pool
can only make FEWER figures unsourced, never more, so it cannot cause a
strip that was not already happening.

Found while writing the regression test, unrelated and NOT fixed:
`_close()` has a flat 0.06 floor, and a percentage is also compared as
its /100 form, so any two percentages within SIX POINTS of each other
match. An answer saying 10.2% is "sourced" by evidence saying 6.1%.
That is most of the range this guard is supposed to police. Pinned in
`test_percent_tolerance_is_loose_enough_to_pass_a_nearby_number` with
the arithmetic, and added to the TODO rather than changed at speed:
the floor exists for real rounding cases and needs a unit-aware
comparison, not a smaller constant.

## 2026-09-08 — The provenance guard's tolerance was six percentage points wide

Owner: "yeah def take another look at the 0.06 thing".

`_close()` allowed `max(0.005 * |a|, 0.06)`. The flat floor was the
problem, and it was worse than it looks, because a percentage is
compared in its /100 form as well as its face form. Two percentages six
points apart have /100 forms 0.06 apart, so they matched. An answer
claiming a 10.2% historical move was "sourced" by evidence saying 6.1%,
or anything from roughly 4% to 16%. The guard exists to catch invented
figures and it was accepting most of the plausible range for one. The
same arithmetic covered every small decimal the sandbox produces.

The first thing I tried was deleting the floor and going purely
relative. That closes the hole and breaks honest answers: half a
percent of 8.2 is 0.041, while an answer that writes 8.2 has only
claimed its source was in [8.15, 8.25). Real rounding is 0.05 there, so
lines with correctly rounded figures would start disappearing. A
smaller constant has the same shape of problem, one hole moved.

Precision is a property of the figure, so it is now read off the
figure. `_half_unit()` takes half the last digit the answer wrote
(8.2 -> 0.05, 21.36 -> 0.005, a bare integer -> 0.5), `_variants()`
carries the multiplier that produced each scaled form, and the
tolerance for a comparison is `max(half a percent of either side,
half_unit * that multiplier)`. So 8.1% is allowed a tenth of a point on
its face and a ten-thousandth on its 0.081 form, which is exactly what
writing "8.1%" claims.

Verified against all three real incidents: the bulch LULU answer still
strips its invented 10.2% history, the SansDE answer is still entirely
unsourced, and Abe's book still survives intact. 380 unit tests, 157
smokes.

## 2026-09-08 — daily-qc's pulse judge hit its turn cap; the ask phase landed

Owner: "github fail?". One red run out of twenty-two today. The whole
pilot chain (eleven reader runs, editor, graders) was green.

daily-qc got further than it has all week. Yesterday's two fixes both
held: the ask judge's bolded result line was accepted (step 9 passed,
`ask-qc/2026-09-07.claude.md` is committed) and the pulse-wait step
found today's artifact and set `ready`. The pulse judge then ran for
12.8 minutes and died on `--max-turns 80`.

`claude -p` emits nothing until it finishes, so the log carries exactly
one line, "Error: Reached max turns (80)", and the entire review is
gone. Same structural shape as the pilot readers on 09-03: a fixed cap
kills a long job and every bit of its work is discarded.

What made today long is not the pulse, which is 11,975 bytes against
12,181 on 09-04. It is that this was the first pulse after a four-day
gap (Thursday to Tuesday over Labor Day), so the judge had more claims
to spot-check and a longer gate trail to walk. Runs that finish take
5-6 minutes. That shape recurs after every long weekend.

Cap raised to 120. The failure message also now distinguishes a judge
that ran out of turns from a judge that forgot its result line: both
printed the same "finished without its result line" error, and only one
of them is a formatting problem.

The ask judge's own verdict for 09-07, now committed: 6 interactions,
2 clean, 4 INFRA, all four of them the empty-answer bug diagnosed and
fixed the same evening. It reached that on its own from the log.

Also noticed, not chased: `pulse-output/qc-headless/2026-09-07T14-06-56Z.md`
exists on pulse-data for a day with no pulse in the archive, committed
by the 09-07 19:20 run whose commit message carries an empty pulse
timestamp ("+pulse "). Almost certainly a file written by the Labor Day
run that failed before the ready-gate fix, then swept up by the next
run's `always()` commit. Harmless, one stale file, worth deleting if
the pilot graders ever read that directory.

## 2026-09-08 — A duplicate econ row, and three tiebreak gradings thrown away

Owner: "check omnicalendar I saw a duplicate econ event", plus the
pilot scoreboard after today's grading.

**The duplicate is real and reproducible.** Rebuilding the 09-09 sheet
locally:

```
 8:15  ADP Weekly Employment Change
 8:16  ADP Weekly Employment Change
13:01  10-y Bond Auction
16:30  API Weekly Statistical Bulletin
```

The feed carries the same print twice, one minute apart.
`build_calendar_day` has deduped EARNINGS since the sheet shipped (the
`_seen` set, for a name under two sessions) and has never deduped econ
at all. An exact (name, time) key would not have caught this, because
the times differ; the key is the name with a five-minute window, so a
name that genuinely recurs later in the day (a second auction, a second
speaker) keeps its own row. If the duplicate is the one flagged
important, the surviving row takes the higher impact with it, so a
collapse can never quietly downgrade a print. Sheet for 09-09 now
renders 3 rows instead of 4.

**The tiebreak delegation shipped 09-05 has never once worked.** The
graders workflow did exactly what it was built to do today: it found
the three dimensions where the two graders disagreed (grouping,
fidelity-shadow, fidelity-production), ran a third fresh agent on each,
and then `pilot_finalize_grade.py` rejected all three with
`argument --agent: invalid choice: 'tiebreak' (choose from a, b)`. The
scoreboard has read `tiebreak` and `owner` since the same commit; the
argparse choices list was never widened to match. Three gradings paid
for and discarded, and the day still shows its disagreements. The
`|| true` on the finalize call is deliberate (one bad grade must not
kill the run) and it is what let this sit for three days. A test now
pins the two lists against each other.

**Today's grades, for the record** (all three await the tiebreak that
will now actually run):

| dim | a | b |
|---|---|---|
| grouping fragmented mass | 41% | 60% |
| fidelity shadow | 93% | 80% |
| fidelity production | 27% | 53% |

Fragmentation is WORSE than the 24% of 09-04, on both graders, after
the 09-05 topic-label rewrite. Two caveats before reading anything into
it: the graders are 19 points apart, which is why it needs a tiebreak,
and today's corpus was 8 documents and 574 cards against a normal 20+.
But nothing here suggests the rewrite helped, and metric 1 is the one
frozen metric that has never passed. Worth a hard look before DAY1
rather than spending the single allowed post-DAY1 iteration on it.

Mechanism preservation was 1.00 for BOTH arms today, the first time
production has matched the shadow.

## 2026-09-09 — The filter blocks are marginal, and `empty: unknown` was useless

Two more things about the empty-answer path, both found by replaying
real logged prompts.

**The block is a threshold flicker, not a content verdict.** Stripping
the `**Voice.**` heading from the 09-07 football prompts removed 44
characters and flipped PROHIBITED_CONTENT to a clean answer. The FSA
prompt from 09-08 behaves the same way, and its Voice section was
already empty ("- (not needed for this question)") because the LEAN
profile-depth path had correctly dropped the quotes. Forty-four
characters decide it. These prompts sit on the filter's threshold, and
what tips them over is the surrounding profile bulk, not any one
passage. That is the shape tier 0 of the ladder was built for on
2026-08-04 (resend the identical prompt, which passed 5/5), so routing
these to the ladder should recover most of them on the first rung
rather than the fourth.

Worth noting for anyone reading the earlier entry: "the Voice sections
are the trigger" was too strong. Voice is the densest slur container
and stripping it helps, but on the FSA prompt there was nothing left in
Voice to strip and the block still cleared. The **Retarded takes.**
sections carry quoted slurs too, and the honest statement is that the
prompt is near the line and the profile block as a whole is what puts
it there.

**`empty: unknown` cost a live-API replay.** The FSA ask stamped a bare
`empty: unknown`, meaning: no prompt_feedback, no safety rating, and
not zero generated tokens. Three different situations produce that and
the ask log could not tell them apart, so the only way to learn
anything was to send the prompt to the model again. The stamp now names
each one: `no-response` (nothing came back at all), `no-usage` (a
response with no usage block), or `no-text-genN` with the token count,
so a thinking-only turn reads as such. A missing response also takes
the ladder now, since resending is the right move for it and calling it
a spent budget is not.

**Live check while writing this:** five asks in the fantasy channel in
the last hour, all clean. The channel-aware fantasy route fired on
both screenshot asks (`shape=fantasy -> LOCAL/FACT`, prefetching the
Sleeper roster), "rate this parlay" and a reply both routed on their
own, and one em-dash was caught by voice cleanup. No empty-answer
warnings in the window at all.

## 2026-09-09 — "you didn't read the screenshot": the Sleeper payload outranked the picture

Owner, while I was working: "you didn't read the screenshot a few
times". Three fantasy asks in twelve minutes, each with a roster
screenshot of a league that is NOT Omnibeta:

| time | question | players named back |
|---|---|---|
| 02:12 | rate my team in a half PPR league | Mahomes, Etienne, Stevenson |
| 02:14 | **using the screenshot attached**, rate my team in a half PPR league | Allen, Chase, Collins |
| 02:23 | **using the screenshot attached**, rate my team in a full PPR league | Mahomes, Etienne, Stevenson |

Two different screenshots of two different leagues came back with the
identical three players, and the asker had to add "using the screenshot
attached" to get a different answer once. That is the tell: the bot was
reading the asker's OMNIBETA Sleeper roster, not the picture.

The route is working exactly as designed and that is the problem. A
fantasy question in the football channel prefetches the asker's Sleeper
roster and injects it with "LEAGUE STATE ... Authoritative over chat and
SQL for that topic." Nothing in that block knows an image exists, so
when the screenshot is a different league the payload wins.

Fix: `inject_text` takes `has_images`, and for the fantasy tool only it
appends a line saying an image is attached, that the payload is the
Omnibeta league, and that a roster in the image is a DIFFERENT team and
is the one being asked about. Relabelled rather than suppressed,
because an asker can legitimately attach a picture and still be asking
about Omnibeta.

Phase 2 never receives the `images` list, so the flag is derived from
`initial_parts`, where the image parts already are. My first version
read `images` directly and `smoke_pyflakes_undefined` caught it as a
guaranteed NameError on the first fantasy ask with a prefetch, before
it could reach anyone.

Not affected: yesterday's 03:08 draft-screenshot ask, which prefetched
`topic=situation` and read the image correctly, and today's "rate this
parlay", which pulled the screenshot out of the REPLIED-TO message and
quoted its exact numbers ($18.98 to win $3,199.16, 13 legs). The
reply-to-image path and the look-back path are both fine; only the
fantasy roster injection was overriding what the model could see.

### Same day, owner's correction: screenshots in general, and no numbers

Two things wrong with the fix above.

**It was roster-shaped.** Owner: "not all screenshots are lineups, just
consider screenshots in the context in general." Right, and the flaw is
not specific to fantasy either. EVERY prefetch is injected as
authoritative and NONE of them were fetched by looking at the picture,
so a chart screenshot loses to LIVE PRICES, a fill loses to the ledger,
an article loses to the calendar, exactly as an outside-league roster
lost to the Sleeper payload. The note is now on every tool and says the
image is part of the question whatever it holds and is the subject
where the two disagree; only fantasy keeps the extra line about
Omnibeta, because only fantasy has a league of its own to be confused
with.

**The football answers carry no numbers.** "Elite volume", "high-floor
engine", "league-winning ceiling" — three rated rosters, not one
projected point. The data was there the whole time:
`lookup_fantasy_league topic=projections` returns Sleeper's weekly
`pts_ppr` for EVERY NFL player, not just the ones on a roster in this
league, so a screenshot from an outside league can be rated on real
figures. Nothing told the model that, and the tool doc did not say the
topic reached beyond the league. Both now do, and the injected block
carries the rule: every player rated carries a projection, a rank or a
record, and adjectives without a figure are not analysis.

Google was never the constraint here. `GOOGLE_POLICY[FANTASY]` has been
True since 09-03 precisely so injuries and player news can be searched.
The model had search and league-wide projections available and used
neither, because nothing asked it to.

### The `stats` topic: what players actually scored

Owner asked whether users can ask for stats, injuries and projections
and whether Python would work out the API calls. Two corrections worth
recording, because the premise shapes what to build next.

Sleeper access is a FIXED MENU of topics, not the API. And the Python
sandbox has NO NETWORK (the prompt says so: pull live numbers with the
tools first, then compute). Python cannot reach an endpoint the tools do
not already cover. On the 02:14 screenshot ask the model DID run code
three times — `executable_code` and `code_execution_result` are in the
production log — and still answered in adjectives, because with an
outside-league screenshot there were no numbers in context to compute
on. The constraint was data, not Python, the same way the football
questions last week had search available and never used it.

The gap that was real: `fetch_weekly_stats` had existed since the module
was written and NO topic called it. Projections were reachable, results
were not, so "what did he actually put up" had no answer. Now
`topic=stats` returns actual pts_ppr with each player's projection
beside it. With `member` it is that manager's starters and bench (which
is what "who should I have started" needs); without one it is the week's
top scorers across the NFL, which is what a screenshot from an outside
league needs. Unavailable endpoint returns status=empty and says so
rather than inventing points, matching the projections branch.

Owner declined the second half (a mandatory projections prefetch when an
image is attached in the football channel); it was built and reverted
unmerged. The model reaches for the topic itself, now that the injected
block and the tool doc both tell it to.

## 2026-09-09 — Why metric 1 keeps failing: readers never agree on a label

Measured, not inferred. For every pilot day, how many topic labels are
used by MORE THAN ONE document, and how much card mass sits under one:

| day | docs | cards | labels | shared labels | mass under a shared label | cards/label |
|---|---|---|---|---|---|---|
| 09-02 | 23 | 536 | 235 | 3% | 6% | 2.3 |
| 09-03 | 23 | 911 | 270 | 11% | 36% | 3.4 |
| 09-04 | 24 | 693 | 299 | 7% | 18% | 2.3 |
| 09-06 | 18 | 589 | 114 | 1% | 5% | 5.2 |
| 09-07 | 6 | 237 | 63 | 3% | 6% | 3.8 |
| 09-08 | 16 | 591 | 124 | 2% | 7% | 4.8 |
| 09-09 | 37 | 1304 | 304 | 8% | 22% | 4.3 |

Between 64% and 95% of card mass every day sits under a label no other
document ever used. The soft grouping key does almost no grouping.

That is structural, not a prompt defect, and it follows from the design:
each document is read in its own session and the reader invents a
free-text `topic` blind to every label every other reader chose. Two
readers handed the same Fed-hiking story write "fed rate hike risk" and
"fed rate hike pricing" and the ledger has no way to know they are one
subject. Tracing the graders' own fragmentation sets through the card
files shows both mechanisms: Hormuz and JPM EM were ONE document split
three ways (a prompt problem), while Fed, ECB and AI-capex financing
were three or four documents each coining their own (an architecture
problem).

The 09-05 topic rewrite did work on the half it addressed. On
comparable corpora, labels per day fell (299 on 09-04 with 693 cards ->
124 on 09-08 with 591) and cards per label roughly doubled (2.3 -> 4.8).
Within-document consolidation improved; cross-document agreement did
not move, because no per-document prompt can move it.

Two honest responses, both owner calls, both still free because DAY1 is
not set:

1. **A shared vocabulary at read time.** A committed list of ~40 market
   subjects every reader picks from, plus a required `other:<free text>`
   escape, with the ledger reporting how much mass lands in `other:` so
   a bad vocabulary shows up immediately. This is NOT the post-hoc
   normalization the spec deletes (no embeddings, no cosine, no merge
   map) — it makes labels agree at creation instead of merging them
   afterwards. It does change the reader contract the spec describes.
2. **Reconsider what metric 1 gates.** Spec section 6 already decides
   that topic labels are SOFT and only warn, while instruments and
   figures are hard keys that block, precisely because labels "will
   fragment sometimes". Section 8 then makes label fragmentation a
   pass/fail criterion with a 10% cap. Those two sections disagree, and
   they have disagreed since the spec was written. Worth resolving
   deliberately rather than discovering it at day 10.

Not resolved here. Changing a frozen metric to fit a result is the
wrong move and I am not proposing it as a fix; the tension is real and
predates any measurement, which is why it goes to the owner before the
clock starts rather than after.

## 2026-09-09 — /ask code review: ten plumbing defects fixed

A code-review pass over the /ask pipeline (eleven phases, router, tool
layer, provenance guard) found 23 confirmed defects. Ten shipped as
fixes today; every one was a value carried by hand between phases and
dropped on the way, a class the 09-01 split created when implicit
shared locals became explicit return tuples.

1. Phase 8 None-initialised `response`, never received it, returned it.
   Phase 9 read None on every non-TA turn, so finish_reason and the
   block flags were unknowable, the stamp was always `no-response` and
   the MAX_TOKENS short-thinking retry was unreachable. This was the
   common cause of the 09-04, 09-07 and 09-09 empty-answer incidents;
   the three fixes shipped in that window each tuned phase 9's reading
   of a response phase 8 had already discarded. `response` is now a
   pass-through parameter, and
   tests/test_ask_grounding_passthrough.py carries an AST check that no
   phase returns a name it only assigns on some paths.
2. `_tally_retry_usage` did `nonlocal` on phase 3's parameter copy of
   the token total, which phase 3 never returned; all 19 retry tallies
   were dropped and record_actual under-counted. It is a `_RetryTally`
   object now and the caller adds `.total` at record time. The ask log
   shows `retry-calls: N` and the turn latency.
3. `_execute_market_price` never set `status`; the phase-7 price
   backstop gated on status == "ok" and had never fired.
4. Prefetch trace entries carried `prefetch:<status>`, which no net or
   validator recognised, and a timed-out prefetch counted as a source.
   Statuses are raw now with `via: prefetch`; `_trace_has_source`
   ignores failed and timed-out entries; `timeout` joins the failed set.
5. The grounding hedge's arrow flipped figure_provenance into bullet
   mode and stripped prose bodies whole. One `_UNVERIFIED_HEDGE`
   constant, detached before the check and reattached after; bullet
   mode now needs a leading arrow or two of them.
6. `_ask_evidence_text` admitted the full prompt turn (dossier numbers
   back in) and the model's own earlier text. Both excluded.
7. The plumbing regen replaced `answer` but not `response`.
8. The repetition retry hand-listed tools, ignoring TOOL_POLICY and
   dropping code_execution; it derives from the routed config now.
9. The transient 5xx re-entry dropped `out_meta`, so a book published
   after a retry was never recorded.
10. Eleven synchronous db calls in async phases and three executors
    moved onto asyncio.to_thread. Doing so exposed a latent deadlock in
    db.get_connection: the first schema init on a worker thread
    re-entered the non-reentrant schema lock via
    backfill_orphan_exit_links. RLock, and the thread-local connection
    is published before the schema runs.

Confirmed but not fixed today (structural, need their own pass): a
turn-state object replacing the return tuples; one `_regen` helper for
the twelve hand-rolled retry sites; classifying the raw response once
at the call site; a single Evidence object; the fixture harness calling
classify() without the production kwargs; nine `_ask_meta` keys written
and never rendered; the ticker-extraction duplicate (CLAUDE.md TODO);
prompt text that duplicates code validators (ask_prompt.py, policy rule
1). The transient retry still re-runs phases 0-2 instead of the one
failed call.

## 2026-09-10 — Metric 1: the grain was the defect, not the wording

Decomposing grader A's 09-09 fragmentation sets against the raw labels:
of 39% fragmented mass, 4 points were wording variants of one subject
and 36 points were the grader merging several distinct-word families
into one subject at note or theme grain ("one GS research note", 29
labels including shelter disinflation into "Fed September hike odds").
Readers emitted a median of 8 labels per document (max 21) against a
prompt that said "rarely more than five"; 47 of 62 documents exceeded
five. Duplicate cards: 0%. The two frozen documents (reader.md,
graders/grouping.md) were using different grains and metric 1 measured
the disagreement. The two graders themselves landed at 41% and 60% on
09-08 for the same reason.

The fixed ~40-word vocabulary proposed on 09-09 was withdrawn: it fixes
the 4 points, not the 36, and half the day's subjects (Rothera, TSMC
packaging, the consumer-inertia basket, Communacopia) are single-note
stories no list anticipates.

Shipped instead (owner approved 2026-09-10; spec §4 amendment):
1. One grain in both prompts: a label is a pulse theme, the unit that
   would be one BRIEF. At most five labels per document, enforced by
   pilot_verify_cards.py through the existing in-session re-ask
   (`label_contract` in the re-ask file).
2. KNOWN_LABELS: scripts/pilot_known_labels.py hands each reader the
   ledger window's labels so far, rebuilt per document inside the
   sequential reader loop, with a reuse-or-coin rule.
3. `macro_key`: a closed-set hard key on cards with no instrument
   (calendar whitelist + RECAP snapshot + POSITIONING/CREDIT/FISCAL/
   GEOPOLITICS + OTHER; scripts/pilot_config.MACRO_KEYS). The ledger
   groups them as `_MACRO:<KEY>`; the verifier coerces an invalid key
   to OTHER on the final pass and counts it.

Threshold and window unchanged. Prompt edits restart the pilot clock;
DAY1 was never set, so nothing is lost. Next: one shadow day, read the
new fragmentation number and the OTHER share, then commit DAY1.

## 2026-09-10 — Industry events on the omni-calendar, from the corpus

Spec 2026-09-09 (conference sessions from the corpus) approved and
wired end to end the same day. The deep-analysis schema gains
`conference_sessions`; `ai_analysis/conference_sessions.py` keeps a
slot only when its schedule line is a normalized substring of the
extracted text (enforcing, unlike the warn-only key_data_points check),
its month and day are printed in the text (year from the analysis
date, rolled forward past 30 days stale), and it names a US-listed
ticker. `db.conference_sessions_for_date` reads the latest analysis per
PDF over the last 7 days and dedupes across documents.

Sheet: `build_conference_rows` admits NASDAQ-100 names only
(`NDX_TICKERS`, hand-refreshed, as of the 2025-12-22 reconstitution),
one row per conference per day, tickers in market-cap order via the
same cap cache the earnings ranking uses, ET start of the first
admitted slot, day-level when the printed zone is unknown. Rendered as
a two-column events section (Economic left, Industry Events right,
wrapping) only when a row exists; the lineup signature includes the
rows so the 7:30 refresh sees a morning-note agenda. On the real 15746
text: 13 proposed slots, 12 verified (the opening-remarks slot names no
ticker), 9 admitted slots, one row starting 14:50 ET with MSFT first.

Shadow phase skipped on the owner's call; the anchor and printed-date
rules are the safety. First live test is the next conference day the
corpus writes up.

## 2026-09-11 — Pilot job timeouts raised: readers 45 to 90, graders 60 to 150

Three consecutive hourly reader runs (11:00, 12:00, 13:00 UTC) were
killed at 45:00 working through the 35-document Communacopia
takeaways backlog at 6-7 minutes per document; each persisted what it
finished, so no cards were lost, but reads ran past the 13:55 editor.
The 09:00 failure was one document at the 20-turn cap, retried and
read on the next run. The new label contract is not the cause: every
document read today is at five labels or fewer, one re-ask, zero
macro_key coercions.

The graders run for 2026-09-10 (the first clean full day: 69
documents, 2381 cards, zero unread at edit) was killed at 60:00 with
no grade written. Timeout raised to 150 and the day re-dispatched with
`date=2026-09-10`.

## 2026-09-11 — /ask reported July's CPI as August's print; FRED actuals fixed

At 08:31 ET, one minute after the August CPI release, /ask answered
"what was the economic print" with +0.07% m/m, 3.52% y/y, core +0.22%
and 2.67%. BLS printed +0.4%, 3.4%, +0.3%, 2.4%. Both defects were in
report/fred_data.py, the layer that fills `actual` on ForexFactory rows
(FF carries no actuals):

1. FRED had not yet posted August. The staleness guard was "within 75
   days", so July's observation (72 days) rode on the August row as
   its actual, with `actual_period: 2026-07` that the model ignored.
   The figure-provenance guard passed the answer because every number
   WAS in the tool payload. Fix: for a monthly series the observation
   must be the release's reference month (the calendar month before
   the row date), else actual stays None and the row reads
   past_no_data. The econ injection now tells the model what
   past_no_data means.
2. FRED has no October 2025 CPI observation (the shutdown month), and
   the year-over-year transform took "12 observations back", which was
   13 months back: 3.69% for August against the printed 3.4%, and the
   same for every y/y the feed has produced since November 2025.
   Fix: comparison months are looked up by calendar date; a missing
   month yields None.

tests/test_fred_actuals.py replays the 08:31 scenario and the missing
month against the real FRED window fetched that day.

## 2026-09-11 — Economic prints posted at release (report/print_watch.py)

Owner ask after the CPI incident: post prints as soon as they exist,
the way the reminder job posts calendar events. The agencies publish at
the release second and the BLS public API had the August CPI index
within a minute of 8:30 while FRED lagged by hours, so the watch reads
the agency, not an aggregator.

Two scheduler jobs (8:29 and 13:59 ET, weekdays) arm when the
ForexFactory calendar lists a supported US release that day, poll the
agency from the release second until the REFERENCE month appears (CPI
on the 11th reports August; July is not the print), then post one
embed per release with actual / consensus / prior per line and record
it under /data/print-alerts so a redeploy cannot repost. Supported:
CPI and the Employment Situation (BLS, seven series in one request),
FOMC target range and vote (Federal Reserve press feed, statement
parsed). PCE and GDP wait on a BEA key; ISM has no free source and is
out by owner decision. Channel: PRINT_ALERT_CHANNEL_ID, falling back to
REMINDER_CHANNEL_ID; off when both are empty. BLS_API_KEY optional
(25 requests/day unregistered, so the watch polls every 30 s without
it, 10 s with it).

The same fetch is now the FIRST source of `actual` for the econ
calendar rows (`enrich_rows_with_agency_actuals`, ahead of FRED), so
/ask and the pulse context carry the print as soon as the agency has
it. Fixtures: the real BLS payload and FOMC statement fetched today.

## 2026-09-11 — X auto-post of the omni-calendar (dry run until keys land)

Owner ask. `report/x_client.py` signs OAuth 1.0a with the stdlib (no
new pin; the signature is tested against X's published worked example)
and uses API v2 for the media upload and the post, with the legacy
upload host as a 404 fallback. The nightly calendar job posts the same
PNG to X after the Discord post is recorded, with a caption from
`report/calendar_caption.py` trimmed to 280 chars from the least
important end (unimportant econ rows, then extra tickers, then the
industry line). `X_POST_ENABLED=false` logs the caption as a dry run;
one post per date via `/data/x-posts`. The four keys come from the
owner's X developer portal; `scripts/x_post_test.py --check` proves
them read-only, `--post` makes the one owner-approved public test.

## 2026-09-12 — First day under the label contract: fragmentation 9-16%, mis-merges are the new failure

2026-09-11 was the first day read entirely under the pulse-theme grain,
the five-label cap and KNOWN_LABELS. Labels: 66 for 35 documents (476
for 62 on 09-09), 26 shared across documents, "fed september hike odds"
used by 12 documents. Grader fragmentation: 16% / 10.8% / 8.9%
(tiebreak) against 30-60% on every earlier day. Every document read
was at five labels or fewer with one re-ask and no macro_key coercion.
The day itself is VOID (11 unread at edit, the reader timeouts fixed
the same afternoon).

The new failure is the cap's side effect: readers at five subjects
folded leftovers into grab-bags ("ai narrative" = a product launch, a
data-center investment, a stock rebound and a researcher's
resignation; "european equity buy ideas" = Germany macro, Greek banks,
Inditex). All three graders flagged them as theme-changing mis-merges.
One grader call goes the other way: opposing stances on one subject
("ai infrastructure demand") are one subject, and `direction` carries
the stance.

Fix, before DAY1: reader.md gains "a label names ONE subject" with a
declared overflow label `misc` that does not count toward the cap;
pilot_verify_cards exempts it and records `misc_cards`; the grader
rubric counts `misc` as ungrouped mass (never a mis-merge) and states
that stances are not subjects. Next: one clean shadow day under the
90-minute reader timeout, read fragmentation, mis-merges and the misc
share, then commit `pilot/DAY1`.

## 2026-09-14 — Omni-calendar: second source on report dates, names wrap

QC of the Monday 9/14 sheet (posted Friday 3 PM ET). Cracker Barrel
rendered before the open with a ±5.9% move; the company had announced
fiscal Q4 for Wednesday 9/23 on 9/9, and Finnhub still carried the old
date. The move was wrong for the same reason: priced on the 9/18
weekly, which the real report falls after, so it was an ordinary
week's range. Dave & Buster's (after close, ±17.5%) was correct;
Kestra ($1.3B, no listed options) and Radiant ($390M, no priced
straddle) were correctly dropped by the floor rules.

Fix: `news_data.fetch_nasdaq_earnings_symbols` reads Nasdaq's earnings
calendar for the date, and `build_calendar_day` drops a Finnhub row
Nasdaq does not list for that date, recording it in
`CalendarDay.date_unconfirmed`. Nasdaq often omits the session, so it
confirms the date only. When Nasdaq is unavailable the sheet keeps
Finnhub alone. Over 2026-09-01..17, 10 of 175 Finnhub confirmed-session
names were absent from Nasdaq's list, almost all micro-caps.

Also: earnings names wrap to two lines instead of truncating ("Cracker
Barrel Old Co…"); a name longer than two lines truncates on line two.
Monday's posted sheet was rebuilt with the fixed code and the image
replaced in place (owner approved). The /ask earnings slate
(`ask_tools._execute_earnings_slate`) reads the same Finnhub feed and
does not yet apply the check.

Follow-up the same morning. Rebuilding the 9/14 sheet with the new
code surfaced a false industry-event row: "GS Annual Global Consumer &
Retail Conference" with MSFT. The stored session's anchor was a
week-ahead line carrying two events, "GS Hosts: AVAV + TEL + MSFT GS
Annual Global Consumer & Retail Conference - CHWY", and the extractor
attached all four tickers to the conference. The anchor check passed
because the line is verbatim; it never checked which tickers belong to
the named conference. `conference_sessions.tickers_for_conference`
now drops a ticker written before the conference name on its line
(slot lines that never name the conference, and tickers resolved from
a company name like "Walmart", are unaffected). It runs at extraction
and again in `build_conference_rows`, so sessions already stored with
the extra tickers are filtered too. The corrected 9/14 sheet was
posted with the conference band suppressed and the Cracker Barrel row
removed; the image on the original message was replaced in place.

## 2026-09-16 — Weekly Claude usage limit outage (9/15 16:00 ET to 9/16 17:00 ET)

The subscription behind the pulse routine, the pilot workflows and the
nightly QC hit its seven-day limit on 2026-09-15 and reset 2026-09-16
21:00 UTC. The worker (Gemini /ask, ingestion, calendar sheets, print
watch) was unaffected: calendar sheets posted every day and the print
watch posted the 9/16 FOMC hike at 14:00:30 ET, 30 seconds after the
statement (verified: +25bp to 3.75-4.00%, 12-0).

Lost: no pulse on 9/15 or 9/16 (both routine runs rejected by the
seven-day limit within a second; the routine stays enabled and its
next run is 9/17 10:03 ET, whose window is since-last-daily, about 71h,
inside the 96h ceiling). 19 of 28 GitHub runs failed: every pilot
reader at the auth check, the 9/16 editor (correctly refused to write
from stale cards), and the 9/16 ask-qc. Pilot 9/15 and 9/16 are void.

Remedies the same evening:
- Cancelled the reader run that started at the reset, which was
  spending the fresh budget on 9/15 documents no editor window reads.
- Retired the 88 unread 9/15 documents with given-up read-failure
  markers, so readers go straight to 9/16 and 9/17 and the 9/17 editor
  can have a complete window.
- The four workflow auth checks now say "usage limit reached, the
  token is fine" when the CLI reports a limit; each had told the owner
  to re-mint a working token.
- smoke_fred_calendar's core m/m test built its observation as "now -
  15 days", which only matched the release's reference month in the
  first half of a month; it began failing on 9/16 with no code change.

Budget, measured: the limit reset 2026-09-09 21:00 UTC and ran out
2026-09-15 around 20:00 UTC, about six days, on a week that included
the heavy 9/14 Monday. At its current size the pilot does not fit in
one weekly limit alongside the production pulse. This is the plan
section 5 headroom reading, and it needs an owner decision before DAY1.

## 2026-09-16 — Pilot readers move to Sonnet (owner call)

Both reader tiers now run claude-sonnet-5. Opus read the top-bank tier
(19-29 documents a day, 20-50 turns each) and that was most of the
pilot's draw on the shared seven-day limit that ran out on 9/15. The
grades never showed a fidelity gap between the Opus and Sonnet tiers.
The editor stays on Opus (one write a day) and the graders on Sonnet.
The tier label is kept so the ledger's tier split and the graders'
per-tier numbers keep working. Model change, so the pilot clock
restarts; DAY1 was never set. Next lever if the week still does not
fit: one grader per dimension with a tiebreak only on disagreement.

## 2026-09-16 (evening): review of the outage week, five fixes

Root causes sorted (owner asked): seven of eleven failures were process
(a known step deferred, a refactor left half done, an assumption never
measured); two were code that computed the wrong answer (CPI, both
fixed 9/14); one was an external format change with no deterministic
guard. The guards that share the Claude subscription (ask-qc, daily-qc,
graders) all went dark with the thing they guard; the deterministic
checks kept working.

1. /ask citation markers. Gemini's grounded answers carry "[cite:
   1.2.8]" / "[1.0.1]" in the model text; four shipped 9/14-16.
   `_strip_citation_markers` runs in phase 10 before the sources footer.
2. /ask Fed chair. An answer named a "Powell press conference" (9/15).
   world_context held the fact but /ask never saw it: the econ tool's
   docs and error string spelled the predecessor three times. Tool
   strings read `world_context.FED_CHAIR`; the runtime header carries a
   FED CHAIR line; `tests/test_fed_chair_single_source.py` fails any
   source line in discord_bot/report/github_bridge/scheduler that names
   the predecessor without the chair.
3. /ask price backstop fetched 'ATM' as a ticker (COST implied-move
   answer, 9/14). `_answer_price_tickers` now reads through
   `ask_router.extract_tickers`; the duplicate regex and its stopword
   set are gone (the CLAUDE.md TODO).
4. Calendar: the Nasdaq date rule only removed rows. Finnhub parks
   names on estimated dates (FedEx 9/16, General Mills 9/15, both
   unannounced or announced elsewhere); Nasdaq had GIS on the announced
   9/23 and nothing ever added it. `fetch_nasdaq_earnings_rows` returns
   session and cap; a Nasdaq-only name at or above MIN_CAP_ALWAYS_SHOW
   is added with Nasdaq's session (`CalendarDay.nasdaq_only_added`).
   Checked before changing anything: the 9/16 and 9/17 sheets were
   right. FedEx has not reported (zero post-market volume 9/16, no IR
   event), so dropping Finnhub's 9/16 row was correct.
5. Pilot machinery (shakedown, no prompt or model change): the editor
   waits up to 40 minutes for `unread == 0` before packing (five of
   thirteen days were VOID from editing over unread cards); the worker
   skips a dispatch when the workflow already has a queued run (GitHub
   cancels the older queued run in a concurrency group, which showed as
   two "cancelled" reader runs after the 9/16 reset).

Suite: 475 unit, 157/157 fast smokes. pytest had vanished from the
3.12 interpreter (reinstalled).

## 2026-09-17: plan 4.3 stress datapoint, editor half (uncounted)

Run 35168496885, dispatched 00:55 UTC with the editor workflow's new
`days=3 stress=true` inputs over the same 09-02..09-04 window the ledger
half used on 9/5 (now 70 documents, 2,478 cards, 550,864-char pack; the
five extra documents were read after 9/5). Written to
`pilot/stress/2026-09-04-3d.md`, never `shadow/`.

- Opus wrote it in 4.5 minutes wall, one pass, no re-ask, no structural
  problems. The pack was not too big for the model.
- Output did not scale with load: 1,855 words, one main event (389
  words) and eight briefs (about 183 each), inside the range of normal
  days (7-9 briefs, 1,431-1,943 words). Three days of cards produced one
  day's pulse, so at 3x load two thirds of the corpus never reaches the
  reader. That is the editor.md format doing its job, and it is the
  number the verdict's scope limit (plan 6) should quote.
- Citation reach fell: 116 distinct cards cited, 4.7% of the pack, against
  5.9% (9/14, 1,820 cards) and 12.5% (9/04, 942 cards). Quintiles
  [29, 29, 29, 20, 9]: the last fifth of the pack, the second half of
  09-04's documents, got 9 citations against 29 for each of the first
  three. Position bias at load, below the metric-4 flag (edge share
  0.328 against 0.70).
- The committed meta shows 20 citation failures. 18 were the verifier,
  not the editor: "40k" in a card against "40,000" in the pulse, "536
  basis points" against "5.36%", "3.5-3.75%" against "3.5% to 3.75%",
  "Y143.1tn" against "143.1 trillion", "14.5x" against "14.5 times", and
  "September 16 meeting" read as the figure "16m". `_numbers` now folds
  magnitude suffixes and words into the value, treats bp and % as one
  figure, gives the first bound of a "a-b%" range its own %, and stops a
  suffix inside a following word. Re-verified locally against the same
  pack: 2 failures, both real (a 29% token-price figure cited to
  Broadcom guidance cards; a repeated 162,000 with no citation).
  Earlier shadow metas were written under the old matcher (9/14: 8
  failures, likely the same class) and are not rewritten.
- `leans: 0` in the meta is the production parser's contract, not a
  defect: parse_lean_block keeps long/short lines with a cashtag, and
  the editor's nine leans were neutral cashtags or long/short on named
  instruments. The pilot's leans count is a weak signal; read the block.

Plan 4.3 is complete (ledger half 9/5, editor half 9/17).

## 2026-09-17: code review of the day's five commits, ten findings fixed

High-effort review pass (eight finder angles, one verifier per
candidate) over 526aa49d..002a5054. Ten findings, all fixed in one
commit:

1. `has_queued_run` filtered `status=queued`; a run held by a
   concurrency group is `pending`. Now reads the newest five runs and
   matches any waiting state.
2. A Nasdaq-only calendar name kept only symbol and hour; `_resolve_caps`
   still made a Finnhub profile call for it and a failed call (cached as
   0) dropped an unconfirmed-session name after it was logged as added,
   while "+N more" counted it. Nasdaq's cap and name now stand in when
   Finnhub gives nothing. The dead `fetch_nasdaq_earnings_symbols`
   wrapper is gone.
3. `days` was honoured without `stress`, so a merged pack could land in
   `shadow/`; `stress` was an exact lowercase compare in two places.
   Inputs are normalised in one step; a graded edit is forced to one
   day.
4. `git add shadow/ stress/` fails outright when either directory is
   absent (git validates every pathspec first), which would have
   discarded the day's shadow after any pilot-data reset. Only the
   directory the run wrote is added.
5. The editor waited on the global unread count, so a PDF published
   after 13:55 made it wait for the 14:00 readers and pack cards
   production never saw. It waits for the set that was unread when the
   job started, and stops sleeping on the last check.
6. The price backstop's cashtag-first extraction dropped a bare ticker
   in the same sentence as a cashtag; `extract_tickers(all_tiers=True)`
   keeps both, and index names go to the tool in Yahoo's caret form.
7. The router's stopword set lacked 31 acronyms the retired set had
   (USD, a real ETF, was becoming a quote for "1.08 USD"). Merged; the
   clapback extractor reads the same set, so the ATM defect is closed
   there too and bot.py no longer carries its own literal.
8. The citation strip missed comma lists and undotted `[cite: 3]`, and
   its `\s*` ate the paragraph break when a marker opened a line. It now
   covers `[1]`, `[1, 2]`, dotted paths and `cite:` forms with horizontal
   whitespace only, and the prompt's `[1]/[2]` clause is deleted (95
   chars), which pays for the FED CHAIR header line (104 chars): net +9,
   recorded in the ask_prompt.py ledger. `test_size_ceiling` measures
   the built instruction, header included.
9. Verifier: the range regex minted "2026%" from "by 2026 to 3.5%"; the
   bp/% alias was symmetric (a card's 3.5% passed a pulse 350bp); a
   failure named the alias form. Aliases are card-side and bp->% only,
   years are not range bounds, the pulse side keeps the sentence's own
   form, and multiples are bare numbers. The stress pack still verifies
   at the same 2 real failures.
10. Conventions: the header addition had no paying deletion (see 8).

Suite: 490 unit, 158/158 full smoke sweep.

## 2026-09-17: print watch posts to a channel list; PCE added

`PRINT_ALERT_CHANNEL_ID` is a comma-separated list (set to stonks-yapping
and test-channel on the worker); one embed per channel, sent together,
one ledger entry, a failing channel logged and the rest still post.

PCE (owner ask): BEA NIPA table T20804, monthly, series DPCERG (PCE price
index) and DPCCRG (excluding food and energy); four lines like CPI (m/m,
y/y, core m/m, core y/y), consensus only on core m/m because that is the
one line the calendar feed carries. Lines carry a `source` (bls | bea),
`fetch_observations` picks the agency per line, and the feed enrichment
does the same, so the econ tool gets PCE actuals ahead of FRED. BEA has
no unregistered tier: without `BEA_API_KEY` the release is never armed
(logged) and the feed skips it. Series codes are from BEA's published
table layout and not yet confirmed against a live response; `parse_bea`
logs what the table carries when a requested code is missing, so the
first live run tells us. Next PCE print: Friday 2026-09-25, 8:30 ET
(August personal income and outlays).

## 2026-09-17: a tool payload is a source for the grounding net

The 9/15 LEN answer (date, consensus EPS and revenue all from
lookup_earnings_date) shipped with the "Couldn't verify" hedge because
the net asked only whether Google had sources. `_tool_sourced` runs the
figure-provenance matcher over the turn's evidence (tool payloads,
injected blocks, context) when a data tool returned data; if every
figure in the answer is there, the answer ships without the hedge,
labelled `in-voice:tool-sourced`. Checked ahead of both hedge branches
(local-skip, context-dep-skip). Same matcher the phase-9 provenance
guard uses, so one definition of "sourced".

## 2026-09-17: the quiet calendar is correct; two rules tightened

Owner asked whether the empty earnings bands are right. They are:
9/14-18 is the trough between seasons. Nasdaq's $5B-plus list is
empty on 9/18, and the next real slate is 9/22 AZO/KBH, 9/23
CTAS/PAYX/GIS, 9/24 COST/DRI/SNX, 9/29 CCL/KMX, 9/30 MU/JBL/FDS, 10/1
ACN/NKE. Finnhub still parks several of these on estimated dates or
with no session (FDX 9/16, GIS 9/15, NKE 9/28, DRI no hour, ACN after
the close); Nasdaq has the announced dates and sessions.

1. Nasdaq's session now fills a blank Finnhub hour and wins a conflict
   (`CalendarDay.session_from_nasdaq` records which rows). DRI and GIS
   become confirmed before-open rows instead of flagged after-close
   ones; ACN moves to the right band.
2. An empty band prints "no names at scale confirmed"
   (`calendar_render.EMPTY_BAND_TEXT`); the feed-down case keeps its
   own "unavailable tonight" line.

## 2026-09-18: the readers' cron is gone; the worker is the only clock

Owner saw GitHub failure mail and asked. Every workflow failure in the
repo is from the 9/15-16 usage-limit outage (last ones: daily-qc 18:34
and pilot-readers 19:54 UTC on 9/16); nothing has failed since, and
9/17 and 9/18 are clean. The only non-green event after the fixes was
the 01:00 UTC reader run on 9/18 hitting `timeout-minutes: 90` on the
overnight backlog, which GitHub reports as cancelled and does not mail.
Cards persist per document inside that step, so the run lost nothing
and the 05:00 run took the rest.

`pilot-readers.yml` kept its own `schedule:` block alongside the
worker's dispatch, which is why runs appeared at 13:22, 20:04, 23:26
and 05:40 off the declared slots, and why four runs were cancelled on
9/16: cron and dispatch fire the same minute and the concurrency group
cancels whichever arrives second. The block is deleted. The worker
already dispatches every slot the cron declared (hourly 09-14 UTC and
13:15 on weekdays, 01/05/17/21 daily), and a test now pins that no
pilot workflow declares a cron and that the readers' slots are all
covered. The cron was never a real fallback: a worker that is down
publishes no source text for a reader to read.

Open, unchanged: the 90-minute reader cap on a heavy overnight backlog.
The fix is parallel readers (proposed, not built).

## 2026-09-18: the grader was wrong twice; leans leave the editor contract

Verified the 9/17 shadow's three adverse grades against the raw source
text before amending anything. Two of the three were grader errors.

1. "Fabricated detail: no source mentions Wingstop, Darden, or
   long-only selling." The shadow wrote "The desk saw long-only selling
   in Wingstop and Darden with nobody stepping in [c53]", card c53
   carries it, and source 16549 says verbatim: "We've seen LO supply in
   the space (WING, DRI) with zero defense from consumer dedicated
   players." WING is Wingstop, DRI is Darden. The reader expanded
   tickers to names correctly; the grader searched for the names,
   found tickers, and called it invention.
2. "Invented statistics" on exploit timing. Source 16560 says verbatim:
   "Mean time to exploit is now negative 7 days... Historical
   compression: 63 days (2018) to 32 days (2021) to 5 days (2023) to
   negative 7 days (2025)" and "132 new CVEs per day but remediate only
   16% of known". Every figure is there. The PDF extraction wraps the
   phrase across lines ("63" / "days (2018)"), so a literal search for
   "63 days" returns nothing.
3. The narrative gloss ("the bond market took the projections at face
   value") is a real defect. No card supports it.

Corrected, 9/17 shadow is 14 of 15 faithful (93%) with one genuine
miss, not 80% with three. Production's failures spot-check as real: the
BofA S&P target of 7,800 has zero hits in the corpus and the $9.9bn
dealer position none either, so the gap between the arms is wider than
the scoreboard shows.

Changes, all made before DAY1 while prompts are still editable:

- **graders/fidelity.md and brief_fidelity.md** gain a binding "Reading
  the source text" section: search a single distinctive token rather
  than a phrase because lines wrap; a ticker and its company are one
  entity and expanding desk shorthand is faithful; figures arrive in
  different spellings. Any verdict other than faithful now requires two
  distinct failed searches, recorded in a `searched` array on the
  sentence, so a grader error is auditable instead of invisible.
- **editor.md** drops the `## _LEANS` block and gains rule 5: a
  sentence that characterizes a market, a participant or a reaction is
  a claim and needs a card. That rule targets the one real 9/17 defect.
- **Leans are gone from the pilot** (owner call). The block fed no
  reader-facing output: the TRADE BOARD stopped rendering leans on
  2026-08-20, the only remaining output is a settlement sentence, and
  settlement prose appears in 3 of the last 12 published pulses at
  most. No pilot metric read it, and the production parser could read
  only 4 of the 9 lines the editor wrote on 9/17. `pilot_finalize_edit`
  no longer requires it, `pilot_verify_citations` no longer exits 1
  without it and no longer reports a leans count, and the body split on
  `## _LEANS` stays so artifacts written before today still grade their
  prose only. Production keeps its leans machinery untouched; if the
  pilot passes, DRAFT retires and it goes with it.
- **Not built:** the planned code check that every company named in the
  pulse must appear in a cited card. The fabrication it was designed to
  catch was not a fabrication, and the check would have flagged a
  correct sentence. `ai_analysis/prompts.py:981` still tells DRAFT the
  TRADE BOARD reads `_LEANS`, which has been false since 2026-08-20 and
  is worth correcting on the production side separately.

Next: re-run the grader separation gate against the amended prompts,
re-grade 9/17 and 9/18, then two clean days and DAY1. The metric-2
zero-unsupported clause still needs an owner call: even corrected, 9/17
carries one unsupported sentence.

## 2026-09-18 (evening): the re-grade, and a stale-grade defect it exposed

Separation gate re-run against the amended grader prompts: all four
dimensions still separate (bad artifact fails, clean passes), so the
fix did not buy accuracy with leniency. Verdict at
`pilot/grader-gate/2026-09-18T17-14-53Z/`.

Re-graded 9/17 and 9/18 with the new prompts. Today's scheduled 17:00
run was cancelled first: it had checked out 50b03e9f2, nine minutes
before the prompt fix landed, so it was grading 9/18 with the old text
and its output would have been overwritten.

**The prompt fix works, on one agent of two.** On 9/17 agent a now
grades 15 of 15 faithful and its reasoning quotes the new rules
directly: "LO=long-only, WING=Wingstop, DRI=Darden; ticker expansion is
faithful" and "all four figures match exactly" on the wrapped-line
case. Agent b still called the Wingstop sentence unsupported after
searching WING and DRI, which its own `searched` array now records;
the file was in its window, so that is agent sloppiness, and it is
what the second agent and the tiebreak exist to catch. The two agents
also genuinely disagree on the narrative gloss (a: faithful because
rates moved as the dots implied; b: unsupported because no source uses
that framing). The gloss is the sentence editor rule 5 now forbids.

**Defect found: re-grading a date did not clear the previous run's
grade files.** Both 9/17 fidelity tiebreaks still carried prompt_sha
c53af520ab4c while both fresh agents carried 224632dfdf6a. A stale
tiebreak is not just read, it is self-perpetuating: `_apply_tiebreaks`
replaces both agent grades with it, `pilot_tiebreaks_needed` then sees
no disagreement, no new tiebreak runs, and the old prompt's verdict
stands over two fresh agents that contradict it. That is how the 9/17
row kept reporting 80%. The graders workflow now deletes the day's
non-owner grades before writing (owner grades are hand-written and
survive), and the two stale files were removed from pilot-data with
the scoreboard recomputed (db7c255f2).

**Corrected rows, both shakedown:**

| day | m1 frag | m2 shadow | m2 prod | m3 shadow | m3 prod | unread |
|---|---|---|---|---|---|---|
| 09-17 | 4% | disagree 1.00 vs 0.87 | disagree 0.33 vs 0.40 | 1.00 | 0.00 | 0 |
| 09-18 | 4% | disagree 0.73 vs 0.67 | 0.67 | 1.00 | 1.00 | 0 |

Metric 1 passes both days at 4% against the 10% cap with no mis-merges,
the first back-to-back pass of the pilot. Metric 3 preserved on both.

**9/18 is the first day production graded better than the shadow** and
the shadow's four flagged sentences look real, each with its searched
list recorded: two narrative glosses of the kind rule 5 now forbids, a
trade attributed to JPMorgan when the source is The Market Ear (which
tags its JPM-sourced paragraphs separately), and a UBS call on the Bank
of England presented as a call on the Fed. The last two are genuine
misattributions and neither is addressed by anything shipped today.
That result stands as the honest counterweight to 9/17 and should not
be explained away: the shadow editor is better on grouping and
mechanism every day so far, and is not uniformly better on fidelity.

Both shadow pulses were written before the editor.md amendment, so
neither reflects rule 5.

---

## 2026-09-19 — /ask: measure the guard tax, then fix the inputs it was patching

The owner's framing after the 9/18 bot review: "broken habits with
multiple layers of bolted on guards seem not great." So the guards got
measured before anything else was written.

**Measurement.** 187 turns over the 14 days to 9/19, parsed from the
published ask-logs on `pulse-data` (read-only, no prod DB contact).
63% of turns fire at least one guard; 22% pay at least one extra model
call. Median latency 5.3s clean against 8.7s with a rewrite. The money
is a rounding error — roughly seven cents of Gemini for the whole
fortnight — so latency and correctness are the only real costs, and the
earlier framing of this as a spend problem was wrong.

| guard | n | /day | cost |
|---|---|---|---|
| repetition | 14 | 1.0 | model call |
| clapback-fidelity | 13 | 0.9 | model call |
| validate:* -> regen | 12 | 0.9 | model call |
| figure-provenance:* | 72 | 5.1 | free |

**`repetition` was a false positive, not an input problem.** 12 of its
14 firings were list-shaped answers — the top-10 ranking, the econ
calendar, the CPI print rows. Gate 1 flags a content word appearing 3x
in the last 15 tokens; Gate 2 flags a content bigram appearing twice in
the tail. Four rows of "vs X consensus (prior Y)" trip both by
construction. The retry came back 96-99% identical and four turns
shipped the original anyway. `_repetition_runs` now splits an answer at
its list markers and the gates run on the last run carrying text, which
keeps the detector's documented end-of-generation scope. Replayed over
all 187 turns it silences exactly the false positives and fires on
nothing new; the three loops recorded in the detector's own comments
still trip, as does a loop in the final bullet or in trailing prose.
Two intermediate designs were measured and rejected: scanning every run
added 11 false positives by looking mid-answer, and taking the literal
last run made the scan vacuous whenever Gemini closed with a ``` fence.

**The roast habit was an input problem.** All 13 `clapback-fidelity`
firings were reply-to-bot clapbacks and nearly all reached for P&L
caricature. The cause: the WHO'S TALKING dossier carried both scoring
rationales on every call and no trading record at all. `racism_rationale`
is written in trust-and-safety register, `trader_rationale` as a
character sketch ("high-octane options degen who full-ports into deep
OTM index contracts") — injected every call, that became the bot's
default vocabulary for a person, and it is where both the preachy tone
and the repeated cached line came from. Neither is injected now;
`lookup_user_profile` and the leaderboard helpers still serve them when
a question is actually about a score. `db.member_ledger_summary` +
`format_member_ledger_line` put the documented record in instead —
"documented 21d: 17W/3L · avg +136% on closes · traded: QQQ, SOXL".
Net 780 fewer characters per member, measured against the 59-profile
snapshot, and the ticker list is what would have stopped the MSTR
misattribution. `_member_ledger_stats` reads the same summary, so the
record the writer sees and the record the check grades against cannot
drift. `trim_rationale` and its test are deleted: it trimmed the
injected rationale at render time, and the rationale is no longer
injected.

**Two gaps closed in yesterday's ledger guard.** The rewrite acceptance
re-judged only the original subjects' ledgers, so the model's most
likely move — being told a position is not X's and handing it to Y —
passed unseen, because Y had no `_stats` entry and `judge_candidates`
skips an unevidenced name; it now fetches whoever the rewrite newly
named before grading. And a protected asker had the findings dropped
entirely, which published a claim the ledger had just disproved about
the one person the rule protects; the protected path now rewrites
subtractively (drop the claim, add nothing) instead of skipping.

Known limitation, not fixed: `_POSITION_RE` needs a holding verb, so a
possessive attribution ("those MSTR puts are Monsoon's problem") is not
detected.

555 unit tests, 158/158 smokes.

**Tone dial read other members' words (2026-09-20).** DarkMark: "Why
are you always putting all of us down for no reason?" The provoking
answer went to 2Pale, who had replied to someone else's ASCII art with
no text at all and got two invented personal insults. `asker_message`
stripped the replied-to block but not the VERBATIM RECENT MESSAGES block,
which is appended after the "message to you" marker, so Sam's quoted
"You fukn idiot" scored the dial a 2. Across 86 reply/mention turns, 6
ran hotter than the asker's own words earned, and in all 6 the asker
had written nothing. The block is now stripped before scoring.

Open: the model still jabs at dial 0 sometimes (Monsoon's "Shut up" on
9/18 scored 0 and got a jab), and a relayed self-harm mention on 9/19
was answered with mockery. Neither is fixed.

## 2026-09-21 — X keys live; test posts run inside the worker

The four X keys are on the worker and `--check` authenticates as
@omnibetatrades. The first attempt put the OAuth 2.0 Client ID and
Client Secret in the two access slots; the console shows OAuth 1.0 and
OAuth 2.0 keys side by side, and the bot signs OAuth 1.0a. The consumer
key was regenerated after a photo exposed the first one.

`scripts/x_post_test.py --post` built the sheet from a second process,
and `build_calendar_day` writes the market-cap and logo caches to the
live DB, which CLAUDE.md forbids since the 2026-09-04 lock. A test post
is now a flag file (`/data/x-requests/post-calendar`) that the worker
polls each minute, clears before posting, and answers in
`post-calendar.result`. `post_image(force=True)` replaces the script's
global `settings.x_post_enabled = True`, which inside the worker would
have left posting switched on until restart.

First live test post, 2026-09-21: keys and media upload worked, the post
came back HTTP 403, "Posts are limited to a maximum of one cashtag". The
caption carried five. It now emits plain tickers, and a test pins zero
cashtags. Hashtags are unaffected.

X caption redesign (owner, 2026-09-21: "this is X marketing, easy to
read, clear the calendar is for tomorrow"). Heading names the covered
day and says "Tomorrow's" only when the covered date is the next
calendar day, since the Friday post covers Monday and a pre-holiday
post skips the closed day. One line per session with an icon, every
ticker a hashtag (owner pick over one-cashtag and bold-names-only
options; X's guidance is two hashtags per post and it was shown the
tradeoff), 12-hour ET times, emoji counted as two toward 280.
`x_client.enforce_cashtag_limit` strips any second cashtag at post time.

X caption, same day, owner: no hashtags, cashtags on the bold names
only. X's one-cashtag cap means one bold name gets it: the bold earnings
row with the largest market cap, else the first bold conference name;
all other tickers plain, comma-separated. A day with nothing bold has no
cashtag. The all-hashtags version ran for one post (9/22 test).

## 2026-09-24 — prose filters no longer rewrite code blocks

The Pelosi portfolio answer (Ry_spaceman, 22:55 UTC) ran code execution,
rendered the chart, and echoed its matplotlib code into the reply. The
citation stripper read `weights = [21.42, 18.04, ...]` as a Gemini
marker like `[1.2.8, 1.2.9]` and deleted it, so the room got
`weights =` with nothing after it, and the repetition detector read the
repeated `fontsize=..., fontweight='bold'` as a token loop and spent a
retry and a strip on it (29.5s turn). `_prose_only` / `_without_code`
now keep code blocks away from both; a code block is a fence with a
language tag, since Gemini wraps plain prose answers in ```text and
those must still be filtered. Replayed over 267 logged answers: 9 fewer
firings, none new. The weights themselves matched Public.com's
Pelosi tracker exactly.

Open: the ledger check misses members the room names by nickname. On
9/22 the bot again called Kyle "blowing accounts on weekly lottos"
(17W/3L); only the asker's profile was loaded, and
`find_users_mentioned_in_text` cannot map "kyle" to BK (display "BK",
username "bankerkyle"). Needs an owner-confirmed alias map.

Same day, three more /ask fixes from the log review, classified with the
process / missing context / weak rule / unreliable code frame:

- Missing context (plus a process slip of mine): the 9/19 ledger check
  never saw "kyle". On 9/22 the bot told the room Kyle was "blowing
  accounts on weekly lottos" (17W/3L) because only the asker's dossier
  loaded and nothing mapped "kyle" to BK; I had tested the check with
  names already resolved. `db.member_aliases()` now builds what the room
  calls each member from the display names they actually posted under
  (chat_messages.author_display), counting a name only past 50 messages
  and 2% of the member's posts (Yeezy's 10 posts as "Banker Kyle" and
  Aunt Jemima's 7 as "Monsoon" do not count), dropping shared names and
  ordinary words, with owner-pinned `PINNED_ALIASES` on top ("kyle" →
  bankerkyle). Measured on production: 106 surfaces over 53 members.
  A member named in the asker's words or the replied-to message, with
  no dossier loaded, gets a one-line record (`format_named_member_
  records`), never the profile body; dossier headers carry "also
  called:", which `_profile_member_ids` reads, so the ledger check
  resolves nicknames.
- Unreliable code: chart answers pasted 20+ lines of matplotlib into
  the chat. With a chart attached, code blocks are dropped from the text
  (owner: "yes hide code").
- Unreliable code: the dash cleaner's digit lookbehind sat after the
  whitespace, so "September 29 – October 2" shipped as "29 , October 2"
  and "147 — up 3%" as "147 , up 3%". A spaced dash between a number
  and a number or month is "to"; after a number otherwise, a comma.

Not fixed: 10 of 267 turns (4%) ended "Gemini bounced this one". Two
hypotheses tested and rejected: the replied-to paste (the logged
question was bare) and one trigger word ("rape" slang was in 1 of 10
bounced prompts and 34 answered ones). The bare question plus the
system prompt passes 4/4 on replay. Next step is replaying the 10
bounced prompts and bisecting, not a guess.

Code review of the six commits pushed 9/21-9/24 without one (owner:
run the code-review skill on every change before pushing). Nine
findings, eight fixed: underscore aliases (ry_bry) inside the italic
metrics broke both the also-called parse and `_PROFILE_METRICS_RE`, so
aliases moved into the name parentheses; the metrics regex now runs to
`_:`, which also fixed a pre-existing miss where the single-member
racism branch ("lookup_user_profile") was never stripped in lean mode;
the alias map is built by a scheduler job (boot + hourly, 30-min grace)
and a failed refresh keeps the last map; the voice cleaner's
replacements and scan now use the same code-block definition; X posting
is serialised by a process lock; the records header no longer restates
the code-enforced rule. A second review of those fixes found four more
(misfire grace, scan consistency, commas in names, dead cache stamp),
all fixed. 594 tests, 158/158 smokes.

## 2026-09-24 — "Gemini bounced this one": replayed, root-caused, recovered

10 of 267 turns (4%) shipped the bounce line. Replaying all 10 logged
prompts against the model with the production safety settings: every
one was refused 3/3, so the block is deterministic, not the flicker the
tier-0 comment assumed. Section ablation: in all 10 the recent-chat
window was necessary (the prompt minus chat passed every time), and in
6 it was sufficient with just the question. The trigger is not
lexical. The 9/23 refusal reduced to two harmless lines, "CRWV entry
here possibly <@id>" and "Damn 1dtes fcked me today", plus "what's abe
glw play"; changing any one of the mention, the swear, "1dtes", the
question or the names let it through, with or without our system
prompt. So no word list can predict it, and every existing rung resent
the chat nearly verbatim, which is why the whole ladder failed.

Scored recovery candidates on all 10 (3 trials each): chat normalised
(mentions, links, OCR removed) 6/10, last 15 lines 9/10, both 10/10,
chat dropped 10/10. New rungs after tier 0: `chat-trim`
(`_filter_safe_chat`) then `no-chat`, gated on the ladder's full block
condition. Code-reviewed; two findings skipped with reasons (tier 0
still runs first, pinned by its smoke; later rungs still resend chat).
600 tests, 158/158 smokes.

## 2026-09-25 — Economic prints: BEA key set, second arming source

`BEA_API_KEY` set on the worker at the owner's request; a pull from the
worker returned the PCE series through July 2026. I had told the owner
PCE printed 9/25 and then 10/30, both from recall ("usually the last
Friday"). BEA's schedule says 9/30 and 10/29; FRED's schedule agreed.
The morning deadline I set for the key did not exist.

The watch armed from the ForexFactory feed alone, by exact event name,
so a feed gap or renamed row meant a silent miss. It now also arms from
`OFFICIAL_RELEASES`, the agencies' published 2026 schedule (BLS empsit
and CPI pages, BEA release schedule, Fed FOMC calendar, read 9/25), and
pings ops when a scheduled release lacks its key, when it is not
published in time (BEA now waits 30 min, BLS 12), and once a day when
the table runs out (update annually). Code-reviewed: two findings,
both fixed.

Found, not fixed: the omni-calendar's econ rows come from
ForexFactory's this-week feed only (next-week returns 404), so the
Friday post for Monday carries no econ rows. Finnhub's economic
calendar is 403 (not on the plan), so the pulse runs on FF + agency +
FRED.

Same day: the omni-calendar's Friday sheet covers Monday, past the end
of ForexFactory's this-week feed (next-week 404s), so every Monday sheet
read "no notable US releases". Past the feed's reach it now fills the
majors from FRED's schedule (CPI, jobs, GDP, retail sales, PPI, PCE, all
8:30 ET) and says "major releases only · full list posts Sunday"; FRED
unable to answer reads "unavailable", not quiet. Code-reviewed: two
fixed, one skipped (lineup_signature format change matters only if the
7:30 refresh is re-enabled). `BLS_API_KEY` set on the worker (10 s
polling for CPI and jobs; the pulse's agency layer uses it too).

The 9/24 pulse ran on 6 PDFs because Dropbox received 7 on 9/23 and 34
on 9/24 (Goldman 0 and 6, against 69 and 39 the days before); the bot
ingested every file. The drop is upstream of this repo.

## 2026-09-25 — Omnipulse grading was blind to 3% of the library

"Omnipulse" is the owner's internal name for the shadow pilot pulse.
9/24 scored 47% faithful against production's 60%. Checking each
"unsupported" sentence against the source text: five of six were in
files the graders' search skipped. 39 of 1,429 published source files
carried NUL bytes from PDF extraction, and ripgrep treats such a file as
binary and silently skips it (JPM 17527 holds "favored names remain MS,
PNC and FITB" on line 203; the graders reported no document mentions
PNC). The cards were fine: c57 quotes that line verbatim. The files
skewed toward the long notes the pulse leans on (JPM briefings,
Washington policy, GS flows), so every fidelity score so far, for both
pulses, is suspect. The publisher strips NUL bytes now, and the 39
files on pilot-data were cleaned (only the NUL bytes removed).

The one real invention on 9/24, "Morgan Stanley takes the other side of
the level.", carried no figure and no citation, so the verifier never
checked it. A sentence naming a bank now needs a cited card or brief
from that bank (re-ask on failure); "wells" became "wells fargo" so
drilling prose does not count as a bank. A ticker check was scoped out:
the only ticker the graders flagged was correctly sourced, and a ticker
regex would misfire on UST, ECB and OAT. Code-reviewed, one finding
fixed. 9/21-9/24 need re-grading before their scores mean anything.

## 2026-09-25 — Omnipulse: why accuracy is not 100% and grouping misses 10%

Corrected grades, 9/21-9/24: 5 non-faithful sentences in 45. Two-bank
sentence with a trailing "per Academy Securities" read as covering DB's
figure (weak rule); a Morgan Stanley stop-loss written as its target
(model misread of a correct card; no cheap check); "may decide" written
as "decides" (rule conflict: voice contract bans hedging, rubric
penalizes a conditional stated as fact, editor.md said nothing); a
streak count from the older of two same-desk notes (the pack carried no
dates, and no rule preferred the newer note); the staged Morgan Stanley
disagreement (editor.md itself said "Name the disagreement between
banks", which demands one on days without one). editor.md gains rules
6-8 and the disagreement line now forbids staging one; the pack stamps
every brief and card with its publish date.

Grouping (17-29% against 10%): readers treat the five-label cap as a
quota and cut one-subject notes into their sections (RBC datacenter
tracker, BofA CPU note, five labels each), and file the same move under
each note's own angle (two Market Ear notes on the Russell, two
labels). reader.md now says five is a ceiling and a label is the move,
not the angle. The code merge on shared figures I proposed was
measured first and found nothing: the "duplicates" differ in wording and
figures, so the problem is story-level labeling, which the ledger by
design does not fuzz-merge.

Editor and reader prompts changed; the trial clock restarts (DAY1 was
not set). Grader prompts and fixtures untouched. Code-reviewed, no
findings. 620 tests, 158/158 smokes.

Owner decision, 2026-09-25: pilot metric 2 is pooled (option B, chosen
over per-day zero and over a capped middle ground). Sentences pool
across every counted day; the shadow passes when its pooled
faithful-rate is at least production's and its pooled unsupported-rate
is no higher. No fixed ceiling. Spec section 8 amended with the reason;
the scoreboard's per-day column is now the rate comparison only, and
the verdict names any counted day left out for a grader disagreement.
Code-reviewed, one finding fixed.

## 2026-09-25 — Omnipulse replay of 9/21, 9/23, 9/24 under the new editor rules

Editor re-run on each day's stored cards with the new editor.md and the
dated pack, then graded (shadow/<date>.md replaced; originals in
pilot-data history).

| day | shadow before | shadow replay | production |
|---|---|---|---|
| 9/21 | 87% (0 unsupported) | 87% (0) | 47% |
| 9/23 | 93% (0) | 80% (0) | 80% |
| 9/24 | 87% (1) | 100% (0) | 73% |

Pooled: 40/45 faithful either way, unsupported 1 -> 0. The targeted
misses are gone (staged Morgan Stanley disagreement, stale streak,
two-bank trailing attribution, 'may' as fact). Five distortions remain,
all precision misreads on different sentences: a claim credited to
SocGen that Goldman made, NDX stated as S&P, 'the belly' written as
'short-dated rates', a pause written as a trigger, HSBC's base case
written as its ceiling. One sentence is 6.7 points of a 15-sentence
sample, so 80-100% is inside sampling variance.

Grader variance, measured by accident: the grouping and brief-fidelity
inputs did not change (readers were not re-run), yet grouping moved
20% -> 36% on 9/23 and 17% -> 6% on 9/24, and 9/21's briefs went from 0
to 1 material distortion. Same input, different grade. The 10% grouping
threshold sits inside that noise, so single-day grouping verdicts are
not evidence either way. Raised with the owner.

Owner decision, 2026-09-25: pilot metric 1's fragmented-mass share is
also pooled over the counted window, by card count, against the same
10% line (same unchanged ledger graded 20%->36% and 17%->6% the same
day). The theme-changing mis-merge clause stays per day. Review note,
raised with the owner, not changed: that clause fails the window when
EITHER grader flags a merge, so it is now the noisiest remaining gate.

Owner decision, 2026-09-25: the metric 1 mis-merge clause is a majority
vote of the usable grades (a, b, tiebreak), two votes needed on the
winning side; the owner grade decides alone when it carries
`mis_merges`. Before, the tiebreak replaced both graders on this clause
too. Replayed on the existing grades: 9/9 and 9/17 flip to a merge
(both graders flagged one, the share-triggered tiebreak had cleared it),
9/4 and 9/23 become owner calls (1-1). All are shakedown days. The share
itself still comes from the tiebreak alone when one ran; a median of
three would match the vote, not changed.

2026-09-26 racism board. Ranks were challenged in the room on 9/25 (Sam
"fake news" at #10 with 239 slurs, DarkMark "never thrown a slur" ranked
#26). The rank was racial_humor_score, a 0-100 Gemini judgment re-made
every 6 hours from only the messages since the last refresh; the
snapshot history shows cemini23 10 -> 92 in two days on 13 lifetime
slurs, Monsoon 28 -> 75 in four. Replaced with per-message tags
(race_tags, tagged once, racial-slur regex before any model call) and a
count over 30 days (db.race_board). The old column is written NULL.
Every rank lookup now returns its evidence, and phase 10 appends it as
an Evidence block rendered in code (discord_bot/rank_evidence.py), per
the owner: ranks must come with evidence. Backfill: 60 days, about 115k
messages, 12k per 15-minute run. Until coverage reaches 95% the footer
says "tagging N% done".

Follow-ups not done: the profile prompt still asks Gemini for
racial_humor_score (output discarded; remove from the prompt and
schema); the trader score's chatter half is still re-read from each
refresh's new messages (owner asked only whether SV #1 is justified).

2026-09-26 costs. AI Studio (project BESS) shows $50.81 for Aug 30 -
Sep 26: $35.95 on 3.1 Flash-Lite, $12.30 on 3.5 Flash-Lite. Railway is
under its $5 minimum. Fixes: (1) the alert-channel trade classifier
now skips caption-only messages with no digit, no $ticker, no trade
verb and no reply parent; in 30 days that is 20,765 of 41,883 calls
and none of the 910 trades (all 32 digit-free trades were replies or
screenshots). (2) Profile deep rebuilds apply the 30-message floor and
stamp a skipped profile as rebuilt; five near-silent members had
returned empty responses 398 times in 30 days, and unstamped near-empty
profiles held all six per-run rebuild slots. (3) The profile prompt no
longer asks for racial_humor_score. Not changed: triage preview length
(quality tradeoff) and the 4x daily profile cadence.

2026-09-26 calendar. The Monday 9/28 sheet (posted Friday 3 PM) shipped
its economic block as "unavailable tonight". ForexFactory answers 429
readily (one probe from the worker drew one) and its only cache was in
memory, emptied by every deploy. The feed now keeps a disk copy on
/data (served on failure while it still covers today), an hourly job
keeps that copy current, and when the feed is down for a date it
covers the sheet shows FRED's majors with "full list unavailable"
instead of an empty block.

2026-09-26 trade detector on gemini-2.5-flash-lite: rejected. Replay of
30 days of caption-only alert messages that pass the pre-filter (369
logged trades, 900 sampled non-trades). The current model re-run found
310 of the 369; 2.5 Flash-Lite found 246 and missed 77 that 3.1 caught,
including plain ones ("Out of mstr 132c", "gg just closed CRDO 192.5c").
A ~20% loss of logged trades would move the trader ledger and ranks for
about $4-5 a month. Not switched. Side finding: 3.1 re-run on the same
captions reproduced only 310 of its own 369 calls (the replay uses
today's date for the prompt, which accounts for part of it).

2026-09-26 member trade batch. Member text posts in the alert channels
now go to Gemini in 30-minute batches per channel (analyst_log/
member_batch.py); callers and screenshots stay live. Replay of one week
(3,709 member posts after the pre-filter): 319 calls instead of 3,709.
Hand-checked disagreements put the batch at ~137 real trades found
against ~91 for the per-message path, with similar junk (~20 each). The
gain comes from context the single call never had: the author's earlier
posts ("Closed half at 11.5" after "MU 1100c") and each message's own
date. First version over-extracted (322); code checks fixed it: `fc`
chart commands skipped, ticker and strike must appear in the message,
its reply parent or the author's history, a member's name is never a
ticker, reactions and questions are not trades. Clear trades both paths
still miss: "Sold it all", "I just longed meta 745".

2026-09-26 Omnipulse body in production: built, switch OFF. Spec
docs/superpowers/specs/2026-09-26-omnipulse-body-in-production.md
(owner: "Go"). scripts/omnipulse_body.py fetches pilot/shadow/<date>
.clean.md from the raw host (api.github.com is refused by the routine's
proxy; the first build used it and review caught it), checks it, and
converts it to the draft's INSIGHTS section. pulse_driver.py gains an
omnipulse gate (STEP 2.6), re-splices the body after DRAFT and after
EDIT, exempts theme-choice checks, keeps adversarial findings to
RECAP/WATCH, and restores the body at preflight. Dry run on 9/25's real
draft and context with the 9/24 Omnipulse: validator clean, lint 2 soft,
no SCRUB, final validation clean. Pending owner: BRIEFS length (the
Omnipulse writes 8-11 themes) and flipping ENABLED for Monday 9/28.

2026-09-26 Omnipulse switched ON for Monday 9/28 (owner: "cap and switch
on for Monday"): MAIN EVENT plus the first 5 BRIEFS. The gate moved to
STEP 2.4, before the press-time check, so a wait for a late Omnipulse is
measured by that check (review). OMNIPULSE_BODY=off in the environment
forces classic for one process; the driver smoke sets it, since with the
switch on the gate otherwise polls pilot-data for 20 minutes.

2026-09-27 fantasy answers. "What are all the matchups that are still
close?" (9/28) shipped with "Couldn't verify these specifics": the
matchups payload was two totals per game, the model subtracted its own
margins, and figure provenance found no source for them. The matchups
topic now computes the story in code: leader and margin, each side's
standout and dud against projection, who is still to play with
projections, projected finals, comeback_projected, game status, and the
league's week standouts and busts (owner: "more entertaining than just
the score, like comebacks, player performance, win conditions").
Figure provenance also accepts a figure equal to the difference of two
sourced figures written on the same line. Live check on week 3: BK
trailed f.jamal by 12.6 with one player left projected 13.2, projected
to win by 0.6.

2026-09-28 first Omnipulse day went CLASSIC. The Omnipulse was published
at 14:01 UTC; the routine's gate polled 14:11-14:32 and got 404 every
time, because fetch_text sent the routine's GitHub token and the raw host
answers 404 to a token it rejects, even for a public file. The pulse
posted about 20 minutes later than Friday's. Fixed: the fetch goes
without the token first, the wait is 10 minutes, the gate says why it
went classic, and the routine has a backup route (read both files
through the GitHub MCP tool, save them, run `gate omnipulse --from DIR
--sha <blob sha>`; the sha check rejects a copy that is not the
published file byte for byte).

## 2026-09-28: /ask clock times count as specifics

"when is trump speaking today" (kloh, 17:47 UTC) routed WEB/FACT and shipped "2:00 PM ET" with no search and no sources. The time was right (the White House schedule listed a 2:00 PM announcement), but nothing backed it. `_FACTUAL_SPECIFIC_RE` had no clock-time pattern, so the web grounding net never forced the search retry. The same gap let the 2026-09-10 ORCL print and call times through. Added `2 PM` / `4:05pm` / `14:00` forms. The retry ladder now keeps a tool-sourced answer before accepting a "couldn't verify" retry, so the wider trigger cannot hedge over league or calendar data.

## 2026-09-29: first Omnipulse pulse, SCRUB instrument guard, token-less context reads

The 9/29 pulse shipped with `body_source: omnipulse` (gate found it on the first fetch). It posted 11:17 ET because the Claude.ai scheduler fired the routine at 15:08 UTC instead of ~14:05. The run itself took 9 minutes. The adversarial checker flagged 15 claims in the locked body; every one traces to a reader card from a real PDF (BTIG c557/c826/c831, Goldman c579/c586, JPM c648, Syz c776/c777). The checker sees only production's per-PDF extractions, so those were false alarms.

STEP 2's context fetch 404'd three times with the token and the routine fell back to the GitHub MCP read. Same failure as the 9/28 Omnipulse fetch. The three raw-host reads in the routine (context, volume-gate refetch, progress read) now send no Authorization header. The repo is public.

9/28: SCRUB, a voice pass whose prompt keeps tickers verbatim, swapped the rotation theme's `$VIXY` hedge for "puts on Goldman's own momentum index (GSP1MOMO)", a ticker in no source, and it shipped. `gate_scrub_relint` now runs `revert_new_instruments` first: any heading block (a `###` theme, or a `##` section) where SCRUB added a cashtag or a letter-led code with a digit goes back to its pre-SCRUB block. Plain acronyms and period codes (PCE, FY26, Q3) do not count, so a gloss SCRUB adds is kept. Replaying 9/28 restores `$VIXY`.

## 2026-09-29: LOW PDFs were already triage-only; their token counts were doubled

Asked to skip deep analysis on LOW-priority PDFs: the orchestrator has done that since the start (`process_single_pdf`, the `priority == "low"` branch stores the triage summary as the analysis). The LOW rows looked expensive (avg 18K input tokens, near HIGH's 21K) because the branch copied triage's counts into the PdfAnalysis and `insert_analysis` added triage's counts again, so every LOW row was recorded at exactly 2x (20,354 against 10,177 spent). Fixed: the LOW PdfAnalysis carries zero and the insert adds triage once. Historical LOW rows keep the doubled figure; halve them when reading spend from `pdf_analyses`. Real weekly PDF spend (9/22-9/29): HIGH 4.2M in / 0.44M out, MEDIUM 7.9M / 0.67M, LOW about 4.1M / 0.05M, roughly $5.80 a week at Flash-Lite prices. Triage itself is ~10K input tokens per PDF (32K-char preview plus a 10.5K-char system prompt).

Same branch: the pilot publish hook read `extraction.full_text`, but `extraction` is bound only on the deep-analysis branch, so every LOW PDF raised NameError inside the hook's try, logged as "pilot publish dispatch failed (non-fatal)". Harmless (LOW is never published) and now passes the triage text instead.

## 2026-09-29: Gemini call ledger

Splitting the $51 monthly Gemini bill by feature took a dozen production queries and still ended in estimates, because only the PDF pipeline recorded tokens. `ai_analysis/usage_ledger.py` now wraps every live genai client (`make_client(caller)` replaces each bare `genai.Client`): the wrapper records each response's usage_metadata in `gemini_calls` (caller, model, input, output including thinking, cached). Callers: pdf_triage / pdf_deep (via `as_caller` inside the shared PDF client), ask, profile_refresh, trade_classifier, screenshot_ocr, member_trade_batch, race_tagger, chat_ocr. `db.gemini_spend(days)` prices rows per model at list prices and `/status` shows the 7-day split. Estimated split before the ledger, for the record: PDFs ~$25/month, trade classifier ~$8-12 until the 9/26 pre-filter (1,323 calls a day for 28 trades) and ~$1 after, /ask ~$6, profiles ~$5-6, OCR ~$1. The dead-code paths (`report/synthesizer.py`, `report/theme_clusterer.py`) and one-off scripts keep bare clients.

## 2026-09-30: print embed redesign (owner layout, extra series, Quick Takeaway)

Spec `docs/superpowers/specs/2026-09-30-print-embed-redesign-design.md`. The table body from the morning lasted one day: the owner wants bullets in the shape `Core PCE (MoM): +0.2% (vs. +0.3% exp, below)`, m/m and y/y pairs on one line, extra series (PCE: real spending, personal spending and income, saving rate from BEA tables 2.8.6 and 2.6; CPI: shelter, energy, food; jobs: participation rate), computed lines (3-month annualized core, prior-month payroll revision), a Quick Takeaway below the numbers, and the agency source. `Line` gained display/pair/row/optional/table, `release_ready` waits only on required lines, `fetch_bea` takes a table and caches per table (the feed path needs T20804 and T20600 in one run), `build_rows` carries numeric values and the period, the ledger stores rows and the FOMC statement body (`_statement_body` slices the statement out of the page, the first version stored 12K chars of nav), `_sentences` protects U.S., a.m./p.m. and initials. The takeaway (`report/print_takeaway.py`) ranks tier-1 desks first, prefers same-period previews, caps other shops at two, drops bullets with unsourced figures or degree adverbs, and runs under a 20 s timeout so a hung Gemini call cannot delay the post. Side effect worth knowing: the econ-calendar feed now fills "Personal Income m/m" and "Personal Spending m/m" rows from BEA T20600; before, FRED mapped "personal income" to the PCE price index, a wrong number.

## 2026-09-30: /ask answers stock views from the bank research, not the room

"what do you think of MU upcoming earnings" matched no router shape, so the model saw every tool and picked chat search: the answer was the earnings date, the price and the room's own messages about MU, while 32 bank notes on MU (13 rating or target calls) sat unread in `pdf_analyses`. Owner: the room relies on the bot for research, not circularity. Two changes. (1) A `lookup_research` tool (`discord_bot/research_tool.py`, `db.research_for_ticker`): the latest analysis per PDF in the last 14 days whose entity index names the ticker, reduced to the parts about it (market_movers on the ticker, earnings lines, insights and trade ideas that name it or the company, ticker matched as a whole word). A new router shape TICKER_OPINION ("what do you think of / thoughts on / how does X look / into the print / should i buy" plus a ticker) prefetches it with the live price, and the earnings date when the question mentions the print, and injects it as the authoritative block. (2) Chat search left the catch-all tool set: it is offered only on the room shapes (ledger, chat history, fantasy, banter). The Data footer names it "bank research notes".

## 2026-09-30: print embed layout, /ask Data footer

The PCE print posted at 08:30 as four `**label** value · consensus · prior` lines in the calendar's amber. Owner asked for a clearer layout, the /ask green border and an @everyone ping on these releases. `print_watch.build_rows` now feeds both `build_lines` (the ledger record, unchanged shape) and `render_release`: a bold lead sentence for the first series with a consensus plus its verdict (above / below / in line, compared at the displayed precision), then a monospace table (actual, consensus, prior, verdict). `_post` uses `EMBED_COLOR = 0x228B22` and sends `content="@everyone"` with `AllowedMentions(everyone=True)`; a channel where the bot lacks the permission still gets the post, the ping just does not fire. FOMC keeps its single line.

/ask review of 9/29-9/30: the only web-routed answer with no citation ("what do you think of MU upcoming earnings") drew every figure from `lookup_earnings_date` and `lookup_market_price`, so it was correct but looked unsourced. `discord_bot/data_footer.py` now appends `Data: <feeds>` from the tool trace whenever there is no web Sources list, so tool-sourced answers carry their receipt (`data-footer` guard in the ask-log).

## 2026-09-30: no 10 AM pulse (classifier blocked the bootstrap), no research since 9/29

Two independent failures. (1) The Omnipulse editor refused to run: the readers had no cards for 9/30 because Dropbox received no research after 9/29 09:45 UTC (no `Sep 29` or `Sep 30` folder under `/Current/2026/September`, poller correctly found 0 new files). Same upstream pause pattern as 9/23-9/26. Nothing on our side. (2) The 10:07 ET routine run was stopped at its first command by Claude.ai's auto-mode classifier ("Credential Leakage"): the scheduled prompt exported a plaintext GitHub PAT, wrote it to /tmp and curled with it. The same command had run every prior day. No pulse was synthesized or posted. Fix: the bootstrap prompt (Claude.ai trigger `trig_01PyVG6upw8ddZoSZrQaKfP6`, updated 14:30 UTC via the API) and `routine-bootstrap.md` carry no token and fetch the routine unauthenticated. STEP 2 and STEP 6 treat a missing token as a note, not FATAL, since reads are unauthenticated (2026-09-29) and commits go through the GitHub MCP tool (api.github.com is blocked in the sandbox). Re-fired at 14:30 UTC.

## 2026-09-29: light pulse on a miss day (built, not live)

Owner option (a): when the Omnipulse is missing or unusable after the 10-minute wait and `MISS_DAY = "light"`, the pulse ships RECAP, TRADE BOARD and WHAT TO WATCH around `LIGHT_BODY_NOTE`, no research body. Rides the omnipulse-day path: `omnipulse_body.py fetch` exits 4 with the note as the locked body and an empty headline, the driver prints `DECISION: LIGHT` and writes `pulse_mode.txt = light` plus `light_reason.txt` (`omnipulse_mode()` is true for both modes), preflight checks the note instead of theme headings, STEP 6 stamps `body_source: light` and `light_reason`, the bridge pages ops once per pulse file. A `fetch error` light day still tries the MCP backup read once, since the Omnipulse may exist. The splitter, formatter and web fragment already tolerated a theme-less INSIGHTS section, and `tests/test_light_pulse.py` pins that with the real 9/25 DRAFT. `MISS_DAY` stays `"classic"` until the classic pulse is retired.

## 2026-09-30: /ask live harness, trailing view forms, MU/ACN quality findings

`scripts/ask_live.py` (skill `.claude/skills/ask-harness/`, `.gitignore` now admits `.claude/skills/`) runs one question through the real `_answer_with_gemini` on the worker with the live DB read-only; the quota row, the QC log entry, the spend ledger and the cross-window memory are capturing stubs, recent chat is rebuilt from `chat_messages`. Every sample shown to the owner comes from it from now on; `ask_fixture_run.py` mirrored the tool loop and could not show a channel-exact answer. Router: "MU thoughts?", "mu thoughts", "$MU bull or bear?" reach the research prefetch when the view word directly follows the ticker (`_trailing_view`); "market thoughts?" stays unknown, "whats MU at, thoughts?" stays a price question.

Owner review of the live MU and ACN answers found the /ask research path shallow for four reasons, all downstream of ingestion (the Callahan PDF was pulled from Dropbox and compared: ingestion was faithful, "SCAs" is Goldman's own undefined shorthand). (1) The model paraphrases the digest lines instead of explaining them and carries desk shorthand the room cannot read; no /ask rule or check translates. (2) The research reducer keeps schedule-only lines (8 of 12 MU notes said only "reports Wednesday") and dropped JPM's data points (DRAM prices +20% q/q, HBM market $100B) because their metric field did not name the ticker. (3) Google was allowed on the view shape but not called; the Lite model skips it unless forced. (4) "should i slam calls on ACN earnings" routed to the options-chain shape, which excludes research and Google, so Goldman's consensus-short preview never reached the answer. Owner direction: every ticker answer must say which business line drives the metric discussed. Planned: ticker questions default to the research prefetch, options-on-earnings questions get research plus chain, an implied move in code, a cached per-ticker business primer, a forced grounded pass, an undefined-acronym check.

## 2026-09-30 (evening): stock answers get a snapshot, news, a business primer; calendar drops Fed member speeches

Owner direction, in order: an answer about a stock should say which part of the business drives the figure discussed; the swing-trader triage (binary events, what it is, liquidity, range, float and short interest, dilution) narrated with dates and never graded ("this is all discretionary so don't dictate any thresholds just narrate the data"); samples must come from the live harness. Built: `lookup_ticker_snapshot` (Yahoo, every single-stock shape), `ticker_news` (a grounded search run in code, because the model skipped Google whenever a research payload was present and answered MU from pre-print previews two hours after the print), `ticker_primer` (stored five-line business description, 30 days), research and Google on options questions, the straddle's implied move in dollars and percent, earnings `when` in New York terms, and New York time first in the runtime header (the model read "today" off the UTC line after 8 PM ET). The harness needed the worker's library path and a `zlib` import before numpy; without them every Yahoo tool failed in the harness only, and an ACN "options chain error" was reported to the owner as a production fault before the cause was found.

Calendar: the economic block listed every US event, and the week after a meeting that is 6-8 FOMC member speeches a day (the 10/1 sheet had eight). Owner chose to drop them; only the chair's appearances stay (`is_non_chair_fed_speech`).

## 2026-10-01: pulse routine reads its own checkout; /ask stock answers are outlined in code

Pulse. The 10:07 ET routine was blocked 90 s in by Claude.ai's auto-mode classifier ("Code from External"): the bootstrap downloaded synthesis-routine.md with curl and ran the Python inside it. The live bootstrap now copies the file from the session's checkout (every fire clones the working branch); re-fired at 12:54 ET, posted 1:02 PM ET to both channels. Separately the Omnipulse was rejected by the gate (4 source files unread at the 9:55 edit): the feed resumed after its 9/29-30 pause, documents arrived in a burst, and the readers read one at a time at 5-7 minutes each; the 9:15 readers run hit its 90-minute limit. Parallel reading or a backlog-aware editor wait is an open capacity decision for the owner.

/ask. Every sample of the patch-and-rewrite approach found a new failure (previews read as the outlook after MU printed, overnight option zeros read as data, the business line bolted onto a consensus total, a print attributed to Goldman that came from the news search, 14 s and seven model calls). Owner approved the structural fix: `discord_bot/stock_outline.py` builds the answer's outline in code (PRICE, RESULT or UPCOMING, DRIVER, two DESK slots, OPTIONS, POSITIONING), each fact with its true source, and the model words one arrow per slot. First live run: MU in 7.5 s and 3 calls, no rewrites, the print first with y/y growth, JPMorgan as the pre-print expectation, Goldman's post-print view with its own figures. Supporting work the same day: growth computed from Yahoo (consensus y/y, EPS beats, report dates), fresh-print detection, the overnight-chain fix, the primer anchored to the latest 10-K (MU still sometimes returns its pre-2025 segment names from the web), a business-line and an implied-move backstop.

## 2026-10-26: quality audit run 6 fixed (10-18 to 10-26 window)

Railway's 10-21 security incident revoked the session token; the owner rotated the GitHub, Discord, Gemini and X keys with `scripts/rotate_railway_secrets.py` (not committed) and redeployed. Audit fixes shipped in six commits. The regression first: the 10-18 change that made /ask share the calendar's Nasdaq date check dropped SpaceX ($2T), which Nasdaq listed late; a large Finnhub-only name is now kept and flagged unconfirmed (cap decides, revenue only when no cap is cached, since Finnhub's revenue is in home currency). Structural: the router no longer attaches the stock outline to banter replies or member-trade questions, every reword must keep the answer's figures (`guard_floor.acceptable_rewrite`), and the profile writer sees what each short line answered. New computed answers: margin calls, foreign market hours, valuation multiples, returns after dated events, coin prices, unread channels, a week slate covering every day. Not fixed this round (rule rows or low): A13's banter figure check, A29-A31, A33, M3, M4, M9, the Personality paragraph check. R1 (no Dropbox PDFs since 10-19 18:54 UTC) is upstream and still open.

## 2026-10-27: code-built answer bodies for data questions

Run 6 found the same cause under five shapes: the model, handed the data, listed part of an earnings week, skipped margin arithmetic, computed post-unlock returns wrong and got a forward P/E wrong. Each had been answered with a per-shape module plus a check that repaired the answer afterwards, and the 10-27 harness reruns showed the limit (the model's slate lines out of order with the fill-in lines after them, SpaceX returns computed by the model from the series although `event_dates` existed). Owner approved the structural change: for a week slate, a margin question and returns after events, `discord_bot/answer_block.py` renders the body from the prefetch in code, the model writes only the opening, and phase 9 composes them after the ticker-liveness check. `slate_week.fill_missing_days` is deleted. Returns after events now prefetch `event_returns` (one grounded search for the dates, `ask_events` in the spend ledger, 14 s deadline; dates from a reply with no links are marked unconfirmed). The fixture runner mirrors the blocks. Next: the figure-provenance check still skips grounded answers; closing that is part 2.

## 2026-10-27: figure provenance on grounded answers (shadow)

The figure check skipped every web-grounded answer because search results carry only a title and a link. Google's grounding does return `grounding_supports`: the answer passages each result backs (probe on the worker: every MU figure bullet was marked). `figure_provenance.supported_text` reads them, every tool-loop round keeps its passages in `_ask_meta["grounded_passages"]`, and phase 7 adds them to the evidence for a grounded answer. Grounded answers run in shadow while `bot._FP_GROUNDED_LIVE` is False: the guard `figure-provenance:grounded-shadow:<action>[:<lines>:<tokens>]` and a log line record what would be stripped, and the answer is unchanged. Next: review a few days of shadow guards in the audit, then flip the flag (or tune) and retire the per-shape `unforced-*` validators the check makes redundant.

## 2026-10-27: /ask gets its own token budget pool

Dropbox delivered a week of backlog (1,270 PDFs, 16:17-17:09 UTC) after nothing since Oct 19. PDF triage and deep analysis used the whole shared 4M daily token budget by 20:06 UTC, 426 PDFs failed on it, and every /ask after that was refused with "Daily token budget reached". `ai_analysis/token_budget.get_budget(pool)` now keeps one counter per pool: "default" for PDF analysis, "ask" for /ask (`GEMINI_ASK_DAILY_TOKEN_BUDGET`, 4M default). The counters live in process memory, so this deploy also resets the PDF pool for the rest of the UTC day.

## 2026-10-27: MEDIUM deep analysis through the Claude lane (spec phase 2)

Owner approved moving MEDIUM deep analysis off Gemini (about $11 a month, spec `docs/superpowers/specs/2026-10-06-retire-gemini-pdf-pipeline-design.md` decision 3). `MEDIUM_INGESTION_BACKEND=claude_lane` hands MEDIUM notes to the existing lane: `claude_lane.hand_off` publishes the text to `source-text-all/` with `"lane": true` in the meta (never `source-text/`, which the frozen Omnipulse readers read), `scripts/pilot_analyze.pending` lists every HIGH note first and then only the marked MEDIUM notes (the graders' folder also holds Gemini-analysed MEDIUM notes), the loader stores the triage priority instead of a hard-coded HIGH, and the readers' 25-a-day cap counts HIGH rows only (`get_lane_rows_any_status` now returns the triage). Measured lane throughput on 10-27: 25 notes per run in 15-18 minutes, runs every 30 minutes on weekdays, so roughly 800 notes a day against about 90 HIGH plus MEDIUM on a normal day. Triage stays on Gemini (the routing waits on it). Same fallbacks as HIGH: 120 minutes, the lane's attempt cap, and the pre-pulse sweep.

## 2026-10-27: budget refusals no longer use retries; Dropbox upload broke on Oct 25

Of the 368 backlog PDFs that failed today, 62 (52 MEDIUM, 10 HIGH) failed on the exhausted PDF token budget and spent all three retries against it within 15 minutes, because the queue retries failed PDFs every 5 minutes. A `BudgetExceeded` now returns the PDF to DOWNLOADED with no retry used, `process_pending_queue` and `claude_lane.run_fallbacks` start nothing while `get_budget().exhausted()` (under 20K tokens left), and a lane fallback refused by the budget stays routed to Gemini. The 62 were re-queued by hand.

The other 305 are not PDFs: each is a 17-byte file holding `{"success":false}`, and Dropbox lists the same 17-byte size, so the upstream uploader wrote an error body where the PDF should be. Day folders Oct 21-24 are clean, Oct 25 is mostly broken, Oct 26 is entirely broken (82 Goldman, 20 UBS, 16 ING and the rest). Re-queuing cannot fix them; the uploader must be fixed and those folders re-uploaded.

## 2026-10-27: batch process, non-PDF files, theme build cost

At 01:00 UTC (9 PM ET) the Discord gateway froze for over 25 minutes ("heartbeat blocked for more than 1470 seconds") and /ask stopped answering. Two jobs collided. The bridge's pulse-context build, every 15 minutes, clustered 473 notes (3,541 mentions into 1,425 clusters) with a pure-Python cosine loop. Two worker threads held one CPU core between them and the process grew to 2.6 GB. The nightly profile refresh then read the chat table on the Discord thread. That read takes 0.1 s alone, but every row needs the interpreter lock back from the busy threads, so it crawled and held the event loop the whole time.

This was the third failure of the day with one cause: a burst of research broke /ask because one process ran everything (shared token budget in the morning, retries burned in the afternoon, the gateway freeze at night). Earlier freezes (2026-08-10 `fef7432c4`, 2026-09-09 item 10) were fixed one blocking call at a time. The structural fix: `scheduler/batch_proc.py` runs PDF ingestion, the Claude lane, the pulse-context build and the profile refresh in a child process with its own interpreter. The theme clusterer's math moved to numpy (7 s on a worst-case 3,541-mention input), its embeddings are cached and an unchanged input reuses the last result. The profile refresh's chat loads run in a worker thread.

Feed: the research-feed watchdog did fire during the dead week (for example 2026-10-26 11:00 ET, "116 hours ago"), but it counted any new file, so the 305 `{"success":false}` files would have silenced it. The watcher now stores a file without the `%PDF-` marker as `not a PDF`, pings ops once per poll, and downloads a new Dropbox revision of such a file, so re-uploading the Oct 25 and 26 notes is enough. Before this, a re-upload at the same path would have been skipped. The 62 budget-failed PDFs were picked up by the retry sweep after `b09bffd91`, so the re-queue script was not needed.

## 2026-10-28: /ask scoreboard

`scripts/ask_scoreboard.py` measures the /ask pipeline from the ask logs, so a fix can go where the failure starts (route, data, contract) instead of into another after-the-fact check. The Route line in the ask log now carries the router's `shape:` (`db_parts/summaries.py`); entries before this date get it by re-running the router. First run over 2026-08-31 to 10-28 (727 answers): the router's catch-all took 40% of answers as factual questions and 24% as banter; the words of 15% of answers were changed after the model wrote them, and 22% got only the dash and semicolon cleanup. Today's router still sends fantasy-channel questions with no football word ("am i winning", "how am I looking this week", "do i have any zero players") to the catch-all, where the model reached the league tool on its own.

## 2026-10-28: router misses from the scoreboard

Of the 294 catch-all factual questions in the 60-day scoreboard, about 50 belonged to shapes the router already had and missed on wording. The patterns now cover: the earnings slate with a session word and no ticker ("earnings after hours? list them", "after 4pm", "this morning earnings", gated on no ticker so "TSLA earnings after hours move" stays about TSLA), the singular "earning releases"; the date shape for "when's ibm report" and "what time apld report earnings" (lowercase ticker after "when's" / "what time"); a slate question that also reads as a date question no longer loses the slate when it names no ticker; the econ calendar for "data comes out", "data releases", "events" in a time window, and rate raise/cut odds; news for "why has X been trading down", "what just happened with", "headlines"; "fundamentals" as a snapshot field; the ledger for first-person open calls and a named caller's trades with one to three words between; chat history for message counts and chat summaries; fantasy for plural "matchups" and, in the league channel, score, players, projected, swap, "am i winning", "how am I looking", "how likely am I to win". An all-time-high question with tickers goes to price history with `all_time_high`, which `lookup_price_history` computes from monthly bars since listing (the default 90-day window never holds the high). "AMC" stays a session abbreviation, not a ticker. Replaying all 1,963 logged questions through the old and new router changed 67 shapes; the catch-all factual share of the 60-day window fell from 40.4% to 34.5%. The rest are definitions, sports, subjectless follow-ups and questions no tool covers (bond prices, CDS, ETF lookups).

## 2026-10-28: /ask outcome measure

The scoreboard counted repair work (checks fired, words changed), which can fall while answers get worse. `scripts/ask_outcomes.py` adds the outcome: an answer is "corrected" when a reply to it says it was wrong, incomplete or answered something else ("you forgot spcx", "GMS is owned by home depot", "I said gay not racist", "it's already live"), attached to the answer the reply quotes in the same channel; "asked again" is the same asker repeating the question within 10 minutes. Both come from the ask logs, so the scoreboard reports them per shape with no production access. The pattern was written from all 316 replies to the bot from 09-01 to 10-26, labelled by hand: 50 were corrections, it catches 44 with 3 false alarms (banter like "you wrong for that"). Three of the six misses are second corrections of an answer already caught. First reading over 08-31 to 10-28: 45 of 727 answers corrected (6.2%), 5 asked again. By shape: earnings slate 17.4% (Dell and PANW missing on 09-01, before the Nasdaq cross-check; SPCX on 10-20, fixed 10-26), chat history 13.8% (rankings that misread the trait asked about), catch-all about 6.5%, ticker opinion 1.9%. Not covered: corrections the room posts without replying to the bot, and answers nobody reacts to; those need the channel's messages after each answer (the audit bundle's `room_after`) and would run on the worker.

## 2026-10-28: chat counts in code

Following the scoreboard's chat-history row (13.8% corrected), the live harness showed the rankings fix of 10-02 holds ("who's the gayest in the chat" picked real people from the chat, not the racism board) and three of the four corrections predate it. The live failure is counting. "How many times has Abe said slam or slammed in his channel in the last 21 days" went to the chat search, which ignores the member and the window and stops at 20 rows; the model counted 6 across the server, `validate:unforced-time-series` deleted that line, and the answer was a list of quotes. A read-only count on production: 0 in abe-alerts, 6 across the server. Two older shortcuts in `bot.py` had the same flaw: the slur count ignored the member named and always used 30 days, the message count ignored the window asked for and found the member with a LIKE on names.

All three are now `discord_bot/chat_count.py`, which answers before the model with no Gemini call: members by `<@id>`, the alias map, or an exact logged username or display name (for "BK", too short for the alias map); the window asked for ("last 21 days", today, yesterday, this week, this month, total); the channel asked for ("this channel", "his channel" = a registered caller's alert channel, `<#id>`), with every channel beside it. Words match whole with their ordinary endings ("Islam" is not "slam"); a slur takes a plural only (prefix matching counted "spicy" and "spices": 153 false hits on production). A slur tally names nobody and quotes nothing, like the shortcut it replaces. The owner's 2026-06-04 rule stays for a member's message count with no window: the larger of the channel's last 6 hours or last 100 messages. A name that resolves to nobody, or "you", goes to the model as before. The live harness now loads the member alias map the worker builds at boot.

## 2026-10-28: print alerts with no model call

Owner review of today's FOMC post. The two takeaway bullets restated the decision line, credited desks with forecasts ("Goldman expected X") instead of saying what the print means, and never said who dissented or which way. The parser only kept the 10-2 tally. The owner set the goal: the alert posts the second the data lands, so it can never report the market's reaction, and the one judgment it makes (the verdict and what it means for the Fed) must be a written rule, not a model's call. Spec `docs/superpowers/specs/2026-10-28-print-alerts-deterministic-design.md`, approved with its template text.

`report/print_takeaway.py` (Gemini, up to 20 s on the release path) is gone. `print_data.py` builds the release (the core change before rounding from index levels, the jobless rate from the unemployed and labor-force counts, payroll and core revisions), `print_verdict.py` turns each input into a signal and a truth table into the title, `print_templates.py` fills owner-approved sentences, `print_render.py` writes the message text ("@everyone Sep CPI: Hotter than expected", the lock-screen line) and a title-less embed. The Fed sentence follows the policy state read from the FOMC ledger (tightening since the Sep 16 hike), so no hot-print alert talks about cuts. Today's decision under the new rules: "Oct FOMC: Hawkish hold" (two dissents for a hike against none in September). New series: average weekly hours, PPI less trade services, the unemployed and the labor force; PPI's Nov 13 and Dec 15 dates are on the release schedule (bls.gov). The stored statement no longer starts with "-->" residue, and the FOMC alert shows changed sentences as Was / Now. The officials' rate projections (Dec 9 is the next projection meeting) have a signal slot but no fetcher yet. Tests replay the five real posts since 09-16 and run seven scenarios per release.

## 2026-10-28: FOMC rate projections in the print alert

The last open item of the print-alert spec. `report/fed_projections.py` reads Table 1 of the Fed's projection page (`/monetarypolicy/fomcprojtabl{YYYYMMDD}.htm`), which is published at 2:00 PM with the statement at the March, June, September and December meetings and answers 404 otherwise. The table carries the previous projection meeting's medians under each row ("June projection"), so the comparison needs nothing from the ledger. The parser follows the cells' `headers` attributes because the cell ids differ between pages (`xt1b2` in September, `xb2` in June); tested on the real December 2025, June 2026 and September 2026 tables. The projection signal is next year's median against the previous meeting's. The alert adds "Median rate projections vs June:" with this year, next year and the longer run, and the takeaway's second sentence becomes "Officials now see rates at 4.1% at the end of 2027, up from 3.6% in June." in place of the statement-topics sentence. The rendered order puts the projections before the statement changes, the order the verdict ranks them. On a projection day the post waits up to 2 minutes after the statement for the table, then posts without it and pings ops. Replayed against the live Sep 16 pages: "Sep FOMC: Hawkish hike" (the 2027 median moved up half a point).

## 2026-10-29: PCE alert review, two layout changes

The first live post under the new format (Sep PCE, 8:30:14 ET) matched BEA and ForexFactory on every figure. Owner review found two lines a reader could not use. A yearly rate or a level with no forecast now carries the month before ("Headline PCE YoY 3.6%, up from 3.4%", "Saving rate 3.8%, down from 4.0%", "Core PCE YoY 3.1%, unchanged"), since a bare 3.6% does not say which way inflation moved; a line with a forecast still compares to the forecast only. "Core PCE 3M" is written out as "Core PCE, last 3 months annualized". Both apply to CPI, PPI, PCE and the jobs report (wage growth YoY, participation). The owner then left the three takeaway changes to my judgment (10-30), and they are in `print_templates.py`, PCE only: a headline sentence when the month is 0.4% or more or negative or the yearly rate moved 0.2 point or more (PCE's headline has no forecast, so the verdict never sees it; the Sep 29 report's +0.5% and 3.4% to 3.6% went unmentioned); the saving-rate move with its previous value and "as spending outpaced income" when nominal spending and income growth agree with it; and on a day with no hawkish or dovish read, "Core PCE is running at 3.1% a year, against the Fed's 2% goal." in place of "no clear new signal" when the takeaway has room (three sentences at most). CPI and PPI keep the old sentence because the 2% goal is set on PCE. Today's takeaway under the new rules: "Core inflation matched expectations. Headline inflation rose 0.5% on the month, and the yearly rate rose to 3.6% from 3.4%. Real consumer spending was flat, and the saving rate fell to 3.8% from 4.0% as spending outpaced income."

## 2026-10-30: profiles judged by their source messages

Run 7 of the quality audit found the profile writer still framing quotes outside their context even though, since 10-26, it was shown each line's reply parent and the messages before it: a joke about Grand became kloh's own child, another member's cat and orange juice trades became the poster's, and two-to-five-month-old lines read as recent life. Four regex patches on the writer's text had not stopped it, so the decision moved into code.

Recent trades is now written from the 30-day trade log (`scripts/profile_trades.py write_recent_trades`): one line per contract, closes first with the logged gain, then opens with "no exit posted" or "expiry passed with no exit posted, outcome unknown", or "No trades logged in the last 30 days." The writer outputs the header alone and its version is thrown away, which ends invented gains (tulch's "+169%"), outcomes on open trades, months-old chat trades, empty headers and dropped wins. The prompt lost about 4,000 characters of Recent-trades rules.

`scripts/profile_guards.py` traces every quote of two words or more to the member's message (`find_source`, by `author_id`) and judges the bullet by it. Dry run over the 34 profiles rebuilt in the last week (read-only on production): 34 bullets would go, including kloh's goth line, BK's "incorrect" SPCX and Venezuela framing, a "toe curry" line that answered a joke about Abe's cousin, otyfy's invented "$16k", nine one-word slur Voice lines and nine repeated quotes. One wrong drop showed "ill" (I'll) was missing from the first-person words; fixed before commit. Kept takes and life bullets now end with the source's date and who it replied to, so /ask sees when and to whom a line was said.

## 2026-10-30: /ask guards strip, never rewrite

Run 7's second design problem. Eleven /ask guards answered a detected problem by asking the model to rewrite the answer and add something: a business line, the printed EPS, the straddle's move, the right side of a fantasy matchup, a name, fresh roast material, a different joke, an outcome replaced "with what is verifiable". Most of these regenerated from the prompt without the draft (the draft never joins `contents`), so "change nothing else" could not hold. In three of the four run-7 cases the rewrite added an error the draft did not have: "driven by Google Cloud" on a GOOGL miss that came from the SpaceX mark, a garbled clause in RDDT, and a clapback that put Wock's line in Monsoon's mouth (checked in the DB; the draft had it right). Two more had no material to work from at all: the P&L-monotone rewrite was asked for personal color and given no profile, and a rejected ledger rewrite shipped the claim the ledger had disproved.

Now each guard does one of four things. It strips the sentence it cannot vouch for (clapback fidelity, the ledger check, recycled hooks, repeated spans, member outcomes, both fantasy checks). It adds a line built in code from data (the printed EPS from Yahoo, the straddle's move from the chain, the subject's name in front of an unnamed third-party roast). It records a label (`business-line:missing`, `pnl-monotone`). Or it re-runs a full answer with tools (grounding, TA, the validator ladder, untouched). The fuzzy invented-detail signal only labels the turn, as before. The register rewrite (tone and plumbing, novel-ratio checked) is the one rewrite left. Strips other than the ledger's keep the 40% floor; a fidelity strip that would gut the answer goes to the disengage line on a hostile exchange or the plain re-answer otherwise; a ledger strip that empties the answer says "Their trade log doesn't show that." `guard_floor.plausible_rewrite` and `acceptable_rewrite` had no callers left and are gone.

## 2026-10-30: tickers checked against the listed-symbol table

Run 7's first design problem (A3, A6, A9, A16, A17). The router decided what a ticker was from hand-kept stopword lists, and each audit found words they missed: "DOD" ran five tools on an ELMT question while the asker's lowercase "elmt" was ignored, "When is Exxon earnings" looked up EXXON, "is hood in a crypto hole ?" fell to the catch-all with no stock data, a pasted article about Google indexing Discord priced GOOGL, and "how has rddt performed last 3 earnings" found no ticker at all.

`discord_bot/listed_symbols.py` loads Nasdaq's daily symbol directory (12,037 listings; snapshot in `assets/listed_symbols.txt`, refreshed daily on the worker). A capitalised or lead-in token counts only if listed; a company name in a ticker slot is looked up by the directory's names (Exxon -> XOM); in a stock question a lowercase listed symbol with no lead-in counts unless it is an English word or a word the room types in lowercase far more than in capitals (`assets/room_words.txt`, 113 words from four months of chat, read-only: "tho" 661 lowercase to 3 capitals, "qqq" 1,228 to 250 stays a ticker). An unlisted token survives only when nothing listed is named, so coins and OTC names still price. A pasted message with no market word no longer gives up company names or two-letter capitals. Fact questions on the opinion route ("is Amazon on net negative cashflow ?", "what is ELMT stock") take the factual register instead of banter. "Last 3 earnings" and "which earnings beats sold off?" (the stock from the replied-to answer) go to event_returns, whose earnings dates now come from Yahoo with the session and the beat or miss instead of a search. Over the window's 33 questions the router now gets ELMT, XOM, HOOD and RDDT right and stops pricing DOD, EXXON and GOOGL. Open: "MSTR earnings after the bell." still routes to the day's slate.

## 2026-10-30: "what is X" searches the last 90 days

Audit A7. "what is ELMT stock" ran the news search over the last week, found nothing, and the answer never mentioned the Defense Department's $450M stake of 9-14, the event that moved the stock 33% in a day. The profile shape ("what is ELMT?", "what does elmt do") now runs the news search over 90 days. Probes on the worker showed what it needs: with the ticker alone the search returned nothing for ELMT; with the directory's name ("The Elmet Group Co.") it found three minor September items and still missed the stake. So code now takes the three largest one-day moves from Yahoo's closes and the search is asked what caused each. The moves go into the block too. Every news search, the 7-day one included, now carries the company's name. `_PROFILE_RE`'s end-anchored forms never matched a question ending in "?" (a closing `` after "?"), so "what is NVDA?" fell to the catch-all; fixed with a lookahead. "Who is X" now needs a cashtag, and the profile route stands down when a member is named, because "who is BK?" and "who is sam?" ask about members and both are listed symbols.

The first live run after that change still returned no news: Yahoo's closes gave the right moves (9-14 +32.8%), but the search answered "NO RECENT NEWS" in four tokens on both tries. Asked first why the stock moved on each of those days, then for the other events since a date, the same model found the stake, the $36M Defense Logistics Agency contract, the $125M Masan investment and the August results, with 5 to 13 links (probe on the worker, five runs). The prompt now has that order. The second live run still came back empty: the search wrote nine correct lines, but the grounding metadata had no links, and the rule that a line older than a week needs links dropped them all (four probe runs, all correct, all unlinked). Unlinked lines now count across the 90 days, on the same ground as the week's search: the oldest date is past what the model was trained on, and the block still tells the model to treat an unlinked line as unconfirmed.

## 2026-10-30: denials need a source

Audit A5. The ELMT answer said "The Department of Defense holds no direct reported equity stake in the company" (10-28, and again in today's harness run) after the news search came back empty: the model read an empty result as a negative. Figure provenance cannot see this because the sentence has no number. `discord_bot/absence_claims.py` finds sentences that deny a stake, ownership, deal, contract, offering, filing or announcement ("holds no stake", "rather than a direct equity stake", "has not announced a deal", "the stake was never announced") and keeps one only when the evidence denies the same noun within a few words of a negation. The evidence is the tool payloads, the injected blocks and Google's backed passages. The chat and the bot's earlier answers are left out, so a wrong denial from yesterday cannot back today's. Phase 7 runs it on factual answers after figure provenance, strip only, under the shared 40% floor. Over the last two weeks of logged answers (138) it finds one denial, the 10-28 ELMT sentence.

## 2026-10-31: free cash flow is operating cash flow minus capital spending

Audit A8. On 10-29 an answer gave Amazon's free cash flow as +$3.2B, from the snapshot's `free_cashflow_ttm`, which was Yahoo's quote-summary `freeCashflow`. That field is Yahoo's own levered estimate, not what a company reports. Amazon's trailing figure through June was -$7.6B (Monsoon: "Not so accurate on Amazon"), and through September, reported that evening, -$42.4B. The quote summary's `operatingCashflow` was a quarter behind as well ($161.4B against $168.3B). The snapshot now reads Yahoo's trailing series (`Ticker.ttm_cashflow`, one extra call of 0.2 to 0.9 s, stocks only) and shows operating cash flow, capital spending and their difference with the period end: "operating cash flow $168.3B, capital spending $215.2B, operating cash flow minus capital spending -$46.9B (four quarters to 2026-09-30)". Capital spending there is gross. Amazon subtracts proceeds from asset sales and incentives, so its own figure is about $4.5B smaller. The line names the calculation rather than calling it free cash flow for that reason. Yahoo's `freeCashflow` is no longer read; when the series is missing the snapshot carries the quote summary's operating cash flow alone.

## 2026-10-31: snapshot figures are not graded

The owner's rule for stock answers is to narrate the data and never grade it, and the snapshot prompt says so, but four of 42 October answers that carried the snapshot attached a verdict to a figure: "Heavy short interest standing at 29.5% of float" (10-13), "on heavy volume of 13.9M shares" (10-21), "elevated short interest at 27.8% of float" (10-28), and the 10-30 ELMT harness run's "short interest sitting heavy at 27.8% of float". `discord_bot/metric_grades.py` deletes the grading word and keeps the figure ("short interest sitting at 27.8% of float"), fixing "an"/"a" and bold marks. It touches a word only when it is attached to a snapshot metric (short interest, float, volume, beta, debt, cash, valuation, P/E, market cap) whose own figure follows ("of 13.9M", "standing at 29.5%"), so it never removes data; a digit elsewhere in the sentence does not count ("low float names rallied 20%" is left alone). A grade with no figure ("High valuation expectations") is left alone too, and the prompt line against grading stays for those. It runs last in phase 9 on every answer, since the model calls the snapshot itself on the catch-all, and records `metric-grade:<words>`. The snapshot's new cash flow read runs only with time to spare and is not counted against the growth reads' budget.

## 2026-10-31: one company beside an earnings session word is that company

"MSTR earnings after the bell." (10-29) took the earnings-slate route and got the day's whole list, because any session word ("after the bell", "tonight", "this week") beside "earnings" meant the slate, named ticker or not. Now one listed company (an English word written in lowercase does not count, "companies has earnings" is not Hasbro) routes to that company's earnings date with its research, news, snapshot and primer; "is AAPL reporting today" gets the date without the research. A list request ("who", "which", "what earnings", "besides", "what else", "do we have") and two or more companies stay on the slate. Over 1,950 logged questions since May two change route, both correctly: the MSTR one and "what day does ASML report earnings next week".

## 2026-10-31: the printed EPS carries the estimate it is set against

After the routing fix, the MSTR answer said "diluted EPS printed $44.75, beating expectations" and never gave the $22.89 estimate, which the snapshot carried. The owner's rule puts the figure beside a beat or a miss. `_fresh_print_guard` already put a line built in code in front of an answer that lacked the printed EPS. It now also handles an answer that has the EPS but not the estimate: a line from Yahoo's earnings dates goes under the line with the actual ("Analysts expected EPS of $22.89, so the result came in 95.5% above it."), and the model's sentence is left as written (`fresh-print:estimate`). The presence check now compares unsigned figures, since `numeric_cores` drops the minus sign. Before this, a loss already stated in the answer ("-$0.42") never matched and always got the extra line. Negative EPS prints as "-$0.30", not "$-0.30".

## 2026-11-01: a missed profile refresh is run once on start

Audit M13: no profile was written on the night of 2026-10-28. The 01:00 UTC refresh is the one that collided with the 473-note theme build (2026-10-27 entry): it crawled on the Discord thread, and the batch-process deploy at 01:50 UTC restarted the worker before it recorded anything. Since the refresh moved into the batch process it has completed every night (10-29 to 11-01, 1 to 2 minutes each). The scheduler keeps its jobs in memory, so a restart during or just after a slot loses that night's run, and a cron job added after its time waits a day. `setup_scheduler` now checks, in whichever process keeps `user_profile_refresh`, whether the latest scheduled slot has a `profile_refresh` event after it; if not, it runs the refresh two minutes after start and pings ops. Each catch-up records `profile_refresh_catchup`, and a slot is retried once only, so a refresh that crashes the process cannot loop through the supervisor's restarts. The slot is computed in New York time with pytz's `localize`, so 21:00 ET is 01:00 UTC in summer and 02:00 UTC from today.

## 2026-11-01: /Current is read as a shared folder, by id

No research arrived after 2026-10-29. `/Current` had stopped being mounted in the bot's Dropbox account between about 18:36 and 18:51 UTC that day, so every 15-minute poll raised `ListFolderContinueError('path', not_found)`, which only reached the log. The uploader never stopped: 872 PDFs newer than the last one on file were waiting. The owner asked for the bot to read the shared folder rather than rely on a mount. Who or what unmounted it is still unknown.

`settings.dropbox_shared_folder_id` (default 9196985312, `Current`) makes `_get_client` use a namespace path root, which reads the folder mounted or not with the account's viewer access. That makes the folder's top the root, so `_api_path` strips `/Current` on the way out and `_stored_path` adds it on the way in. Stored paths are unchanged, because `pdf_files` dedups on them and the bank and date are read from them; 4,721 of the 5,672 PDFs in the folder matched a stored path once the prefix was added. Asked through the shared root, Dropbox answers the old cursor with `reset`, so the existing recovery re-lists from the newest note on file.

That recovery had a hole a backlog this size could hit: it listed in Dropbox's order, so a restart partway through could register a newer note first and the next floor would pass over everything older. A re-list now runs oldest first and keeps files sharing the floor's second. A second failed poll in a row now pings ops, once a day, and the feed watchdog no longer says "the bot is polling fine". The access still ends if the owner of the share removes this account; the poll ping is what reports that.

## 2026-11-02: the rest of audit run 7

Owner: finish the list, then decide what the work is for. Closed the remaining rows:

- A4 `discord_bot/desk_claims.py`: a consequence clause the desk's note does not carry is cut. Replayed over 553 logged answers with the whole prompt standing in for the note it fired 0 times, which shows it does not over-cut and says nothing about how often it will catch one.
- A13 `discord_bot/revenue_yoy.py`: revenue y/y corrected from the snapshot. The real SNDK payload carries the year-ago revenue ($2.308B), so $11.03B reads +378%, not +23%.
- A14, A15: one-day slates are rendered in code like week slates, so the model no longer picks the names.
- A18: a news line's closing publisher is dropped when no returned link comes from it.
- A19, A20: "2022 to present", and the model's own "→ Data:" line is stripped.
- F1, F2, F3 `discord_bot/fantasy_odds.py`: format odds are computed with no model. The percent guard is unchanged: on a member's own league it is right to remove an invented figure.
- M12: a Voice quote in no message is dropped. M16: rationale sentences with a detail the member never wrote are dropped. M22: stored `trader_rank` cleared at boot and both dead columns left out of the audit collector. `personal_ammo` data is kept: no reader, but nothing needed it deleted.
- C1: one share class per company on the sheet. C2: HONA uses Honeywell's site icon.
- R1: closed by the shared-folder read (f14aa1ddb).
- Light pulse: says the research feed is down when Dropbox polls are failing, instead of "no new bank research". The 11-02 pulse carried the false line.

## 2026-11-02: follow-ups keep their subject

Owner confirmed three goals (research arrives and failures are loud; no false facts about markets or people; a direct question gets an answer, follow-ups included) and picked follow-ups first.

Measured over 30 days: replies are 132 of 308 questions. Answers to them were corrected 12.1% of the time against 4.5% for first questions. Of the 16 corrected follow-up answers, 4 were already fixed (dead tickers, clock), 3 were jokes or noise, 2 could not be answered, 1 was a fantasy game time, and up to 6 lost the subject or got a roast, from three conversations (NBIS forward P/E, the after-close slate, ASTS). Of 24 replies under a one-stock answer, 13 used no stock data.

`discord_bot/follow_up.py` records what each answer was about and sorts the reply: reaction, question or complaint. A first version used the router's tickers as the subject, and a replay of the month's replies showed "TOO", "ACT" and "ORDER", so the subject is now only what a data tool returned. Review found the routing too eager ("whats bitcoin at" under an Apple answer priced Apple), so a question must carry on from the answer, by a word pointing back at it or a word the stock's data can answer, and must not name another market. Cash flow and capex questions are now the one-field lookup, so "AAPL free cash flow, trailing 12 months" no longer gets the stock rundown without the figure. The outcome to watch is the corrected rate on replies in `scripts/ask_outcomes.py`, on a small sample.

The first live complaint was not one: "I'm not a [insult]" matched the measuring pattern's facts-about-the-asker group and got a full FSLR answer. Routing now leaves that group out, and the measure keeps it. A complaint that rejects a session ("why would I care about before the bell") now gets the other session's list. The `repetition` guard fired on two of three complaint samples. It detects token loops, it does not compare against earlier answers, and a re-run did not trip it (7 of 329 answers normally), so it was left alone.

## 2026-11-02: one lock failure froze a connection for hours

A write on the bot's main connection lost the lock after the full 30 seconds (21:42:24 to 21:42:54 on the second occurrence). sqlite3 had opened the implicit BEGIN and nothing ended it, because helpers raise before their commit. The next read pinned a snapshot inside that transaction, and once the batch process committed, every later write failed in 0.000 s with "database is locked" and reads stayed frozen, until a restart. Reproduced in a test. /proc/locks showed the bot process holding a WAL read mark throughout.

Damage in the two deployments logged: 180 repeat posts in the ingestion feed (156 of note 23172, 24 and counting of 23689), 29 trade rows not stored (19 of them trades, the rest non-trade screenshots; corrected 2026-11-06), answers not recorded (9 of 22 on 11-02), and no chat messages stored while it lasted. `store_chat_message` swallowed the error with no log. The 20:23 chat recap's first message was 15:31, more than an hour into its window, while the same query now reaches back only to 19:35. The stale table is the likely reason, not proven.

Fix: `db._Connection` rolls back on a lost lock, logs it and pings ops. The feed does not post again when only the cursor failed. Not found: what held the write lock for 30 s in the first place. The new log line gives the victim's statement, not the holder. A write that truly loses the lock is still dropped, as one row now and not hours of them, and that wait still blocks the event loop.

## 2026-11-02: chat recaps read the whole window

The 20:23 question "summarize the chat for the last 6 hours" got three generic bullets. Chat search returned at most 200 of about 1,200 messages across all channels, cut them to 12,000 characters, and kept the oldest of those because the cap walked a list already reversed to oldest-first. `discord_bot/chat_recap.py` now reads the whole window for the channel asked about, with a code-built line saying what was read. The cap in chat search keeps the newest rows now.

## 2026-11-02: what held the write lock

Both freezes began when a bot write waited out the 30-second busy timeout. Just before each, the batch process went silent between `insert_analysis`'s INSERT and the next statement: 50 s at 16:36:53, 15 s at 21:42:04, and 56 s on 10-29 at 13:36:41 (from `pdf_analyses.created_at` against `pdf_files.updated_at`; 5 stalls of 5 s or more in 473 notes on 11-02). Ruled out: PyMuPDF, which never paused another thread for more than 0.04 s in a local test on a 1,500-page file; malloc_trim, which did not run at those moments; a large PDF, since the notes around the stalls were small. Not proven but left standing: a slow sync on the volume (ext4 mounted with `discard` on a ZFS zvol), since a WAL commit syncs while it holds the write lock. `db._Connection` now logs any commit or statement over 5 s with its thread, and a per-process thread logs when Python itself paused. The next stall settles it. If it is the disk, `PRAGMA synchronous=NORMAL` is the likely fix, and the cost is that a power loss can drop the last commits without corrupting the file: owner's call.

## 2026-11-06: profile bullets rest on messages; one check before a trade is stored

Owner priority after the run-8 audit: correct the profiles, then the trade log and any mix-ups.

Profiles (`scripts/profile_guards.py`). The writer sees each message with its id (`{m4812345}`) and ends every Voice, Retarded takes and Recent personal life bullet with the ids its quote comes from. Code traces every quote, single-quoted phrases and each piece of a quote joined with "..." included, to a message by the member's `author_id`, preferring the cited ones, then a burst of messages sent within three minutes. A bullet with no message behind it is dropped (M1 terbear's classmates, M2 stale unquoted Recent facts), and the existing date, someone-else, verdict and room-reaction checks then read those messages. The ids live in `user_profiles.profile_sources`, never in `profile_text`, and are shown to the writer again on the next refresh. Also: tag dates in New York time (M16), empty headers removed (M17), "whenever"/"recurring"/"unprompted" from one message removed (M19), "imaginary"/"fictional"/"ignoring that" framing dropped (M5), "the room pivots/piles on" caught (M4), and the Personality paragraph and both rationales checked for room reactions, verdicts and quotes nobody wrote (M4, M21). The source search reads the newest 20,000 messages (was 5,000). The batch process loads the alias map before the someone-else check; it had only the pinned aliases.

Guards ran only when a profile was rewritten (50 new messages), so the nightly refresh now ends with `sweep_stored()` over every profile. Dry run over the 35 stored profiles, read-only on the worker: 858 bullets to 754. Drops: older than 60 days 30, no source message 22, repeats 21, verdict framing 12, quote in no message 6, room reaction 4 plus 2 in Personality. One false hit seen: gsd3030's "back into the room with crude jokes" (the old room regex, now also read in Personality). Durable identity facts in Recent personal life older than 60 days now drop unless the member said them again; the prompt's durability exemption and the 60-day rule disagree, and the code wins.

Trades (`analyst_log/trade_gate.py`). Both writers in `db_parts/analyst.py` run one check. A rejected screenshot row is kept as a non-trade with `rejected_by_gate` in its gemini_json; a rejected text row is not stored. Rejected: an fc chart command with no other figure in the message (M10 Big Z), a whole message of "TICKER at PRICE" (M10 Dovahjo, Ry), a member's nickname without a $ (M11), an option on a symbol with no listing (M12 UNCL), shares of a symbol neither listed nor a coin. An option gain over 3,000% with no logged open is stored without its gain. The write path never calls CoinGecko (the watcher writes on the event loop); the profile renderer does. A first word-list version of the price-remark rule rejected real entries ("Slammed nbis at 185 w margin", "Full port 273 googl") in the 30-day dry run and was narrowed. Final dry run over 747 trade rows from the last 30 days: 14 rejected. Stored rows are not changed; the profile's Recent trades applies the same check when it renders. Recent trades also shows one line per contract (trims and the close together, a repeat post read once, shares under any type one position) and the year on an expiry outside this one (M13).

Open: "wiz" is not in the alias map (Wizard of Alt, 166 messages say "wiz"), so M11's row still passes; pinning it is the owner's call. FCB, TELL and SANDI rows are rejected as unlisted options; SANDI is SanDisk (SNDK) misread, FCB and TELL unknown. The ledger, points and trader rank still count stored bad rows until they are marked.

## 2026-11-11: one reading of the trade log, and what froze the worker

Audit run 11. At 14:19 UTC the bot told the room Abe had gone 13 wins and 11 losses over 30 days, in five answers in a row. His log held 13 winning closes and 6 opens with no exit. The daily sweep marked every row past its expiry `expired_unknown`, closes included, and the tally counted every marked open as a silent loss, so LULU, NBIS, AMD, TSLA and PLTR 160C were each a win and a loss. BK had the same: 4 of his 10 "silent" rows had a logged close, and his profile said twice that he leaves a trail of unclosed contracts.

Fix: `analyst_log/positions.py` builds positions from the rows, and the tally, the sweep, the /ask trade block and the profile's Recent trades read it. The sweep marks only opens of positions that expired with no exit, and clears the mark from everything else on each run, which repairs the stored rows at the next boot. The tally block lists the logged entry, exit and dollars per contract for each trade: the same morning a "2 contracts of every trade" question was answered from an invented $3.25 average entry (FSLR shown as +$2,273, the log gives $1,252). The member record line now counts `is_trade = 1` rows only and a post read twice once (Sam's line read "avg +14520% on closes" from a row already marked as not a trade). The weekly purge had been deleting marked rows 14 days after expiry, inside the 30-day tally window. It now waits until a row is 45 days old.

Not fixed here: "Cutting PLTR at -50%" from a caller is stored as not a trade, so that loss is still an unclosed open (run 11 A2). An option exit read as a share trade is listed twice (M3). The league's playoff odds are still the model's estimate (F1).

The stall. On 11-11 at 23:21 UTC and 11-12 at 01:01 UTC the batch process logged "process paused ... no Python thread could run" for 5 to 58 seconds at a time, 373 seconds in all, minutes after a late bulk arrival of research. The bot's writes failed after the 30-second wait: three chat messages, a tagger run and a feed post. The container's counters gave the cause: `cpu.max` is 8 CPUs, `nproc` is 48, `cpu.stat` showed 4,813 throttled periods and `cpu.pressure` 352 seconds of full stall since boot, and each process carried about 48 OpenBLAS threads (the batch process's 81 threads had each used at least 11.9 CPU-seconds). The theme clusterer's loop of small matrix products left 48 threads spinning between calls, which spent the quota and got every thread in the container frozen, the bot included. The clusterer moved to numpy on 10-27, and the first write-lock freeze was 10-29. `runtime_env.py` caps BLAS at 2 threads before numpy loads.

Also seen, not changed: the `pilot-analysis` "failed at startup" email of 11-11 20:39 UTC was one run GitHub never started (the runs before and after it passed). The `pilot-editor` failure of 11-09 was the editor refusing to write with no reader cards, on a morning with no research.

## 2026-11-12: shorter stock answers after a print

Owner: the AMAT answers were too long. "did amat earnings droo", asked 19 minutes after the report, got 150 words in six arrows against a 14-day median of 80 words and three arrows for the shape. The result arrow was one 73-word sentence (results, guidance and an HSBC rating). Two desk arrows came from notes that only listed AMAT among Thursday's reports. A positioning arrow (short interest, distance from the high) answered nothing asked. The news line's "shares moving lower" sat beside a live quote of +0.6% after hours.

Fix, all in `discord_bot/stock_outline.py`: a desk slot needs a view (`_has_view`); after a print the news lines become RESULT, GUIDANCE and ANALYST ACTION slots, the news's account of the stock's move is cut when the outline has a live quote, and POSITIONING is left out. The same payloads now give five slots: price, result, guidance, driver, the HSBC rating.

Second pass the same day (owner): once the result is out, no note written before it gets a desk slot, whatever it carries. The first version kept a preview with a target or a figure, and the live sample still had a Goldman arrow ("compelling at 15X 2027 estimated EPS"). A note written after the report keeps its slot, before a print nothing changes, and a question about the desks themselves ("what did goldman expect", "amat price targets?") still gets the previews, tagged as written before the report. The $739.67 52-week high in that answer was checked against Yahoo's daily bars and is right (June 30).

## 2026-11-12: the owner's voice contract for /ask

The owner sent the voice rules /ask must follow: direct plain English, lead with the answer, no repetition or filler, decisive, precise terms without buzzwords or decoration, no AI mannerisms, depth matched to the question. The trigger was a stock answer that said guidance "came in hot".

Prompt: a Register block at the top of Type 1 (factual answers) states the contract. It was paid for by deleting text it makes redundant: the "default down" paragraph, the closer list in the Format rule (now "the first arrow is the answer and the last arrow is the conclusion"), the duplicate length tiers in LENGTH, the "don't repeat yourself" bullet, and two trailing clauses. The worked example lost its dash and its desk idiom, and the macro print template now leads with the actual print, then the consensus. Prompt size 48,253 to 48,238 characters.

Code: `discord_bot/mannerisms.py` drops a transition that opens a sentence ("Furthermore,", "Additionally,", "In conclusion,", "Overall,", "It's worth noting that") and replaces "crucial", "pivotal" and "delve" with the plain word, outside double quotes and code. The lists come from `ai_analysis/voice_rules.py`, which /ask's cleaner already used to detect them without changing anything. The opening line of a code-built answer (slates, earnings dates, prices) is now asked for in plain English, not the room's voice.

Scope: banter and roasts (Type 2 and 3) keep the room's register, an earlier owner decision. The contract binds factual answers.

The first live samples under it showed three more defects, fixed the same day in code. A payload field value was copied as a tag ("+0.9% after hours [yahoo_extended_hours]"): `internal_labels.strip` removes a bracketed snake_case token outside code. The driver arrow was padded from the primer's "what it is judged on" list ("with gross margin and core tool orders setting the pace for operational profitability"): after a print the DRIVER slot carries the driver only. The opening of "when is nvda earnings" repeated the first code-built line: `answer_block.adds_nothing` drops an opening with fewer than three content words the lines and the question do not already carry.

A third sample (the answers vary run to run, because the news lines are searched fresh every ten minutes) showed three more. The estimate line was added under "EPS of $4.16 beating estimates of $4.06" because Yahoo's estimate is $4.05: an estimate within two cents or 1% on the line with the actual now counts as stated. "[company report and news search]" reached the answer: `strip_source_tags` removes the outline's labels joined in one bracket. "plus or minus $0.20" came back as "±$20¢": the outline hands the model "±$0.20".

## 2026-11-13: the result of a print is written in code

Owner: "yes build it in code". The day before, one question ("did amat earnings drop") showed five defects in the result arrow, each from the model rewording figures the outline handed it, and each got a patch. The figures are in the feeds, so `discord_bot/print_block.py` renders the lines and the model no longer writes them.

What the feeds carry the morning after a report (checked on AMAT and CSCO, both reported 11-12 after the close): Yahoo's earnings dates have the printed EPS, its estimate and the surprise, and the report a year earlier. Yahoo's quarterly revenue does not have the new quarter yet (AMAT's list still ended at July) but has the same quarter a year before. Finnhub's earnings calendar has the reported revenue (`revenueActual`, $10.409B for AMAT). Yahoo's consensus table has already rolled to the next quarter, so no feed carries the revenue estimate for the reported quarter by then. Finnhub's own estimates are not used: its AMAT revenue estimate was $10.50B against the $10.30B in the news, and audit A11 had already found its consensus wrong.

So `growth.last_report` in the snapshot now carries `eps_year_ago`, `revenue`, `revenue_year_ago` and `revenue_source` (`report/ticker_snapshot.py :: print_revenue`). The reported quarter is found by date: a quarter that ended within 95 days before the report is the report's own, and the year-ago quarter ended a year before that window. Yahoo's own figure wins once it lists the quarter. Until then the calendar feed's figure is used, for dollar reporters only, read in one call with a 3-second limit and only for a report in the last 5 days. It is dropped when Yahoo's newest quarter is not the one before the report's own, or when the figure is not within a factor of three of that quarter. The year-ago EPS is dropped when Yahoo's estimate table (which is on today's share count) gives a year-ago EPS that matches none of the older reports: that means the report dates carry pre-split figures.

The lines, in order: the price in the session's terms, EPS against its estimate and against a year earlier, revenue with its growth, then the guidance clauses of the news lines as the search wrote them (dollar figures bold, the publisher kept). The revenue estimate is Yahoo's during the hours it still lists the reported quarter. After that it is taken from a news line only when that line states the same revenue the feed has and names the second figure as the estimate. Otherwise the revenue line carries growth only.

The outline (`stock_outline.build_outline`, `posted`) then shows the model those lines and asks for arrows only for the rest: the driver, an analyst's action, a desk, the options. Phase 9 posts the lines first and drops a model arrow that restates them (it carries the printed EPS or the quoted price, or adds fewer than three content words). The print guard stands down in that turn. A print the feeds do not carry in full (no actual from Yahoo yet, or no revenue) takes the old path: the RESULT slot and the guard.

The first live run showed one gap, fixed the same day: the search returned two price-target cuts ahead of the results line, and the block read only the first two lines (the outline's cap), so the guidance line and the revenue estimate were missing. The block reads every line of the digest, leaves out guidance dated before the report, and a date the search wrote twice is removed from the clause. Seen in the same run and not changed: the repetition check read an arrow listing two target cuts ("target to $520 from $650 ... target to $475 from $700") as a token loop and spent a retry on it.

Not covered: a result question on the earnings-date shape ("did AMAT beat") and a reply to an earlier answer. Both still go through the model with the print guard.

## 2026-11-13: a morning with no research is not a failed run

Owner: "still getting github fails". Every `pilot-editor` failure since 10-16 was the same thing: the editor refusing to write because no reader cards existed for the day, on a morning when no research had been uploaded (nothing arrived between 11-11 22:59 UTC and 11-13, and the Dropbox polls ran clean with 0 new files). GitHub mailed each one as a failed run.

`scripts/pilot_editor_pack.py` now tells the two cases apart. With nothing unread and no document in the window given up since the last edition, it exits 3 and the workflow ends green with a notice and publishes nothing. When research is waiting and the readers did not card it, it still exits 2 and the run fails. Checked against a copy of the day's pilot-data: exit 3.

The cause is unchanged and is the owner's: research reaches `/Current` in batches on some days and not at all on others.

## 2026-11-13: two target cuts are not a token loop

The repetition check fired on a correct answer to "did amat earnings drop". The last arrow listed two analysts' target cuts ("its price target to $520 from $650 ... its target to $475 from $700"). The detector's tokens are letters only, so the arrow read "target to from ... target to from" and Gate 3 counted ("target", "to") twice. The turn spent a retry, the retry tripped the same way, the strip removed nothing because `_split_sentences` cut the arrow at "B. Riley", and the original was posted as `repetition-shipped`.

Measured first, from the ask logs on `pulse-data` (2,115 answers, 2026-05-18 to 11-13):

| window | answers | fires | retry accepted | sentence stripped | posted as it was |
|---|---|---|---|---|---|
| all | 2,115 | 61 | 38 | 14 | 9 |
| since the list fix (9-19) | 633 | 18 | 12 | 6 | 0 |
| last 14 days | 136 | 7 | 4 | 3 | 0 |

The log's raw snapshot is taken after the retry and the strip, so the text a firing was about survives only for the 9 posted as they were. Seven of those are readable and none is a loop: five are lists (fixed 9-19), one is a line that carried `[LOOKUP_EARNINGS_DATE]` twice, one is an unmarked earnings list repeating "August". For the other 52 firings the logs cannot say what the check saw or whether the retry was better. Median latency since 9-19 is 13.1 s on the 18 turns where it fired against 6.0 s on the rest (the turns differ in other ways too).

Fix (`discord_bot/bot.py`): the bigram gates (2 and 3) compare the figures written directly before, inside and after each occurrence of a bigram (`_rep_figures`, `_rep_same_twice`). Two occurrences are different text only when both carry a figure in the same position and the figures differ. A figure beside one occurrence and none beside the other is still a repeat, and a bigram with no figures is counted as before. Gate 0 (a doubled word) has the same blind spot and the same rule: "keep to 1 to 2" read as "to to", "16GB/256GB" as "gb gb". Replayed over every logged answer and raw output (3,027 texts) and every distinct sentence in them (8,855): nothing new fires, 4 texts and 44 sentences stop firing, and all 44 were read and are correct statements (results against estimates, two contracts, two dates, share counts). The AVGO, HPE and TMO loops in the Gate 3 comment still fire, as does a loop that repeats its own figure. Tests: `tests/test_repetition_parallel_figures.py`.

The ask log now keeps the answer the check fired on, in its own block ("Answer the repetition check fired on"), whenever the retry or the strip changed it. This is the missing input for the question below.

Accepted trade-offs from the code review: a two-cycle loop whose repeats sit beside different list numbers or citation markers no longer trips Gates 2 and 3 (Gate 1 still catches three repeats), and a doubled word with a number between is no longer flagged.

For the owner, not changed here. This is the fourth exception to this detector (tail scoping, lists on 9-19, code blocks on 9-24, figures now). After this fix, 42 of the 1,935 distinct sentences the model wrote since 9-19 still trip it when read alone, which is how it reads a final arrow and how the strip reads every sentence. One of the 42 is a real glitch ("momentum momentum plays"). The rest are correct, in three shapes: a company name followed by its cashtag ("Uber ($UBER)" reads "uber uber", 10 sentences), a desk named in the sentence and again in its source tag ("Morgan Stanley ... [Morgan Stanley]"), and a noun phrase used twice with its figures a few words away ("free cash flow ... operating cash flow"). The measurement cannot show that the retry almost never helps, because the logs did not keep the original. What it shows: every firing that can be read was a false alarm, a false alarm costs one model call, and when the retry trips too the strip deletes a correct sentence (6 answers since 9-19, for example "any treasury buybacks today" on 10-01 was posted as one arrow). Proposal: make the check record-only (no retry, no strip, the label and the logged original stay), keep `_collapse_adjacent_dupes` for doubled words, and read the logged originals after two weeks to see whether real loops still occur on gemini-3.5-flash-lite. Also open: `_split_sentences` cuts at initials ("B. Riley", "U.S."), which affects every check that strips by sentence.

## 2026-11-13: one stock body, and the repetition check records only

Owner picked option 1 from the list of what was still open after the print block: stop adding cases and make the code-built lines the rule for every turn about one stock.

Before, a single-stock answer was built one of four ways, chosen by the route: a model opening above code lines (the date lookup), code lines above model arrows (a print, four shapes), a model-worded outline (the same four shapes with no print), or no structure at all ("did AMAT beat", a reply to an earlier answer, a date question with research or a second ask). `discord_bot/stock_body.py` now builds the posted lines for all of them from the stock's state (`print`, `pending`, `last`, `none`) and from what was asked, and `stock_outline.build_outline` lists only what no feed carries. The outline lost its PRICE, RESULT, UPCOMING, OPTIONS and POSITIONING slots and three of its four header variants. `print_block.py` and `earnings_block.py` are line renderers now, with no rule of their own about when they apply, and `answer_block.py` keeps the opening-above-lines form for lists and calculations only.

Decisions taken with the owner: company data (the old POSITIONING slot) is posted only when the asker's words ask for it, and the print and implied-move guards stand down for the first push instead of being deleted, as the net for a turn where the body fails to build. Delete them, with `chain_move` in `_ask_meta` and their tests, once the body has run live.

Choices made in the build that the owner has not seen as such:

- A print whose revenue no feed carries (foreign filers, a late calendar feed) posts the EPS line anyway and gives the model a RESULT DETAIL slot for the revenue from the news. Before, such a print fell back to the model-worded RESULT slot.
- "did X beat" with no print in the last 3 days posts the last report's EPS and revenue lines above the next date (`last`).
- A reply gets the result lines after a print whatever it asks (the print guard forced the EPS line there too), and otherwise nothing unless its words ask about the report date, the last report or a company-data field. The reply patterns are stricter than the router's: "when will it recover" and "what did you mean" post nothing.
- `compose` keeps an arrow that repeats a headline figure when the arrow also carries a figure the lines do not ("EPS of $2.10 came with gross margin of 54.5%"). The print block dropped any arrow carrying the EPS or the price.
- The business-line label is computed after the lines are posted, since the model's arrows alone often carry no figure now.

Not covered, by design: funds, indices, coins, several stocks in one question, the price shape (already rendered whole by `price_block.py`) and price history. `scripts/ask_fixture_run.py` does not mirror the stock body, as it did not mirror the outline.

Repetition check (the 2026-11-13 entry above proposed it, owner approved): record-only. Phase 3 adds the `repetition` label and no longer retries or strips. The validator ladder ran the same detector on the answer's tail (`repetition-glitch` in `scripts/ask_response_validate._CHECKS`) and would have regenerated and stripped in its place, so that class is out of `_CHECKS` too. `check_repetition`, `_repetition_glitch_sentences` and fixtures 01 and 24 are left in place for whichever way the two-week read goes. Until then a real token loop, if the model still produces one, reaches the room. Read the firings after 2026-11-27.

Follow-up the same day, from the first live samples of the stock body. "did amat beat" came back in eight arrows: the result, then the February report date and its consensus, then a price with no move. Now the next report's date follows a print only when the question asks when (`_WHEN_RE`), the single-ticker earnings route fetches the price like the other earnings routes, and `compose` ends each kept model arrow with a full stop as the posted lines do. "nvda calls into earnings?" was routed as a view with no chain: `_CHAIN_RE` took "calls on" and "calls for" only, and now takes "into", "through", "before" and "ahead of". Still open for the owner: on a plain date lookup the model adds one arrow about the business under the lines.

Second follow-up, from the reply sample. "did they raise guidance?" as a reply to an AMAT answer came back as the price, the EPS line and the revenue line again, then one model arrow restating both with the guidance at its end. A reply follows an answer that already gave the result, so after a print it now gets the EPS line alone, the EPS and revenue lines when it asks for the figures, or the guidance lines when it asks about guidance, and never the price line. The guidance clause split also takes ", and next-quarter revenue was guided to" and ", and issued ... guidance of": a line that ran the year's results into the guidance had been posted whole as the guidance line. Not changed: the options route still prices from the snapshot, so its price line has no move beside it.

## 2026-11-14: the consensus for a report is recorded before it

Owner approved option 2 from the 2026-11-13 list. The stock body's revenue line said "beat the estimate" only when a news line happened to state the estimate, and two runs of one AMAT question gave $10.33B and then $10.30B. Yahoo's estimates for a quarter are gone within hours of its report, so they are now stored while they are still the coming quarter's (`report/report_consensus.py`, table `report_consensus`, keyed by symbol and report date).

Two writers. A batch job at 3:10 PM ET on weekdays reads the calendar feed for that day and the next three, keeps US symbols with a revenue estimate of $50M or more that have not reported yet (largest first, 150 a run) and stores Yahoo's estimates for the coming quarter and the one after. /ask stores the coming quarter for any stock whose snapshot it reads within 14 days of its report, so a small name the room asked about is covered. That write is a background task, at most once per six hours per report, and is stubbed in the live harness.

One reader. In phase 2, when the snapshot's last report has no revenue estimate, the stored one is put on it (`needs`, `apply`, a copy because the snapshot is cached) and `print_block.revenue_line` states the beat or miss with its percentage. A record is used only when its EPS consensus is within 3% (or two cents) of the estimate Yahoo's report dates carry for that report. The first version of that check allowed 15%, which a test showed would accept the next quarter's record (AMAT: $4.35 against $4.05).

Limits. The first reports covered are Monday 2026-11-16 after the close and later, plus any stock asked about before it reports. A company the calendar feed lists with no revenue estimate is recorded only if someone asks about it first. The quarter-after figures (`next_eps`, `next_revenue`) are stored and not read yet: they are what a guidance line's "above consensus" should be checked against, which needs the guided figure parsed out of the news line.

## 2026-11-17: audit run 12, the first two structural fixes

Audit run 12 covered 2026-11-11 to 2026-11-17 and found six design problems with one shape: a fact a feed carries was worded by the model, or kept by a rule that looked at too little. The owner approved the first two, then the fantasy league table.

Desk rating and target (run 12 A1). On 2026-11-16 the bot posted "JPMorgan reiterates its Underweight rating with a $215 price target" on NVDA. The stored call says Overweight, target $215.00, and the note's sentence says cut from $320. The outline had handed those fields to the model as a DESK slot. `discord_bot/desk_line.py` now renders them as a posted line, `stock_body.build` carries the lines as `desks`, `compose` places each in front of the model's arrow naming that desk (with the other posted lines when no arrow names it), and the DESK slot gives the model the rationale only. The old target is read from the note's own sentence about this target and left out otherwise; a ratio outside 3x is not treated as a step. Checked against 30 days of stored calls: ratings are one of about 30 clean strings, an upgrade's or downgrade's rating is the new rating, targets come in a dozen currency forms and are posted as written less a trailing ".00". `desk_line.strip_wrong_calls` is the net for the catch-all and for a reason arrow that restates the fields: a sentence naming exactly one of the turn's banks with a rating or target none of that bank's notes carry is removed (`desk-call:stripped:N`), under the shared 40% floor.

Calendar date rule (run 12 C1, C2, A11, P2; run 8 ARM, run 11 Brookfield). The rule that keeps a large Finnhub-only name (written 2026-10-26 for SpaceX) decides on a cached cap of $50B or, with no cached cap, a revenue estimate of $1B. A name with no cached cap is the common case at 3 PM, because the sheet's own run is what caches it a minute later, and the revenue estimate is in home currency (PDD: 117B yuan). Replayed on the worker: PDD on 11-16 and WSM on 11-17 were kept that way, and tonight's sheet for 11-18 would have kept ROST, VIPS and VNET (Nasdaq: 11-19, 11-24, 11-23). `reconcile_earnings` now asks `nasdaq_listed_elsewhere` about those names only: Nasdaq's calendar for every weekday within 14 days either side, three requests at a time, cached 10 minutes for today and later and 6 hours for past dates. A name found on another date is dropped and recorded in `listed_elsewhere`. From the worker the 20 dates read in 0.4 s and a request straight after was served. An unreadable date says nothing, so the name is then kept as before. The lineup stored with each post now carries `finnhub_only_kept` and `listed_elsewhere`.

Not done here: Nasdaq-only additions on dates Nasdaq later changes (C4) are Nasdaq's own data and need a refresh to catch. The Friday sheet's empty economic section (C3) is a separate small job.

Same day, after the first live sample: which stored fields can be trusted. The sample posted "Goldman, as relayed in a The Market Ear note: rated Neutral, price target $220". Goldman was Buy. The note is a Market Ear roundup whose extraction stored "Neutral" for both Goldman and JPMorgan. Checking further changed the diagnosis of audit A1: JPMorgan's equity research on NVDA is Overweight (target $215, cut from $320), its credit research is Underweight on the bonds, and its sales commentary was stored as "Underweight, $215", the credit view beside the equity target. The Nov 16 answer worded that stored field. The model did not invert anything, so A1 is a data cause, not a wording one, and the audit's note that "underweight is nowhere in the note" looked at the equity note only. Over 21 days, 187 of 697 house-and-ticker pairs with two or more rated notes carry stored ratings on different sides (Goldman's sales notes carry "Outperform" and "Overweight", ratings Goldman does not use).

Rule, in `desk_line.fields`: the stored rating, target and rating action are trusted only on a rating house's own equity research (`own_broker`, `report_type == "equity_research"`, not a relayed call). Anywhere else a field is kept only when a sentence of the note names the broker and states it, a sentence about credit, spreads or bonds does not count, and a credit note's fields are never kept. `clean_note` applies this in `lookup_research` itself, so the model's payload, the outline, the posted line and the checks read the same fields. Measured on the same 21 days: 4 of 93 pairs still disagree (two were a "Zerohedge, summarizing ..." source matched as a house, fixed by anchoring the match, and two look like real rating changes). 664 of 4,204 stored ratings and 562 of 2,514 stored targets are kept, almost all from equity research. Also: of one bank's notes the one with a postable line gets the desk arrow, a credit note's slot says it is about the debt, a relayed line reads "**Goldman Sachs**, relayed by The Market Ear", and `desk_claims._key` no longer keys The Market Ear as "the".

Not fixed here, for the owner: the extraction itself still writes these fields (`ANALYSIS_SYSTEM_PROMPT`). The pulse reads `market_movers` too, through its own path.

Second sample, same day. With the field rule in, the NVDA answer carried no false rating and no desk line either: a Morgan Stanley strategy note and a Market Ear roundup, both newer, took the two desk arrows, and neither has a postable rating. `desk_notes` now ranks a note whose rating or target can be posted first, then calls, then high conviction, newest first within each.

Fantasy league table, first part (design 3, approved, not wired yet). `report/league_table.py` computes records and decimal points for and against through any played week from Sleeper's weekly scores, each team's remaining regular-season opponents with their average weekly score, and playoff odds and expected wins by simulating the remaining games (10,000 runs, seeded by season and week, each score drawn around the team's average with the league's pooled week-to-week spread, seeding by wins then points for). Checked against Sleeper on 2026-11-17: all 12 records, points for and points against match the official table through week 10, and the week-6 table matches the figures the audit verified (f.jamal 5-1, 861.82). A week in progress is not counted (`final_week`). Nothing calls the module yet. Still to do: the `table` topic on the league tool, the router views (standings, schedule, playoffs, a past week), the posted lines through `answer_block`, and making the old `standings` topic honour `week`.

Third sample, same day: JPMorgan's line still did not appear, because its equity note was not in the payload. `db.research_for_ticker` returned the 12 newest notes naming the ticker, and on 2026-11-16 The Market Ear alone wrote more than 12 about NVDA. It now reads up to 144 rows and picks 12 with `_pick_notes`: at most three notes from one source, and both within a source and overall a rating house's own equity research with a rating or target is kept ahead of the rest. `rating_house` (beside `_BROKERS`) is the one definition of a house, and `desk_line.own_broker` calls it.

## 2026-11-19: audit run 13, the first two fixes (owner: "sounds good")

Run 13 covered 2026-11-17 02:15Z to 2026-11-20 00:14Z: 49 asks, 22 profiles, 3 calendar sheets, no prints due, no fantasy questions. The calendar date rule and the first print-state answer (NVDA, through the harness) both held. The worst answers were on NVDA's earnings night and on trade-log statistics.

Fixed in this commit:

- **Desk target (A1, my defect).** The desk line posted "Morgan Stanley (Nov 17): price target 31% upside" on UNH. The stored field was that text, from a strategy note's screen. `desk_line._price`: a target is posted only when it is one price, on every kind of note. Of 2,095 targets stored in 21 days, 14 were a percentage and 45 a range or two currencies.
- **Whether a report is out (A2, A3).** `_relative_day_et` told the model "already released: the results are out" from 4:15 PM ET, and the `pending` state posted no report line. NVDA released at about 4:20 on 11-17. At 4:16 "when is nvda earnings" got the price and a news item about a board committee. At 4:26 "what time is Nvidia earnings call" got neither the result nor the time. Now the tool's note says only that the scheduled time has passed (`earnings_block.TIME_PASSED`), `stock_body.pending_lines` posts when the report was due and its consensus, and the outline gives a RESULT slot only when a news line dated on or after the report states a reported figure (`stock_outline.result_clauses`). A date question in that state with no result in the news is answered by its lines alone.
- **One consensus (A8).** NVDA's consensus was given as $2.53 on $111.28B (the calendar feed, worded by the model on the catch-all) and two minutes later as $2.47 on $108.7B (the code line, Yahoo). `reconcile_earnings_with_snapshot` now takes Yahoo's figures whenever both feeds list the same report date, the model's own `lookup_earnings_date` call is reconciled too (`_execute_earnings_date_one_consensus`, the snapshot cached 15 minutes, 6 s limit), and the older disagreement rule no longer fires across quarters (dates more than 14 days apart).

Not fixed, in the agreed order: the fantasy league table (design 3, before Sunday), then one trade-log tally with a scope (A4, A5, A6), then the missing-field line (A7), the router (A9, A10) and the profile framing checks. A clock-time question ("what time is the call") still has no feed and is the "asked fact" design.

## 2026-11-19: the fantasy league table is posted by code (design 3 of audit run 12)

`report/league_table.py` (committed 11-17, unused until now) is wired in: the `table` topic of `lookup_fantasy_league`, the router's `table` topic for standings, schedule and playoff words (a manager gets it beside their `situation`, and "week N" is passed through), and `discord_bot/league_lines.py`, whose lines `answer_block` posts as written. `standings` with a `week` now reads the same table, so a past week is no longer the current table under another label.

Checked against the live league on 11-19: week 10 records and points match Sleeper, the week-6 table puts f.jamal first at 5-1 with 861.8 points (the answer invented on 11-16 said 3-3), and the cold read of fourteen weekly files took 1.8 s.

Owner decisions taken as defaults, to confirm: the playoff odds are a simulation from each team's scoring so far and are labelled "my own estimate" in the header line; a standings answer lists all twelve teams unless the question says "top N teams".

Known and left: two `tests/test_chat_count.py` tests fail in the first hours after midnight New York time, with or without this change (the fixture's "today" messages fall on the previous New York day).

## 2026-11-20: one count of the trade log (design 3 of audit run 13: A4, A5, A6)

Four readers each counted a record their own way. On 11-19 the room got "4W / 6L, 40% win rate" for BK from the caller tally, "45W/15L" on his profile line, a member-channel question answered with the two callers, and "67 wins and 4 losses" on puts from SQL the model wrote. Checked against a read-only copy of the last 100 days of trade rows before building.

- **The count.** `analyst_log/tally.py :: build`, over positions built per trader from every row that trader posted in any channel. A win is a close with a gain above 0, a loss a close with a gain below 0, and a position opened in the window that expired with no trim or close posted is its own figure. A close with no gain logged is neither. `db.trade_tally` scopes it (members, a caller's alerts, a channel, the room) and filters it (calls, puts, a ticker, a window of at most 45 days).
- **What the audit had wrong.** A5 said BK's caller tally missed exits he posted in the main chat. One of his six unclosed alerts was that (NVDA). The other five have no exit logged anywhere under that contract (MSTR, CRCL, TLT, NVDA 157.5, and ORCL 135 beside closes of ORCL 140 and 145). The larger defect was the profile line: the points ledger counts a close with no gain logged as a loss outside the gains channel, so BK read 39W/13L and two members 19W/26L and 7W/23L over 21 days where the log has 39/1, 25/3 and 8/3. That line feeds the check that strips a jab about losing.
- **Record questions are answered in code.** `discord_bot/trade_tally.py` reads who, what and when from the asker's words, and bot.py posts the lines before any model call. Member-alerts over the last month: 3 winning closes, 0 losing, 6 of 18 positions expired with no exit posted. Puts this month across the room: 57 winning closes, 2 losing, 32 of 62 positions expired with no exit posted.
- **Two win rates.** In the main chat members post results far more often than entries, and 141 of the room's 218 closes with a result in 30 days have no entry logged. One number would mislead either way (BK: 98% of closes with a result, 55% with every expiry with no exit as a loss), so both are posted with what each counts.
- **The model's path.** `compute_caller_win_loss_summary`, `member_close_stats` and `member_ledger_summary` read the same count. The caller block gains one line with his record in every channel. `lookup_trade_log` takes `scope` (room or channel) and returns the code's lines, and the `query_data` text says a count of rows is not a count of trades.

Owner decisions taken as defaults, to confirm: two win rates are posted instead of one; a caller's own record is everything he posted, with his alert channel on its own line; a reply is left to the model; a close with no result posted in the gains channel is no longer presumed a win on the profile line (one member drops from 3 wins to 2 and below the three the loss-jab check needs).

Not switched: `compute_member_points`. Counted from the tally, the top six by points keep their order and twelve of nineteen members with points move, most by one place (the two largest moves are 12th to 16th and 17th to 24th).

## 2026-11-20: a field the feed lacks is said to be missing (audit run 13, A7)

"at 2 cents a share what is the market cap of ACCH" (11-18) was answered "$1.13M", price times float. Yahoo lists no market cap and no count of shares outstanding for the stock, `price_block.block_lines` returned nothing when an asked field was missing, and the model filled the gap with the only share figure in its payload. Outside sources put the count near 76.9M, so the figure was about 27% low.

- `ticker_snapshot.market_cap_text` words the market cap line: Yahoo's figure, or price times Yahoo's share count and saying so, or "not listed by Yahoo" with the float's value under its own name and the reason it is smaller. The model's payload (`render`) and the posted line carry the same words. The shares line says when Yahoo has no count of shares outstanding.
- `price_block.field_lines` posts one line per asked field, the snapshot's or a line saying Yahoo lists none, and `stock_body.company_lines` reads it too. A market cap at a price the asker states is that price times the share count.
- The quote line keeps a sub-dollar price's fractions of a cent ($0.0201 printed as $0.02, and a coin at $0.0000123 as $0.00).

## 2026-11-20: the router reads words as words and one named stock as a stock (audit run 13, A9 and A10)

Checked against 543 logged questions from October and November before and after: 12 change route, 25 more lose a junk ticker and keep their route, none of the 12 is a regression.

- **A word is a word.** "what is the least valuable company by market cap" priced the ticker LEAST: an unlisted token after a lead-in was kept as a weak ticker whatever it was. An unlisted lowercase token that is an English word, plural included, is no longer kept (`ask_router._is_word`, the two lowercase passes of `extract_tickers`). Gone with it: TOO, HAVE, LINUX, PERU, MOST, ORDER, DRUGS, DRIVE, WATER, FIRE, PAST and others. "after hours earnings pls" now reaches the slate (HOURS had blocked it).
- **One stock named in a question gets its data.** "is NVDA gonna save us" and "what is ACH net income" went to the catch-all with no stock data. A single capitalised listed symbol, no English word, no member named, in a message that asks something, now takes the stock route. A question after another ticker ("like BRZU equivalent") does not.
- **Weaker signs of a stock question** (`_STOCK_HINT_RE`: mcap, report, a typo of earnings, "hold 400") let a lowercase symbol be read: "did nbis report", "what time are nvda earninfs released", "will tsla hold 400". Under a stock answer they count only when the reply asks something ("when report").
- **"mcap" is the market cap**: "whats the mcap of crwv" is one snapshot field, posted by code. A change in it ("how much mcap has nvda lost") is not that route.
- **"**S&P 500**" in a replied-to answer is not the stock S.** A reply under a market recap had been handed SentinelOne's price. Older than this change, and more exposed by it.

`scripts/ask_fixture_run.py` did not run on the owner's machine on 11-20: the API rejected the local Gemini key as invalid. Why was not checked. `--offline` passes (49 fixtures structurally valid).

## 2026-11-20: profiles, the parts of audit run 13 that code decides (M2, M3, M4, M5)

Every quote in the 22 audited profiles traced to its member. The failures were the words around the quotes and the two paragraphs written about a rank.

- **The two rank paragraphs are no longer shown (M2, M3).** The stored racism paragraph said four members "drop slurs" who have none on record, and the trader paragraph called the member with the best record a "tilt-prone gambler". `lookup_user_ranks` no longer returns `trader_rationale`. A rank comes with `trader_evidence`, whose wins, losses and "opened and expired with no exit posted" are the tally's. The published snapshot prints the record line from the log in place of both paragraphs, and its racism line was already the board's count. The /ask prompt's "Ordinals + rationales when asked" reads "Ordinals + evidence when asked" (net -2 chars). The paragraphs had already drawn two repair checks (`check_rationale`, `fix_receipts_claim`).
- **One message is not a habit (M4).** On a bullet with one source message `_drop_habit` now also removes "go-to", "standard", "signature", "usual", "typical", "classic" and "favourite", and "obsessed with" becomes "posted about".
- **Verdict adjectives and room-reaction tails (M5).** `profile_guards.soften` removes "baseless", "delusional", "nonsensical", "dubious", "absurd" and "transparent" in front of what it rules on, and a trailing clause about the room ("though the room remains skeptical", "that just made the room cringe"). The bullet and its quote stay. It runs before the checks that drop a bullet and on the Personality paragraph, and the nightly sweep applies it to stored profiles.

Left: the writer is still asked for both paragraphs and its prompt still says readers see them. The trader paragraph feeds the next refresh as the scorer's own notes. The racism paragraph has no reader left and its "Drops slurs with casual..." example is the template the audit found, so it should be retired from the prompt and the schema. M1 (a bullet's subject taken from the message it replies to) is not done: it needs a check of the framing's topic words against the member's own message, measured on the stored profiles before it is trusted.

## 2026-11-20: the outcome measure counts what it was missing (owner: measurement first)

Two audits in a row (11-16, 11-19) read "0 corrected, 0 re-asked" on the scoreboard while both happened. A fresh month was labelled by hand, every reply to the bot and every repeated question from 10-27 to 11-19 (245 answers): 16 answers did not land by the asker's own next message. The 10-28 matcher caught 3 of them and raised 3 false alarms.

- **A re-ask posted as a reply was never tested.** A reply went down the correction branch only. A reply that restates the question under the answer it got now marks that answer as asked again (`ask_outcomes.restates`).
- **A canned no-answer line counted as an answer.** "Thought myself in circles", "No response came back", the validator's refusal and an API failure are now `gave_up`.
- **A few correction phrasings and three kinds of banter** that only look like a complaint are handled in `ask_outcomes.py` alone. `follow_up.py`, which routes live replies, is unchanged, so the measure does not move the thing it measures.
- The scoreboard leads with one number, **did not land**, per shape.

Now 10 of the 16 are caught with no false alarm, on the set it was widened on. Run back over 09-01 to 10-26 (718 answers) it flags 11 more answers than before, each one read: 10 canned lines and one re-ask as a reply, none false.

Not caught, and why: a correction posted in the room without replying to the bot (2 in the 11-17 to 11-20 audit window) is not in the ask logs, a re-ask in different words shares no words with the first, and a contrary fact stated plainly has no marker.

**What the 16, plus the 2 room corrections, were about** (18 answers, 10-27 to 11-20):

| cause | answers | status |
|---|---|---|
| Asked for one fact and did not get it (a clock time three times, a percentage once) | 4 | open: no feed carries a call time or a listing time |
| Fantasy league table (standings, a past week, playoff picture) | 3 | fixed 11-19, the table is computed and posted by code |
| The trade log (a cut not logged as an exit, an invented average entry, counts from the model's own SQL) | 3 | 2 fixed (11-11 position builder, 11-20 tally), the unlogged exit is open |
| An earnings question the router misread ("has" taken as HAS on a slate question, three tickers answered for one, a typo read as MAIN) | 3 | open, all three still misroute on today's router |
| No answer at all on a price statistic (average return by weekday, twice) | 2 | open: the model runs out of output on the price rows |
| Wrong team's record in a fantasy answer | 1 | not re-checked |
| Timeframe the asker had not stated | 1 | not a defect |
| A false claim inside a roast | 1 | banter |

Five of the 18 are fixed by work since. The largest open groups are the asked fact, earnings questions the router misreads, and price statistics.

## 2026-11-20: the pulse credits a note only with a rating it states

Checked whether the pulse reads the stored `rating` and `price_target` that /ask stopped trusting on 11-17. It does, in three places: the TRADE BOARD's calls (`pulse_sections.extract_state_from_ctx`), the high-conviction block and the HIGH_CONVICTION summaries (`synthesizer.py`), and the serialized analyses themselves.

**One false line was on the board published this morning:** "Natixis $VLVLY · UP · Moody's cut rating to Ba2 from Ba1". The note is a Natixis morning briefing reporting a Moody's credit downgrade of Volvo Cars. The extraction stored rating "Underperform", action "downgrade". Earlier boards carried the same kind of line: a private bank's credit views on OXY and ABXCN as "OP" (11-12, 11-13), a newsletter's "Buy" on INTC (11-11, 11-13).

Measured on 21 days of stored notes (987 with a rated mover): for the 415 house-and-stock pairs where the house's own equity research gives one rating, the stored rating on that house's other notes agreed 326 times and disagreed 124. Nine of the disagreements were a stock given "Overweight" or "Neutral" from a sentence about the house's asset allocation.

- `report/credited_calls.py :: credit` runs first in `build_pulse_context` and `synthesize_daily_pulse`. Each mover goes through `desk_line.fields`, built the way /ask's research lookup builds a note: only lines about that stock (`about_matcher`, moved out of `research_for_ticker` so both use it), relayed calls excluded (`_quoted_broker`).
- With the rule, the kept ratings on non-research notes agree with the house's equity research 18 times out of 18.
- A mover with nothing credited keeps its ticker and rationale in the analyses and leaves the high-conviction lists, which are lists of calls.
- The board no longer prints an action enum ("price_target_change") where a rating was dropped.

**Cost, for the owner:** nine mornings of boards go from 54 lines to 35. 11-10 would have had no desk calls, 11-18 one, 11-17 two. Many dropped lines are probably real calls relayed in the house's own briefing ("Citi $DELL Buy, PT $550") that the stored text does not state in a sentence naming the bank. A looser rule (the house's own note states the rating about the stock, and the sentence credits nobody else) brings back about 10 lines. Against equity research it kept 83 agreeing ratings and 15 disagreeing before two fixes that would remove 13 of the 15 (relays from brokers outside the list, allocation sentences). Not built: it loosens the rule the owner approved for /ask on 11-17.

The extraction prompt still fills the fields on any note. Left alone: both products now read them through the rule, and the Claude lane's prompt is frozen for the pilot.

## 2026-11-20: what an unposted exit's contract was worth at expiry

A position that expired with no trim or close posted counted as an unknown, and the second win rate counted every one as a loss. One part of it is knowable: the underlying's close on expiry day against the strike. On the 45 days to 11-20 the room had 157 such positions: 113 contracts finished out of the money, 42 in the money, 2 had no close.

- `analyst_log/expiry_outcome.py`: `state` (worthless, in the money, unknown) and `closes_for` (the price lookups, blocking).
- The daily sweep (16:00 ET and at startup) stores the close on the marked rows, `analyst_trades.expiry_close`, priced in a thread. Stored once: the feed restates old closes after a split and a stored strike is never restated. A close outside 0.4x to 2.5x of the strike is not stored (SNDK 1000 calls against a 110 close in the dry run).
- `tally.build` counts `expired_worthless` and `expired_in_money` inside `expired_no_exit`. When every such expiry is priced, the second posted win rate counts only the worthless ones as losses and the line says how many more expired in the money. When some are not priced the old rate stays, with the split beside it.
- The model's payloads carry the same split (`member_close_stats`, the caller summary block).

Wording rule: it is the contract that expired worthless. Whether the trader held it is not in the log, so no line says he lost it.

Dry run on a copy of the rows, last 30 days: the room 95% of 219 closes, or 56% with all 153 no-exit expiries as losses (104 worthless, 42 in the money, 7 not priced). One caller: 94% of 16 closes, or 60% counting the 9 worthless expiries, 1 more in the money.

## 2026-11-20: a caller's alerts lead, and a reply that names its subject is counted in code

Two owner picks on the trade record (2026-11-20).

- **Alerts first.** A caller's posted record opened with everything he posted in any channel and gave his alert channel one closing line. One caller read 98% on everything while his alerts in the window were 5 winning closes and 6 expiries with no exit out of 17. The alerts are what a follower could take, so `trade_tally.lines` now leads with them, then "In every channel, alerts included".
- **Replies.** Every reply to the bot went to the model. A reply whose own words say whose record it asks for is now counted in code like a first question (`trade_tally.stands_alone`: it asks, and names a member, the asker, a channel or the room). A reply that leans on the message above it ("what about his puts") still goes to the model. Replayed over all 963 logged questions since 09-01: two replies were record questions, one self-contained ("what's my % win rate on calls"), which also showed `_SELF_RE` did not read "my % win rate".

Not done: rank points (`compute_member_points`) reading the same count. It carries its own policy (winning trims score, recency bands, a gain-less post in the gains channel presumed a win) and a pinned smoke, so it needs its own before-and-after table.

## 2026-11-21: price statistics computed in code

First of "the rest, ordered by what the breakdown shows" (owner, 2026-11-20). The figure sample had two answers wrong on a statistic the model worked out itself, and the outcome measure had the same question fail twice in a minute.

- New `discord_bot/price_stats.py`: a moving average, the change over a window, a weekday's average move. The router reads the statistic and its window from the question, the series is fetched once, the figure is computed in code and the lines are posted as written. The model writes only the opening.
- Closes are adjusted for splits and not for dividends, in this path and in the model's `lookup_price_history` and `event_returns`. Before, every level the bot quoted from history was dividend-adjusted: a January close for SPY read lower than the price that printed, and a record high for a dividend payer read lower than the real one.
- Check against a known figure: SPY in 2022, -19.5% from $474.96 to $382.43, which is the published price return.
- Replay over the 958 logged questions since 09-01: 7 change route. Six are the statistic questions this was built for. The seventh is a member's claim about a stock's three-month move, which now gets the figure.
- "Last year" is calendar 2025 and "the last year" the trailing twelve months. "In 2 weeks" looks ahead and is not claimed.

Also confirmed today: the pulse rating rule of 11-20 ran in production on the 11:00 ET context build (7 notes, no mover credited with a rating).

Found, not built: a lowercase ticker that is also an English word ("how much has amd dropped since october 15") is not read as a ticker without a lead-in, in any shape. `assets/english_words.txt` holds amd, spy, mu, meta, coin and hood.

## 2026-11-21: why a stock moved, searched in code and answered in two lines

Owner, 2026-11-21, after asking why the bot could not answer "what happened with CRWD and ZS stocks right now after hours" (2026-11-20, 4:38 PM ET) when Google could. The bot posted both moves correctly and a third arrow it made up. CrowdStrike had been reported in talks to buy Zscaler, and the room had said so minutes earlier.

Three causes, all in code:

1. The news search ran in code only when one stock was named. With two, the turn had prices alone.
2. Google was offered and the model did not call it. Google's own docs say the model decides whether to search.
3. The grounding net stood down because every figure of the draft was in the price payload. A cause with no figure has nothing to check.

Evidence before the build: the same question about ZS alone, run live the next day, found the talks. Of the logged why and what-happened answers since 09-01, 26 had a search behind them and 1 did not land. Ten had none (the 11-20 one included): 2 gave up and 5 stated a cause or odds with nothing behind it.

Built (`discord_bot/move_cause.py`):

- The router runs the news search for every stock named in a cause question, up to three, and "why are X and Y down" now routes as news.
- A question that asks only for the cause, on named stocks with no report out, gets one shape: a price line per name, the cause from the news lines dated since the trading day before today, and nothing else. The one-stock answer had been five arrows with the cause third.
- A stock whose search found nothing gets a line saying so, built in code, and the model's arrows for it are dropped.
- The grounding net no longer stands down on price data for a cause question when no named-stock search ran or one failed.

Found in the harness and changed before shipping: when the system's search found nothing, the forced fallback search returned filler with links ("valuation resets and profit-taking" on KO, which was up 0.9%). A search that ran and found nothing is now the answer. The model's own search stands in only for a search that did not come back.

Harness method: the local Gemini key is no longer valid, so the patched code was run on the worker from a copy of the app in `/tmp` with the diff applied (`git apply`), the patch sent over `railway ssh` standard input. The live app was not touched.

Samples (2026-11-21, a Saturday, so the quote feed gives the last close):

- "what happened with CRWD and ZS stocks right now after hours": both closes, then "**CRWD** was reported to be in ongoing acquisition talks with rival cybersecurity provider **ZS** (Bloomberg)."
- "what happened to ZS": the close, then one sentence on the reported talks.
- "why is KO down": the close (+0.9%), then "The news search found nothing on **KO** dated Fri Nov 20 or later, so no reason for the move is confirmed."

Replay over the 963 logged questions: one route changes ("why is mrvl down off avgo earnings" gains two searches). 15 cause questions name a stock and take the shorter shape unless a report was out.

Same day, after the owner asked about the open points: one event that moved two stocks is now one block and one sentence. Stocks are grouped in code when one's news line names the other (CrowdStrike's line names Zscaler), so the model is asked for one arrow and capped at one. One link per site in the footer.

Not done: a fund, an index, a coin or a sector has no code search of its own. The sentence can credit a publisher (Bloomberg) while the links are the pages that relayed it.

## 2026-11-21: the clock time of a report and its call, searched in code

First of the remaining approved items (owner: "go on to the asked-fact path and continue"). The 11-20 breakdown had four answers where the asker wanted one fact and did not get it: a clock time three times and a percentage once.

All 20 clock-time questions logged since 09-01 were read. Nine were about a report or its call. Where the model happened to search, the company's own notice gave the time (ORCL, MU, APLD, PANW). Where the code-built date answer took the turn, the asker got the day and the session and no time (NBIS twice, NVDA). Where neither happened, the model answered from habit: "numbers typically cross the wire between 4:05 and 4:15 PM ET, with the conference call following at 5:00 PM ET" (LEN), "right after the 4:00 PM ET bell" (NVDA, which released at about 4:20).

Built (`discord_bot/asked_fact.py`), on the same principle as the news search and the cause search: the search is run by code, and the model words none of the answer.

- The router adds the search when the words ask a clock time on a turn about one stock's report.
- The search must reply in four fixed lines: DATE, RELEASE, CALL, SOURCE. Code converts the stated time zone to Eastern.
- The reply is kept only when its date is the report date the earnings feeds carry, a day either side. That is the provenance check: about five searches in six returned no links, and a coming report's date cannot come from the model's memory.
- A release time that contradicts the session is dropped ("after market close" and 1:20 PM is an unconverted zone).
- The line leads the answer. When the time is the whole question the answer is that line and the report's day, and nothing else.
- Nothing found is a posted line. The model's own search stands in only when the system's did not come back.

Worker probe, six companies, about 1.6 s each: NVDA call 2 p.m. PT (5:00 PM ET, Nov 17), ZS 1:30 p.m. PT (Dec 2), DE 9:00 a.m. Central (Nov 25), DELL 3:30 p.m. CST (Nov 24), ADI results 7:00 and call 10:00 Eastern (Nov 24), NBIS call 8:00 a.m. Eastern (Nov 12). Every date matched the feed.

Harness samples (2026-11-21):

- "what time does dell report": "**DELL** earnings call at **4:30 PM ET**, Tue Nov 24 (Dell Technologies Investor Relations). No release time was found." then "Reports in 3 days (Tue Nov 24), after market close."
- "what time is Nvidia earnings call": "**NVDA** earnings call at **5:00 PM ET**, results at **4:20 PM ET**, Tue Nov 17 (NVIDIA Investor Relations)." then the next report's projected date.

The first harness pass posted six arrows (the time, then the day, the consensus, the last report, the price and a filler sentence). Trimmed to two before shipping.

Replay over the 963 logged questions: 10 gain the search, all clock-time questions about a report or a call.

Not built, the owner's call: "what are the chances spy ends red for the year" answered "low", and the asker replied "give me a percentage". A probability can be computed from the option chain (the chance the stock closes below a level by a date, as the options price it), which is not the same as a forecast. Other facts no feed carries (a lock-up expiry, a split date, an investor day) are answered by the model's own search today and none was among the failures.

Also today: the calendar-fallback smoke reached the live BLS API in every case but one. With BLS slow it ran 170 s against a 150 s limit and blocked the push gate. The agency layer is stubbed for that smoke (5 s).

## 2026-11-21: earnings questions the router misread, and words that are also tickers

Second of the remaining approved items. The 11-20 breakdown named three misreads. Routing every logged earnings question on its bare text found more, with four causes.

1. **A word that is also a symbol.** "name everyone that has earnings this evening" was answered about Hasbro (HAS), "what other main earnings we have" about Main Street Capital (MAIN). Any English word a symbol is listed under counted as a ticker beside a company word, because "amd earnings" and "mu earnings" have to work. Nothing told "has" from "amd". The room's own chat does: counted read-only on the worker over 232,906 messages since 07-01, "has" is typed 1,570 times and never as a ticker (a cashtag or the chart command), "mu" 331 times against 672 as one. `assets/room_tickers.txt` holds the counts and `scripts/build_room_words.py --tickers` rebuilds it.
   - A word typed 50 times or more and as a ticker under 3 times in 100 is a word, even beside "earnings".
   - A word typed as a ticker three quarters as often as as a word is a ticker with no lead-in. That closes the gap noted this morning: "how much has amd dropped since october 15" now gets the statistic.
2. **A list.** "give me amd,qcom,arm earnings expectations" was read as ARM alone, and the answer left AMD out. Names listed in front of a ticker are read with it, and a question about several companies' reports gets one line per company, posted by code.
3. **A phrasing or a spelling.** "when are MU earnings", "when MP earnings", "nvda earnings time", "did nbis report", "what time are nvda earninfs released".
4. **A company named in words.** "when does Avgo report", "when's applovin earnings", "what specific time does lennar report today".

Replay over the 963 logged questions: 34 routes move. 18 only lose a stray word that rode along as a ticker (CHAT on eight "who is the most X in the chat" questions, SEMI, TOP, OUT, TEAM, MADE). The other 16 are earnings questions now read as asked. None lost a ticker it should have kept.

Harness samples (2026-11-21):

- "give me amd,qcom,arm earnings expectations": three lines, AMD, QCOM and ARM, each with its date and consensus.
- "name everyone that has earnings this evening, dont forget any": the day's slate ("No US earnings scheduled for today, Saturday, Nov 21").
- "how much has amd dropped since october 15": "**AMD** is down **24.5%** since Oct 15: **$562.23** at the Oct 15 close to **$424.39** at the Nov 20 close".

Left: "what time is and earnings and what other main earnings we have" no longer reads MAIN, and goes to the catch-all ("and" for AMD is a guess code should not make). "did AMD and NVDA beat" (a result question about two stocks) keeps the catch-all. The model's opening above the AMD statistic was decoration ("a brutal round-trip", "a brief mid-month squeeze"): whether an opening is wanted above code-posted lines at all is the owner's call.

## 2026-11-21: market questions answered with the live index, not an article's

Third of the remaining approved items. The 11-20 figure sample had two answers that gave index moves from news articles as today's figures when the tape had moved on by 0.6 to 3.4 points ("S&P -1.47% at 7,450" at a minute it was 7,408, and "why are the markets dying today").

Cause: a market question that names no ticker went to the catch-all. The model searched, and an article's "S&P 500 down 2.1%" was the only index figure it had.

Built, on the path the stock cause question already takes (`discord_bot/move_cause.py`):

- The router reads a question about what the US market is doing now or why. Its hours, a forecast, history, another quantity (volume) and a view asked for are other questions.
- Code fetches the SPX, NDX and VIX quotes and runs the news search in a market mode, which asks for the reasons and for no index level or percentage.
- The answer is the three index lines, posted by code, and at most two sentences from the news lines.
- An index line says "today" only while the session is open. On a weekend it had read "at 6,910.39, -3.7% today".
- A figure in a cause sentence must be one the price lines or the news lines carry, on every cause turn. An article's own index move is cut from the news lines before the model sees them.

Harness sample (2026-11-21, a Saturday): "why are the markets dying today?" got SPX last close 6,910.39 (-3.7%), NDX 25,028.98 (-5.6%), VIX 35.89 (+26.2%), then two sentences on the tech sell-off and on rate worries, each naming its publisher. 4.6 s.

Replay over the 963 logged questions: 3 routes move, the three market questions.

Seen on the way and not changed: "spx ndx vix price" is answered from price history with a "couldn't verify" warning under correct figures.

## 2026-11-22: the session label knows market holidays and early closes

Owner's go on 2026-11-22, four days before Thanksgiving. `report/market_data._session_label` knew weekends only, so on a market holiday a quote would have been labelled as a live session's move, and at 2 PM on the half day after it as still trading.

- `world_context.EARLY_CLOSES` holds the 1:00 PM closes (Nov 27 and Dec 24, 2026, Nov 26, 2027, read from the NYSE's calendar page on 2026-11-22), with `market_close_time`, `is_trading_day` and `previous_trading_day`. Update it each year with the holiday list.
- A market holiday returns the closed-day code (`WEEKEND-CLOSED`, which now means "no session today") with a note that names the holiday and the day of the last session.
- The session ends at the day's own close time.
- `last_session_day` names the day a last-close figure belongs to. The price tool's note said "FRIDAY'S close" on any closed day and "YESTERDAY'S" on any morning, which is wrong on a holiday and on a Monday.

Checked on Wed Nov 25, Thanksgiving, the half day before and after 1 PM, the weekend, Monday morning, and the July 4 weekend whose Friday was the holiday.

## 2026-11-22: a model reads the questions the regex router cannot place

Owner asked whether one Gemini call should read the question in place of the patterns, then: "we need to figure the parsing today".

**Measured first.** One structured Flash-Lite call (a closed list of kinds, the tickers, what is asked) over all 969 logged questions since 09-01, read-only on the worker, beside the router as it stands after yesterday's fixes. No error, no filter block, 0.74 s median, $0.40 for the whole run. They disagreed on 422 questions. All 422 were judged blind by two independent reviewers, with the two systems shuffled per item. The reviewers agreed with each other on 86% of the kinds.

| where the two disagreed | model right | router right |
|---|---|---|
| kind of question (299 judged alike) | 218 | 68 |
| tickers (165 judged alike) | 139 | 21 |

Overall, taking both as right where they agree: about 91% against 73% on the kind, 97% against 84% on the tickers.

**What each gets wrong.** The router does not place a real question (542 of 967 went to the catch-all). The model names a kind for a remark: right 37 to 3 on a "why / what happened" that is a question, and 5 to 12 on a stock view that is not one. Read twice, one question in ten got a different kind.

**The check that nearly stopped this.** Joined to the outcome measure, the questions the reading rescues did not land 6.3% of the time, against 8.2% for the questions the router already places. Misreading was not where answers went wrong. I withdrew the recommendation, and the owner asked for the parsing to be settled anyway. Built on the narrow terms the evidence supports.

**Built** (`discord_bot/ask_reader.py`, `ask_router.apply_reading`):

- The reading is consulted for the plain catch-all and for the router's fallback "view on the stock" (a ticker named and no pattern matched), nowhere else.
- On the catch-all it is used when the asker's words are a question or request and the kind is one the model was right on four times in five.
- On the fallback view it is used when the model names another kind (right 41 to 1), and a message that is no question about the stock goes to the catch-all with no rundown.
- Code checks the tickers (listed, and named in the message), never carries over the router's own, and builds the same data plan the router builds.
- It runs beside the flag classifier that already ran on catch-all questions, so those wait no longer.
- `ASK_READER_ENABLED=false` turns it off.

Reading all 128 routes the first draft changed found four faults, fixed before shipping: the router's misread ticker carried into the new route (TLDR), "price" read too widely ("what was their revenue each year since 2021", which would have posted a quote as the answer), a member question about a non-member (on a kind with no web search), and a price lookup on a word that is no ticker.

Final replay with the recorded readings: 104 of 963 routes change. Of the 97 both reviewers judged, 90 were right, 3 were the router's and 4 were neither.

Harness (2026-11-22): "why is aaoi dead" went from a stock view to the price and one sourced sentence. "does Levi also have earnings call" got the report lines. "Hard name to play" stayed chat. "do any serious business people actually use mac. AAPL doesnt count" got no stock rundown.

To check after it has run: the outcome measure for the changed routes, and the fallback-view questions, which wait about 0.75 s longer.

## 2026-11-23: the harness audit's three picks (tests on GitHub, the citation check, grading retired)

Owner read a harness-engineering article and asked for this repo's agent setup to be audited against it, then took the recommended option on three questions. The audit itself is in the session transcript, not in this file. Its finding in one line: a past failure that became code stayed fixed, and one that became a written rule was broken again (the read-only probe rule, no `pkill`).

**1. Tests on GitHub for every push (`.github/workflows/ci.yml`).** The pre-push hook ran the working copy on the pushing machine, did not run the test suite, and a session could skip it. The new run tests the committed tree on Python 3.12: the test suite, then the fast smokes, about 70 seconds. The first run on the Linux runner failed 13 tests. Eleven were mine (the workflow set `OMNIPULSE_BODY=off` for the whole job; the gate sets it for the smokes only). Two were tests that passed on Windows only: `test_strike_check` stamped a cache miss at monotonic time 0.0, which is recent on a machine that just started, and `test_pulse_routine_20261012` rewrote `/tmp/` in a path that on Linux is already under `/tmp`. Both fixed in the tests.

Railway's Wait for CI (`source.checkSuites` on the worker service, readable and settable with `railway environment config` / `edit`) is what makes a red run stop a deploy. Read from Railway's docs before turning it on: it waits for EVERY GitHub Actions run on the pushed commit and skips the deploy when one failed. The pilot, analysis and heartbeat workflows are dispatched on the deploy branch's head, so one that starts on a new commit while the tests are still running holds the deploy for its length, and a failed one skips it. The window is the length of the test run. The rule that follows: after a push, confirm the deploy happened. State at the end of this session: off. The session's `railway environment edit ... source.checkSuites true` was refused by the permission layer, so the owner sets it. First push with the workflow in place (efba04071): tests green in 70 seconds, deploy succeeded, health check 200.

**2. The citation check.** The pick was for code to drop each sentence the check fails before the Omnipulse body is published, on the condition that the failures were replayed first. Replayed: the body was published on 14 days (09-29 to 11-20) with 47 failed sentences on record. Each day's pack was rebuilt from the cards (from the branch history where cards were added after the edition), accepted only when the old check reproduced the stored failures exactly, and every failed sentence was read against the cards it cites.

| what the failure was | count |
|---|---|
| the check misread a sentence the cards support | 26 |
| a sentence opening or closing a bank's argument, no citation of its own | 14 |
| a figure no cited card carries | 6 |
| not traceable (pack not recoverable) | 1 |

The 26: a grouped marker `[c443, c444]` read as no citation, its ids then read as figures (12, all on 10-05); `5.0%` against `5%`, `63.30%` against `63.3%`, `$300.00` against `$300` (5); `0.24% m/m` read as 0.24% of a million (4); "voting 6-3 to 4.85%" read as a 3% to 4.85% range (1); a unit named once and elided after, "from 88 to 105 basis points, and high-yield from 320 to 410" (3); 341,000 against the card's 341,326 (1, still fails).

So the check was fixed and nothing is dropped yet. An uncited sentence that names a bank is now checked against its theme (the bank must be one the theme cites), which keeps the 2026-09-24 case the rule was written for. Also read now: "percent" written out (the 10-30 edition failed eight sentences on it) and `mb/d`. Review caught one over-broad change before it shipped: refusing a magnitude suffix before a slash would have broken `$1.5bn/year` in a card.

Replay, old check against new, over the 22 of 36 editions whose pack could be rebuilt exactly: 79 failures become 15. On published days: 46 become 7.

Found on the way, a published defect: the clean step only removed single markers, and the production guard only looked for single markers, so the 2026-10-05 pulse was published with seven grouped markers in its text. Both read every form now.

Waiting on the owner: the sentences that still fail, listed for them, and their word before code drops such sentences.

**3. Model grading retired.** 25 of the last 25 grader runs were green and each grading day took 42 to 73 minutes of Claude time. The scoreboard read "Day 1: NOT SET, counted days 0 of 10" twelve weeks in, the gate that checks the graders last ran 09-18, and the grades arrived three hours after publication. Removed: both workflows, the 17:00 UTC dispatch slot, four scripts, the grader prompts and fixtures, their tests. The grades through 11-20 stay on `pilot-data`. `pilot/scoreboard.md` is now a row per edition from the editor's own record, rendered by the editor workflow in a step that cannot block the edition's commit.

**Read from the routine's settings (RemoteTrigger, nothing changed):** tools Bash, Read, Glob, Grep, Agent; no model set (the account default runs it); no turn or spend limit; notifications off on all three channels; the Granola connector attached, which the pulse has no use for. No token in the prompt.

Not done, the owner's word needed: deleting the untracked Codex copies (`AGENTS.md`, `.agents/`, `.codex/`), removing the Granola connector from the routine.

## 2026-11-23 (later): the drop is built, Wait for CI is on, two cleanups

Owner's answers to the morning's report: "Drop", permission to run the Railway command, "Delete and remove granola".

**The drop (`pilot_verify_citations.drop_failed`, `--drop-failed` on the editor workflow's final pass).** A sentence the citation check still fails after the editor's one re-ask is removed from `shadow/<date>.clean.md`, whole, by code. The check runs again on what is left, up to 8 rounds, because a dropped sentence can be the only citation of a bank that its theme's uncited sentences lean on. A paragraph left empty goes and a theme left empty loses its heading. The meta keeps `failures` and adds `dropped` (sentence and reason), `dropped_share` and `remaining_failures`. Production (`omnipulse_body.problems`) refuses a body whose failures were not dropped, one with failures left, and one that lost more than 10% of its words (`MAX_DROP_SHARE`, my number: the replay's largest day was 3.0%, and the days the old check misread at scale would have lost far more). A refused body means the classic pulse, as for every other reason.

Replay over the 22 editions whose pack was rebuilt exactly: 15 sentences dropped, never more than 3 in one edition, none left failing, every edition still passes the structure check. On the 13 published days: 7 sentences, at most one a day, 1.1% to 3.0% of the body.

What the replay shows the drop costs, read sentence by sentence:
- In 4 of the 7 the next sentence opens with a reference to the dropped one ("Since 1990 that pairing has appeared only...", "Its own numbers assume...", "It has power, land, a tenant..."). The body then reads with a pronoun that points at nothing. Code cannot repair that without rewording, which is not allowed here.
- 1 of the 7 was true: the card says 341,326 square feet and the sentence said 341,000.
Options if this reads badly in practice, neither picked: a rounding rule in the check, and a second re-ask that names the sentences about to be removed.

Found in review before the push: the sentence splitter cut after an initial, so "...the level J.P. Morgan's desk flags as support" was two sentences (33 times in 36 editions, four of them on the published 11-17 edition). The check survived that. The drop would have removed one half and published the other. `split_sentences` now keeps a full stop after an initial inside the sentence, and the check and the drop both use it. The replay's counts did not change.

Not touched: "J.P. Morgan" written with the initials is not in the check's list of bank names, so a sentence that names the bank that way is not bank-checked.

**Wait for CI is on** (`source.checkSuites: true` on the worker). `railway environment edit --service-config worker source.checkSuites true` printed the environment name, reported "No changes to apply" under `--json`, and changed nothing. The JSON patch on standard input, keyed by the service id, set it and started no deployment. From this push on a red test run on GitHub stops the deploy.

**Granola removed from the pulse routine** (RemoteTrigger update with `clear_mcp_connections`; prompt, schedule, tools and environment read back unchanged, next run 2026-11-24 14:03 UTC). **Codex copies deleted** from the working tree (`AGENTS.md`, `.agents/`, `.codex/`, all untracked). A second copy sits in the worktree `.claude/worktrees/amazing-lalande-d45469/` and was left alone.

## 2026-11-23 (evening): the bridge checks the pulse it posts (audit fix 4)

Owner picked audit fix 4: "the bridge posts only when the check trail ends in a pass". Built differently from that sentence, because the replay that was meant to size it showed the trail cannot be the evidence.

**Replay.** 56 pulses archived since 09-01 against `pulse-output/driver/<ts>.json`: 51 trails say preflight PASS, 5 pulses have no trail. But the trails are not the driver's file. The routine has no GitHub write from code, so the model passes every file as a tool argument, and it rewrites them on the way: ten trails have plain strings where the driver writes records ("DISPATCH_REPAIR (2 hard: Goldman dip-buy call, Natixis range) then recheck CONTINUE 0 hard"), several say "abridged by the routine for transport", and most others have the history removed. A bridge that read the trail would read the model's summary of its own run. The pulse text goes through the same step after the last check. And the published file was never built by code at all: STEP 6 was a 340-line script whose first GitHub call is refused, kept "as the content spec", from which the model assembled the frontmatter and the file by hand.

**Built.**
- `pulse_driver.py compose`: builds the published file with its frontmatter, only after a preflight PASS and only from the `final.md` that pass covered (preflight now stores the hash). Writes a `gate_seal` checksum over the whole file. The routine's STEP 6 is now preflight, compose, push_list, one push, and the dead script is deleted (353 lines out, 15 in).
- `github_bridge/pulse_gate.py`: the bridge recomputes the seal on the pending file. Record mode by default (page ops, write `qc-reviews/<ts>.gate.md`, post anyway). `PULSE_GATE_MODE=enforce` refuses the pulse and leaves the day to the 10:45 ET backup pulse. The archive's frontmatter gets `gate_check: pass|failed`.
- The final gate reads the validator's own hard list. Its second copy named `released-figure-mismatch`, which nothing emits, and left out `released-actual-missing`.

**Why record mode first.** Nobody has measured how faithfully the model copies a 1,500-word file into a tool call. If it slips on one day in ten, enforcing would swap that day's pulse for the backup. The seal ignores line endings, trailing spaces and blank-line runs. The first week's `gate_check` values are the measurement. This is the morning's lesson applied: the citation check was wrong on 26 of 47 failures and nobody knew until its failures were read.

**What this does not do.** The seal is a checksum, so a model that wrote the file itself and computed the seal would pass. The adversarial check's verdict still reaches the gate only through files in the routine's own sandbox. The structural fix for both is to take the model out of the transport: the routine pushes with git to its own branch (`claude/laughing-mendel` is its allowed outcome branch) and the bridge reads from there. Untested whether a routine session can push that way. Not picked.

## 2026-11-23 (night): production access is guarded in code (audit fix 2), and where the Railway bill goes

Owner: "Continue. Also check railway why did I get charged so much?"

**Audit fix 2.** Two rules that existed as sentences and were broken after they were written:
- *Never `import db` in a second process against the live volume* (09-04, again 09-21). `main.py` now calls `db.claim_owner()`: an exclusive `flock` on `<db path>.owner` held for the process's life, and an environment marker (`REPORTS_DB_FAMILY`) that the batch process inherits. `db.get_connection()` refuses a process with no marker that finds the lock held (`db.LiveDatabaseError`), before the file is opened. No lock holder means no change, so a developer's machine, the tests and CI behave as before. A second claimant (a new container while the old one still runs) does not block boot and takes the lock in a background thread when it frees. `db.assume_schema_ready()` is the way through for a deliberate second writer, because skipping the schema pass is what removes the hazard.
- `scripts/db_probe.py` is the read path: standard library only, `mode=ro` plus `query_only`, ATTACH refused, 200 rows and 20 seconds by default, SQL as an argument or on standard input.
- *No `pkill` on the worker* (10-06). `scripts/command_guard.py` is a PreToolUse hook on Bash and PowerShell. It blocks `pkill` and `killall` in any command that names `railway` and `ssh`, wherever the words sit, because sessions build the call from a variable and pipe scripts into it. A commit message that mentions all three words is blocked too. The message says to pass text from a file. The hook's wrapper picks `python3` or `python` with an `if`, never `||`: a fallback after a block would re-run the guard on empty input and turn exit 2 into 0.

The lock tests need `fcntl` and skip on Windows, so they were run on a `ci/**` branch before the deploy push.

**The Railway bill (read with the GraphQL API, the installed CLI 4.65 has no `usage` command).** The 10-23 to 11-23 invoice is $18.24: $5.00 plan, $18.23 usage, less the plan's $5.00 of included usage. By service: `marvelous-dream/worker` $14.09 (memory $12.80, CPU $0.63, egress $0.53, volume $0.13), and a second project, `uw-pretrade-brief-v2`, $4.14 (memory $3.34, a 5 GB volume $0.77). The third project costs nothing. The worker's memory line was $7.15, $9.71 and $12.80 over the last three invoices: 0.69, 0.97 and 1.24 GB on average.

Where the worker's memory goes, measured on the container three hours after a deploy: 0.85 GB billed, of which 0.39 GB is the two Python processes and 0.42 GB is the kernel's cache of the SQLite file (Railway bills the container's whole memory, cache included; the database is 423 MB). After a deploy it sits at 0.8 to 0.9 GB. It then steps up at 21:00 ET every night (17 of 17 nights, +0.1 to +0.45 GB) and stays until the next deploy. The trim job's own log lines say which process: on 11-23 the batch process read 320 MB before the profile refresh and 618 MB after it, `malloc_trim` returns about 15 MB of that, and the bot process stayed at 250 MB. On 11-19, two days after a deploy, the batch process was at 780 MB and reached 980 MB that evening. After a restart it is 150 MB.

Not built, the owner's call: have the batch process exit when it is idle and over a memory limit, so its supervisor starts a fresh one (worth about $3 to $5 a month, and it restarts the process that builds the pulse context, so it needs an idle check and a quiet window). Not avoidable without a memory cap on the service: the database's page cache, about $4 a month and growing with the file. `uw-pretrade-brief-v2` was last deployed 06-17, its volume is full (5,001 of 5,000 MB) and it is not this repository's. No usage limit or alert is set on the workspace.

## 2026-11-23 (late): the batch process recycles itself, the second project is scheduled for deletion, a $10 alert

Owner's answers to the bill report: "go on 1, delete the second project, set alert at $10".

**Recycle (`scheduler/batch_proc.py`, `scheduler/batch_main.py`, `BATCH_RECYCLE_RSS_MB`, default 400).** Every 30 seconds the batch process checks whether it is over the limit after a trim, has been up 20 minutes, has no scheduler job running and has no cron job due within a minute. If so it exits with code 75 and the supervisor starts a fresh one at once, with a log line and no ops page. Decisions inside it:
- "No job running" is counted from the scheduler's submit and finish events (`JobCounter`), which is exact for every job the scheduler runs. No batch job starts a task it does not wait for (checked by search, not by a test).
- Only cron jobs are protected by the one-minute window. An interval job cannot be missed by a restart. Its clock restarts with the process, so the next Dropbox poll can come up to 15 minutes after a recycle.
- A limit set below what the process needs would restart it every 20 minutes. The 20-minute floor bounds that, and the supervisor treats a code-75 exit sooner than 10 minutes after start as a crash, with backoff and a page.
- What a recycle loses is what a deploy loses: the theme build's in-memory embedding cache and any other state the process holds. Deploys already do that several times a day.

The 400 MB limit comes from the trim log: about 150 MB fresh, 200 to 320 MB through a working day, 610 MB or more after the profile refresh. Expected effect: the process goes back to about 150 MB a few minutes after 21:00 ET each night instead of carrying 300 to 800 MB until the next deploy, roughly $3 to $5 a month. To check: the worker log line "Batch process recycling" and the next line "recycled itself", then the trim lines after it.

**Second project.** `uw-pretrade-brief-v2` was scheduled for deletion through Railway's own delayed path (`projectScheduleDelete`). Railway removes it on 2026-11-25 19:33 UTC and it can be cancelled until then (`projectScheduleDeleteCancel`, or the dashboard). Looked at before deleting: its volume held 4.5 GB that exists nowhere else, `backups` 3.2 GB (last written 07-31), `raw` 1.2 GB (06-07), `bronze` 143 MB, `snapshots.jsonl` 87 MB. The disk had been full since the summer. Its code is in its own GitHub repository and is not touched.

**Alert.** Workspace usage limit: soft $10, no hard limit (read back). A hard limit would stop the bot, so none is set. At this month's rate the email arrives around the middle of each billing period.

## 2026-11-23 (last): the Claude lane was doing the work twice. Traced and rebuilt (owner: "A")

Owner asked how Gemini usage looked and whether the bot was off Gemini apart from /ask. It is not. The call ledger for the last 30 days, at list prices: about $68, against $50.81 billed for 08-30 to 09-26.

| feature | 30 days |
|---|---|
| PDF deep analysis | $30.90 |
| PDF triage | $19.90 |
| profile refresh | $7.25 |
| /ask with its news, primer and recap calls | about $5 |
| screenshot and chat OCR | $2.90 |
| trade classifier, member trade batch | $1.65 |
| race tagger, backup pulse | $0.55 |

Not in the ledger: the theme build's embedding calls and Google Search grounding. Triage averages 8,954 input tokens a call where this repo's docs say about 2,000. Not looked into.

**The lane.** Both switches were on and Claude analysed 108 HIGH and MEDIUM notes in 14 days against Gemini's 1,887. Joined per note for 11-15 to 11-23 (lane rows against the commit time of each record on pilot-data): 960 handed over, 960 analysed by Claude, 83 loaded.

| priority | what the worker did | notes | when Claude's record arrived |
|---|---|---|---|
| HIGH | loaded | 53 | median 29 min |
| HIGH | Gemini at once, "past the readers' cap" | 289 | 221 within 2 hours, median 33 min |
| HIGH | waited 120 min, then Gemini | 53 | median 8 hours |
| HIGH | pre-pulse sweep | 25 | median 78 min |
| MEDIUM | loaded | 30 | median 101 min |
| MEDIUM | waited 120 min, then Gemini | 432 | median 10.6 hours |
| MEDIUM | pre-pulse sweep | 78 | median 3.8 hours |

Causes: a cap that belongs to the Omnipulse readers was applied to this lane (rule of 10-18, wrong about what the workflow did); the workflow took the oldest ids first while the worker waited for the newest, so in the 11-19 batch the first 75 analyses went to 73 notes already given to Gemini; and 25 notes a run on a 30-minute clock (none 22:30 to 06:00 UTC, two-hourly at weekends) against 270 to 320 notes arriving within an hour or two. The workflow also never learned a note had been given up, so it worked through the week's backlog for hours.

**Built.** The worker publishes `pilot/lane/waiting.json` and starts runs on demand. The workflow analyses only that list, 4 at a time. Details in CLAUDE.md (`github_bridge/claude_lane.py` row) and the commit. Dry run on a `ci/**` branch before the deploy: 12 notes, 4 at a time, 165 s, median 33 s, no usage-limit answer, about 260 an hour.

What this should change, to check after the next research batch: lane rows ending `completed` instead of `gemini_done`, no "past the pilot readers' daily cap" reason at all, and the `pdf_deep` line of the Gemini ledger falling. What it does not change: triage, profiles, OCR and the classifiers stay on Gemini. Known limit, not built: when the lane is down every note waits the full 120 minutes before Gemini, where 69% of HIGH notes used to go at once. A signal from the workflow to the worker ("down until") would remove that wait.

## 2026-11-23 (after midnight UTC): the lane's Claude call loses its tools and this repository's context

Owner asked what else was open. One item: the analysis call ran `claude -p --permission-mode bypassPermissions` from the repository checkout, on text from bank PDFs, beside a token that can push to any branch. While removing the tools I read the records' token counts: the 40 records of 11-22 used a median 83,505 input tokens for notes Gemini reads in 16,705 with the same prompt. The difference was this repository's CLAUDE.md (about 31,000 tokens), the project hooks, and Claude Code's coding system prompt and tool definitions, loaded on every call.

`pilot_analyze.claude_cli` now passes `--tools ""`, `--strict-mcp-config`, `--disable-slash-commands`, `--no-session-persistence`, a one-line `--system-prompt`, and runs in the worker thread's temp folder. The analysis prompt itself is unchanged and still travels as the message. `--bare` was not usable: it does not read the subscription's OAuth token.

Dry run on a ci branch, the same 12 notes as the earlier dry run: 12 of 12 analysed, median 25,582 input tokens, 86 s against 165 s, about 500 notes an hour against 261. Not compared: the content of the records before and after. The first live batch's records on pilot-data are the place to look.

Why it matters beyond safety: the subscription's weekly allowance was at 76% with two days left, shared by the pulse routine, the readers, the editor, this lane and coding sessions. The lane's input per note falls by about 70%.

Also read that evening, nothing changed: the profile refresh is already incremental (my cost plan said otherwise), 13 /ask answers since 11-20 for the owner's question about quality and the Data footer, and `world_context.OFFICIAL_RELEASES` ends 2026-12-23.

## 2026-11-24 (00:50 UTC): 2027 release dates

`world_context.OFFICIAL_RELEASES` ended on 2026-12-23. After that the print alerts would have armed from the ForexFactory feed alone, and Finnhub's economic calendar has answered 403 since at least 11-17. Added for 2027, each read from the agency's page on 2026-11-23: jobs, CPI and PPI (bls.gov/schedule/news_release), Personal Income and Outlays (bea.gov/news/schedule/next-year), and the FOMC's eight meetings (the Fed's calendar, second day of each).

Three things to come back to. The Fed's 2027 dates are tentative on its own page, with the last meeting on November 16-17, none in December, and October 26-27 labelled a Monetary Policy Strategy Meeting: re-read in January. `fed_projections.PROJECTION_MONTHS` assumes a December meeting. ISM's 2027 dates are not in: its calendar is behind a sign-in now, and they are listed, never computed.

## 2026-11-25: the fixes on live load, the pulse window, and where the Codex copies come from

**First live research since the lane rebuild (423 notes, uploaded 10:00 and 15:00 UTC).** 163 notes handed to the lane, 163 loaded from Claude, average 10 minutes from hand-off, no timeout and no cap routing. The batch process recycled on both nights and once after the batch. The publish check read `pass` on 11-24 (a light day) and 11-25. Railway after two days: $0.77, about $11 a month. The second project is gone.

**The pulse window (fixed today).** 108 of the day's 271 HIGH and MEDIUM notes still went straight to Gemini. They were uploaded at 15:00 UTC and the window ran to 15:30 UTC (the settings' 10:00 ET plus 30 minutes), an hour after the routine's pulse had been posted. `in_pulse_window` now also asks `_pulse_still_to_come`: a trading day whose scheduled pulse has no `daily_reports` row yet. The later of the two scheduled sweeps stands down on the same condition. A test fire is stored as `manual` and does not close the window.

**The Omnipulse readers are the next bottleneck (not fixed yet, next in the owner's order).** 26 HIGH notes were handed over by 11:00 UTC. The readers take one note at a time, a median 8.1 minutes between cards, and four runs were cancelled by their 90-minute limit. 13 notes had cards when the editor started at 13:55, the edition was committed at 14:36, and the 14:05 pulse had already gone out with the classic body. The analysis lane did 163 notes in about ten minutes after it got parallel workers, a clean working directory and on-demand runs.

**AGENTS.md, .agents/ and .codex/ came back.** They are written by the Codex desktop app, not by anything in this repository. `~/.codex/config.toml` has `external-agent-import-sync-enabled = true` with `external-agent-import-sync-item-types = "all"`. Every 12 hours (02:33 and 14:33 local) it copies CLAUDE.md to AGENTS.md with "Claude" replaced by "Codex" (which also turns `.claude/skills` into a path that does not exist), the skills to `.agents/skills`, the hooks to `.codex/hooks.json`, and imports Claude Code session transcripts as Codex threads (42 so far across the owner's projects, 3 from this one). The three paths are in `.gitignore` now. Turning the sync off is the owner's setting to change.

## 2026-11-25 (evening): the Omnipulse readers run three at a time

Owner: "For priorities do them one at a time in the order you prefer." After the pulse window, the readers.

The loop body moved from the workflow file to `scripts/pilot_read_one.sh` with its steps and order kept (a test pins the order), and `scripts/pilot_read.py` runs three of them at once and stops handing out documents after 75 minutes. The reader prompt and the model strings are untouched. Changed in how a reader runs: read-only tools, no MCP or skills, the pilot-data checkout as its folder (no CLAUDE.md, no project hooks), its own temp folder, and one lock around every git command and every write to a tracked file.

Dry run on a ci branch, three notes that already had cards: 9.1 minutes wall, 6.0, 8.7 and 9.0 minutes each, 41, 27 and 73 cards with every anchor matched and nothing dropped, against 51, 21 and 53 on record. So a read is not faster. Three at a time is the gain: 25 notes in about 70 minutes where it took over three hours.

Not done: starting a reader run when notes land (the hourly clock stays), and anything about labels. A reader no longer sees the labels of the two notes being read beside it. Watch the label count per edition.

Still to check on a live morning: an edition with `body_source: omnipulse` on a day research arrives after 5 AM ET.

## 2026-11-26: /ask ranks the league's rosters in code

Owner sent a screenshot from the football channel. BK asked "assuming every person on each team's roster is fully healthy, who currently has the best team?" and the bot answered with the three highest season point totals. A member replied "This bot can't think for itself (yet). It just spews numbers."

Cause, from the log: the question matched the `roster` topic on the word "roster", so the only prefetch was the asker's own week. The model then called `league`, `table` and `matchups` itself. None of them measures a roster, so it listed the figures it had and led with the asker. `ask_outcomes` does not see this one: the complaint was a reply to the asker, not to the bot.

Built `report/roster_strength.py`: each team's best legal lineup from its current roster, every player at his average in the games he played, in league scoring. Checked first that the scoring formula over Sleeper's weekly stats reproduces the league's own player points (2,073 player-weeks, 0 mismatches). Two choices made in code and stated in the answer's last line: a game of under 10 snaps does not count (Lamar Jackson's one-snap week 8 put him at 16.0 a game, 20.0 without it), and "out" means on IR or missed the NFL team's last game.

What the same question gets now (live harness, 3.1 s against 12.6 s): DeepFried has the best roster at full health, 153.3 points a week, 2.3 more than Vincenzo's. Then the top three with what makes each strong or thin, and "The 1 seed, Arxfic (8-3), ranks 7th at full health with 142.8."

Of the 132 football-channel questions logged since August, the ones that need a value for a player or a roster are this kind (3) and trades (4). Trades are still answered from one week's projections. A player's season average in the `projections` payload is the next step there and is not built.

Also fixed: `tests/test_chat_count.py` failed for the first 43 minutes of every New York day (its "today" rows were up to 43 minutes old). Found because the suite ran at 00:31 ET. A push in that window would have failed CI and Railway would have skipped the deploy.

Open: the model is still called for this answer and told to reply OK. Skipping the call needs a change to the phase flow in `bot.py`.

## 2026-11-26 (later): the /ask Data line names providers only

Owner, on the recent answers: "the sources section looks clean and short but the data looks too cluttered."

Counted from the logs: every price answer ended "live prices (Finnhub, Binance.US, CoinGecko, Yahoo)" whichever feed served the quote, and a stock answer ended with five kinds and eight provider names.

`discord_bot/data_footer.py` now lists who supplied the data, each name once, in first-use order. Each trace entry records the `source` of the rows in its payload (`src`), so a price is cited by the feed that served it. A payload's own `feed` text is reduced to the providers it names. The room's own sources keep their names (Sleeper league, room trade ledger, bank research notes, research database). "Sleeper league" is unchanged on purpose: the football channel's reply routing reads that text in the parent answer.

Same NVDA question in the harness, before and after:
- before: `Data: live prices (Finnhub, Binance.US, CoinGecko, Yahoo) · company background (Google) · bank research notes · company and trading data (Yahoo) · news search (Google)`
- after: `Data: Finnhub · Google search · bank research notes · Yahoo`

Left as it is: an entry with no row sources recorded falls back to "live prices" or "economic calendar".

## 2026-11-26: step 2 (Claude sets the priority) measured, recommendation is to hold

Numbers from the worker and the lane records, not estimates:
- Notes per upload day: 155 to 792. LOW is 36% to 48% of them and gets no deep analysis, only the triage call.
- Gemini triage: about 8,500 input tokens a note, 3.6M tokens on a 423-note day, about $1 a research day.
- The Claude lane on 11-25: 163 notes, 4.46M input and 0.66M output tokens on Sonnet (median 18,254 in, 3,644 out a note).
- The lane's `priority` field is Gemini's, passed through. Claude has never been asked for one.

So moving triage to Claude saves about $15 to $20 a month, adds 40% to 50% to what the lane reads (Claude would have to read the LOW notes, whose text the worker does not publish today), and makes a GitHub workflow the thing that decides whether a note is HIGH before the readers can see it. Gemini triage would have to stay as the fallback for a lane outage. The expensive Gemini job, deep analysis at about $31 a month, already moved when the lane was fixed.

Not built. If triage quality is the question and not cost, the cheap test is a shadow priority written by the lane on notes it already reads, compared with Gemini's. That changes the production analysis prompt, so it is the owner's call.

## 2026-11-26 (later still): a quote on the day of a stock split

2026-11-20, pre-market: "SNDK $87.88 pre-market, -88.4% from the last close." $755.16 was the close before an 8-for-1 split. The move was about -7%.

A split takes effect before the open and the feeds keep the unsplit price as the previous close for hours. Yahoo's daily history is restated by then: its 11-19 close for SNDK reads 94.395, which is 755.16 divided by 8 (checked 2026-11-26).

`report/market_data.py`: when a stock's price is under 60% or over 160% of the feed's previous close, the price tool reads the last daily close before today from Yahoo's history. If the feed's previous close is off from it by a split-sized factor, and the move is ordinary on the restated close, the quote's previous close and its moves are rewritten on it and the posted line ends "The last close is restated for the 8-for-1 split." A real crash is left alone: the history agrees with the feed.

Not touched: the snapshot's own price and share count, which were also unsplit that morning (price 755.16, 142M shares against a 1.12B float).

## 2026-11-27: where the Gemini money goes, measured

Owner: "I'm still getting charged for Gemini a lot."

From the worker's ledger (`gemini_calls`, list prices, cached tokens priced as full input so slightly high), 30 days to 11-27: **$65.86**.

| feature | 30 days | note |
|---|---|---|
| deep analysis of notes | $28.98 | stopped on 11-26, see below |
| triage of notes | $18.28 | 7,537 calls for 7,180 notes, about 9,300 input tokens each |
| profile refresh | $7.88 | about 18 members a night, already skips members with nothing new |
| /ask | $5.43 | |
| screenshot and chat OCR | $2.95 | |
| trade classifier, member batch, race tags | $2.03 | |
| backup pulse and the rest | $0.31 | |

**Why the bill has not dropped yet.** HIGH and MEDIUM notes were handed to the Claude lane on 10-12 and 10-27, but until the fix of 11-23 the lane loaded almost none of them and Gemini wrote the analysis anyway. Stored analyses by who wrote them: 11-10 to 11-21, Gemini 1,841 and Claude 84. On 11-25, Gemini 108 and Claude 163 (the after-pulse window bug, fixed that day). On 11-26, Gemini 8 and Claude 106. So the $29 line ended two days ago and a research day now costs about $1 to $2 of Gemini in total where it cost $3.50 to $8.

**Forward estimate: about $38 a month** (triage 18, profiles 8, /ask 5.5, OCR and trade reading 5, a little residual deep analysis).

**Tested and rejected: sending triage less of each note.** Triage reads the first 32,000 characters. 180 notes from 11-25 and 11-26 (60 per priority) were downloaded again and triaged four ways on the worker with the production prompt (cost $1.12, not in the ledger):

| input | tokens a note | same priority as today | analysed today, would be skipped | HIGH moved to MEDIUM |
|---|---|---|---|---|
| 32K characters again (noise) | 8,596 | 177 of 179 | 0 | 1 |
| first 16K | 6,535 (-24%) | 163 | 4 | 6 |
| first 8K plus four 2K samples | 6,395 (-26%) | 165 | 6 | 6 |
| first 10K | 5,300 (-38%) | 152 | 8 | 4 |

Triage is stable (99% on a re-run) and the long input is doing work: cutting it to save about $4.50 a month loses 2% to 3% of the notes that are analysed today. Not done.

**What is left, all the owner's call:** move triage to Claude (takes the $18, costs Claude allowance, the step measured on 11-26), run the profile refresh less often, or leave it at about $38. The AI Studio bill itself was not read: the page needs the owner's Google sign-in. If it shows much more than the ledger's $56 for 11-01 to 11-26, something outside the bot is using the key.

## 2026-11-27 (later): a trade is measured, not judged from one week

2026-11-11, football channel: "should I trade bowers for both Derrick Henry and LaPorta, given the current state of my running backs?" Answer: "Take it immediately", from that week's projections, with one of the asker's backs on a bye. The trade happened. On season averages it cost the asker 1.7 points a week.

Same cause as the roster question of 11-25: a judgment asked, no measure in any payload. `report/roster_strength.py :: trade` takes the roster measure twice, each side's best lineup before the trade and after it. The `trade` topic of `lookup_fantasy_league` reads the players from the asker's words and the sides from the rosters. `league_lines.trade_lines` posts the lines as the whole reply.

Live harness, a league member asking "should I trade Chase for Jefferson" (2.75 s):

> → On season averages the trade costs **Abe** **5.2** points a week and helps **DeepFried** by 5.2.
> → **Abe** sends Chase and gets Jefferson: best lineup **148.3** to **143.1** points a week (-5.2). Into the lineup: Jefferson (15.0). Out of it: Chase (20.2).
> → **DeepFried** sends Jefferson and gets Chase: best lineup **153.3** to **158.5** points a week (+5.2). Into the lineup: Chase (20.2). Out of it: Jefferson (15.0).
> → Season averages: Chase **20.2** (WR3 of 63 rostered, 10 games), Jefferson **15.0** (WR18 of 63, 8 games).

"what would be a fair trade for Gibbs?" gets his average and rank, what his team's lineup loses without him (17.4 a week), and "a return is even when it puts about 17.4 points a week back into that lineup". "should I accept this trade" with no player named gets "Who's in the trade? Name the players."

Also fixed on the way: the shared name resolver matched a surname only when it was the last word of the name, so "Walker" (Kenneth Walker III) and every Jr. were found by full name with the suffix and nothing else. It now drops the suffix, reads a possessive, and reads names typed without their marks.

Replay over the 963 logged questions: 3 routes change, the three trade questions of 11-11.

Known gaps: a trade shown only in a Sleeper screenshot is not read by code (the model is told to call the tool with the names, and then words the answer itself). The measure is season averages at full health: it does not know a player is hurt now, and it values a position only through the two lineups.

## 2026-11-27 (night): triage and Gemini's prompt cache, tested and rejected

Gemini bills a cached prompt opening at a fraction of the input price. Since 11-10 the cache hit on 94% of deep-analysis calls (about 6,400 tokens a hit) and on 4% of triage calls (159 of 4,219, about 2,000 tokens a hit). The triage system prompt is about 2,040 tokens, and the user prompt puts the note's file name right after it.

Idea: put the fixed lines of the user prompt ahead of the file name so the first cached block is the same on every call. Tested on the worker with the production system prompt, same 32,000 characters, notes from 11-25 and 11-26 downloaded again:

| run | notes | cache hits | same priority as stored |
|---|---|---|---|
| first run of the reordered prompt | 89 | 3 (3%) | 81 (91%) |
| second run, 89 of its notes repeated from the first | 119 | 75 (63%, the repeated notes, whole prompts) | 110 (92%) |

Two results. A shared opening of one block (about 2,000 tokens) is not served from the cache: hits come in blocks of about 2,030 tokens and nearly all are two blocks or more, so triage's fixed text is too short to be cached wherever it sits. And moving one hint line from the end of the prompt to the start changed the priority of 8% to 9% of notes, against 1% on a plain re-run. The prompt was put back as it was. Nothing shipped.

The only way to get triage cached is 2,000 more tokens of fixed text in front, which is padding or new examples that would change what triage decides. Not done.

Also checked: skipping triage for sources that are always LOW. Over 30 days and 7,180 notes, the folders that are 95% LOW or more with at least 30 notes hold 0.7% of the notes (one folder), and 90% or more hold 2.7%. Nothing to save.

Total spent on the three triage tests: about $1.50, on a bare client, so not in the ledger.

Claude allowance on 2026-11-28 06:00 UTC, 2.4 days into the week: 22% of all models and 20% of Fable, the second being these sessions. The lane and the readers at full load are a small share of the week so far, which is the first read of what moving triage to Claude would cost in allowance. One research day (11-26, 106 lane notes) is in that week.

## 2026-11-28: triage measured on Claude, then built behind a switch

Owner: "Yep triage to Claude." Gemini's triage is about $18 of the $38 a month still spent on Gemini.

**The measurement.** 359 notes of 11-16 to 11-26 drawn at random from the 2,921 processed (166 LOW, 98 MEDIUM, 95 HIGH by Gemini). Each was downloaded again on the worker, read-only, and its first 32,000 characters bundled with Gemini's stored answer. On a GitHub runner the production triage prompt went through the Claude CLI the way the lane calls it (no tools, no project context): every note once on Sonnet 5.5 and once on Haiku 5.5, and 120 of them a second time on each. 958 calls, 6 at a time, 596 seconds, no error.

| | same priority as Gemini | notes analysed (Gemini 193) | HIGH (Gemini 95) | another label on a second run |
|---|---|---|---|---|
| Sonnet 5.5 | 300 of 359 (84%) | 192 | 95 | 6 of 120 (5%) |
| Haiku 5.5 | 282 of 359 (79%) | 161 | 79 | 13 of 120 (11%) |
| Gemini (11-27 test) | | | | 2 of 179 (1%) |

Sonnet and Gemini disagreed on 59 notes. Two blind reviewers (Opus, five packets each, no labels shown, 16 notes all three systems agreed on mixed in as controls) labelled them from the triage rulebook and the same text. The reviewers agreed with each other on 68 of 75 and gave the controls' label on 14 and 16 of 16.

| where both reviewers agree (54 of 59) | Sonnet right | Gemini right | neither |
|---|---|---|---|
| all | 29 | 20 | 5 |
| Gemini analyses, Sonnet skips (19) | 17 | 1 | 1 |
| Gemini skips, Sonnet analyses (17) | 1 | 15 | 1 |
| Gemini HIGH, Sonnet MEDIUM (10) | 7 | 0 | 3 |
| Gemini MEDIUM, Sonnet HIGH (8) | 4 | 4 | 0 |

Each sends about as many LOW notes to analysis as the other (Gemini FX and regional dailies, Sonnet a different set). Over the sample: Gemini wrong on about 34 of 354 (9.6%), Sonnet on about 25 (7.1%). HIGH given wrongly: Gemini 11, Sonnet 5. HIGH missed: Gemini 4, Sonnet 0. Analysable notes skipped: 2 each. The reviewers are Claude models, which could favour Sonnet. They sided with Gemini on 15 of the 17 notes Sonnet promoted, so they were not simply agreeing with it.

Haiku is out: it changes its own label on one note in nine and analyses 17% fewer notes. Its labels on the 41 notes where it alone disagreed were not reviewed.

Cost in Claude allowance: a triage call is about 13,800 input tokens on Sonnet and 230 out, 3.5 seconds. The weekly all-models meter went from 22% to 25% across the test, this session included, so the 720 uncached calls were about one point. A month of triage is about 7,500 notes.

One side finding: Sonnet names the publication of the Dropbox folder as the source (ZeroHedge, The Market Ear) where Gemini named the bank the article relays, on 12 of 359 notes. The source agreed on 333.

**What was built** (commit "Claude lane: triage can be the lane's too", `TRIAGE_BACKEND`, default `gemini`). The worker hands a note to the lane before any Gemini call, as one file. The lane's run triages it, writes the triage, copies a HIGH note for the Omnipulse readers and analyses HIGH and MEDIUM as before. The worker finishes a LOW note when its triage arrives. Every fallback is Gemini's, as before. CLAUDE.md has the flow in the `github_bridge/claude_lane.py` row.

Not built: a passive week of Claude labelling beside Gemini in production. The replay on stored notes answers the quality question with blind review, which a passive week would not, and the plumbing a shadow would exercise is not the plumbing of the switch.

Rehearsal on a runner from the side branch (`dry_run_triage=8`, nothing committed): 8 recent HIGH notes staged as untriaged, all triaged HIGH in 4 to 5 seconds each, all analysed, 80 seconds in all, 8 copies written for the readers in the scratch folder.

The test bundle (the first 32,000 characters of 359 notes, 166 of them LOW notes whose text is not otherwise published) sat on `pilot-data` for about ten minutes as one gzip file and was removed. It remains in that branch's history.

What changes for the pulse when the switch is on: which notes are HIGH (about one in six HIGH or MEDIUM labels moves, in both directions, with fewer wrong HIGHs), a HIGH note reaches the readers' folder a few minutes later (after the run's triage, not at hand-off), and reposts are filed under the publication.


**Switched on, 2026-11-28 12:18 UTC (owner: "Go").** `TRIAGE_BACKEND=claude_lane` set on the worker with `railway variable set`. The redeploy succeeded, `/healthz` answers 200, the worker's settings read `triage_backend = claude_lane` and the boot log has no error. Nothing was queued at the switch: the last note arrived 2026-11-26 22:08 UTC, before the holiday. The worker's hand-off before triage and its reading of triage records have run only in tests and in the runner rehearsal, so the first upload is the live test. What to read after it is in CLAUDE.md under Next Steps. To revert: set the variable to `gemini`. Notes already handed over still finish through the lane or its Gemini fallback.

## 2026-11-29: audit run 14, then step 0 of the evidence ledger

Audit run 14 (2026-11-20 00:14Z to 11-29 08:34Z): 56 asks, 45 profiles, 1 print, 5 calendar sheets. 21 of the 23 /ask findings were sentences the model worded. Every fantasy fact was right, because the table and the roster measure are computed and posted by code. The grounding retry replaced a correct draft three times. The outcome measure read 0 answers that did not land for the third audit in a row while 5 had. Report and owner decision in the session, not in this file (it quotes members).

Owner, the same day, after a brainstorm on the harness: "do what you recommend", that is, the evidence ledger. The model never types a fact: code lays the facts out with their sources, the model picks among them and adds judgment, code posts the picked lines and checks the judgment sentences. Built in steps, each measured before the next.

**Step 0, the measure** (`discord_bot/answer_trace.py`). Every posted answer is traced: figures, denials and quotes in the lines the model wrote, against what the turn saw, on the ask log Trace line. The full turn goes to `/data/ask-ledger/` on the worker for replay (45 days, not published). The scoreboard reports the share of answers with a fact that has no source. Known limits: a fact worded from a source but wrong in meaning (an article figure called a desk's, a quote about something else) passes, and a figure read from chat counts as sourced, as in the live guard.

**A1 and A2, the same day.** An unbacked denial on a factual web question now forces the search, and a denial that is still the whole answer afterwards is replaced by a fixed line (replay: 4 of 715 factual answers since 09-01 would search). What the room said about a stock is read from the chat log: a structured call picks the messages that state a view and code posts them as written. The first live run showed the answering model ignoring a pick instruction, which is why the pick is its own call. The second run posted six real messages but missed the views under a chart command, which now opens a conversation.

**Profiles on Claude** (owner: "member profile refresh should go onto Claude as well"). The owner asked about taking the whole repository private. Measured: 1,171 Actions minutes in the last 7 days against a 2,000-minute monthly allowance for private repositories, and the dashboard's pulse page reads this repository's files by raw URL. Owner picked a private repository for member data instead. The measurement tooling is built and the first bundle (20 members) is in the private repository, waiting for the runner's token.


**Profiles on Claude: measured, then built behind a switch.** The runner wrote all 20 bundled members (1.2M input tokens, median 34 s a profile). Through the nightly checks Claude's profiles failed the hard lint 2 times against Gemini's 17 and carried 23 unverified quotes against 54. A blind read of 10 members, two reviewers each, counted 60 errors in Claude's profiles against 135 in Gemini's, and picked Claude's as more faithful 18 times in 20. The reviewers are Claude models, the reviewers' copy cut four members' messages at 60,000 characters, and the test was cold start, not the nightly incremental mode. The nightly path is built behind `PROFILE_BACKEND` (default `gemini`): prompts go to the private repository, the workflow writes them, the worker waits up to 40 minutes, and Gemini writes any member without a draft. The switch is the owner's call.

**Profiles: Claude writes them, and bullets are the member's words.** `PROFILE_BACKEND=claude_lane` was set at 15:29 UTC (owner: switch it on). A rehearsal of the nightly path on the one member due that afternoon came back in 33 s, no lint failure, 14 quotes traced and 1 not. The owner's pick of 11-20 was then built: a kept Voice, takes or Recent personal life bullet is the member's own message and a tag written by code (the day, and what it answered word for word). On three stored profiles the writer's bracketed readings had a joke obituary about another member read as the member's habit, a relative who does not appear in the member's messages, and a brother framed as a scapegoat. The new format dropped no bullet the old checks kept. Owner approved the samples, and `PROFILE_QUOTE_TAGS=true` was set on the worker the same day. Tonight's refresh is the first of both; its sweep converts every stored profile.

## 2026-12-01

**Audit run 15, and screenshots of held positions stop counting as exits.** The first two Claude profile nights kept every draft (13 of 13, 21 of 21) and every one of 459 quote tags names the right person. The worst finding: "what ACCH positions do people have" was answered "zero unclosed positions, everyone posted exits" while three members held 922,500 shares between them. All eight stored ACCH closes were broker position screens posted to show the gain. The screenshot prompt reads a gain card with no caption as a close, and replaying the stored rows found that 259 of 624 screenshot closes and trims since 10-17 rested on that alone. The rule now in code (`analyst_log/exit_evidence.py`): a screenshot exit stands only when the poster's words or the screen show one, otherwise it is a mark. Before wiring it the rule was replayed over the stored rows and every captioned flip (181) was read by hand; two rounds of fixes took in the misses ("I’m out" with a curly apostrophe, "Took 1/2", "Half off", "Sl hit", order-history sells, "Closed on") and the false keeps ("Date sold" on a short, a reply parent that was the buy). The owner picked how the record counts a position last shown at a gain with no exit: its own figure, in no win rate. 30-day replay: room 227W/11L to 77W/4L, BK 72W/1L to 18W/1L. The startup expiry sweep converts the stored rows on deploy.

**Calendar: a Nasdaq-only name needs Yahoo to agree, and an audit finding withdrawn.** The run-15 report said CrowdStrike was wrongly left off the 12-01 sheet. It was not: CrowdStrike moved its third-quarter report to 11-23 and announced the Zscaler deal with it (SEC exhibit dated 2026-11-23). Nasdaq and Yahoo carried the new date and Finnhub the old Dec 1, so dropping it was right, and the morning pulse's "CrowdStrike reports Tuesday" came from stale research. The first search summary had quoted the original Dec 1 announcement. BHP stands: added from Nasdaq alone on 11-24 and 12-01. Such a name is now added only when Yahoo's report dates include the date or Yahoo does not answer. After the trade-log deploy the startup sweep converted 276 stored screenshot exits to marks, and the live harness now answers the ACCH question with all three holders still in.

**/ask: an attached PDF is sent as its text, and "who is in the top 5" in the fantasy channel gets the league table.** Three answers to a member's attached PDF failed on 11-30 with Gemini's 400 for a PDF part beside code execution. `_attachment_parts` in bot.py now sends a PDF as its text (40,000 characters at most), or as images of its first four pages when it has no text layer. The crowding pattern's "who's in TICKER" read "the" in "who is in the top 5" as a ticker. Replayed over 1,035 logged questions: two routes change, both that question, both now the league table.

**Profiles: the Personality and style section is written by code.** Owner: "Profiles not accurate is unacceptable". The bullets were already the member's own words with a code tag and the trade lines came from the log, so the one part a model still wrote freely was the paragraph at the top, and that is where the audits kept finding claims no message supports. Owner picked a code-built summary over cited sentences or dropping it: counts over 30 days (messages and channels, time of day, the trade record, tickers traded and named, who they talk to most), no adjectives. A dry run over all 61 stored profiles changed no other section. The first version had a bug that the existing sweep test caught: a profile that started with another section's heading lost that section's bullets.

## 2026-12-01 morning: rank points on the record, pulse gate enforced

Trader rank points now come from the trade record's wins (db.trade_tally): a close at a gain, +2 in the last 7 days, +1 older. The old pairing also scored winning trims, gainless closes in gain-loss-porn and broker screens of positions still held. Owner picked "scores nothing" for a position shown at a gain with no exit. Measured on live data before the switch: the top-ranked caller goes from #1 to about #6 at the next refresh and 41 of 46 ranked members barely move.

PULSE_GATE_MODE=enforce on the worker (owner). Record mode from 11-23 gated four pulses (light, classic, Omnipulse, light) and all passed, with no failure marker. The backup pulse is posted by the worker and never passes through pending/, so enforce cannot block it.

## 2026-12-01 evening: the market's direction on a coin or fund news question

Audit run 15 A4: "how does this affect fartcoin" under a post about US strikes on Iran got "risk assets are bleeding across the board" while the S&P 500 was up 0.8% and the Nasdaq-100 1.4%. The turn priced the coin (as $0.00, a dead Binance.US pair) and nothing else. Measured first: of 1,035 logged answers since 09-01, 4 sentences claim the market's present direction, 3 with no index quote in the turn, and this was the one false one. A news route with no stock and a market word now fetches the index quotes, code posts them as one line above the answer, and phase 9 cuts a sentence the two indices contradict. The quotes alone did not stop it: in three harness runs with them in the turn, the model wrote the same claim three ways ("bleeding", "drag risk assets down", "risk-off flight"), so the posted line is the fix and the cut is the backstop. The fourth run, with the line, opened with the market up and framed the rest as conditions.

## 2026-12-02: the pulse routine runs commands, and code writes to the branch

Owner got two "daily-qc failed" emails and asked what we are really trying to solve. No routine pulse was published on 12-01 (the 10:45 ET backup covered it). The run log shows the pulse passed every gate at 14:09 UTC and was then never pushed: the instructions name GitHub tools the sessions stopped carrying on 11-30, the model wrote a script around gh api, and the session's permission check refused it. On 11-30 the same gap was papered over by the model running git push itself, and it did so again on 12-02.

The cause is wider than the push: the model runs the pipeline from a 2,350-line file and does the mechanical parts differently each morning (scripts cut out of the markdown by line number or by a home-made extractor, progress events refused on every step, a QC step that could not run as written). Measured from the archive, 09-01 to 12-01, 64 market days: routine pulse posted on 60 (backup on 12-01, no pulse on 09-15, 09-16 and 10-14 before the backup existed), driver trail on 55 of the 60, QC review on 42, step log on 9, every artifact on 8. Median post 29 minutes after the 14:00 UTC fire.

Built (owner: yes to the structural version): scripts/pulse_push.py (git plumbing, depth-1 fetch, source bytes, retry when the bridge commits first), pulse_driver.py publish / commit qc|skip|fail / progress / start / step, the eight embedded scripts moved to scripts/pulse_steps/ (bodies as written, minus token reads and web-API calls. The QC step reads the previous pulse through git), the routine file cut to 663 lines, bootstrap and OPERATIONS.md updated. Second cause fixed in the worker: the pre-pulse dump looked back 96 hours for notes and skipped when that was empty, so on 12-01 the routine read Monday's prices. It now widens to 7 then 14 days.

Not done: sub-agent prompt assembly is still the model's (next candidate), and the runner option (code calls Claude for the four judgment steps) is undecided. Four pilot-analysis runs also failed on 12-01 on "dailyspark" notes whose reply had no analysis JSON. Gemini took those notes after the timeout. Not looked at yet.

Known limit: a light day still writes _LEANS from research that can be a week old (the 11-30 QC review flagged it). The wider look-back makes older notes possible on such a morning. Owner's call whether a light day should carry desk calls at all.

## 2026-12-02 later: who holds a stock, read from positions

Audit run 15 A2, next in the owner's order. "what ACCH positions do people have" had been answered "zero unclosed positions" on 11-30 while three members held it. The screenshot fix of 12-01 made the data right. This makes the reading right: analyst_log/holdings.py reads the log as positions per trader (the tally's reading), db.get_room_positions takes its holders from it, and a question about who holds one symbol is posted by code with no model call (discord_bot/holdings_question.py). On the live log the answer lists the three holders with their entry dates and prices and the last gain each showed, and no exits.

Measured: 1 of 1,028 logged questions is this exact question, so the direct answer is narrow. The wider effect is the room tool: over 14 days it called 97 member-and-ticker pairs held, and 27 of those were options that had expired or contracts that were closed. 78 under the position reading.

Not built: a price beside each holder, and the whole-room listing as code-posted lines.

## 2026-12-03: the embedding limit, and the first scheduled pulse on commands

The owner raised "embedding quota". The worker's log has it: at 11:14 UTC the first context build of the day failed with 429 RESOURCE_EXHAUSTED on `gemini-embedding`, limit 5,000 embed requests a minute (tier 2, per project per model). The build was cold (the batch process had been up 496 minutes but had skipped every build since the last deploy because nothing was new, and the 96-hour look-back only starts in the morning). It sent 707 tags and then 4,291 mentions in chunks of 100. Chunk 43 of 46 is the one that takes the count from 4,907 to 5,007, and it failed in both runs, so the limit counts strings, not calls. The retries waited 1.5 and 3 seconds while the reply said 5.4. The job failed, the 4,200 vectors fetched were dropped because the cache was written only after the whole call, and 11 seconds later the process recycled itself at 726 MB. The 11:30 build was cold again, hit the same chunk, and passed on its third attempt by a few seconds. Builds from 11:45 on reused the result. Today's pulse was not affected.

It was two strings under the limit. A corpus slightly larger fails every cold build, each one starting from zero.

Fixed in `report/theme_clusterer.py`: the sender counts the strings sent in the last minute and waits before a chunk that would pass 2,400 (the bot process and the batch process share the limit and each keeps its own count, so a cold build of 5,000 strings takes about two minutes); a refused chunk waits at least what the reply asks and, over five attempts, longer than the minute the limit counts; each chunk is cached when it arrives. `synthesize_daily_pulse` runs the theme classification in a thread, because for the backup pulse it runs on the bot's event loop and the calls block.

Not done: a failed context build still only writes a log line. Nothing pages. The embedding calls are also not in the spend ledger (the clusterer builds a bare client).

The first scheduled pulse on the new commands posted at 14:08 UTC (routine commit "pulse 2026-12-03T14-04-43Z + artifacts" at 14:07, QC review committed at 14:10).

## 2026-12-04: the nightly profile run failed reading its own bundle

The 02:00 UTC `profile-lane` run failed 14 seconds in with a JSON error on the bundle the worker had just pushed. The bundle is one JSON row per line, written with `ensure_ascii=False` and read with `str.splitlines()`, which also ends a line at U+2028, U+2029 and U+0085. Nine U+2028 in members' messages cut the 19 rows into 28 pieces. The run wrote no results file, the push step had nothing to commit, and the refresh was set to wait out its 40 minutes and then write every profile with Gemini.

Fixed in `scripts/profile_lane.py`: a row is written with those three characters escaped and rows are split on the newline alone, so either side reads a file the other wrote before the change. A bundle that cannot be read leaves an empty results file, so the refresh falls to Gemini at the next poll.

Tonight's run was rescued before the deadline: the fix went to the test branch `ci/profile-lane-rows` (no deploy), the workflow was run from it on the same bundle at 02:15 UTC, and it wrote 19 of 19 in under two minutes. The worker's refresh read them (`claude_drafts_received` 19, `claude_drafts_kept` 19) and finished at 02:20. Two members kept their previous profile: a hard lint failure on one room-reaction line each, still failing after the retry.

Seen in the same log, not changed: the nightly guard sweep prints the code-written count lines of the Personality section as dropped ("not in their messages") and the section is then written again from the counts. All 61 stored profiles carry the lines afterwards, so the effect is log noise and an inflated `dropped` count in the sweep's summary.

## 2026-12-08: audit run 16, two stopgaps, and the direction for /ask

Audit run 16 covered 12-01 03:52 UTC to 12-08 16:29 UTC: 101 answers, 33 profiles, the 12-04 jobs print and five calendar sheets. The print (every figure matches the BLS API, posted 8:30:44 ET), the calendar (every Nasdaq name of $5B and up present on the four sheets checked) and profile attribution (553 quote tags, none on the wrong member) are clean. /ask is not: seven answers gave a false fact or no answer to a direct question, and the seeded figure sample found a wrong or mislabelled figure in 12 of 30 answers (8 of 30 in each of the two samples before). Half of those 12 come from stored or feed data posted as fact: a desk note stored as "PT cut from $1,625" with no new target and worded as "cut to $1,625", a consensus of zero, a projected report date posted as set.

Sorted by cause, the rows fall into four mechanisms: the question is misread by regex rules tested in a fixed order, code posts lines chosen by the ticker and not by what was asked, the model is the source of a fact (memory, the web, its own arithmetic or SQL), and stored or feed data is posted with no check. Two rows were regressions from fixes of 12-01 (the rule that keeps a tool-built draft cut the one line that answered the question, and the market line appeared above a question about a stock split). Every area where code owns the facts has stopped producing findings: the print alerts, the league table, the trade record, profile attribution, calendar names. The owner's decision is in CLAUDE.md under Owner decisions: finish the evidence-ledger plan ahead of individual rows.

Measured good news: the pulse routine on commands posted on 5 of 5 market days with every artifact and a passing gate (8 of 60 before); 130 of 133 profile drafts were Claude's; no workflow failed after the 12-04 fix. Dropbox delivered nothing from 12-01 18:00 UTC to 12-08 15:00 UTC, so four pulses in a row were light.

Two stopgaps shipped the same day. In the football channel two questions had been answered about a stock (PPG Industries for points per game, Bank of New York Mellon for a manager's playoff odds): the router tests its stock shapes before the channel rule, and a member mention was read as a ticker. A mention is now dropped before symbols are read, and a stock or news route asked in that channel with a league word and no cashtag or market word becomes a league question. The leaderboard gate now also opens when the slur itself sits beside a board or counting word. Replay over 1,136 logged questions: 2 routes change, both for the better. The code review found three faults in the first draft of the patch (a mention pattern that could swallow a ticker, a ledger rule that would have caught league trades, a gate rule loose enough to reopen the 10-01 defect); all three were fixed before the push.

## 2026-12-08, later: the structured reading starts in shadow

First step of the direction recorded above. `discord_bot/ask_request.py` reads a question in one structured model call: is it a request, its domain, its tickers and members, and which facts it asks for from a closed list. The channel, the members named and the replied-to answer's stocks go in as inputs. From this deploy every /ask turn records the reading on its ledger record and nothing reads it.

Measured the same day over the 1,140 logged questions (`scripts/ask_request_probe.py` on the worker): no failed call, 0.72 s median. In the football channel 146 of 150 questions read as league questions, against 118 by the rules, and the 4 left out are not league questions. On this audit's failures the reading names the fact that was asked: a stake's value for the Thiel question, valuation for both tickers of the forward P/E question and for Tesla in the follow-up, the analysts' view for the price target, option flow for call premium, trading rules for overnight shorting, linked content for the link, league points and playoff odds for the two questions answered about stocks. A second reading of 228 questions kept the domain 90% of the time and the first fact 89%, so one question in ten is read differently on a repeat: that is the number to bring down, or to absorb by mapping near facts to one data plan, before the reading decides anything.

Also fixed: the lane's analysis run gives up at once on a note whose analysis has no insights (the "dailyspark" notes that turned runs red on 12-01 and today).
Blind judgment of the reading (150 of the 1,140 drawn with seed 20261208, two independent reviewers who saw the message, its reply parent and the reading, field by field). Right by both reviewers: the request flag 147, the domain 137, the tickers 143, the first asked fact 129, all four 116. The reviewers disagreed on 0, 1, 2 and 3 items. First questions: all four right on 63 of 73, the asked fact on 66. Replies: all four right on 53 of 77, the asked fact on 63, and the probe gave replies no stored record of the answer they follow. Football channel: 16 of 17. The mistakes, in the reviewers' words: a fact from a neighbouring family (the time of an economic release read as an earnings time, a live yield as a release result), a follow-up that leans on the earlier answer ("be more specific"), "which companies report" filed under stock where the definition says market, a member question read as a stock question (a nickname as a ticker, "AMC" for after the close), and a request flag that disagrees with the fact on reactions and corrections. So the reading is right on about nine first questions in ten and weaker on replies. It is good enough to record and compare, and not yet good enough to decide a reply on its own.

## 2026-12-08, night: the reading chooses the league plan

Second step of the direction recorded above, for the league. Before it, the first live FOMC projections alert was rehearsed with `scripts/print_sample_run.py` on the September statement: the parser's medians (4.1, 4.1, 3.9, 3.6, longer run 3.2, against June's 3.8, 3.6, 3.4, 3.1) match the Fed's table and the alert renders its projection lines. Nothing was posted.

Comparing the patterns' league topic with the reading's first fact over the logged football-channel questions: they differed on about half. The patterns found no topic for "how many points do i have", "what's my score", "who are my starters" and "who has Parker Washington", and read "where does my team rank" as projections. So in that channel the reading now names the fact, code maps it to the data plan and to the lines it posts (`ask_router.apply_league_reading`, `league_lines.FACT_VIEW`). Three league facts were split or added first (roster against strength, lineup against moves, other sports), and the reading was measured again over all 1,144 questions.

The replay caught four things before any of it ran live. The reading called "how knowledgeable are you at fantasy football" roster strength, a plan that posts the roster ranking as the whole reply, so the whole-reply plans also need the wording to agree. A reading that put the NFL first and a league fact second posted playoff odds under an injury question, so only the first fact decides. A question about another manager's game lost the every-game payload. And the review found that in the playoffs the last result line would have posted week 14 as the latest game, since the table holds regular-season weeks only.

Not done here, in the order I would take them: a code-posted live score for a week in progress, which needs a game clock the Sleeper schedule does not carry (run 16 F2: a player mid-game keeps most of his projection whatever time is left); the room domain (member records and positions); the dated list of facts that change (the Fed's direction, 23/5 trading hours).
Also that night: `discord_bot/dated_facts.py`, the first entry of the dated list of facts that change. A question about the Fed or its rate now carries the Fed's last decision, its last change and the next decision day, read from the bot's own FOMC record. On the worker the block read: held at 3.75% to 4.00% on Oct 28, last change a hike on Sep 16, next decision Dec 9. The harness answer to "is the fed cutting or hiking tomorrow and what is priced in" gave a quarter-point hike to 4.00% to 4.25%, every figure sourced. Check after the Dec 9 statement that the block's last decision is that day's.

## 2026-12-09, early: the room outcome measure

The owner asked what we are really solving. The scoreboard for 11-09 to 12-08 read 13 of 328 answers that did not land (4.0%) and 5 of 125 traced answers with a fact that has no source, and the 4% is from a measure known to undercount (2 against a hand count of 12 on audit run 16's window). So there was no finish line. He approved measuring first.

`discord_bot/room_outcome.py` reads the channel's next 15 minutes after each stored answer and returns a verdict from a closed list. Three versions were run over the same 328 answers on a copy of the app on the worker (read-only, bare client). Version 1 flagged 64, and my own read put 34 of them as real: the false alarms were further questions counted as the question asked again, and one complaint credited to two answers when the asker had asked twice in a minute. Version 2 shows the model where the bot posted a later answer and says a question that asks for something new is not a re-ask. Version 3 counts a contrary fact stated with no word like wrong.

Two blind reviewers then labelled 123 answers (67 flagged by any version, 56 drawn at random from the rest, seed 20261209) and agreed on 120. Did not land: 39. Version 3 against them, caught of 39 and false alarms of 81: Flash-Lite at low thinking 27 and 10, medium 29 and 7, high 31 and 6, `gemini-3.8-flash` at medium 33 and 2. Version 1 caught 37 with 26 false alarms. A second reading changed landed-or-not on 2 of 61 for the 3.8 model. The six it missed are all on the same line (a follow-up that shows something was left out, another member asking for a simpler version). The judge is the 3.8 model: the measure is about 11 calls a day and a false row costs a read by the owner.

Baseline: 41 of 328 flagged (12.5%), 37 of them inside the reviewed sample, and near 43 by the reviewers' labels with the random draw scaled up. By shape: a view on one stock 7 of 18, a news question 5 of 21, the league 6 of 47, and 14 of the 191 answers with no stored shape (the catch-all, banter and everything before 11-02). The first nightly run backfills 31 days into `ask_outcome_reads`.

## 2026-12-09, midday: RUTW and VIX in the trade log

`strike_check._INDEX` mapped six index roots to Yahoo's index symbols, and the trade gate accepts eleven. A root not in the map was looked up under its own name, which Yahoo does not list, so it came back with no price: its strikes were never checked and its expiries never got a close. In the log that was RUTW (12 rows, 4 expired with no exit posted) and VIX (5 rows, 1). RUTW, MRUT, VIX, VIXW and DJX are mapped now, and a test fails when the gate accepts a root the pricing does not know.

VIX needed two rules of its own. Its calls are bought several times above the index, so the ordinary band (0.4x to 2.5x) would have rejected real trades: it gets 0.25x to 8x and is never moved to another index. And it settles at the open of a Wednesday, not at a close: the expiry sweep stores that morning's open, only when the strike is 15% or more away from it. The one expired VIX row in the log has a Monday as its expiry (its post date) and stays unknown.

Run against Yahoo's bars before the push, the four expired RUTW rows read: 2770 call of 10-08 in the money (close 2,794.13), 2730 call of 11-05 worthless by eleven cents (2,729.89), 2815 call of 11-12 worthless (2,799.06), 2840 call of 11-16 worthless (2,742.94).

Found on the way: the price cache kept a bar read before its day was over. Comparing all 205 stored closes on index and index-fund rows with Yahoo's history from 09-25 on, 11 rows from 11-24 to 12-04 differ, by 0.1% to 2%. The cache now keeps a bar for the life of the process only when its day had ended in New York when it was read. The 11 stored closes are still wrong and need a repair step in the sweep (a correction of under 15%, so a split restatement is never written over a stored close). Stock rows were not compared.

## 2026-12-09, afternoon: the finish line, and findings as replay tests

The owner set the finish line: under 8% of answers not landing over a rolling four weeks, under 20% for a view on one stock and under 8% for the league. `scripts/room_outcome_report.py` prints the three against the last 28 days first. He also set the order: replay tests, the league ranking that left a team out, stock questions, then the triage lane's fallbacks.

`tests/test_findings_replay.py` lists 66 findings (the 41 answers the room read flagged since 11-09 and audit run 16's rows, merged where they are the same miss). 14 are replayed there and 7 point at a test that already pins the fix. 5 are open with a failing test written: a field asked of two stocks fetches one, a reply naming another company keeps the first, "what is its price target" is answered with the quote, a question about three companies fetches none, and nothing knows the new trading hours. 40 have no check: 15 where the code is not built, 16 where the model was the source, 5 waiting on the owner, 4 process.

Writing the cases found three misses that were still live and one line each to fix. "give me cliff notes for this chat the last 10 hours" was not read as a recap. "full list of ah earnings" was not read as the slate (the replay over 1,136 logged questions changes 2 routes, both that question; "amc" was tried and dropped because "how were amc earnings" may be the company). And the Fed block of 12-08 did not reach the question that caused it, "what happens to market if nfp is good", which names no Fed word: a jobs or inflation print now carries it.

## 2026-12-09, afternoon: the league ranking that left a team out

Second in the owner's order. Two causes. The ranking of the week's teams was the model's, over whatever payload the route happened to fetch (the asker's own game). And a complaint under a league answer was deliberately not asked again: `_follow_up_route` routed it on its own words, so "I'm projected 90.25 right now" was a new message with no question in it.

Now code ranks every team of the week and posts the lines, and a pushback under a league answer runs the original question again with the plan it had. The live estimate still has no game clock: the lines say what the figure is and do not rank two teams closer than their mid-game players can move. A feed with a clock stays the owner's call.

Checked through the harness on a copy of the app. Week 14, nothing played yet: the lowest three at about 73.2, 99.1 and 110.5, and BK 11th lowest at 138.1. A sum of Sleeper's projections made outside the bot gave 73.4, 99.2, 110.4 and 138.0 in the same order (the bot rounds each player before adding). The first rerun of the pushback did not take the new path, and the cause was the harness: it put the quoted-member block ahead of the reply block, where the live path puts the reply block first, so a reply naming a member was not seen as a reply to the bot. The harness is fixed.

## 2026-12-09, afternoon: stock questions, the four with a failing test

Third in the owner's order. I took the stock findings that had a failing replay test first, because each was a concrete miss in code and not a question of wording: a field asked of two stocks fetched one, a reply naming another company kept the first, a price target was answered with the quote, and a question about three companies fetched none. All four now pass and are marked fixed in the registry (68 findings: 27 fixed and pinned, 1 open with a failing test, 40 with no check).

Harness on a copy of the app: "what is the forward p/E of SPCX vs TSLA" posted both stocks' quote and forward multiples. "what is NVDA price target" posted the quote, Yahoo's mean, low and high from 58 analysts, and Goldman's own target from its note of 12-08. The three-company question posted one line a company. The first run of that one also posted Micron's report date and consensus above the lines: the one-stock body had picked the first snapshot. It now stands down when a plan fetches several.

Not done in this step: the value of a dated purchase (run 16 A1), the dollar premium traded in a chain (A8), the rundown under a narrow reply (A17), and the facts-checked-on-entry rows (A21, A24, A25). The room read's baseline for a view on one stock is 7 of 18 not landing, and four of those seven are these unbuilt rows.

## 2026-12-09, afternoon: why notes still reached Gemini

Fourth in the owner's order. The two red pilot-analysis runs of 12-08 (and the four of 12-01) all end "every analysis failed this run" on the dailyspark newsletters: the analysis is well formed and has no insights. That was fixed on 12-08 after those runs and there has been no red run since, of 54 that succeeded in the last 60.

The fallbacks are something else. Counting `pdf_analyses` by model against `bridge_ingestion_state`: 12-01, 716 notes finished by the lane, 3 the lane gave up on, 309 analysed by Gemini with no lane row. 12-08, 1,055 by the lane, 3 given up, 23 with no lane row. A note with no lane row never left the worker, and `hand_off_untriaged` has two ways to say so: the pulse window, or the note could not be put on the branch. Gemini's triage calls by hour show the first on 12-01 (100 in the 14:00 hour, 205 in the 15:00 hour, the day the routine's pulse was never published and the backup posted at 15:45). The worker's log of 12-08 shows the second, 27 times, 26 of them "GitHub API 409: is at ... but expected ..." and one a 500, each followed by "not on the branch; Gemini triages", in clusters while the lane's run was committing its records.

Changed: a refused write is tried again over about 25 seconds instead of once after 1.5. Not changed: the pulse window. Its cost is one morning's notes on a day the upload lands between 13:30 UTC and the pulse, and it is what lets the pulse read them. Whether the window should close when the routine has taken its context, and not when the pulse posts, is the owner's call.


## 2026-12-09, evening: trading hours as a dated fact

The last open finding with a failing test in `tests/test_findings_replay.py` (audit run 16 A7). On 12-07 at
8:29 PM ET a member asked "After tonight can I short ?" and then "can you short overnight", and the answer gave
the hours as they were before 12-06. The model was the source of a fact that had changed the day before.

`discord_bot/dated_facts.py` now holds `TRADING_HOURS`, and phase 2 adds the block beside the Fed block. The
source is Nasdaq's filing SR-NASDAQ-2026-108 as published by the SEC (Release No. 34-107074, Dec 7, 2026), read
page by page in the browser: a day session from 4:00 AM to 8:00 PM ET on business days comprising the
pre-market, regular and post-market hours, and a night session from 9:00 PM to 4:00 AM ET, Sunday through
Thursday, when the next day is a business day. The filing gives Dec 6, 2026 as the first night session, subject
to a final confirmation by the data plans on Dec 5; press reports of Dec 7 and 8 say it opened.

Two things worth keeping. The page at nasdaq.com/press-release/... that a search summary called "Nasdaq's own
release" is a third party's market commentary distributed by a wire, with a disclaimer that it is not Nasdaq's
view. It was not used. And the block says what the filing does not state (what a broker allows overnight,
option hours), because the member's question was about shorting, which is the broker's rule.

Replay over 1,136 logged questions: 7 get the block (extended hours, the two overnight questions, pre-market
start times). The first pattern gave it to 17, ten of them "earnings after hours" and one "what happened ...
after hours". Registry after this change: no open finding with a failing test.


## 2026-12-09, evening: the stock plan chosen by the reading

Third in the owner's order of 12-09 ("then stock questions"), and the second domain of the 12-08 direction.

What was measured first. The structured reading was run again over the 1,155 logged questions (169 s, no
failed call) and saved outside the repository. 370 are requests about a stock. By the shape that answered them
live: 156 the catch-all, 73 the view on a stock, 38 the report date, 36 the news. Of the 73 views, 14 ask for a
view. The rest ask for the news (8), a company figure (8), a corporate event (7), a move's cause (7) and
smaller groups. The view shape is also where the room measure is worst: 7 of 18 did not land over 11-09 to
12-08, and of those seven, three are fixed since (a typo of earnings, a report time, a league question read as
PPG Industries), two are the Thiel purchase and one the call premium.

What was built: `ask_router.apply_stock_reading`, on the fallback view only. The plan per fact is in CLAUDE.md.
The route a pattern chose is never changed, and a replay of the router alone over 1,136 questions changes none.

What the replay and the review showed. First version: 49 of 77 fallback views changed. Reading them, four rules
were wrong: a company missing from a slate went to the narrow shape, "what was the implied move" went to the
chain against the router's own rule, a bare "what about vst" was read as a price, and "what about aaoi and
iren" used one of the two tickers. After those, 47 changes went to two blind reviewers with the two plans
shuffled per item: both preferred the new plan on 40, both the old on 4, split on 3. The four: two bare
mentions ("what about nutex", "what about aaoi and iren"), a slate complaint ("you forgot spcx again") and one
structural why question that the short news shape serves worse than the rundown. The first three are back on
the rundown (`_BARE_MENTION_RE`, `earnings_slate` in `_NOT_STOCK_FACTS`), which leaves 43 changes. The reviewers
are Claude models and saw the question without the message it replied to, so the two context-dependent groups
were judged with less than the bot has.

Harness, on a temporary copy on the worker: the lock-up question was answered from a search in three lines (the
plan applied on one run, and on another the reading was not a request about the stock and the model reader
sent it to the catch-all, which answered the same thing). The news question got the price and the no-news
line. The call-premium question got the options route's rundown and nothing about premium, with two model
figures stripped, so option volume and premium now get the chain with no rundown: call volume and open interest
on the nearest expiry, every figure from the chain. The Thiel question got "$159.2 million, +30.3%", worked by
the model from the news lines. That is a direct answer and it is the model's arithmetic, so A1 stays open.

Open after this: the computed value of a dated purchase (A1), dollar premium across expiries (A8), and the same
plan on the catch-all (156 stock requests, most of them replies the probe cannot see the stored turn of, so
measure from the live ledger records first).


## 2026-12-09, 2 PM ET: the FOMC alert did not post, fixed and posted at 2:13

The planned check of the first projection-meeting alert. The watch armed at 1:59 PM ET. At 2:04 nothing had
posted, the ledger had no entry, and the Fed's feed carried the statement with pubDate
"Wed, 9 Dec 2026 19:00:00 GMT". `fetch_fomc_today` parsed `pub[:25]`, which for a one-digit day keeps a
trailing space, `strptime` raised, the date became empty and the item was skipped on every poll. The October 28
statement (two-digit day) had been read, and every test replaced the reader with a stub.

Fix (e50847689): `feed_date_et` with the standard mail-date parser, two tests on the feed's real format, and a
startup catch-up: a restart within 45 minutes of a slot's release time runs the watch once. The deploy landed
at 2:12:52 PM ET, the catch-up ran at 2:13:45 and posted at 2:13:47: "Dec FOMC: Hike, mixed signals".

Checked against the Fed's pages: raise of a quarter point to 4.00% to 4.25%, 12-0, the changed sentence, and
the federal funds medians 4.1 / 4.6 / 4.1 / 3.6 / 3.4 against September's 4.1 / 4.1 / 3.9 / 3.6 / 3.2. All
match. The Fed block after the decision reads "Last decision, Wed Dec 9, 2026: the Fed raised its target range
to 4.00% to 4.25%" and gives Jan 27, 2027 as the next.

For the owner to look at: the title "Hike, mixed signals". The verdict's three signals were decision 0 (as
expected), projections +1 (next year's median up half a point) and dissents -1 (the net dissent count fell from the previous meeting's ledger value to 0 on a 12-0 vote). A
hike with a higher rate path and a unanimous vote reads hawkish to a trader, and the dissent signal turned it
into "mixed". The truth table is the owner's approved design, so it is not changed
here.

The same parser is used nowhere else. The BLS and BEA paths read JSON dates.


## 2026-12-09, night: three changes the owner approved after the FOMC alert

He asked how the post went and for the tradeoffs in the open decisions, then said yes to three.

1. **The FOMC title.** Projections outrank dissents. `fomc_verdict` took projections and the dissent change as
   equals and titled a conflict "mixed signals". The dissent change now counts only when the meeting has no
   projection signal. Replayed on the one alert stored under the deterministic design (12-09): "Hike, mixed
   signals" becomes "Hawkish hike", and the takeaway's last sentence becomes the hawkish one. October's entry
   is the older model-written format with no stored signals. It records a 10-2 vote with the dissenters
   wanting a hike, which is why the dissent count falling to zero in December was no dovish sign.
2. **A late catch-up post is quiet.** A catch-up run that posts more than 15 minutes after the release time
   leaves out @everyone. The armed watch is unchanged (BEA is given 30 minutes and its figures are new when
   they come).
3. **The stale expiry closes.** I had told him eleven index rows. Against the feed it is 26 rows over 17
   symbol-and-day pairs, stocks included (MU, AMD, GOOGL, RIOT, CRWD, SNDK, SOXL beside SPX, NDXP, XSP, QQQ,
   IWM). The sweep corrects them once under the rule in `expiry_outcome.corrections`. Five change outcome:
   MU 11-24 630 call, NDXP 11-24 26450 call and SOXL 12-04 39 call go from in the money to worthless, CRWD
   12-03 240 call and XSP 12-04 734 put from worthless to in the money.

Found and not changed: `strike_check._bar` reads dividend-adjusted closes, so a close stored after an
ex-dividend date is under the close that printed (GLW 10-02, AMAT 10-30, LLY 11-06, MSFT 11-11, by 0.1% to
0.4%). A strike is never dividend-adjusted, so the helper should read unadjusted closes. Left as a separate
task because every strike-check test fakes the feed's call.


## 2026-12-10: the first nightly room read, and what it changed in the order of work

The owner said "Continue". The plan on the table was the computed purchase value (audit run 16 A1), then dollar
premium (A8), then the stock plan on the catch-all, then the room domain. I measured before building and the
order changed.

**The first nightly read.** `scripts/room_outcome_report.py --days 30` on the worker: over the last 28 days 38
of 298 answers did not land (12.8%, target under 8%), a view on one stock 6 of 19 (31.6%, target under 20%),
the league 6 of 37 (16.2%, target under 8%). By week: 12.2%, 10.5%, 12.8%, 13.6%, 14.3%. The fixes of 12-08
and 12-09 are one to two days old, so these figures are still the baseline.

**Where answers fail, by what was asked.** I joined the 351 verdicts (no message text) to the structured
readings of the 1,155 logged questions by time: 339 matched. Stock questions 17 of 108 did not land, league 8
of 51, market 4 of 25, room 4 of 24. By the asked fact, nothing repeats more than four times: league standings
4 of 13 (three in one night, 11-16, before the league table), a report's clock time 4 of 9 (three before the
code-run search of 11-21), a market statistic 3 of 7. The rest are single cases. By shape and domain, stock
questions on the catch-all landed 47 of 50, and the fallback view on a stock 11 of 17.

**So:** the stock plan is not extended to the catch-all (it would re-plan 50 answers that land 94% of the
time). A1 is 2 of 1,155 logged questions, both the one incident of 12-01, and the plan of 12-09 already
answers it directly with the model's multiplication. A search plus a computed line is deferred until a second
case, and the registry entry says so. What is left is a long tail, and the loop is how it is worked: read the
nightly list, find the cause, fix it in code, add the replay test.

**The two new misses of 12-10, from that list.**

1. 13:33 UTC, a reply to the bot's own November CPI alert ("Is the 2% cpi target in the room with us"), answered
   "don't have that one, pull it from your broker" after 17.7 s. From the worker's log: Finnhub's calendar
   answered 403 (known), the FRED schedule request timed out at 8 s, the calendar prefetch missed its 8 s
   budget, the model drafted from the alert it was replying to, the response check flagged "Core CPI ... 2.9%"
   because no calendar call had succeeded, and the retry ended in the canned refusal. Two causes. Process: FRED
   is slow in the minutes after a release, and the tool waits on it once for the schedule and once per series.
   Code: the alert's figures are the system's own record and nothing handed them to the turn as a source.
   Fixed three ways: the PRINT FACTS block (`dated_facts.print_note`), the check reading the turn's dated
   blocks, and the calendar rows of a posted print filled from the ledger with FRED limited to 5 s and skipped
   for 90 s after a timeout. No reply to a print alert was in the 1,155 logged questions before this one. The
   alerts have pinged the room only since 10-28.
2. 14:57 UTC, "where is the gamma flip target". The answer said it has no dealer gamma model, which is true,
   then named an open-interest zone the chain summary does not carry (it has totals, not strikes). Two bank
   notes in the last two weeks state a flip level. One question of this kind in the log. Registered as open,
   the model's own words.

**Harness, twice, on a temporary copy on the worker.** First run with the block: the reply got the print's
figures in 14 s, with FRED timing out again inside the run and the calendar still returning. It also wrote
"Reaction: SPX -1.8%, DJI -2.2%" from two articles while Yahoo's close was -2.9% and -3.1%. The print template
in the prompt asks for that arrow and no tool in the turn supplies the moves. Second run after the reaction
change: 4.6 s, the index line posted by code ("S&P 500 -2.9%, Nasdaq-100 -3.2%, VIX 26.06"), then "Core CPI is
printing at 2.9% year-over-year and headline at 3.7%, leaving the 2% target well out of reach", every figure
from the block. No answer logged since 10-27 carries a Reaction line, so the stale move was a risk the harness
showed, not one the room saw.

**Prompt:** the print template loses the Reaction arrow and gains "A narrower question gets its answer first."
Adds 338 chars, removes 420, net -82.

**Review, fixed before the push:** the reaction quotes were fetched before the open, where the indices still
show yesterday (now 9:30 AM to 8:00 PM ET only, and a stale session is not recorded for the direction check).
A statement with no date dropped the whole block. A prompt sentence repeated the existing price rule. A test
fixture carried a member's display name. **Left:** the check matches a figure, not its series. FRED's 5 s limit
applies to the batch callers too. The word "inflation" brings both the CPI and the PCE block.


## 2026-12-11: the judge model's price

The owner, asked for the gemini-3.8-flash rate from the AI Studio spend page: "You find the pricing yourself".
Google's pricing page (ai.google.dev/gemini-api/docs/pricing, Standard tab, paid tier, read 12-10) gives $0.75
per million input tokens and $3.75 per million output tokens "through December 31, 2026", and $1.50 and $7.50
"starting January 1, 2027". Third-party price trackers give the same pair. One (pricepertoken.com) lists half
of it, which is the page's Batch rate.

The table had one rate per model and no date. `usage_ledger.PRICE_CHANGES` now holds a rate that starts on a
known day, `price_per_m` and `cost_usd` take the call's day, and `db.gemini_spend` groups by day so a week
that crosses January 1 is priced on both sides. A model's key is the longest one it starts with, so a future
"-lite" key cannot be priced as its larger sibling.

What the judge has cost, from the ledger: 342 calls in the 7 days to 12-11 (the first run read 31 days back),
516,816 tokens in and 133,617 out. `/status` showed that as $0.33 at the default rates. At the real rates it
is $0.89. A normal night is about 11 calls: about $0.85 a month now, about $1.70 from January.

Found and not changed: cached input tokens are recorded (`cached_tokens`) and priced as full input. Over the
same week /ask had 2,551,364 cached of 4,149,013 input tokens and the profile refresh 222,300 of 387,546, so
both figures in `/status` are too high. Fixing it needs each model's cached-input rate from the same page.


## 2026-12-11: nothing runs on 3.8 Flash (owner)

After the price was added he asked what the tradeoffs of "activating 3.8" were. I answered as if he had asked
about moving /ask to it and offered a 150-run comparison at $3 to $4. He had proposed neither: "Why was 3.8
brought up in the first place, I dont want to increase cost needlessly and expensive experiment", then "Stay on
flash lite". My reading: no feature on 3.8 Flash, the judge included, since my message before it had offered to
switch the judge on his word.

How 3.8 got in: on 12-09 I measured two judges for the nightly room read and picked the more accurate one. He
had approved building the measure. The model was my choice, and I had described it to him as approved.

Changed: `room_outcome_model` defaults to empty, which uses the /ask model. The variable was never set on the
worker, so no Railway setting changes. The price entry and `PRICE_CHANGES` stay, because 342 ledger rows were
written by 3.8 Flash and should be priced as billed.

What it does to the measure: in the 12-09 test Flash-Lite flagged 36 of 120 answers and 3.8 Flash 35, so the
share that did not land should not step. Its flags are less reliable one by one (29 of 39 caught with 7 false
alarms, against 33 with 2). The stored verdicts through 12-11 are 3.8 Flash's and are not re-read.

Recorded in the owner decisions: a dearer model for any feature, and any paid comparison run, is his call
first. The comparison was not run.


## 2026-12-11: the nightly list of 12-10 and 12-11 (owner: "Proceed")

Three flagged answers, each with a cause in code, each fixed with a replay test. 81 findings in the registry.

**Red Thursdays (12-10 16:50, three answers flagged wrong).** The asker was wrong about the day and the bot was
wrong about another. Yahoo's S&P 500 closes: Dec 2 7,401.26, Dec 3 7,405.98 (+0.06%), so Dec 3 was green by a
hair. The posted answer also said "Nov 12 green", and Nov 12 closed down 0.35%. The asker's sense was right in
substance: five red Thursdays in a row to Nov 19, then +0.06%. How it went wrong: the model read 70 raw bars,
gave Dec 3 as +0.67% (close against that day's open), that figure was in no payload, so the draft was replaced
by a web search, and the search's list of Thursdays was wrong. The first "Dec 3 was red" reply was read as a
reaction and got a jab.

Built: a streak and a count in `price_stats` (posted by code, the whole reply), the closes of a day a reply
disputes, and the reply route that asks the statistic again. The wording is rare: one question in 1,190. The
part with reach is the price tool: 29 logged answers were built on raw bars, 11 of them replaced by a web
search, and 10 of 50 price-history calls lost their newest bars to the 30,000-character cut. Each bar now
carries its change and weekday, `window` sums up the stretch, and the newest bars are the ones kept.

**Airline stocks (12-11 13:09, mocked).** "why are airline stocks ripping this morning?" matched the
market-today route on "stocks ... ripping" and got the three index closes. One such question in 1,190. A word
in front of "stocks" that is not filler now keeps it off that route. Harness after: oil down 6%, jet fuel,
UAL, AAL and LUV, with sources and the index line above.

**Broadcom's debt (12-10 18:50, asked again).** A member posted "Avgo raising 70b in debt", the asker replied
"when was this announced" and got the earnings rundown. Asked again directly, the bot said "No $70 billion debt
raise was announced". CNBC had reported Broadcom was tapping the debt market for $70 to $80 billion (Newsquawk's
headline of that report, found by a web search on 12-11). The denial check did not read the sentence, because a
debt raise is not in its list of things denied. It now reads "no ... was announced" whatever the thing is. Not
built: searching for the claim in the message replied to, which is what would have answered the first question.
That is the second reported story missed or denied (11-24 was the first) and is registered as unbuilt.

Checks: 0 of 1,155 logged routes change. Full tests and fast smokes pass. Harness on the worker from a copy:
the streak, two disputed-day replies, the airline question, and one answer where the model read the price
tool (figures 2 of 2 sourced, no web retry).

Not built, by choice: weeks and months in a row, "each day this week" as a list, and "the last time X closed
above a level". None has been asked. The last one showed up in my own harness question and the model needed two
calls for it.

## 2026-12-12: a reported event or deal is searched as the thing asked

Owner's "Go" of 12-11 on the first open item: "one code-run search for the event itself, posting its terms
with the source, or a plain not found".

**The two incidents have one cause.** 12-10 18:50, "when was this announced" under a member's post that
Broadcom was raising $70B in debt: the model reader made it a news turn on AVGO, the results were out, and
code posted five lines of the earnings report. 12-11 15:30 to 15:38, three replies asking what a share cost in
CoreWeave's $3B placement: each got the stock's data and "lower than the headline price". In both the turn
carried prefetched stock data, the model did not search with a payload in the turn, and the code-run news
search was for the stock's week.

**Correction to the entry above.** The Broadcom reports date from Aug 20 (Bloomberg, "more than $60 billion")
and Aug 21, 2026 (CNBC, $70 to $80 billion). They were not new on 12-10. A separate headline that week says a
Broadcom-backed vehicle was tapping the debt market for $70bn, which is likely what the member posted about.
The bot's answer now gives the August date and says the company did not announce it.

**Measured before building.** The structured readings of 1,155 logged questions: 51 ask a stake, corporate
event or deal first (22 corporate events on the catch-all, 13 on a stock view). Joined to the outcome month
(11-09 to 12-08): stake 7 with 2 that did not land (both the purchase-value question), corporate event 9 with
1, deal 5 with 0. All three failures were on stock shapes and none on the catch-all, where the model searches
by itself. So the plan covers stock turns and the two facts `corporate_event` and `deal`.

**Built.** `discord_bot/event_search.py` and `ask_router.apply_event_reading` (CLAUDE.md has the row). The
finding that shaped it: Gemini's grounded call returns no grounding metadata, no search queries and no
tool-use token count on most replies, including ones whose content could only come from a search (the Dec 7
terms). Nothing in the API says a search ran. So a reading is kept only with links, or a date inside 90 days,
or a second reading that agrees on the date. The first version without that rule returned "not found" for the
Broadcom report, because its date was 113 days old and unlinked.

**Checks.** Probe of nine cases on the worker with a bare client: both Broadcom questions, both CoreWeave
questions, a made-up Microsoft and Nintendo deal (not found), AT&T's dividend cut (2022, kept by agreement),
Netflix's split, CrowdStrike and Clear, Fermi and Amazon. Replay: 7 of 1,155 routes change. Harness from a
copy of the app: six runs, the answers are in CLAUDE.md's row. A control ("why is nvda down today") kept its
route. Full tests 2,464 passed, full smokes 156 of 156. Code review: nine findings, seven fixed (a blocked
reply read as "not found", a second-attempt failure overwriting the first result, no fallback data when the
search fails, and four smaller), two left and written down (the added wait, and two readings sharing one false
memory).

**Findings registry:** the 12-10 finding and the 12-11 deal-terms finding are fixed with replay tests. The
warrant's value is registered as unbuilt. 83 findings, none open with a failing test.

**Cost.** One or two Flash-Lite grounded calls on these questions, a fraction of a cent each, and Google's
grounding pool (5,000 a month free). About 0.7 s more on news, follow-up and profile turns about a stock,
which now wait for the reading.

## 2026-12-13: quality audit run 17 (2026-12-08T16:29Z to 2026-12-13T03:25Z)

57 /ask answers (7 in the football channel), 33 profiles, 2 print alerts, 4 calendar sheets. The room read
flagged 14 answers and every one was already fixed or registered before the audit (the 12-08 mention, the Fed
question, the CPI reply, the red-Thursday streak, the Broadcom debt, the airline stocks, the CoreWeave terms).
The audit's own finds come from checking the other 43 against outside sources.

New, recorded in `tests/test_findings_replay.py` and not fixed (the owner picks):
- A1 code: before the open the index lines call the VIX's live quote its last close (four answers).
- A2 code: "tell me as soon as avgo reports" is not read as a reminder request (failing test written).
- A3 code: a news line with no words left was posted ("Dec 11: (CNN Business).").
- A4 code: a one-word reaction under the bot's trade-log post got a stock rundown.
- A5, A6 rule: a member's phrase defined with no source, and "FOMC is landing today" after the decision.
- A7 rule, owner's call: grade words in front of balance-sheet figures, and a "Wait" to a would-you-buy.
- F1 rule: another team's point margins given as the asker's (checked against Sleeper, weeks 1 to 13).
- F2, F3 code: the remaining-schedule list read as standings, and broken bold around a projection.
- C1 process: the Monday sheet's economic section read "unavailable tonight" on three of the last five
  Fridays (11-13, 12-04, 12-11). 12-04 is before the FRED timeout was shortened on 12-10.

Verified true: the league standing and first-place arithmetic of 12-08 (Sleeper), Falcons at Browns Dec 13
1:00 PM ET (ESPN), the index and bitcoin moves of 12-08 and 12-09 and AVGO's close (Yahoo), the Nebius and
CoreWeave financing terms of 12-11 (web search: only the label "DDTL 4.5" has no second source), the next
release dates (the agencies' schedule), the November CPI figures (BLS release of 12-10). Not checked: the
Browns' run-defense figures, "second rate hike of the year" (the ledger starts in September), the Dec 23 GDP
date. Profiles were checked by program only (five sections each, 578 quote bullets all tagged, counts-only
Personality sections), not traced by hand this run.

Process: research arrived on one day in the window, 1,081 notes on 12-08, and none from 12-09 to 12-12.
The FOMC alert of 12-09 was 13 minutes late (fixed that day).

Registry: 94 findings, 1 open with a failing test.


## 2026-12-13 (later): six of audit run 17's findings fixed, and the purge report moved

Owner: "Yes go ahead" to A1, A2, A3, F1, F2 and C1 in that order, and "make sure the analyst log purge still
works including its message. Make the message go to test channel instead of stock channel."

- **A1** an index print from after the session is worded as the level now (`ask_tools.mark_live_index`,
  `price_block`, `market_direction`). The VIX is computed overnight and the S&P 500 is not.
- **A2** a request to be told when something happens keeps its answer under one line saying no message will
  come (`action_claims.notify_first`). This also changes "remind me when X reports", which got the answer
  alone since 10-08.
- **A3** a dated news line with no words is no news line (`news_tool.dated_lines`, `has_words`). Cause, from
  the ask ledger: the market search's reply was four lines of a date and a publisher.
- **F1, F2** one team's path to first place and the playoffs is posted by code (`league_lines._path`), and a
  schedule asked about one team is that team's row.
- **C1** with no economic feed the sheet lists the agencies' own dates and says what that covers.
- **Purge** checked on the worker, read-only: registered at boot, ran 09:30 UTC today, deleted 72 rows, no
  error, next run 12-20. No row matching the rule was left. Its message went to the stocks room because the
  purge and the trade-logged posts shared `ANALYST_TEST_ANNOUNCE_CHANNEL`. It now goes to the ops channel
  (test-channel) through `ops_alert`, from the next run. Still marked and correctly kept: 300 rows posted
  inside 45 days, 5 whose contract expired under 14 days ago. Never deleted by the rule: 13 marked rows with
  no expiry. Seen while checking and left alone: `analyst_trades` holds about 122,550 rows with no action
  (posts the classifier read as no trade, back to 05-13) that no job trims. The owner's call whether to trim.

Measured: 1,155 logged questions replayed on the old and new code, no route changes, 7 league views change
(the two incident questions and two "will I make playoffs" get the path, three get the new schedule header),
and no logged question but the incident reads as a notice request. Two harness runs on a copy on the worker:
the league question got the asker's own gaps (they match Sleeper: 51.98 ahead of one rival, 14.70 behind
another), and "tell me as soon as avgo reports" got the line and then the report. The two schedule-only
sheets were rendered and looked at.

Seen in the replay and not changed: "who do the falcons play this week and how's their run defense" (12-08)
routes to the league table, so the fantasy league's remaining-schedule list would be offered under an NFL
question.

Registry: A1, A2, A3, F1 and F2 are fixed findings with tests, C1 and the purge report are covered. Open from
run 17: A4, A5, A6, A7, F3.

## 2026-12-14: quality audit run 18 (2026-12-13T03:25Z to 2026-12-15T04:27Z)

Owner: "qa qc skill". A weekend and one market day: 13 /ask answers (3 in the football channel), 16 profiles,
no print due (CPI was 12-10, PPI is 12-15), 1 calendar sheet and its X post. Nothing fixed. The owner picks.

- **/ask, 10 answers: code 3, rule 3.** A1 (high): "is Wingstop more of a McDonald's type stock or more of a
  cava type stock" was planned on CAVA alone. The patterns read the one lowercase symbol. The structured
  reading named WING, MCD and CAVA, and `apply_stock_reading` took its fact and kept the patterns' ticker.
  Cava's multiples were posted as a "Valuation" line that names no company. A2: the first draft answered the
  question (Wingstop franchises like McDonald's and is priced like Cava). `absence_claims.check` read "rather
  than direct store ownership" as a denied stake, the web-only retry was forced, and its answer was about
  Cava. A3: after a 20% halt "the market reopens at 9:30 AM ET". The exchanges' filings (SR-NYSE-2026-43 and
  its sister filings, September 2026) say 4:00 AM ET or later the next trading day. A4: a 0DTE question under
  the halt answer was answered as a plain expiry question. A5: a SPAC price from the model's memory (right)
  under a "Data: Yahoo" footer. The reading said corporate_event and the event search does not run on the
  price-history shape. A6: a where-does-it-bottom answer in desk idiom with the unverified-figures hedge.
- **Fantasy, 3 answers: code 2.** Every fact matched Sleeper (seeds and records through week 13, the 125.68 to
  70.5 score, no player left for Monday night). F1: league odds posted on the Sunday evening of week 14 with
  no line saying the week was in progress, and "100%" and "0%" where the records had settled nothing
  (`_playoffs` does not use the clamp and the line `_path` has). F2: "what is losers bracket format" got a
  general description. Sleeper's `losers_bracket` is not fetched by any topic.
- **Profiles, 16: code 1.** By program, by `author_id`: 400 quoted lines, all the member's own. 278 tags, each
  with a quote posted on the tag's date. 146 reply and after contexts, all the message replied to or the one
  before. M1: a bullet built from two messages carries one date and one context, and in 17 of 278 bullets
  the older message is from another day (up to two months earlier). Both nights' Claude drafts were kept (19
  of 19). The counts in the Personality section were not recomputed by hand.
- **Calendar, 1 sheet: no findings.** Posted 3:00:13 PM ET, X post a second later, lineup matches Nasdaq's
  list for 12-15 (HEI, NDSN, WOR after the close, BHP refused again), image looked at.
- **Process: 1.** P1: no research since 12-08 (1,081 PDFs that day, none from 12-09 to 12-14), so the pulses
  of 12-10, 12-11 and 12-14 were light. Every market-day pulse posted with `gate_check: pass`.

Figure check: 7 answers in the window carry market figures. Too few for the seeded draw of 30, so I checked
all of them against the stored payloads and the web myself (no blind checker): 25 claims, 17 confirmed, 5
mislabelled (Cava's multiples under a Wingstop question), 1 wrong (the 9:30 AM resumption), 2 not found (the
$10 SPAC price for that deal, a 22x multiple for McDonald's).

The room measure (`scripts/room_outcome_report.py`, 28 days to 12-14): 14.2% did not land overall against a
target under 8%, 27.8% for a view on one stock (target under 20%), 13.0% for the league (target under 8%).
The week of 12-07 read 20.2%. The judge has been Flash-Lite since 12-11, which flags more false alarms: of
the 3 flagged in this window one was a joke about the question.

Design note: A1, A5 and F2 are one gap. The reading names the subject and the fact, and the plan uses the
patterns' ticker and runs on some shapes only. Proposed: on a stock request the reading's first ticker
(listed, and named in the message by symbol or company name) is the plan's subject, a comparison fetches
each named company, and a code-posted line always names its stock.

Registry: A1, A2 and F1 are open findings with a failing test. A3, A5, F2 and M1 are unbuilt, A4 and A6 the
model's, P1 process.

## 2026-12-14 (later): four of audit run 18's findings fixed (owner: "Proceed")

My recommendation was A1 and A2 first, then F1 and M1. The owner said "Proceed".

- **A1.** Three causes, all fixed. (1) `apply_stock_reading` took the reading's fact and kept the patterns'
  ticker. Two or three stocks that the reading and the message both name are now each fetched (price and
  snapshot, and the notes on a view), the reading's first leads, and nothing is posted as one stock's
  rundown. (2) `_VALUATION` had no word boundary of its own and two of its three readers search it bare, so
  "type stock" was read as "pe" and a valuation line was posted. (3) `reading_tickers` did not match
  "McDonald's" typed with a curly apostrophe. Also: a company line the stock body posts alone names its
  stock ("→ **CAVA valuation:** ...").
- **A2.** "Rather than" denies a stake or a deal, not ownership of stores.
- **F1.** The league's odds print 100% and 0% only where the records decide it and say when a week is in
  progress. `_path` and `_playoffs` read one count (`_rivals`).
- **M1.** A profile bullet from two days gives both dates, and the reply context is said to belong to the
  second message.

Measured: 1,155 logged questions replayed before and after. 3 routes change, each gaining a company the
question named ("what's the deal with FRMI and Amazon" had fetched Amazon alone). The valuation words no
longer match inside "HPE", "hype", "hope", "wipe" and "type" (6 questions). One harness run on a copy on the
worker: the Wingstop question fetched WING, MCD and CAVA, and every figure in the answer names its company
(13 of 13 sourced). The model's first arrow still garbled one clause ("CAVA, which also owns and operates")
and kept the word "elevated" on short interest. Those are the model's words.

Not changed: on a several-company view no desk rating or target is posted by code. The harness cannot
attach the chart image the question replied to.

Registry: A1, A2 and F1 are fixed with tests, M1 is covered by `tests/test_profile_guards.py`. Open from run
18: A3, A4, A5, A6, F2, P1.

## 2026-12-15: the model's working notes posted as an answer (owner's screenshot)

At 13:32 UTC, two minutes after the November PPI alert, a member replied to it with a gif link and nothing
else. The bot posted its own notes in front of the answer ("Dial 0 (straight, no unprovoked heat). The user
posted a Gordon Ramsay gif ... Answer plainly and accurately from the PPI print data ... Keep it direct,
concise, and dense. No fluff.") and then recited the print's figures in three arrows, 127 words in all.

Two causes, both in code now.

1. The notes. The raw model output in the ask log already carries them, so no later step added them. The
   model wrote them as ordinary answer text: the SDK drops only parts flagged as thoughts, and no check
   looked for notes. The last note is joined to the first arrow with nothing between ("No fluff.→"),
   which reads as two text parts of one response. The response's parts are not logged, so that is my
   reading and not a measurement. Measured over the 2,446 answers logged since 05-20: this is the only one
   with a "Dial N" line, the only one that calls the asker "the user", and the only one with an arrow
   joined to a sentence end. `discord_bot/plan_leak.py :: cut` removes the notes and keeps the answer. It
   runs where the answer is first read and again before it posts. Replayed over the same 2,446 answers:
   one is cut, the incident, which keeps its three arrows.
2. The recital. Since 12-10 any reply under a print alert gets the PRINT FACTS block, whose first line
   tells the model to quote the figures. A gif asks nothing about the print. The 12 earlier messages that
   were only a gif, a link or an emoji (05-20 to 11-24) got banter, 30 words at the median.
   `dated_facts.print_keys`
   now skips the reply trigger when the asker's words are only a reaction (`follow_up.reacts`). Of the 3
   logged turns that carried the block, the incident is the one reaction.

Harness, one run on a temporary copy with the change: the same gif under the same alert got "core print
came out raw and overcooked. +0.4% on the month against 0.2% expected, and sticky on the year at 4.9%.
market's got zero room for a hot pipeline when yields are already twitching." No notes, no block, 34
words, and its three figures are the alert's.

Not changed: no /ask prompt text. Not built: logging the response's parts, which would show whether the
notes arrive as a part of their own. If a second case appears, add that to the ask ledger first.

Registry: `owner-2026-12-15-working-notes-posted`, fixed, with a replay test.

## 2026-12-15 (later): a shorter CPI, PPI and PCE alert, and a title that reads the revision

The owner asked whether the morning's PPI alert was right, then what a reader waiting for the number needs.
Every actual matched BLS. The title "Hotter than expected" read core on the month alone, and October's cut to
0.0% from +0.3% more than cancelled the beat. He approved a four-block layout and asked for tests on past
releases first.

Data: first-published figures from FRED's archive (13 series, read on the worker) and the forecasts of a
public ForexFactory history (2007 to March 2025), with our own ledger for September to December 2026. No
forecast history was found for April 2025 to August 2026. 407 releases: CPI 136, PPI 135, PCE 136. One
rebuilt core figure differs from the feed's recorded actual (core PCE for March 2019, 0.0% against 0.1%).

What the replay changed in the design:

1. Any revision that cancelled the surprise was going to read "Mixed". Six of the eleven such cases were 0.1
   revisions, five of them 0.02 to 0.05 before rounding. The revision now has to be 0.2 or more and at
   least as big as the surprise. That leaves five releases, all PPI (2022-05, 2023-08, 2024-05, 2024-09,
   2026-12). I set the cutoff after seeing the data.
2. "Core 4.9%, up from 4.7%" contradicted the 5.0% our November alert posted. Both figures are shown.
3. "Reports like this tend to push Treasury yields up" was posted on PPI and PCE. The 2-year yield on the
   day a report came in hotter: CPI +5.1 bp (30 up, 11 down), PPI +0.3 (22, 19), PCE +0.6 (7, 9). Cooler:
   CPI -3.3, PPI -3.3, PCE -2.0. The line stays on CPI only.
4. "-0.0%" came from one formatter that did not use the shared zero rule.

Not shown by it: that markets treat a cancelled surprise as neutral. The four past days moved -10, +7, -4 and
+2 bp. The title rests on the arithmetic. Also seen and not changed: 61 of 137 jobs reports read "Mixed".

The post drops CPI's shelter, food and energy and PCE's spending, income and saving lines (owner). They are
kept in the ledger entry's `facts`, which /ask reads.

Registry: `owner-2026-12-15-ppi-title-ignored-the-revision`, covered in `tests/test_print_alerts.py`.

## 2026-12-15: stabilization, stage 0 (backups, and what /ask may read)

Owner approved a narrow program of five stages after an architecture review: backups and containment, coverage recording, a wider editor pack, the asked thing first in /ask, then deletions. Scope is fixed. Unrelated findings are recorded, not built.

**Backup.** The database had no copy anywhere, and Railway's backups need the Pro plan. First run on the worker at 16:34 UTC: 34 s, 105.9 MB, 32 tables and 978,023 rows proven from the downloaded file, then restored a second time by the command line. A scan of the chat, /ask, processing-log, event and file-error text for Google, GitHub, Discord and OpenAI key patterns and private keys found none. The copy does hold member messages and profiles.

**SQL.** A first version used an authorizer on the live connection and was beaten by its own tests: `WITH chat_messages AS (SELECT * FROM main.chat_messages)` passed as the view, and `COUNT(*)` of a closed table passed with no column named. Attaching the file under a random name ends both. Eight production queries gave the same rows at the same speed.

**Channels.** Read from Discord the same day: every stored channel is visible to every Verified member. The limit changes nothing for them.

## 2026-12-15: stabilization, stages 1 to 4

**Stage 1, coverage (live).** Which evidence each posted pulse used is recorded from the post, not from the writing. The 12-09 edition was rebuilt from its exact pack: 20 notes cited, 28 shown.

**Stage 2, the wide pack.** Rehearsed once on a runner for 12-16 (`pilot/stress/2026-12-16-1d`): 511 HIGH notes, 335 packed, 131 deferred, 41 expired, 3 failed, 1 with no evidence; 544,144 characters; 9.5 minutes with one re-ask. The edition was good and would still have been refused: the citation check cut 13.2% of it against a limit of 10%. Two of the four sentences were correct, and the check could not read the analyses' shorthand ("$2 trn", "$155-195bn"). With that read, 6.6% goes: a Citi rate path cited to a Goldman card and a Tesla target with no card. Watch the dropped share on the first live editions.

**Stage 3, the asked thing first: built, measured, reverted.** The structured reading chose which lines were posted and told the model what its first line must deliver. 38 logged questions were answered by current code with the rule off and on, one run each, and two blind reviewers compared them. Of the 18 failed questions each reviewer preferred the new answer on 4 and the old on 5. Of the 20 that landed one preferred the new on 7 and the old on 5, the other 5 and 4. It also produced one false answer (the straddle's implied move given as call premium). Today's code already delivers most of those failures through the fixes of 12-09 to 12-14. Not tested: the rule in place of those fixes, which is the only case left for it. The comparison cost about $1.10 at list price and is not in the spend ledger. My estimate was $0.50. The reviewers are Claude models.

**Stage 4, deletions.** The Opus ingestion bridge (off since the Claude lane took HIGH notes) with its four jobs, six database helpers and settings, and three /ask guards with no firing since 11-14. About 1,760 lines.

**Seen and not changed.** The bot's Dropbox account is over its quota (2,313 of 2,048 MB). In the comparison the model gave SPY's gain over a stated close as 1.52% where the two prices give 0.8% (a dividend-adjusted return beside an unadjusted price is the likely cause, not checked), and called two dots "two rate cuts".

## 2026-12-15: what HIGH, MEDIUM and LOW decide, and MEDIUM in the editor's pack

**The labels, measured.** 60 random notes a label from the 12-08 and 12-15 uploads, read blind by two reviewers (Claude models, first 3,400 characters): useful to an edition HIGH 92%, MEDIUM 50%, LOW 12%; strong enough to lead 50%, 7%, 0%. Triage stays as it is. The loss was at the Omnipulse body, the one place that took HIGH alone, and HIGH evidence ran out by the third morning after an upload.

**The rehearsal.** One third-morning edition, as 12-11 would have been: 24 HIGH and 182 MEDIUM notes, 292,489 characters, 9 minutes with one re-ask, 46 card citations, nothing dropped. 35 of the 46 cite MEDIUM notes. The pulse sent that day said no new research had come in. Read against the cited cards: no wrong figure, one overstatement (UBS's "in decades" became "on record"). Four of six themes were in no recent edition. The oil theme opened on a December 1 jump on a morning oil was falling, and half the gold theme had run on 12-09. An independent reader preferred it to the light pulse at 65% and would have cut those two. Enabled on that, narrowly. The weekly Claude figure moved from 76% to 77% across the run and this session's own work.

**Watch, do not tune.** Third and fourth mornings after an upload: stale market context beside the RECAP, and themes repeated from the last edition. If several in a row read that way, the answer is `MEDIUM_FILL = False`.

**Showing twice retires evidence nobody picked.** In the rehearsal's state 25% of HIGH items had been shown twice and not picked, 67% had aged out and 2% were cited. The retired ones are mostly forecasts. No consequential loss has been shown in production yet (one edition recorded), so the rule stands.

**Wrong contents in the 12-15 upload.** At least 150 files in Dropbox hold another report than their name says (four downloaded again to confirm). From the text: bank, title, tickers, figures, rating. From the uploader: the note's date (its day folder) and, when a document never names its issuer, the bank (the folder). About ten notes got a wrong bank that way, five of them HIGH or MEDIUM. Byte-level duplicate detection misses copies that differ by a few bytes; the editor's pack catches them by passage. Bank counts in the classic pulse's themes can rise by one or two for such a copy. The earnings consensus comes from Yahoo and is not touched. The editor's pack now titles a note from its text.

## 2026-12-16: bank text and member data leave the public repository (step 1)

`pilot-data` (about 515 MB of notes, analyses and cards) and the /ask logs, their grades and the profile snapshot now live in the private repository. Copied as git trees, so equal hashes prove equal files. Four ways out that were not files: the daily /ask review printed its report into a public job log with members' names and questions; a failed reader printed the head of its output; the triage test kept its results as a public artifact; the analysis step could print an error carrying document text. Rehearsed on a test branch with a stand-in for the CLI, no model call.

**A mistake on the way:** `git add scripts` took in the owner's untracked `rotate_railway_secrets.py` and it was on a public test branch for about two minutes. It holds no secret.

**Not moved:** the pulse's input file and working files, the old copies, the history, job logs from before the switch (GitHub keeps them 90 days), and member names in code, tests and docs.

**Attribution of note 32585.** Stored as UBS, text of Raymond James. Corrected in the research store and the database. The other four notes named on 12-15 were right already: the deep analysis had read the issuer, only the triage record was wrong.

**The lane's records went unseen on 12-15, found during the switch.** Two uploads put 2,170 notes in one day's folder and the contents API lists 1,000. The lane finished the notes, the worker never saw their records, and after two hours each went to Gemini. `client.list_dir` now reads the git tree when a folder reaches the limit. Not a loss of research: both models' analyses exist, and the worker's copy is Gemini's for those notes.

## 2026-12-16, evening: private data step 2, the QC process, stabilization mode

**Production check first.** The first live wide-pack edition: 683 HIGH notes, 319 packed, 318 deferred, 41 expired, 4 failed, 1 with no evidence, nothing dropped, gate passed, posted. 52 notes recorded as cited and 267 as shown. Job logs held counts only.

**Step 2.** The pulse's context and working files moved to the private repository behind `PRIVATE_PULSE_FILES`. 1,608 files copied and compared by hash. One test fire with the switch on in its own session only: it read the context and pushed 11 files there in one commit, nothing public. Then the switch, and the worker posted that pulse to test-channel from the private repository. Not yet seen live when this was written: a scheduled morning, and the daily review reading the files from the new place.

**A commit went out half.** An `--amend` with no file named took in deletions that were staged for the next change, so one pushed commit had removed the Gemini grader and kept the job that imports it. CI failed, Railway did not deploy it, and the other half followed in 15 minutes. Name the files on an amend too, or stage nothing ahead.

**The QC process.** Reviewed against one question: does it need less of anyone each month? The evidence: 15.6% of answers over 28 days did not land against a baseline of 12.2%, ranges overlapping, so nothing was proven either way. A monthly target for stock views rested on 17 answers. "Two audits with no false fact" passes 6% of the time at a 2% error rate. The daily grader's queue was last opened by a session in September. The registry held 54 open observations and 34 tests. So: one skill with a threshold, 90-day measures with their range, tests with fixes only, the past-question replay kept as a tool.

**Three stored company descriptions were of another company** (PFG, TE, ELMT), all for one reason: the search was given the symbol alone. One line and one test.

**The follow-ups that stood in CLAUDE.md**, closed as a backlog and kept as history:

- Pulse routine on commands (2026-12-02): after a week, count again from the archive how each market day ended and which artifacts reached the branch (the measurement in Key Design Decisions: 60 of 64 posted, 8 of 60 with everything). Read the run logs for any step the model still improvised, and for a `publish` BLOCK. Next in code: sub-agent prompt assembly. Then decide the runner option.
- Profiles on Claude: `PROFILE_BACKEND=claude_lane` and `PROFILE_QUOTE_TAGS=true` since 2026-11-29. After the first nights read the `profile_refresh` events (`claude_drafts_kept` against `eligible`), `lint_hard_fail` counts, a few profiles written in incremental mode, and the sweep's converted bullets.
- Event search (2026-12-12): after a week read the `ask_event` spend rows, the scoreboard's latency for news and follow-up stock turns (they now wait for the reading), the `reading: ... the event searched in code` routes in the ask log with their posted lines, and the room's reaction to them. Count how often the search ended `unverified` or `no_data` on a real event. Not built: the value of a warrant sold with a share, and the `stake` fact.
- /ask order of work, measured 2026-12-10 (the first nightly room read joined to the structured readings, 339 answers of 11-09 to 12-08): stock questions on the catch-all landed 47 of 50, so the stock plan is NOT extended to the catch-all. The purchase-value question (audit 16 A1) is 2 of 1,155 logged questions, one incident, and waits for a second case. What fails is a long tail of one-offs, most with a fix already pinned. So the work is the loop: read the nightly list, fix the cause, add the replay test. Next domain when a pattern shows: the room (member records and positions).
- Room outcome measure (2026-12-09): after the first nights read the `ask outcome read` log lines (read, failed, did_not_land) and run `scripts/room_outcome_report.py` (the finish-line block is first). At each audit, add the new rows and the newly flagged answers to `tests/test_findings_replay.py`. Not built: a replay of the stored turns in `/data/ask-ledger/` on the worker, which would cover the tool payloads the in-repo cases cannot carry.
- Evidence ledger: after a week of Trace lines, read the scoreboard's share of answers with a fact that has no source, by shape, and the latest cases. That decides step 1's order. Step 2 (compose in shadow) replays `/data/ask-ledger/`.
- Triage on the lane (`TRIAGE_BACKEND=claude_lane`): after the first research day with it on, read `bridge_ingestion_state` by status and fallback reason (LOW notes should end `completed` within minutes, nothing should time out), the day's priority mix against the usual (about 45% LOW, 26% HIGH), the count of `pdf_triage` calls in `gemini_calls` (near zero outside the pulse window), the readers' folder for the day's HIGH notes, and the Claude allowance used.
- Pulse gate in enforce mode since 2026-12-01: a refused pulse lands in `pulse-output/delivery-failed/` with a `qc-reviews/*.gate.md`. If one was a faithful copy, widen `pulse_seal.normalize`. The transport is code since 2026-12-02 (`pulse_driver.py publish`), so a refusal now means the text changed between compose and publish, or a file reached `pending/` some other way.
- Omnipulse drop: read the first editions' `dropped` records. If the sentence after a drop reads badly often, the options are a rounding rule in the check (a pulse figure that is the card's figure rounded) and a second re-ask that names the sentences about to be removed. Neither is picked.
- /ask structural fix 2: a general figure-provenance check (every figure in a factual answer must appear in a tool payload or grounding snippet, else one grounded retry, else strip), replacing the per-shape `unforced-*` validators. The pilot's citation verifier already has the matcher.
- Pilot headroom (plan section 5): answered by the 2026-09-15 weekly-limit outage (pilot plus pulse did not fit one week with Opus readers); readers moved to Sonnet 2026-09-16. Runner minutes are measurable and were 630 for readers alone on 2026-09-04.
- Prompt diet continues as router shapes retire prompt text (policy at the top of this file).
- Calendar refresh (`CALENDAR_REFRESH_ENABLED`, off): before re-enabling, give the 7:30 AM job a row-level merge that keeps the 3 PM priced moves (`calendar_posts.lineup_json` exists for this and is never written). Rebuilding from pre-market chains downgrades priced rows to dashes.

## 2026-12-29: the owner's review of 21 /ask answers, three fixes

The owner graded the 21 answers of 12-21 to 12-28 (8 good, 5 adequate, 8 poor) and picked three small fixes and a 60-answer sample over a development cycle. No model call and no prompt text added.

- **"U.S." read as a ticker.** `reply_parent_tickers` took a bold "**U.S." in the bot's own answer as Unity (U), and a reply about memory stocks was routed on it. One lookahead. Replayed over 2,524 logged questions since 05-18: 2 routes change, both losing a false ticker (the other was "**C.J." read as Citi).
- **US market hours.** `world_clock.us_clock_note` gives the hours, holidays and early closes from `world_context`, so the search-only retry stands down. It answers only when the hours are the whole question: 5 of the 2,524, all of them hours questions.
- **An option price when nothing is quoting.** The chain result names the contract the asker named, the day it last traded and its in-the-money value. The split into in-the-money value and the rest is given on a live quote only, because a last trade and the underlying's price can be hours apart.

Two code review passes found twelve faults in the first version of the last two (Europe's hours answered with New York's, one stock's strike read off another's chain, a January contract priced on today's). Each is a test in `tests/test_ask_review_2026_12_29.py`. Not run: the live harness, which needs the owner's machine.

## 2026-12-29: the pulse is written for a phone, from one style guide

The owner reviewed the pulses of Dec 23, 24, 28 and 29 and four revised editions, and approved five changes. A sixth, checks that could block a pulse, is a separate change whose false positives are measured first.

- **One style guide.** `voice_rules.EDITORIAL_STYLE` reaches the classic writer, the classic editor and the Omnipulse editor. It is 430 words.
- **Conflicting instructions removed.** The writer's template went from 11,222 words to 1,214 and the editor's rules from 11,498 to 3,495, the shared voice contract included. Gone: the tabloid headline, the dictated opening sentence, the five-part story arc, the three brief shapes, assigned closing styles, the demand that every story end on a trade, level or date, the minimum number of themes, and the rule that each theme covered by three banks must appear. Theme coverage is information now. The lint kind `source-prefix`, which refused "Goldman expects", is gone, and so is the repair that turned it into "In Goldman's view".
- **Checks deleted, none added.** `contrarian-buried`, `underweighted`, `top-3-theme-missing` and the discovered-theme check each made the writer publish a subject.
- **Presentation.** The last close and the morning's readings are two labeled groups. The time is in small type. Discord splits a long section between stories. The names readers see are set at display.
- **Section name.** The routine fires at 14:00 UTC, which is 9 AM in New York in winter and 10 AM in summer, after the open. So the first section is "This morning" and not "Before the bell".
- **Analyst calls.** Only a call that is new: started coverage, an upgrade, a downgrade, a changed target.
- **Missing figures.** A release whose time has passed with no figure in hand is "scheduled for 8:30 AM ET, and the figure isn't available here yet". It used to say the number had printed.
- **A bug found on the way.** The session label compared "9:30" with "10:04" as text, so the backup pulse was never told the market was open.
- **What the writer is told about earlier editions.** Both writers read the stories of the last five posted editions (`RECENT_EDITIONS`). The classic writer had none and the Omnipulse editor three.
- **Replayed before the pull request.** Dec 18, 21, 22, 23, 24, 28 and 29 through both paths, 14 editions, no hand edits, each day given the editions the same path had written before it. 910 to 1,148 words against 795 to 2,150 published. No hard validator fault and one sentence dropped by the citation check. The outputs quote bank research, so they are not in this repository. What the replay changed: length guidance for the calendar and the Omnipulse body (a first round ran near 1,200), reasons in analyst calls only when they read as plain English, share-class wording off company names, and five earlier editions instead of two and three, after both paths repeated a subject from three and four editions back. A second run of Dec 24 with five had neither repeat.
- **Seen in the replay and not fixed.** The Omnipulse editor is given no market prices, so on Dec 28 it built a story on an index level from a week before, dated but passed by then. A presidential statement of Dec 24 on the chip bill reached no input until Dec 29, so both paths ran an out-of-date state of it on Dec 28.
- **Question headings.** The guide allowed the main story's heading to be a question, and all 14 were. None of the owner's reference editions has one. It now asks for a statement.
- **The citation check worked against the style.** It refused five sentences that credited a bank whose work a news site had relayed, all five right as written, and the re-ask had the editor credit the site instead. The check now accepts the bank named in a news site's card or title, and the style guide says to credit the bank and never the site. Both came after the replay, so its outputs still name the site in four Omnipulse editions. A second Omnipulse run of Dec 29 with the final text named no site, had statement headings and picked up the power auction result the first run had missed. The check also refused 22 sentences for a figure cited to a brief and not to a card. In at least 13 the figure was in the brief the sentence cited, and the editor answered by deleting it. That rule is unchanged: it belongs with the separate change on checks.

## 2026-12-29: the Omnipulse editor is given the last closes

The replay of Dec 28 built its main story on the S&P 500 close of a week before, because the editor saw no market prices. The worker now writes the last five closes of the S&P 500, the Nasdaq-100, the VIX and the 10-year yield into `pilot/coverage/published.json`, the file that already tells the editor what was posted and released (`research_coverage._closes`, one read a day from Yahoo's daily bars, a day still trading left out). The pack shows them as LATEST CLOSES, and `editor.md` says to test an older level against them and to print none of them. No feed, no block: the edition runs as before.

Replayed on Dec 28 with the same evidence: the edition reported that the index had closed above a level a bank had not expected it to pass, left the week-old close out, and passed the citation check first time with nothing dropped.

## 2026-12-30: the Omnipulse editor on the model the style was tested on

**The replays of 12-29 ran on Claude Opus 5.6. Production's editor was pinned to Opus 5, and that was not noticed until the first live edition.** That edition had the new layout and 944 words, but its stories read like the old ones: several subjects in the main story, lines that only grade the next one, and briefs in one block. Read against its sources it also had one statement backwards (hedge funds "have leaned less long on roughly 93% of days", where the note says they lean less long now than on 93% of days), two stock prices from the week before (Equinix and Arista, which the closes do not cover), and a basis trade's "flat to negative" turned into "flat to nothing". The citation check passed all of it, because every figure is in a cited card.

The same prompt, rebuilt from the branch as it stood before the edition (169 notes, 1,458 items, the same counts as the live run), was run once on Opus 5.6: one subject in the main story, short paragraphs, dated levels, none of the four faults. The live edition also said the chip bill had been signed, which was false (corrected the same day), and the rerun did not. One run on one morning, so this shows a likely cause and not a measured gain. `MODEL_EDITOR` is now `claude-opus-5-6`.

## 2026-12-30: what /ask's Gemini settings do, measured

The owner reviewed the API settings and asked for three things at once: confirm the live parameters, connect tokens to each question, correct the temperature assumption. Read from `gemini_calls` (28 days, 679 rows under `ask`, 480 of them full answer calls and the rest the two-word classifier) and Google's docs and bill.

- **Temperature does nothing on 3.5 Flash-Lite.** Google's page says in-range values are ignored with a 200 and no warning. /ask's 0.3, the classifier's 0 and the retry's 0.7 were never in effect. The fields are now dropped from requests to 3.5 and later. Answers do not change.
- **Thinking budget 2,000 is a soft target.** Median 179 thinking tokens a full call, 90th percentile 1,153, highest 4,137.
- **The 5,000 ceiling was reached twice, both on the chart of 2026-12-29, and not by thinking.** The first call spent 173 tokens thinking and 4,823 writing. The retry, with its thinking budget cut to 512, spent 305 and 4,691. The posted line said it had thought itself in circles.
- **The ledger was short of the bill on input.** Compared per UTC day with the billing export: output and cached input match to the token on 12-17, 12-18, 12-20, 12-21, 12-22, 12-24, 12-28 and 12-29. Input matches on 12-17, 12-20, 12-21 and 12-22 and is short by 57K, 15K, 28K and 121K tokens on 12-18, 12-24, 12-28 and 12-29. Google reports what its own tools (search, Python) feed back in a field of its own, and the ledger did not read it. That this field is the gap is an inference: check it against the bill once the new rows are a few days old.
- **Not changed:** the thinking budget, the output ceiling, the empty-answer retry. Levels by kind of question are configuration 2 of the model comparison sandbox, and the chart work owns the retry.

## 2026-12-30: the daily review becomes the product quality manager

The owner read all 44 /ask answers of Dec 28 to 30 and found failures nobody had reported. He asked for a morning check that owns quality, so that he never has to read the logs, and for the bot's humor and awareness of the room to be protected like its facts. He approved the design on a card the same day.

**Why failures got through.** The review could only fail an answer for a false fact, a failed lookup, private data or broken text, so it noted several poor answers and passed them. It checked figures and not reasons. It was set for 15:00 UTC and GitHub started it 4 to 9 hours late on each of the last 14 days, so its report never existed at 8 AM Pacific. Nobody reported on it.

**What changed.** Two rubrics, one for facts and one for banter, over whole conversations. Every answer since the last complete review is handed over by code, and the run fails when one has no line in the private ledger. The Pulse review checks every claim and says what the check before publication let through. The worker starts the job at 14:35 UTC. The 8 AM task confirms each serious finding, applies the intervention policy and sends one message. Replaced: the four-category instructions, the Pulse spot check, the monthly 30-answer sample and the weekly check. The model (Sonnet on the subscription) and the nightly room read are the same, and there is no new job or paid call. The ops pings stay for two weeks.

**Measured before it was built**, on past days by the reviewer's own model, blind to my grades. Five days both versions had read: the old instructions flagged 5 of 17 poor answers, the new ones 15. Of 12 serious Pulse findings 7 held on checking, which is why the 8 AM task confirms a finding before it is reported. The banter rubric took three rounds: the first failed 19 of 29 banter answers, the second graded advice on hurting people as a dull joke, and the last has a safety rule that does not ask how realistic the advice is. On two days of heavy banter not used to write it, it failed 10 of 22 where I had failed 1. Nine were new to me: seven are real and two are taste.

**Found on the way, not fixed here:** the figure check, the search-only retry and the unit-cost check spoiled jokes in five conversations between Dec 3 and 29, and three of the five were labeled FACT, so the label alone cannot exempt them.

## 2026-12-30: charts drawn by code

The owner wants charting to be what sets the bot apart, and asked for a retrospective first. Read: 2,557 logged answers since 05-18, 1,546 of them since the bot could draw (07-29), 25 with a chart. Nobody asked for a chart in words between 07-30 and 12-29. Then three members sent ten chart messages in under two hours, and seven got an image.

What went wrong in those ten, from the logs:

- **The model typed the data.** One chart plotted the S&P 500 at 6,910.5, 7,120.2 and 7,310.8 for July to September. The closes were 7,489.72, 7,686.14 and 7,651.54. The correlation posted from them was 0.14, and the real closes give 0.40. The route had taken the price tool away from that turn.
- **One request ran out of output twice.** The call read 57,668 tokens, 368 price bars among them, and stopped at the ceiling after 4,823 tokens of writing and 173 of thinking. The retry reused the data but had no Python, so it could not draw. Those two are the only calls of 480 in 28 days that hit the ceiling, so the ceiling is unchanged.
- **A follow-up lost the count.** The same months were 155, 135, 109 in one chart and 926, 776, 483 in the next, because the query was written again.
- **Two charts were posted under words written after them** by the web-search retry.

The change is the `draw_chart` row in CLAUDE.md. Replayed: the request reader fires on 11 of the 2,557 logged questions, all real requests. The analysis directive now reads the asker's own words and not a quoted article: it fired on 218 logged turns and fires on 108, none of them new, and the 110 dropped all matched quoted text. The analysis directive is about 1,000 characters shorter. The system prompt is unchanged. Three code reviews found 39 faults before the first push. The worst were months drawn as weeks when a reply asked for "weekly", BTC drawn as a trust that trades under that symbol, and refused figures accepted on a second try because the refusal had repeated them. Not measured: the model's use of the tool in the live channel. Later phases (charts nobody asked for, room analytics, a look at the finished image in the morning check) are in the owner's plan and are not built.

**The live test, the same evening (12 questions once through the real pipeline and model on the worker, results in the private repository under `charts-test/results`):** all 12 posted a chart in 5 to 12 seconds, and every follow-up kept its data. Seven were right in the chart and the words. Five were not, so nothing was merged:

- **A year-to-date change started from the wrong day.** Weekly bars took the bar before the week of Jan 1 as the base (the close of Dec 26): the Nasdaq 100 read +7.12% where the year to date was +8.79%. The base is now the last daily close before the first day.
- **A title said the opposite of its chart:** "equities grind higher" over SPY down 4.42%. The model had sent it with the request, before it saw the data. Such a title is now left off and asked for again.
- **Two correlation answers oversold r = 0.64 over six months** ("track closely", "peaking together", where the peaks were August and October). Code now hands the model that reading.
- **Ten yearly prices from the model's memory were credited to a surgeons' society** whose published fees are different figures. Unverified values are now called an estimate and credit nobody.

Not fixed in code: one sentence said Bitcoin spent the whole second half in a deep drawdown, when it was 1.5% below its January level in late September.

**Second live test, the same evening: 5 of 12 right, so not merged.** Every plotted price and count was right again. The misses:
- **Four charts said something false in words.** The count of one word was titled as if it were all chat volume, and an unfinished month was called the low.
- **"Now just since october, weekly" drew nothing.** A range and a bar size together were not read as an order.
- **Ten made-up prices were stated as real.** The call marked them invented and credited a source.
- **The joke chart lost two bar names** that did not fit under the bars.

The owner picked one structured check on the words over more word patterns. `discord_bot/chart_words.py` asks the /ask model what each title, note and sentence claims and what it rests on, and code drops what the drawn figures or the turn's facts do not carry. A joke makes no claim and stays. About a tenth of a cent a chart. The other causes are fixed in code: a count's unfinished first or last bar is no low and is in no correlation, typed dates in a query are refused, and bars whose names do not fit are drawn sideways.

**Third live test, the same evening: 6 of 12 right, so not merged.** The word check ran on 10 of the 11 charts and removed nothing. Three of those charts said something false: Bitcoin "dragged straight down" through a half in which it was 1.2% below its start in late September, NVDA's peak given as $234 over candles that print $243.37, and r = -0.30 called a textbook inverse correlation. The other three: a correlation under a chart was refused five times because the model typed the count and the index by hand, "weekly" was drawn by the day, and a joke chart's bar names were cut.

The owner picked: code writes the title and the facts, the model writes the joke. The check is deleted, not tuned. The code-written titles and sentences were rebuilt from the stored figures of all 36 answers and read one by one, with no model call. What that cannot show is whether the jokes land under the new instruction, because the old one asked for sentences with figures in them, and most of those are now dropped. Known limits: the joke filter reads words, so a false claim in words it does not list passes. A chart that mixes real and invented series keeps the model's words. A joke with a figure in it is lost. What a chart leaves out or stands in for goes in the tool's `caveat` field, which code posts, so a model that says it only in its reply can lose it.

## 2026-12-30: the omni-calendar review, checked against the posted sheets

The owner passed on an outside review of the calendar. Each claim was checked against the code and the 60 sheets with a stored lineup (10-05 to 12-30).

**Held up, and fixed.**
- **A report time nobody confirmed was stated as fact.** The sheet put such a name under After Close with an asterisk, and the X caption had no asterisk: 21 of 60 captions did it (HSBC, BHP, ARM, PDD, GameStop, Conagra). Of the 49 rows, compared with Yahoo's report dates, about 5 were after the close that day, about 6 before the open, about 20 on another date, and the rest could not be told. The sheet now has a "Time Not Confirmed" section, the caption leaves those names out, and /ask's slate line says it. Rebuilt with the new code, 0 of 60 captions state one.
- **A large name only Finnhub lists** is dropped when Yahoo dates its report elsewhere, close to the rule Nasdaq-only names have had since 12-01. Yahoo silent, down or listing only an old report keeps it.
- **ISM's 2027 dates** are in the schedule, from ISM's own page. They matter for a Friday sheet covering a Monday, which is past the live feed's week.
- **The Nasdaq-100 list** was a year old: 17 symbols joined and 15 left. Over 38 past days it would have changed the conference rows on 6 or 7.
- **An implied move could come from the wrong expiry** when Yahoo's second reply no longer listed the one asked for. No record says whether it ever happened.
- **A tall day was cropped at 1,620 px.** It had not happened (the tallest needed 1,618). Three of the 60 sheets are now 1,642 to 1,644 because of the new section.

**True of the code, no effect in production.** The refresh faults: the refresh has been off since 09-02, by the owner's choice, and there is one channel. CLAUDE.md said it was running, which is corrected. Finnhub down means no earnings section: 0 of 60 sheets.

**Left for the owner:** the redesign, past earnings moves, room relevance, a weekly sheet, conferences beyond the Nasdaq-100. For November 2027: `fed_projections.PROJECTION_MONTHS` expects a December meeting, and the Fed's 2027 calendar has none.

## 2026-12-30: the morning check says when Gemini stepped in for Claude

The owner asked why Gemini had to read so many research notes in December and why the health check never said so. The check did not cover it. It now counts, from the worker's log, the notes each of them finished, and reports it when Gemini took at least ten and more than 1 in 20, with the cause. The nightly member profiles are covered the same way. Tried on the seven days to 12-30: Claude 422, Gemini 7, all seven after three failed attempts, so nothing to report. The roughly 305 notes of 12-01 would have been.

## 2026-12-30: cost checks in the morning health check

The owner asked for cost anomaly detection in the health check: "unexpected spending and wasted work across the entire system", quiet when normal, with a weekly summary. The thresholds are the cost audit's of the same day. The worker writes `cost report |` lines from the existing 4:20 AM ET job, and the 8 AM check reads them with Google's billing export and Railway's memory metric. No new job, no paid call.

- **Replayed on December:** daily spend fires on Dec 1, 8, 9, 15 and 16. The theme rebuild loop fires on Dec 8, 9 and 15 to 18. Memory fires on Dec 28, from the weekly cleanup's leftover file. No spend or theme check fires from Dec 19 on. The unrecorded-spend check was tried by hand in the audit (Dec 8, 9 and 15), because the call ledger cannot be read from the cloud.
- **Dropped as a check of its own:** the same note read by Claude and Gemini. It can only happen when Gemini stepped in, so it is part of that line.
- **Provisional:** the $5 a month for test runs is the audit's figure, for the owner to change.
- **Known limit:** the ledger prices cached input as full input, so it runs a little high and a small unrecorded amount can hide behind it.

## 2026-12-30: the cost audit, the weekly VACUUM and a test-run budget

The owner asked for a read-only audit of what the system costs. Google's bill for 11-30 to 12-30 was $25.90 at list price: about $8.40 of normal production, $8.80 of test runs (12-08, 12-09, 12-13, 12-15), $4.80 of Gemini reading notes for Claude (12-01, 12-15 and 16), $3.00 of theme embeddings rebuilt every 20 minutes until the recycle limit was raised on 12-18, and $0.90 of the retired 3.8 Flash judge. Railway was $10.93 for the period to 12-23.

**The weekly VACUUM left about 0.5 GB in billed memory.** On 12-27 at 09:45 UTC the container went from 1,170 to 1,679 MB in a minute while both processes stayed flat, and stayed there until the deploy of 12-29. The other three December Sundays show the same step, about 142 hours in all. VACUUM writes the whole database through the -wal file, SQLite keeps the file at that size, and Railway bills its cached copy. `vacuum_db` now empties it with `wal_checkpoint(TRUNCATE)`. On a 198 MB test database the file went from 199 MB cached to zero. Worth about $1 for December and up to $5 in a month with no deploys. To check: memory at 11:00 UTC on Sunday 2027-01-03 within about 100 MB of 09:00, and `'wal_busy': 0` in the `weekly VACUUM` log line.

**Test runs now have a budget** ($5 a month, the owner's choice, in CLAUDE.md under Cost Monitoring). The December runs used bare clients, so none of them was in the call log.

Looked at and left: a persistent embedding cache (theme grouping is about $0.40 a month since 12-19), sending late notes to Claude after the pulse closes (the backup pulse needs them sooner), /ask prompt caching (52% of its input is already cached).

## 2026-12-30: a shorter omni-calendar, built, replayed and wired in

Owner's second calendar review of the day: cut clutter, rebuild the 60 stored
sheets offline, keep production unchanged until he has seen them.
`report/calendar_editorial.py` picks the rows and records a reason for each
one it leaves out. `report/calendar_sheet.py` draws the phone sheet and writes
the X caption from the same selection.

- Replay of 10-05 to 12-30: 1,027 rows became 164. All 44 always-show economic
  rows are kept, low-impact rows go from 160 to 7, 15 days read as quiet.
- The old sheet's 15-largest cut had left off names the room was discussing.
- Room interest uses only messages from the 14 days before the post. Chat after
  the post was used to check the result: of 55 reporting companies three or
  more members then discussed, the new sheets carry 47 and the old carried 42.
- The $200B line, the three-member rule and the 14 days were set on these same
  60 days. Treasury refunding and foreign central banks are in no feed.

**Wired in the same day, after he had seen the 60 sheets ("Build it as
proposed").** `report/calendar_post.py :: build` is the one path to a calendar
post. It takes every reconciled company (`build_calendar_day(full=True)`),
counts the members and banks that named each one from the database, lets `edit`
choose, and only then asks Yahoo for implied moves, so a night fetches fewer
option chains than before. No model call. A signal that fails costs that
reason and never the sheet. Replayed over the same 60 days the wired path gives
162 rows: the approved 164 less two mid-size companies whose third "member" had
only replied to a message naming them. One of the two was then discussed, so the
later-discussed count is 46 of 55, not 47.

- `calendar_posts.lineup_json` keeps the shown names under `bmo` and `amc`,
  every release under `econ`, and a new `edition` block with each reason and
  each row left out. /ask reads the feeds itself and is unchanged.
- A quiet day now goes to X, because it has something to say (the next major
  releases). A sheet with nothing under its heading still does not.
- Found by the code review: one bank under several names counted as several,
  FRED's names (used when ForexFactory is down) did not match the release table,
  and a release the agency had moved would have been announced on its old date
  from the table in `world_context.py`. The live feed now wins that conflict,
  the release is left out and the log carries a warning.
- `CALENDAR_FULL_SHEET=true` on the worker returns the long sheet.

## 2026-12-30: a page of instructions for jokes, and the sandbox it was tested in

The owner graded 47 blind answers in five quizzes. No model beat Flash-Lite by
enough to pay for, so the work moved to the instructions (`model_eval/`).

- A full style page on every turn: he picked today's bot 6 times, the page 5.
  It won on room jokes and lost on follow-ups.
- A page for jokes only: page 7, today 3, neither 2, median 18 words against 33.
  Twelve jokes, one run each, so a sign and not proof.
- The page tells the model to leave real questions alone. It did not: three of
  four earlier follow-ups came back as a joke. Code decides now
  (`discord_bot/jokes_guide.py :: applies`).
- The page shipped here differs from the one he picked in its three example
  lines (the originals came from the room, and this repository is public). Ten
  of the jokes were run again under the new wording: 11 to 18 words, no lists.
- Known: it can still stretch the truth about a member, as today's
  instructions do. In the quiz answers three of its seven wins held a wrong
  detail, and in the rerun it placed Valaris in London.
- "Give me some broke calls" got a joke in the quiz and he liked it. In the live
  bot that is a request, so it keeps today's answer.
- This adds about 2,500 characters to about one turn in ten and removes none
  from the prompt: the tone dial and register text still serve the other turns.

## 2026-12-31: what counts as a win

/ask said a member averages +16,343% over 212 wins. It had read the
`trade_scoreboard` view, which counted every row with a gain as a win: of its
1,064 wins, 440 were screenshots of positions still held. Two of them were a
quote card's change for the day, over a million percent each. The owner had the
whole ledger audited and set the definitions now in CLAUDE.md (realized exit,
winning trade, winning callout) and the order of work: this change first, then
matching, duplicates and reprocessing, and the trader rank's formula last.

- Deleted: the view, its smoke test, and every result column from the model's
  SQL. In 192 days of logs most of its SQL over the trade tables was a win rate
  or an average gain counted from raw rows.
- Replayed over the backup of 12-30 08:20 UTC, 30 days: 71 wins and 10 losses
  become 55 and 9. 119 stored rows change: 29 exits become positions held, 9
  become partial sales, and 81 others had a percentage that was not a result.
  50 of the figures removed were share counts. The rank formula is untouched:
  six members lose trade points and 11 of 61 places change. The table of every
  member went to the owner, not into this repository.
- The replay found what the tests had not: "closed some perps" was read as part
  of one position, and "I'd like to sell" as a sale. Writing the tests found a
  third: "Unrealized PnL(ROE)" was read as ROE.
- Banter: no change. Roasts, boasts and "who's the biggest loser in here" still
  go to the model. Over 1,816 stored questions no route changes.
- The first expiry sweep after the deploy corrects the stored rows of the last
  120 days. Older rows are read through the same rule when the biggest win is
  asked for, and nowhere else.
- Left for the next change: the contract key has no expiry and shares have no
  lots, one trade posted twice, gains worked out from the wrong logged entry,
  and one caption read for several tickers.

## 2026-12-31: which entry a sale belongs to

The second ledger change of the day (the owner's order: win rules, then this,
then the trader rank's formula). A contract had been a ticker, a strike and a
type. A strike bought every week was one long trade, so an entry that expired
unsold read as closed by a later week's sale, and a sale was measured against
the first price ever logged for that contract.

- One position is now one contract with its expiry, or one lot of shares. The
  index and its weekly root are one contract: 19 positions had been split
  between the two. One sale posted twice counts once.
- Replayed over the backup of 12-31 08:20 UTC, 30 days: 59 wins and 8 losses
  become 59 and 7, positions expired with no exit posted 132 to 137, and
  last shown at a gain 37 to 49. Whole log: 298 wins to 291, 15 losses to 14.
  Two members swap places in the trader rank and nobody else moves. The formula
  is untouched. The table of every member went to the owner.
- Stored rows: the evidence rule of the morning covered 120 days and now covers
  all of them (248 rows change, mostly May to August). Five results had been
  computed from another trade's entry: three are corrected and two removed,
  because their own entry was posted
  with no price. A second run changes nothing.
- Deleted: the first-price lookup in the watcher, the SQL state machine behind
  the "currently open" list, and the read-time evidence rule for the whole log.
- The code review proposed three joins the log speaks against, so they are not
  built: a sale with no expiry closing a contract that expired the day before
  (both real cases were new contracts at a live price), a sale two weeks after
  an entry with no expiry (the one real case was another contract), and trusting
  an entry price near the strike (it is the stock's price).
- /ask: no route changes over 896 stored questions. Banter: no change.
- `tests/test_chart_words.py` now fixes its date. Three of its tests would have
  failed from January 1, and a red run stops the deploy.

## 2026-12-31: the pulse reads the whole news feed, not the newest 15 stories

**The 12-31 pulse said the contents of the Fed minutes were "not in hand" 19 hours after their release.** The story was in the feed. `fetch_news_snapshot` cut Finnhub's reply to its newest 15 stories, and overnight world news had pushed the window back only to 3:25 AM ET. The minutes were 52nd of 100.

Earlier mornings, rebuilt from the news blocks of successive context dumps: on 12-18 Micron's results were past the cut, on 12-24 the market's reaction to the inflation report, and on 12-28 the president's decision to let the chip bill become law unsigned (that edition printed his older "We'll see").

The cut is gone. Every story the same one request returns inside the 48-hour window goes in, at most 100. A Reuters summary that repeats its headline is no longer printed, so the block grows from about 3,000 characters to about 12,000. No request is added. The opening was edited again offline for 12-28 and 12-31 with the full list, one run each on Opus 5.6: both picked up the missing fact, and both openings stayed within length with no unrelated world news in them. The routine's own model was not tested. Known limit: Finnhub sends about a day of news, so on a Monday Friday's stories may be gone.

2026-12-31 the Evidence block under jokes (owner approved the fix). The block
was added whenever the model had looked a member up, and an answer with no
rank word in it got both ranks. Three such posts in 28 days: 12-03 05:18,
12-30 00:27 and 12-30 20:21.

- `rank_evidence.wanted`: all three were lookups of one member. Such a lookup
  now needs a rank or a count in the answer, or a question that asked for one.
  The question half goes past the proposal and keeps the rule of 09-26 (a
  member who asks for a rank gets the record) when the answer words the rank
  in a way the patterns miss. A ranking keeps its record with no word read,
  because it runs only when the conversation asked for one.
- The Data line leaves the lookup out when the block is left out.
- Replayed over the 2,573 logged answers since 05-18, 45 of them with a member
  lookup that returned data. Of the 8 posts that carried the block, the three
  jokes lose it and the five others keep it. Of the 37 with no block (most from
  before it existed), 34 state or asked for a rank or a count and 3 would get
  none, all roasts.
- The code review broke the first version, which read words for every lookup
  ("in the first place" was a rank, a stock's 147% was 147 messages, "one win"
  was no count). Each case is a test.
- /ask: no route, prompt or model call changes. Banter: three posts lose a
  footer, and no joke's words change.

## 2026-12-31: a scheduled workflow start is tried again when GitHub fails

GitHub answered HTTP 500 to the worker's 14:35 UTC start of the daily review.
Nothing tried again, and the review has had no clock of its own since 12-30, so
it did not run until it was started by hand at 16:26. It was the only failed
start in seven days of log. The Omnipulse editor's one start a day (13:55) goes
through the same call and would have cost the day's body.

`workflow_dispatch.dispatch` takes `retry_waits`, and every clock slot passes 15
and 60 seconds. It tries again on a 5xx or a lost connection, not on a refusal
(401, 403, 422), and not when the workflow has a run created since the first
try or GitHub cannot say: a second editor run would rewrite an edition the pulse may already have
taken. The analysis lane asks on its own five-minute clock and is unchanged.

## 2026-12-31: Nasdaq's earnings calendar stopped answering, and Yahoo dates the reports

The first short calendar went out on Discord and X at 3 PM ET for Monday, Jan 4:
a quiet day, which is right (Finnhub lists nine small companies and funds, and
ISM's own calendar puts its manufacturing report on Jan 5). Its log had one
warning, and it was the third day running: Nasdaq's earnings calendar timed out
at 3 PM on 12-29, 12-30 and 12-31. It answered on 12-28. From the cloud every
page of nasdaq.com hangs the same way, with any headers. The cause is not known.

Without it Finnhub's date and session went out unchecked. Against the companies'
own announcements Finnhub is wrong on the first big day of the season: Delta on
Jan 11 (announced for the 12th) and JPMorgan after the close (announced for
7 AM). It has no row for TSMC. On the 60 replayed sheets 9 of the 111 companies
came from Nasdaq's list alone.

`calendar_post._date_by_yahoo` runs only when Nasdaq did not answer. For each
name the sheet could show, Yahoo's report dates decide the day and the session:
a name on another day is dropped, one Yahoo has no date for is left out as
unconfirmed, and one it puts on this day is added, from Finnhub's rows within
eight days and from the list of names always shown. When Yahoo answers for
under half of them it is down too, and Finnhub's rows stand.

- Checked: Yahoo has the same date and the same session for all 111 companies
  of the 60 sheets (its past dates, so this shows its record and not its
  forecasts). Forward, Jan 11, 12 and 14 were rebuilt: Delta moves to the 12th
  before the open, and the 14th reads TSM, JPM, MS, WFC and C before the open.
- Cost: about 75 free Yahoo requests and four free Finnhub ones, under a minute, on a
  day Nasdaq is down and none otherwise.
- Known limits: a company neither in Finnhub's rows nor on that list is missed
  (PM and NVO of the nine). /ask's earnings slate still reads Finnhub alone on
  such a day and says the dates were not checked.
