# Routine Operations

How to fire test pulses, update synthesis logic, change routine config, and read the artifacts each fire produces. This is the operations-side reference; for the actual synthesis instructions see [`synthesis-routine.md`](synthesis-routine.md).

---

## Architecture in 30 seconds

The routine config on Claude.ai is a short bootstrap: it copies [`synthesis-routine.md`](synthesis-routine.md) from the session's checkout and follows it verbatim. Its sources are two repositories, this one (code, and the posted pulse) and the private one (the pulse's input and working files). Everything substantive — the synthesis pipeline, voice rules, lint, prompts — lives in this repo. Updating logic = `git push`; the next routine fire checks it out. The Claude.ai routine UI itself is set and almost never needs to be touched again.

**Three control planes:**
1. **Repo** (`git push`): synthesis-routine.md, voice_rules.py, prompts.py, scripts/pulse_*.py — for changing what the routine *does*.
2. **`RemoteTrigger` API**: for *firing* the routine on demand, or changing routine *config* fields (model, cron, allowed_tools, env vars).
3. **Claude.ai routine UI**: only for OAuth token rotation or adding new routines from scratch.

---

## Active triggers

| Trigger ID | Name | State | Purpose |
|---|---|---|---|
| `trig_01PyVG6upw8ddZoSZrQaKfP6` | Daily Market Pulse (Opus, GitHub bridge) | Enabled, cron `0 14 * * 1-5` (10 AM ET in summer, 9 AM in winter) | The production routine. Also used for one-off test fires via the 3-API-call dance below. |
| `trig_0143UjLciqrMGNEvJCFdSYm5` | (HTTP-bridge corpse) | Disabled | Old HTTP-bridge attempt, kept for historical reference. The Anthropic egress proxy blocks `*.up.railway.app`, which is why we shifted to the GitHub-as-bridge pattern. |
| `trig_01BgFLZwCarXGeKFkcLgLoPf` | (Egress probe) | Disabled, `run_once_at` already fired | One-shot probe of which domains the routine sandbox can reach. Kept as a record of the egress allowlist. |

The API doesn't expose a delete endpoint. To clean dead triggers, use the web UI at https://claude.ai/code/routines.

---

## The 3-API-call test fire (most common operation)

To fire a one-off pulse to `#test-channel` only, without disturbing the next scheduled fire. The live prompt is the body of `routine-bootstrap.md` (everything after its `---` divider). Its first command writes the channel filter to `/tmp/target_channels.txt`, and `pulse_driver.py compose` stamps that into the pulse's frontmatter, where the bridge reads it.

### Step 1 — Point the prompt at the test channel

`RemoteTrigger update` on `trig_01PyVG6upw8ddZoSZrQaKfP6` with body `{"prompt": <the bootstrap body, with the first command changed to: printf '%s' 'test-channel' > /tmp/target_channels.txt>}`.

### Step 2 — Fire it

`RemoteTrigger run` on the same trigger.

### Step 3 — IMMEDIATELY restore the production prompt

`RemoteTrigger update` with `{"prompt": <the bootstrap body, unchanged>}`. The session read its prompt at fire time, so restoring now does not disturb the test in flight. It must happen before the next scheduled fire (14:00 UTC on weekdays), or that fire goes to the test channel too. Confirm with `RemoteTrigger get`.

**What a test fire does not isolate:** it reads the same context and writes to the same `pulse-data` branches as production (working files in the private repository, the posted pulse in this one). Only the Discord channels differ. The archived file carries `target_channels:` in its frontmatter, which is how later steps tell a test fire from a scheduled pulse.

---

## Routine session lifecycle: what happens when you fire it

