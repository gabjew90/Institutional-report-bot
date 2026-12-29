---
name: quality-audit
description: Check the bot for consequential problems (a false fact, a failed lookup, a missed or broken post, private data posted) under the intervention policy of 2026-12-16. Use when an ops ping or the owner reports a serious mistake, at the start of a working session when the last check is over a week old, and when the owner asks for an audit, a QC pass, or "check the QC queue".
---

# Quality audit

It looks for four things and leaves the rest: **consequential factual errors,
retrieval failures, publication failures, privacy breaches.** It also keeps
the work itself small. "Nothing to act on" is a good result.

## What is acted on

**At once:**

- a false fact about the market or a person that someone could act on, or
  words or calls credited to a person or a bank that are not theirs
- a lookup that failed in a way the reader could not see: the wrong company,
  member, team or period answered, or "no data" where the data was there
- a scheduled post (pulse, calendar sheet, print alert) missing, late or
  materially wrong
- private data posted, a security hole, lost data

**Bad data** is corrected where it is stored, and its cause found. One wrong
record is no reason for a new safeguard.

**Two separate incidents of one mechanism within 28 days** are investigated:
severity, how often, what a fix gains, what it adds, what it could break.
"Leave it" is a valid outcome.

**Everything else is left.** Style, tone, length and taste are not logged.

A fix is one change that names what it replaces, with one test that fails
without it. A change to routing or to a line code posts goes through
`scripts/ask_replay.py` first (free, commands in its docstring) and every
difference is read. A dearer model, a paid run or a new job is the owner's
call.

## The check (minutes)

```bash
export MSYS_NO_PATHCONV=1
railway ssh "/opt/venv/bin/python scripts/room_outcome_report.py" 2>/dev/null   # no ssh (cloud): the 4:20 AM ET run logs the last 30 days as "room outcome report |" lines
railway ssh "/opt/venv/bin/python scripts/quality_audit_collect.py --since <last check> --only prints,calendar,ingestion,grader" 2>/dev/null | grep -v "^Using SSH key"
```

1. **The daily review's queues**: `grader_queue` in the output, and
   `pulse-output/findings-queue.md` in the private repository. Check each
   entry against its source before believing it, then mark it `[fixed
   <commit>]`, `[logged]` or `[false alarm]`. The owner is pinged about an
   entry nobody has marked.
2. **The report**: missing scheduled posts, and the latest answers the room
   called `wrong`. A small model reads the room, so read the answer itself.
3. **Prints and calendar**: anything missing, late or wrong against the
   agency or Nasdaq.

A claim is **verified**, **contradicted**, **unsupported** (its evidence is at
hand and does not carry it) or **insufficient evidence** (the evidence is
missing). The last is neither an error nor a pass. Say what was missing.

**No other routine checks.** A further check is added only for an incident,
and it ends with that incident.

**Verify a change in production** when the event it was built for next
happens (the next decision day, the next print, the next question of that
kind), not by a separate run. Write the result on the queue entry or the
quality-log row it belongs to.

**Search-only retry, through 2027-01-18** (owner, 2026-12-21; the retry was
left unchanged that day): count the answers whose Route line in the ask logs
reads `retry: in-voice` or `retry: bare-probe` since the last check (the ask
logs are on `pulse-data` in the private repository), and for each one say
whether the posted answer was better, worse or no different from the raw
model draft above it. Log the counts in the quality-log row. A worse one is
an incident like any other. Do not remove or narrow the retry because of one:
reassess its net benefit from the running tally (2026-12-01 to 12-21: 5
worse, 3 better, 1 wrong both ways, 10 no different, of 19 that replaced the
draft).

## The sample (monthly)

```bash
railway ssh "/opt/venv/bin/python scripts/quality_audit_collect.py --since <30 days ago> --only asks --monthly" 2>/dev/null | grep -v "^Using SSH key"
```

Thirty answers in three groups (owner, 2026-12-21), each answer tagged
`sample_group`: **15 numeric** (random answers that state a figure) and **10
non-numeric** (random answers with no figure: a date, a cause, a denial, who
said what), drawn first from every answer, then **5 risk** from the answers
left (a search-only retry replaced the draft, `trace` has an unsourced figure,
denial or quote, or the room read it as not landed). Drawing the random groups
first keeps answers at risk in them at their true share. Check each claim against its origin, never the
answer's own footer, and count the answers a reader could act on and be wrong.

Report the three groups apart, each with its size: "numeric 1 of 15". Only
the two random groups estimate how often the bot is wrong. The risk group is
picked for trouble, so its error rate says where to look, not how common
errors are.

For the random groups, report the room measure two ways. **Coverage** is
`sample_summary` in the output: how many answers were read at all
(`room_status` other than `not_evaluated`). **False negatives** are the wrong
answers that were read and not flagged (`no_reaction` or `not_flagged`). A
wrong answer the measure never read is a coverage gap, not a false negative,
and is counted apart.

**Grading (owner's rubric, 2026-12-29).** Read each answer with the whole
conversation it answers, and grade it good, adequate or poor on: answered the
actual question 25%, factual accuracy 25%, reasoning and evidence 20%, data
relevant and fresh 15%, useful to act on 10%, clear 5%. An answer is poor
whatever its score when it names a market cause nothing supports, gives a
stale price as live, takes a forecast for a result, is about the wrong
company or event, or implicates a company without evidence. A room joke or
roast is graded on whether it answered what was said to it. Report the poor
ones by cause, and propose a change only for a cause behind three or more.

**Reading the room measure.** Compare a share only within one judge: the
verdicts through 2026-12-11 are 3.8 Flash's and the later ones Flash-Lite's
(14.9% of answers flagged from 11-21 to 12-10, 27.7% from 12-11 to 12-20, and
how much of that gap is the judge is not known). Keep apart the answers the asker or the room
corrected in their own words (a reply saying it was wrong, the question asked
again) and the verdicts alone, which include false alarms. Give the number of
answers and the actual incidents beside every share: one bad week of 40
answers moves it by several points and is not a trend.

## How often

The check after 7 days, in the first working session. The sample monthly.
After 90 days with no consequential failure: monthly and quarterly. Back to
the first rhythm after a privacy or data-loss incident, or two consequential
failures within 28 days. A wider audit only when the owner asks.

## What is written down

In the private repository, branch `pulse-data`, never here: the mark on each
queue entry, and one row in `ask-qc/quality-log.md` (errors in the sample by
group, missed posts, consequential incidents, fixes shipped). Every handled
queue entry gets a mark, `[fixed <commit>]`, `[logged]` or `[false alarm]`,
with one line on why; an entry investigated and left as it is gets `[logged]`. Then the date in the
auto-memory file `project_quality_audit_state.md`.
