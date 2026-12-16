---
name: quality-audit
description: Check what the bot published (Omniwiz /ask answers, member profiles, economic print alerts, the omni-calendar, the pulse) for consequential problems, under the intervention policy of 2026-12-16. Use for the light check at the start of a working session when the last one is over a week old, for the monthly accuracy sample, and when the owner asks for an audit, a QC pass, or "check what the bot has been saying".
---

# Quality audit

The aim is to catch consequential defects, stop fixed ones from coming back,
and need less of anyone's time each month. It is not to find more to fix. A
check that ends in "nothing to act on" is a good result.

## 1. What is acted on

**Act at once** on a consequential failure:

- a false fact about the market or a person that someone could act on, or
  that credits a person or a bank with something they did not say or do;
- a privacy, security or data-loss problem;
- a scheduled post (pulse, calendar sheet, print alert) that is missing, late
  or materially wrong.

**Bad data is corrected when it is found** (a wrong stored description, a
note filed under the wrong bank). Find how it got in. One wrong record is no
reason for a new safeguard.

**Investigate** when one failure mechanism shows up in two separate incidents
within 28 days. Two incidents: different questions on different days, with the
same cause. Investigating is not yet changing code. Write down severity, how
often it happens, what a fix would gain, what it adds in code, and what it
could break (in the replay of November, automatic corrections of answers made
13 better and 26 worse). Then recommend, "leave it" included.

**Everything else is logged and left**: a clumsy sentence, an answer someone
disliked, a joke that fell flat, one odd route.

A fix, when there is one:

1. is one structural change at a time, and the commit names what it replaces;
2. goes through the replay of past questions (section 5) before the push, and
   every difference is read;
3. brings one regression test that fails without it
   (`tests/test_findings_replay.py`, or beside its module);
4. is looked at again a month later: did the failure stop? If not, undo it or
   find the cause, never a second patch on top.

A dearer model, a paid comparison run or a new job is the owner's call first.

## 2. Cadence

| check | when | what | time |
|---|---|---|---|
| Light | the first working session after 7 days | section 3 | minutes |
| Accuracy sample | once a month | section 4 | under an hour |
| Full | the owner asks, or an escalation below | sections 3, 4 and 6 | a session |

Nobody has to schedule this, and nothing is asked of the owner unless
something needs a decision. The dates are in the auto-memory file
`project_quality_audit_state.md`.

**Less often:** when the last 90 days meet all of these, the light check goes
monthly and the sample quarterly.

- no consequential failure in the last 60 days, and none open
- no mechanism seen twice within 28 days
- the pulse and the calendar sheet out on at least 98% of market days
- usefulness not worse than the baseline (the range, not the point)
- the accuracy samples' share of material errors not higher than in the 90
  days before

**More often again:** back to the first table for 28 clean days after any one
of these.

- a privacy, security or data-loss incident
- two false facts someone could act on within 28 days
- two scheduled posts missed or materially wrong within 28 days
- usefulness worse than the baseline (the report says so)

## 3. The light check

```bash
export MSYS_NO_PATHCONV=1
railway ssh "/opt/venv/bin/python scripts/room_outcome_report.py" 2>/dev/null
railway ssh "/opt/venv/bin/python scripts/quality_audit_collect.py --since <last check> --only prints,calendar,ingestion,grader" 2>/dev/null | grep -v "^Using SSH key" > <scratchpad>/light.json
```

1. The report's two quality lines, and its latest answers that did not land.
   Open only the ones read as `wrong`, and those where the reaction names a
   person or a figure. The room read is a small model's: read the answer
   before believing the flag.
2. `grader_queue`: the daily Claude grader's findings, consequential ones
   only. Check each against its source before calling it one. The grader has
   been wrong in both directions.
3. `prints`, `calendar`, `ingestion_pdfs_per_day`: anything missing or late.
4. Log what was found (section 7). Act only under section 1.

## 4. The accuracy sample

```bash
railway ssh "/opt/venv/bin/python scripts/quality_audit_collect.py --since <30 days ago> --only asks --sample 30" 2>/dev/null | grep -v "^Using SSH key" > <scratchpad>/sample.json
```