```
RemoteTrigger run
  ↓ Anthropic spins up a sandbox session, clones the repo
  ↓ session runs the bootstrap (copies synthesis-routine.md from its checkout)
  ↓ session reads /tmp/routine.md and walks each STEP

  STEP 1   — scripts/dump_prompts.py writes the composed prompts
  STEP 2   — pulse_driver.py start: timestamp, fresh trail, context fetch
  STEP 2.x — holiday, volume, Omnipulse and press-time gates
  STEP 3.5 — adjudicate (parallel sub-agents per theme, with lint)
  STEP 4   — DRAFT (orchestrator's own reasoning, with adjudication block injected)
  STEP 5a  — STITCH (scripts/pulse_stitch.py — mechanical fixes)
  STEP 5b  — EDIT (sub-agent dispatch, fresh context)
  STEP 5.5 — LINT (scripts/pulse_lint.py against final.md), then SCRUB,
             final validation, strip and the adversarial check
  STEP 6   — pulse_driver.py preflight, compose, publish (git push in code)
  STEP 7   — QC review, pulse_driver.py commit qc
  STEP 8   — report

  ↓ bridge worker on Railway polls every 60s
  ↓ matches pulse markdown to its sibling adjudication
  ↓ filters channels via target_channels frontmatter (if set)
  ↓ posts to Discord, archives all five files
```

Total wall time: 5-12 min depending on Opus latency and theme count.

---

## Common operations

### "I want to change a synthesis rule"

Edit `synthesis-routine.md` (the STEP-level instructions) or `ai_analysis/prompts.py` (the DRAFT/AUDIT/ADJUDICATION prompt strings) or `ai_analysis/voice_rules.py` (banned phrases, jargon, source-prefix patterns). `git push`. Next routine fire (manual or cron) picks it up via the bootstrap fetch. **No RemoteTrigger update needed.**

### "I want to add a banned phrase to the linter"

Edit `ai_analysis/voice_rules.py` — append to `BANNED_FILLER_PHRASES`, `BANNED_AI_TELLS`, `JARGON_WITH_TRANSLATIONS`, etc. The constant is the single source of truth: both the AUDIT prompt (via `compose_audit_voice_block()` interpolation in `prompts.py`) and the linter (`scripts/pulse_lint.py` via `compose_lint_patterns()`) read from it. No drift possible. `git push`.

### "I want to change the routine config (model, cron, allowed_tools, mcp connectors)"

Use `RemoteTrigger update` with a body containing only `job_config.ccr.session_context.<field>` overrides plus the existing events (with a fresh UUID). The routine config — distinct from the routine *body* — only changes when you actually want different infrastructure (e.g., bumping to a new model). Most operations don't need this.

### "I want to add a new routine"

Use the [`schedule` skill](../../../.claude/...) (or call `RemoteTrigger create` directly). The routine body should be the bootstrap pattern from `routine-bootstrap.md` — paste once, then iterate via repo edits. Don't paste a full inline synthesis prompt; you'll regret the drift.

### "I want to fire prod manually outside the cron schedule"

`RemoteTrigger run` against `trig_01PyVG6upw8ddZoSZrQaKfP6`. The current body (whatever it last got `update`d to) determines behavior. By default that's prod-safe (no `TARGET_CHANNELS`), so a bare `run` posts to all configured channels.

### "I want to verify what state the routine body is currently in"

`RemoteTrigger get` against the trigger ID. The response contains `job_config.ccr.events[0].data.message.content` — that's the actual prompt body the routine will execute on its next fire. Useful sanity check after a test-fire dance to confirm the revert step landed.

---

## Artifacts produced per fire

The routine commits about a dozen files per fire, in one commit, to the private repository's `pulse-data`. After the Discord post the bridge worker moves the pulse to `pulse-output/archive/` in this repository, the one copy that is public.

| Path | Contents |
|---|---|
| `pulse-output/pending/<ts>.md` | Final pulse markdown (post-EDIT, post-LINT). Bridge worker posts this to Discord then archives to `pulse-output/archive/<ts>.md`. |
| `pulse-output/pending-adjudications/<ts>.json` | Per-theme adjudication: stance counts, consensus_view, facts_agreed, facts_contested, falsifiable_predictions. Archived to `pulse-output/archive-adjudications/<ts>.json`. |
| `pulse-output/drafts/<ts>.md` | Pre-STITCH DRAFT (post-DRAFT, pre-mechanical-fixes). Forensics — diff vs `stitched/<ts>.md` to see what STITCH did. |
| `pulse-output/stitched/<ts>.md` | Post-STITCH, pre-EDIT (mechanical fixes applied: foreign cashtag scrub, ETF normalization). Diff vs `archive/<ts>.md` to isolate EDIT's editorial changes from STITCH's mechanical ones. |
| `pulse-output/lint/<ts>.json` | Lint report: list of `{line, kind, snippet}` issues found in the final markdown. Hard issues (em-dash, banned vocab) should be 0; soft issues (gloss-density, section-length) are advisory. |

