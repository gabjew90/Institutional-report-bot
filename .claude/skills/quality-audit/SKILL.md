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

## The sample (monthly)

```bash
railway ssh "/opt/venv/bin/python scripts/quality_audit_collect.py --since <30 days ago> --only asks --sample 30" 2>/dev/null | grep -v "^Using SSH key"
```

Thirty random answers that state a figure. Start with the figures `trace` says
had no source, and check each claim against its origin, never the answer's own
footer. Count the answers a reader could act on and be wrong. It is the one
measure of factual accuracy that does not wait for someone to complain.

## How often

The check after 7 days, in the first working session. The sample monthly.
After 90 days with no consequential failure: monthly and quarterly. Back to
the first rhythm after a privacy or data-loss incident, or two consequential
failures within 28 days. A wider audit only when the owner asks.

## What is written down

In the private repository, branch `pulse-data`, never here: the mark on each
queue entry, and one row in `ask-qc/quality-log.md` (errors in the sample,
missed posts, consequential incidents, fixes shipped). Then the date in the
auto-memory file `project_quality_audit_state.md`.