Thirty random answers that state a figure. `trace` names the figures, denials
and quotes that had no source in the turn: start there, then check every claim
against its source (the agency, the company, Yahoo, Sleeper's public API, the
trade log), never against the answer's own footer. Count an answer as a
**material error** when a reader could act on it and be wrong. Count smaller
slips apart.

Beside the sample, look at three member profiles, the last print alert and the
last two calendar sheets:

- **Profile:** every line is this member's own (`chat_messages` and
  `analyst_trades` by `author_id`). A fact moved between people is
  consequential.
- **Print alert:** the actual figures against the agency's release, the post
  within minutes of it.
- **Calendar:** posted about 3:00 PM ET, moves plausible, names against
  Nasdaq's calendar. The image is at `image` in the bundle
  (`railway ssh "base64 -w0 <path>"`).

Write the result to the private log (section 7) as one row.

## 5. Replay before a push

Any change to routing or to a line code posts is run over past questions
first. It is free and makes no model call:

```bash
railway ssh "/opt/venv/bin/python scripts/ask_replay.py export --days 90" > <scratchpad>/in.b64
git worktree add --detach ../before origin/claude/financial-pdf-discord-bot-mDpbk
PYTHONIOENCODING=utf-8 py -3.12 scripts/ask_replay.py run <scratchpad>/in.b64 <scratchpad>/before.json --code ../before
PYTHONIOENCODING=utf-8 py -3.12 scripts/ask_replay.py run <scratchpad>/in.b64 <scratchpad>/after.json
PYTHONIOENCODING=utf-8 py -3.12 scripts/ask_replay.py diff <scratchpad>/before.json <scratchpad>/after.json
git worktree remove ../before
```

Read every difference. One that is not better is a reason to narrow the
change. What the model writes is not in it: a paid run of the harness
(`.claude/skills/ask-harness`) is for a change that cannot be judged without
one, with the expected cost stated first.

## 6. The full audit

Collect everything (`quality_audit_collect.py --since <time>`, no `--only`).
Besides sections 3 and 4, read every answer in the window for the failures
that matter most:

- **The wrong thing answered.** Read the question in its channel and reply
  chain. "How am I doing" in the football channel is about the asker's team.
- **The wrong person.** Facts and trades given to a member against
  `whos_talking` and `asker_trades_21d`. A jab about losses has to match the
  log.
- **The wrong team or score.** League answers against Sleeper
  (`https://api.sleeper.app/v1/league/<league id>`, the id in
  `report/sleeper_data.py`), not against the bot's own payload.
- **A desk credited with what its note does not say.**

Report it as one short table, consequential findings first, then what reached
the investigation threshold, then a count of the rest:

| finding | cause (code, process or rule) | what it led to | evidence | proposed |
|---|---|---|---|---|

Cause is why it happened, never the symptom. **code:** the program did the
wrong thing. **process:** a feed, job or input failed. **rule:** a prompt rule
or design decision produced it. For each consequential finding show the
question as asked and the answer as posted, in the report to the owner only.

## 7. What is written down

Everything goes to the private repository (`gabjew90/institutional-report-bot-private`,
branch `pulse-data`), never to this one: the questions are members'.

- `ask-qc/findings-queue.md`: the daily grader appends here. A check marks
  each entry `logged`, `fixed <commit>` or `false alarm`.
- `ask-qc/quality-log.md`: one row a check, with the four measures over the
  last 90 days. They are kept apart because they move apart.

| measure | from |
|---|---|
| material accuracy | material errors in the accuracy samples, with the sample size |
| usefulness | the report's line |
| reliability | the report's line |
| maintenance burden | fixes shipped (`git log --since="90 days ago" --oneline` counted by hand, features apart), checks in the suite, and the owner's decisions asked for |

Then set the dates in `project_quality_audit_state.md`:

```
Last light check through: <UTC time>
Last accuracy sample: <date>, <n material> of <n>
Cadence: <first table | reduced>, since <date>
Open, consequential: <none | one line each>
```

No finding gets a registry entry, a task or a test because it was found.
`ask-qc/history/` holds what was recorded before 2026-12-16.