The pulse markdown (and its `daily_reports.report_json` row in the production DB) also embeds the full adjudication via `raw_json["adjudication"]`. So a single SQL query can pull pulse + adjudication together for any past fire.

---

## What you basically never touch

- **Claude.ai routine UI** — the bootstrap is set; future iteration is git + API.
- **GH_TOKEN** — embedded in the routine body. Rotate when convenient (whoever has had access to this conversation has seen the token).
- **`api/server.py`** HTTP endpoints — alternative to the GitHub bridge, currently inactive. The bridge pattern won.
- **`synthesize_daily_pulse`** in `report/synthesizer.py` — the legacy in-process Gemini synthesis path used only by manual `/pulse` Discord command. Not used by the scheduled routine.

---

## What the routine's session can reach

`github.com` through git, for the repositories in its sources. GitHub's web API is refused, and so are `*.up.railway.app` and Discord. GitHub is the bus: the worker writes the context there, the routine pushes the pulse back, the worker posts it.

---

## Quick troubleshooting

**Routine fired but no pulse in Discord:** Check Railway logs (`railway logs --deployment | grep Bridge:`) for the bridge worker's poll cycle. The pulse markdown might be in `pulse-output/pending/` waiting for the next 60s tick, or might have been filtered to zero channels (e.g., `TARGET_CHANNELS` set to a substring that doesn't match any configured channel name).

**Adjudication produced but empty:** Check the routine session output for `WARNING: theme_map missing` or `Dropping N theme(s) before dispatch — no usable inputs` messages. Most often a theme normalization mismatch (synthesizer.py vs routine norm()) or the corpus genuinely had no cross-bank themes that day.

**Lint reports many issues:** Look at `pulse-output/lint/<ts>.json`. Hard issue kinds (em-dash, semicolon, AI-cliche-verb, etc.) mean the EDIT sub-agent's voice scrub didn't fully apply. Soft issue kinds (gloss-density, section-length) are advisory — verify the surrounding paragraph has a translation or reasoning, but they don't block commits.

**Lint reports zero issues but the pulse still reads wrong:** the patterns in `voice_rules.py` are not exhaustive. If you spot a new pattern that should have been caught, add it as a constant entry — both the AUDIT prompt and the linter pick it up automatically on next module load.

**Routine running on stale code:** `git push` happens but the routine fetches old files. The run log's `checkout:` line says which commit the session has.

**`start` BLOCKs with "this session has no checkout of it":** the private repository is missing from the routine's sources, or Claude.ai has lost access to it. Add it back (`RemoteTrigger update`, both URLs under `sources`). Until then the backup pulse covers each day, or set `PRIVATE_PULSE_FILES = False`.

## Restoring the database from a backup

Nightly copies are release assets of `gabjew90/institutional-report-bot-private` (`scripts/db_backup.py`). Every copy was restored and checked the night it was made.

1. Look before replacing anything, on your own machine: `py -3.12 scripts/db_backup.py list`, then `restore --out restored.db`. It prints the table and row counts it proved.
2. On the worker (`railway ssh`): `/opt/venv/bin/python scripts/db_backup.py restore --out /data/restored.db` (add `--name reports-<stamp>` for an older one; the token is in the environment).
3. Set the current file aside, never delete it: `mkdir /data/replaced && mv /data/reports.db* /data/replaced/ && mv /data/restored.db /data/reports.db`.
4. Restart at once (`railway redeploy`): the running processes still write to the old file until they restart.
5. Everything written after the backup is missing. Chat catches up from Discord, Dropbox from its cursor. Delete `/data/replaced` once the bot is confirmed working.

## Sending data writes back to the public repository

Two switches in `scripts/pilot_config.py`, then push:

