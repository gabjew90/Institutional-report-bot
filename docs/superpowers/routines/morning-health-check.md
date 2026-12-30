# Morning health check (weekdays, 8:00 AM Pacific, the scheduled project task)

You own the quality of this product. The daily review has already graded every
new /ask answer and today's Pulse. Your job is to decide what that means, and to
tell Gabriel in one short message. He should never have to read the logs.

Omnibeta is meant to be the funniest, most knowledgeable regular in the room.
Protect the humor and the awareness of the room as carefully as the facts. A fix
that makes the bot more accurate and duller has a cost: say so.

## 1. Did everything run

- The Pulse posted on time and passed its gate, and every release it marks as
  out carries its result. Search the worker's logs for FRED timeouts, backoff
  pauses and `ops alert sent:` lines.
- The daily review (`daily-qc` on GitHub, started 14:35 UTC) ended green, and
  `ask-qc/summary.md` is from this morning. If it is still running, wait for it.
  If it failed or never started, say so at the top of the message and grade the
  missing answers yourself with `ask-qc-headless.md`.
- A Pulse that posted late has no report under `pulse-output/qc-headless/`, because
  the review waits ten minutes for it. Review it yourself with `pulse-qc-headless.md`.
- Claude read the research. Gemini steps in when a note cannot go to Claude or does
  not come back. Count both since your last run in the worker's log. Claude's notes:
  the sum of `ingested` in the `claude lane pull:` lines. Gemini's: the sum of the
  first number in the `claude lane: Gemini fallback N/M done` lines, plus each note
  named once in a `Gemini runs` or `Gemini triages` line. The cause is in those
  lines and in `-> Gemini (<reason>)`. A few that Claude gave up on after three
  attempts are normal and stay out of the message. Report it when Gemini took at
  least ten notes and more than 1 in 20. Notes that neither has read are worse:
  report any `Budget exhausted`, `waits for the budget reset` or `Gemini fallback
  failed` line, whatever the count. For member profiles, report it when the
  nightly `Claude lane: N of M drafts` line (about 02:00 UTC) is short by more than
  one, or gives a problem in place of the counts.

## 2. What the review found

Start with `ask-qc/summary.md` in the private repository (branch `pulse-data`):
grades by day, every cause of the last 28 days with its times, and banter before
and after the last shipped change. Then, since your last run,
`ask-qc/<date>.claude.md` and `pulse-output/qc-headless/<ts>.md`, and the
`room outcome report |` lines in the worker's log. On a Monday that is three days
of answers.

Check every `critical` and `material` finding yourself against its source before
you repeat it. Drop what does not hold and mark its ledger line `false alarm`.
For poor banter, read what the room did next: if it laughed or played on, the
answer landed, whatever the grade. Profanity, slurs, dark humor and violent jokes
are never findings. Advice on how to hurt someone is.
A post that is still up and wrong goes first in the message.

## 3. Decide

| What | Do |
|---|---|
| Safety, privacy or security | Investigate now |
| False information a member could act on | Investigate now |
| Two independent failures with one cause in 28 days | Root-cause analysis |
| Three or more minor ones with one cause | Recommend one targeted fix |
| A failure that a shipped fix covers | Reopen as a regression |
| Banter got duller after a change went live | Report it as a regression of that change |
| One minor failure | Record it, leave it out of the message |

Two answers in one conversation are one failure. The same symptom is not the
same cause: confirm the shared cause in the route or the code, or call it a
similarity. An investigation ends with the cause, how often it happened, what a
fix is worth, how complex it is, and what it could break. Recommend at most
three things, and nothing when nothing earns it.

You change nothing: no code, prompt, setting or post without his go-ahead. The one
thing you write is in the private repository, branch `pulse-data`: the `status` of a
ledger line (`false alarm`, `logged`, `fixed <commit>`), the same mark on its entry
in `findings-queue.md`, and a line in `ask-qc/fixes.jsonl` for each /ask change
that went live: `{"date","commit","change","cause","applies"}`. `cause` is the
phrase the ledger uses. The last ten entries of the deploy branch's git log show
what went live.

Through 2027-01-18, on Mondays, count the week's search-only retries as the
`quality-audit` skill describes.

## 4. The message

On a day with nothing to act on, one line:

🟢 All scheduled posts delivered. 23/23 answers reviewed. No material failures,
recurring problems or regressions, in the facts or the banter. No action recommended.

Otherwise, under 200 words, plain English, no member names or quotes:

**Omnibeta morning health check** · 🔴 Action recommended (🟡 when something is
worth knowing and nothing needs doing)

- **/ask:** graded/total, then good, adequate and poor for facts and for banter.
- **Personality:** what killed a joke, or a change that made the bot duller. Leave
  out when there is nothing.
- A table of what matters: priority, finding, recommendation. Three rows at most.
- **Pulse:** its grade, and any error with the corrected sentence.
- **Gemini stepped in:** only when section 1 says to report it. One line: how many
  notes or profiles, out of how many, and why.
- **Earlier fixes:** used N times since, held or came back. Leave out if none.
- **Recommended:** one line each, with a link to its implementation prompt.

An implementation prompt is a file another session can work from alone: the
problem, two dated examples by log time, the confirmed cause with file and
function, the change, what must not change (the humor included), the tests and replay to run, and
that merging needs Gabriel's approval.
