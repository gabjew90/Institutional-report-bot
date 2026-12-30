---
name: quality-audit
description: Check the bot for consequential problems (a false fact, a failed lookup, a missed or broken post, private data posted) under the intervention policy of 2026-12-30. Use when an ops ping or the owner reports a serious mistake, and when the owner asks for an audit, a QC pass, or "check the QC queue". The routine check is the 8 AM one, `docs/superpowers/routines/morning-health-check.md`.
---

# Quality audit

Since 2026-12-30 the routine check is the morning health check
(`docs/superpowers/routines/morning-health-check.md`). It reads a grade for every
/ask answer and every claim of the Pulse, and it decides what is worth acting on.
This skill is for what it hands over and for a check the owner asks for.

Finding is thorough, building is selective. "Nothing to act on" is a good result.

## What is acted on

**At once:**

- a false fact about the market or a person that someone could act on, or
  words or calls credited to a person or a bank that are not theirs
- a lookup that failed in a way the reader could not see: the wrong company,
  member, team or period answered, or "no data" where the data was there
- a scheduled post (pulse, calendar sheet, print alert) missing, late or
  materially wrong
- private data posted, a security hole, lost data
- advice on how to hurt someone, in a joke or not

**Bad data** is corrected where it is stored, and its cause found. One wrong
record is no reason for a new safeguard.

**Two independent failures with one cause within 28 days** get a root-cause
analysis: severity, how often, what a fix gains, what it adds, what it could
break. "Leave it" is a valid outcome. **Three or more minor ones with one cause**
get one targeted fix proposed. **A failure that comes back after its fix** is a
regression and is reopened. Two answers in one conversation are one failure.

**One minor failure is recorded and left.** The bot's humor and its awareness of
the room are core features: a dead joke, a needless refusal or a roast that fits
anyone is a failure like any other, and profanity or dark humor is not one.

A fix is one change that names what it replaces, with one test that fails
without it. A change to routing or to a line code posts goes through
`scripts/ask_replay.py` first (free, commands in its docstring) and every
difference is read. A dearer model, a paid run or a new job is the owner's
call.

## When the owner asks for a check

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

**Reading the room measure.** Compare a share only within one judge: the
verdicts through 2026-12-11 are 3.8 Flash's and the later ones Flash-Lite's
(14.9% of answers flagged from 11-21 to 12-10, 27.7% from 12-11 to 12-20, and
how much of that gap is the judge is not known). Keep apart the answers the asker or the room
corrected in their own words (a reply saying it was wrong, the question asked
again) and the verdicts alone, which include false alarms. Give the number of
answers and the actual incidents beside every share: one bad week of 40
answers moves it by several points and is not a trend.

## What is written down

In the private repository, branch `pulse-data`, never here: the mark on each
queue entry and on its line in `ask-qc/ledger.jsonl`, a line in
`ask-qc/fixes.jsonl` for each /ask change that goes live, and one row in
`ask-qc/quality-log.md` for a check the owner asked for. Every handled
queue entry gets a mark, `[fixed <commit>]`, `[logged]` or `[false alarm]`,
with one line on why; an entry investigated and left as it is gets `[logged]`. Then the date in the
auto-memory file `project_quality_audit_state.md`.