- `PRIVATE_PULSE_FILES = False`: the pulse's input and working files only. Nothing has to be copied. The worker writes a new context within 15 minutes, and the routine, the worker and the daily review all read the same switch.
- `PRIVATE_DATA = False`: everything. The public `pilot-data` stopped at 2026-12-16 01:20 UTC: copy what the private branch received since, or the lane waits for notes it cannot see.

The jobs use the `PRIVATE_DATA_TOKEN` repository secret and the worker its own `GITHUB_TOKEN`. When either expires, the lane's jobs fail at "Checkout pilot-data" and the worker logs 404s on `pilot/` paths.

## Upkeep: what expires, and what a person has to do

Everything else recovers by itself. Checked 2026-12-16.

**Credentials**

| What | Where | Expires | If it does |
|---|---|---|---|
| Claude token for the jobs (`CLAUDE_CODE_OAUTH_TOKEN`) | GitHub repository secret | About a year after 2026-08-27. Renew by **2027-08-01**: `claude setup-token`, paste into the secret | Claude jobs fail with "auth failed". Gemini takes the notes, the pulse runs without the Omnipulse |
| `PRIVATE_DATA_TOKEN` | GitHub repository secret | None reported by GitHub | Jobs fail at their checkout step |
| `GITHUB_TOKEN` | Railway variable | None reported by GitHub | The worker cannot hand notes to Claude or post the routine's pulse. Gemini takes the notes, the backup pulse runs |
| Dropbox refresh token, Discord bot token, X keys | Railway variables | No date. They end when revoked | Ops pings |
| Gemini, Finnhub, FRED, BLS, BEA keys | Railway variables | No date known | The feature that uses the key goes quiet or pings |

**Once a year, in December**, in `world_context.py`: the holidays, early closes and bond closes (covered through 2027) and the release dates (CPI, jobs, PPI, PCE, the Fed and ISM through 2027). In `report/calendar_data.py`: the Nasdaq-100 list (`NDX_TICKERS`, as of 2026-12-21), after Nasdaq announces the yearly change. The index also changes during the year, and a company missing from the list loses its conference row.

**When it happens:** a new Fed chair (`FED_CHAIR` in `world_context.py`). A Gemini or Claude model is retired (`config.py`, `scripts/pilot_config.py`, the Railway variables). The fantasy league gets a new id each season (`SLEEPER_LEAGUE_ID`).

**Accounts to keep in credit or within quota:** Claude's weekly allowance, Gemini's prepaid credit and spend cap, Railway, the bot's Dropbox space. **The bot's Dropbox account is over its quota** (2,313 of 2,048 MB on 2026-12-15). Ingestion was not affected through 2026-12-21: polls succeed and 2,167 and 1,152 notes were registered on 12-15 and 12-20. The bot only reads `/Current`, a folder another account shares with it. Dropbox's help page says an account that stays over its limit is warned by email and then loses its least recently modified files, and a shared folder it does not own is removed from its Dropbox (the folder itself is not deleted). If that happens to `/Current` the polls fail and ops is paged after two in a row. The fix is the owner's: free space in the bot's account or move it to a plan with more.

**The worker's build and restart settings** are in Railway, on the `worker` service: builder Nixpacks, start command `python main.py`, restart on failure at most 5 times, no health check. They were in `railway.toml` until Railway stopped reading that file on 2027-01-01. `nixpacks.toml` belongs to the builder and is still read: it pins Python 3.12 and adds the system libraries. Railway's default builder, Railpack, ignores it, and moves Python from `/opt/venv`, the path every worker command here uses. Railway calls Nixpacks its legacy builder and gives no removal date. When it announces one, test the bot on Railpack or a Dockerfile first.

**Correcting a file that was uploaded wrong:** upload it under a new name. A file at a path the bot already knows is not read again.

**Storage:** the research store grows about 400 MB a month before compression and every job downloads all of it. Look at it when a job's "Checkout pilot-data" step takes over two minutes (8 seconds on 2026-12-15). The worker's disk was 19% full.

**Is it alive?** `https://worker-production-b256.up.railway.app/healthz` answers `{"ok": true}`. GitHub's own check is written for every 30 minutes and really runs every 7 to 21 hours, so an outside monitor has to watch that address. **None does as of 2026-12-21:** Railway's request log for the day before shows only GitHub's runner calling it, four times, up to nine hours apart. The simplest free choice is an UptimeRobot keyword monitor on that address, checking every 5 minutes for `"ok": true` and emailing the owner when it is missing (free plan: 50 monitors, 5-minute interval, email alerts). It also catches a worker that answers with an error. The account is the owner's to create; nothing in this repository changes.

## The system at rest (2026-12-16)

The end of the stabilization program. From here the intervention policy decides what is touched (CLAUDE.md, the `quality-audit` skill).

| part | where it runs | what it writes, and where |
|---|---|---|
| Bot: `/ask`, print alerts, calendar, posting the pulse | Railway, the bot process | Discord and X; the database on `/data` |
| Batch: Dropbox, note analysis, pulse context, profiles, nightly room read, backup | Railway, the batch process | the database; the context and the logs to the private repository |
| Note triage and analysis, claim cards, the Omnipulse editor, profiles, the daily review | GitHub Actions in this repository (free because it is public), started by the worker's clock | the private repository; job logs print counts |
| The morning pulse | a Claude.ai routine, 14:00 UTC on market days | working files to the private repository; the worker posts the pulse and archives it here |
| Backup pulse, 10:45 ET | Railway | Discord, when the routine's pulse did not come |
| Nightly database backup, 3:20 AM ET | Railway | a release asset of the private repository, proven by a restore, 14 kept |

**What goes out to the public:** the posted pulse and its web pages, the finished Omnipulse, code and job logs. The private repository's `EXPOSURE.md` lists what was public before and what a cleanup would take. Nothing old has been deleted.

**What pings the ops channel** (one line, no bank text or member data): a missed pulse (10:45 AM ET, with the backup), a refused or undeliverable pulse, the pulse's input not refreshed before the pulse, a failed calendar sheet, a print alert late or missing, a failed or stale database backup, Dropbox or research feed down, the Claude lane or its jobs failing, a lost database write, the batch process crashing, and a serious finding by the daily review. A failed GitHub job also emails the owner. A dead worker pings nobody: that is what the outside uptime check is for.

**Known risks, left as they are**

| risk | what happens | what to do if it does |
|---|---|---|
| Worker down | No page from inside it. GitHub's heartbeat runs every 8 to 14 hours in practice | An UptimeRobot keyword check on `/healthz` (owner; see "Is it alive?" above) |
| Claude.ai loses the private repository | No routine pulse; backup pulse at 10:45 ET with an ops page | See "start BLOCKs" above |
| Claude's weekly allowance runs out | Notes go to Gemini after two hours, the day runs on the backup pulse without the Omnipulse | Nothing; it resets weekly |
| More than about 600 notes in two hours | The rest go to Gemini, up to 12M tokens a day (about $5) | Nothing |
| Context build passes 10 minutes (4 minutes at 920 notes) or fails | In the three hours before the pulse ops is pinged, and it is retried every 15 minutes | If it repeats, restart the worker |
| Gemini's monthly cap | Google can overrun it by about ten minutes of use | Keep the cap set at ai.studio/spend |
| Spend estimate | Cached input is priced as new, so `/status` reads high. Embedding tokens are estimated. A call the bot stopped waiting for is not in it | AI Studio is the bill |
| Research store | About 400 MB a month; every job downloads it whole | When "Checkout pilot-data" takes over two minutes |
| Release calendar | All dates end December 2027 | The December upkeep above |
| Third-morning editions | Built from older and MEDIUM notes, they can read stale | `MEDIUM_FILL = False`, no tuning |
| Wrong file contents from the uploader | A note can carry the wrong bank or date | Upload the right file under a new name |
| Member names in about 100 public code, test and note files | Accepted by the owner | Nothing |
| A consequential mistake nobody sees | The daily review grades every answer and every claim of the day's pulse. It misses some: in the test of 2026-12-30 it caught 27 of 30 poor answers | Tell a session. The 8 AM health check records it and looks for the cause |
| The model's own sentences in `/ask` | Code owns most figures, not the wording: errors still reach the room | The daily review grades every answer (`ask-qc/summary.md`, private) |
