"""APScheduler job definitions for automated pipeline execution."""

import logging

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from config import settings

# A restart this many minutes or fewer after a release time runs the print
# watch once more (see the catch-up beside the print watch jobs).
PRINT_CATCHUP_MIN = 45

log = logging.getLogger(__name__)


def setup_scheduler(bot=None, role: str = "all") -> AsyncIOScheduler:
    """Create and configure the scheduler with all pipeline jobs.

    `role` "bot" or "batch" keeps only that process's share of the jobs
    (scheduler/batch_proc.py); "all" keeps every job in one process."""
    from pytz import timezone
    tz = timezone(settings.timezone)

    scheduler = AsyncIOScheduler(timezone=tz)

    # Job 1: Poll Dropbox for new PDFs (every 15 min)
    scheduler.add_job(
        _poll_dropbox_job,
        trigger=IntervalTrigger(minutes=settings.dropbox_poll_interval_minutes),
        id="poll_dropbox",
        name="Poll Dropbox for new PDFs",
        max_instances=1,
        misfire_grace_time=300,
    )

    # Job 2: Process pending PDFs (every 5 min, offset from polling)
    scheduler.add_job(
        _process_queue_job,
        trigger=IntervalTrigger(minutes=settings.process_interval_minutes),
        id="process_queue",
        name="Process pending PDF queue",
        max_instances=1,
        misfire_grace_time=300,
    )

    # Job 3: Daily Market Pulse (9am PST / 12pm ET)
    # NOTE: when GitHub-bridge is enabled, the Opus routine produces the
    # scheduled pulse instead. Skip registering this internal Gemini job to
    # avoid duplicate posts. Manual /pulse from Discord still works as before.
    from github_bridge.jobs import bridge_enabled
    bridge_active = bridge_enabled()
    if not bridge_active:
        scheduler.add_job(
            _daily_pulse_job,
            trigger=CronTrigger(
                hour=settings.daily_pulse_hour,
                minute=settings.daily_pulse_minute,
                timezone=tz,
            ),
            id="daily_pulse",
            name="Daily Market Pulse (Gemini)",
            kwargs={"bot": bot},
            max_instances=1,
            misfire_grace_time=600,
        )
    else:
        log.info("GitHub-bridge active — skipping internal Gemini scheduled pulse")

        # Missing-pulse watchdog. Only meaningful when the routine owns the
        # scheduled pulse, since it exists to catch the routine dying
        # silently. 12:30 local (ET) is comfortably past the routine's
        # worst observed finish: the 2026-08-07 run exhausted its full
        # 90-minute volume gate and still committed by 11:58 ET.
        # Backup pulse (owner, 2026-10-13): when the Claude routine has not
        # delivered by backup_pulse_hour:minute ET on a market day (out of
        # Claude usage, a crash), the worker writes the pulse with Gemini.
        # The 12:30 watchdog below then finds a pulse and stays quiet; the
        # backup pings ops itself so the routine's failure is still seen.
        scheduler.add_job(
            _backup_pulse_job,
            trigger=CronTrigger(
                day_of_week="mon-fri", hour=settings.backup_pulse_hour,
                minute=settings.backup_pulse_minute, timezone=tz,
            ),
            id="backup_pulse",
            name="Backup pulse (Gemini) when the routine did not deliver",
            kwargs={"bot": bot},
            max_instances=1,
            misfire_grace_time=1800,
        )
        scheduler.add_job(
            _missing_pulse_watchdog_job,
            trigger=CronTrigger(
                day_of_week="mon-fri", hour=12, minute=30, timezone=tz,
            ),
            id="missing_pulse_watchdog",
            name="Watchdog: scheduled pulse missing",
            kwargs={"bot": bot},
            max_instances=1,
            misfire_grace_time=3600,
        )

    # Research feed watchdog (2026-10-04): the Dropbox feed stalled for two
    # days with no signal. 11:00 and 16:00 ET, market days.
    scheduler.add_job(
        _research_feed_watchdog_job,
        trigger=CronTrigger(day_of_week="mon-fri", hour="11,16", minute=0, timezone=tz),
        id="research_feed_watchdog",
        name="Watchdog: research feed stalled",
        kwargs={"bot": bot},
        max_instances=1,
        misfire_grace_time=3600,
    )

    # Channel config watchdog (2026-10-04): a channel renamed in Discord
    # stops being read with no signal. Daily 9:05 ET.
    scheduler.add_job(
        _channel_config_watchdog_job,
        trigger=CronTrigger(hour=9, minute=5, timezone=tz),
        id="channel_config_watchdog",
        name="Watchdog: configured channel renamed or deleted",
        kwargs={"bot": bot},
        max_instances=1,
        misfire_grace_time=3600,
    )

    # Bridge jobs (only register if GITHUB_TOKEN is set)
    if bridge_active:
        from github_bridge.jobs import dump_context_job
        scheduler.add_job(
            dump_context_job,
            trigger=IntervalTrigger(minutes=settings.bridge_dump_interval_minutes),
            id="bridge_dump_context",
            name="GitHub bridge: dump pulse context",
            max_instances=1,
            misfire_grace_time=300,
        )
        scheduler.add_job(
            _bridge_post_pending_job,
            trigger=IntervalTrigger(seconds=settings.bridge_post_poll_interval_seconds),
            id="bridge_post_pending",
            name="GitHub bridge: post pending pulses",
            kwargs={"bot": bot},
            max_instances=1,
            misfire_grace_time=120,
        )

        # Web fragment publisher — regenerates pulse-output/web/{latest-
        # fragment.html, latest.json, archive.json} when a new pulse archives.
        # Host sites (GitHub Pages, embeds elsewhere) fetch these three files
        # to render the pulse into their own layout. Idempotent: skips when
        # latest.json's ts already matches the most recent archive.
        from github_bridge.jobs import publish_web_fragment_job
        scheduler.add_job(
            publish_web_fragment_job,
            trigger=IntervalTrigger(seconds=settings.bridge_post_poll_interval_seconds),
            id="bridge_publish_web_fragment",
            name="GitHub bridge: publish headless fragment + JSON for embeds",
            max_instances=1,
            misfire_grace_time=120,
        )

    # Reanalyze background processor — picks up persistent reanalyze jobs
    # and runs them to completion. Survives worker restarts: a job in
    # 'processing' state gets re-attached on next tick, resuming from the
    # processed/failed/bridge_queued lists already persisted to DB. Runs
    # every 60s so a freshly-queued job starts within a minute, but with
    # max_instances=1 a long-running job blocks subsequent ticks until done
    # (which is what we want — one reanalyze at a time).
    scheduler.add_job(
        _reanalyze_processor_job,
        trigger=IntervalTrigger(seconds=60),
        id="reanalyze_processor",
        name="Process pending reanalyze job",
        kwargs={"bot": bot},
        max_instances=1,
        misfire_grace_time=300,
    )

    # Real-time ingestion feed (only registers if DISCORD_INGEST_FEED_CHANNEL_ID set)
    from discord_bot.ingestion_feed import feed_enabled
    if feed_enabled():
        scheduler.add_job(
            _ingest_feed_tick_job,
            trigger=IntervalTrigger(seconds=settings.ingest_feed_interval_seconds),
            id="ingest_feed_tick",
            name="Ingestion feed: announce next pending",
            kwargs={"bot": bot},
            max_instances=1,
            misfire_grace_time=120,
        )

    # Claude analysis lane for HIGH documents (2026-10-06). New documents
    # go to it only with HIGH_INGESTION_BACKEND=claude_lane; these jobs run
    # whenever GitHub is configured, so turning the switch off still
    # finishes what was handed off. See github_bridge/claude_lane.py.
    from github_bridge import claude_lane
    if claude_lane.reachable():
        scheduler.add_job(
            _claude_lane_pull_job,
            trigger=IntervalTrigger(minutes=5),
            id="claude_lane_pull",
            name="Claude lane: pull analyses, route overdue to Gemini",
            max_instances=1,
            misfire_grace_time=300,
        )
        scheduler.add_job(
            _claude_lane_fallback_job,
            trigger=IntervalTrigger(minutes=5),
            id="claude_lane_fallback",
            name="Claude lane: Gemini on fallback rows",
            max_instances=1,
            misfire_grace_time=300,
        )
        # Before the pulse hour (Eastern) and before the routine's own UTC
        # cron; they are the same moment in summer and the second is a no-op.
        _lead = claude_lane.SWEEP_LEAD_MIN
        _et = settings.daily_pulse_hour * 60 + settings.daily_pulse_minute - _lead
        _utc = claude_lane.ROUTINE_UTC[0] * 60 + claude_lane.ROUTINE_UTC[1] - _lead
        for _id, _minutes, _zone in (("et", _et, tz), ("utc", _utc, "UTC")):
            scheduler.add_job(
                _claude_lane_sweep_job,
                trigger=CronTrigger(day_of_week="mon-fri", hour=_minutes // 60,
                                    minute=_minutes % 60, timezone=_zone),
                id=f"claude_lane_pre_pulse_sweep_{_id}",
                name=f"Claude lane: pre-pulse sweep ({_id})",
                max_instances=1,
                misfire_grace_time=600,
            )
        log.info("Claude lane: pull (5m), fallback (5m), pre-pulse sweep registered")

    # Opus-bridge HIGH ingestion (only registers when backend=opus_bridge AND
    # GITHUB_TOKEN is set). Job is a no-op otherwise — see opus_bridge_enabled().
    from github_bridge.ingestion import opus_bridge_enabled
    if opus_bridge_enabled():
        scheduler.add_job(
            _bridge_dump_high_ingestion_job,
            trigger=IntervalTrigger(minutes=5),
            id="bridge_dump_high_ingestion",
            name="Opus bridge: dump pending HIGH ingestions",
            max_instances=1,
            misfire_grace_time=300,
        )
        scheduler.add_job(
            _bridge_pull_completed_ingestion_job,
            trigger=IntervalTrigger(minutes=2),
            id="bridge_pull_completed_ingestion",
            name="Opus bridge: pull completed analyses",
            max_instances=1,
            misfire_grace_time=120,
        )
        scheduler.add_job(
            _bridge_watchdog_timeout_job,
            trigger=IntervalTrigger(minutes=5),
            id="bridge_watchdog_timeout",
            name="Opus bridge: watchdog (timeout stale committed rows)",
            max_instances=1,
            misfire_grace_time=300,
        )
        scheduler.add_job(
            _bridge_fallback_sweeper_job,
            trigger=IntervalTrigger(minutes=5),
            id="bridge_fallback_sweeper",
            name="Opus bridge: run Gemini on fallback_to_gemini rows",
            max_instances=1,
            misfire_grace_time=300,
        )
        log.info(
            "Opus-bridge HIGH ingestion: dump (5m), pull (2m), watchdog (5m), "
            "fallback sweeper (5m) all registered"
        )

    # Daily analyst-trade expire sweep — marks positions whose expiry has
    # passed as 'expired_unknown' so they drop out of the "currently open"
    # view. Posts a summary to the announce channel if anything was marked.
    # Only registers if the watcher is enabled (analyst_channel_name set).
    if settings.analyst_channel_name:
        # 2026-06-02: moved from daily 04:00 AM -> daily 16:00 ET (4 PM,
        # market close). All options expiring "today" expire exactly at
        # market close, so one sweep right after close catches every
        # silent-expiry the same day instead of waiting until 4 AM
        # tomorrow (12h lag with the old schedule). Hourly cadence was
        # considered but redundant — expirations only happen at one
        # moment per day, not continuously through the day.
        scheduler.add_job(
            _analyst_expire_sweep_job,
            trigger=CronTrigger(hour=16, minute=0, timezone=tz),
            id="analyst_expire_sweep",
            name="Analyst log: mark expired positions",
            kwargs={"bot": bot},
            max_instances=1,
            misfire_grace_time=3600,
        )
        # Startup catch-up: redeploys cycle the in-memory scheduler, so if
        # a deploy happens between cron fires (or right after the 04:00 ET
        # slot), the daily sweep can be missed. Schedule a one-shot run
        # ~2 minutes after boot — `next_run_time=now+2min` triggers once
        # then drops the job. Cheap, defensive, prevents drift.
        from datetime import datetime as _dt, timedelta as _td
        scheduler.add_job(
            _analyst_expire_sweep_job,
            trigger="date",
            run_date=_dt.now(tz) + _td(minutes=2),
            id="analyst_expire_sweep_startup",
            name="Analyst log: startup catch-up expire sweep",
            kwargs={"bot": bot},
            max_instances=1,
            misfire_grace_time=600,
        )
        # Weekly purge — hard-deletes trade rows that have been marked
        # expired_unknown AND are past their retention window
        # (settings.analyst_trade_retention_days, default 14). Runs Sunday
        # 04:30 local — 30 min after the daily mark sweep so Sunday's
        # newly-expired rows DON'T get purged that same morning.
        if settings.analyst_trade_retention_days > 0:
            scheduler.add_job(
                _analyst_purge_job,
                trigger=CronTrigger(day_of_week="sun", hour=4, minute=30, timezone=tz),
                id="analyst_purge",
                name="Analyst log: purge old expired rows",
                kwargs={"bot": bot},
                max_instances=1,
                misfire_grace_time=3600,
            )

    # Daily chat_messages retention purge. Deletes rows older than
    # settings.chat_retention_days (default 180) to keep the table
    # bounded. Runs at 04:00 local — well outside trading hours, also
    # before any other scheduled work hits the DB. Skips entirely when
    # retention is 0 (purge disabled).
    if getattr(settings, "chat_retention_days", 0) > 0:
        scheduler.add_job(
            _chat_purge_job,
            trigger=CronTrigger(hour=4, minute=0, timezone=tz),
            id="chat_messages_purge",
            name="chat_messages: daily retention purge",
            max_instances=1,
            misfire_grace_time=3600,
        )

    # Daily append-only retention purge. Trims pdf_analyses,
    # processing_log, pipeline_events, daily_reports (manual only).
    # Runs at 04:15 local, 15 min after the chat purge so the two
    # don't contend for the SQLite write lock. Without this, the
    # tables grow unbounded — CLAUDE.md TODO line 282 has flagged
    # processing_log specifically; pdf_analyses grows via the
    # /reanalyze append-only design; pipeline_events grows from
    # every Gemini call's token-budget event.
    scheduler.add_job(
        _retention_purge_job,
        trigger=CronTrigger(hour=4, minute=15, timezone=tz),
        id="retention_purge",
        name="append-only tables: daily retention purge",
        max_instances=1,
        misfire_grace_time=3600,
    )

    # Daily user-profile refresh. Always registered now — the profile
    # builder reads ALL ingested channels in chat_messages (no narrower
    # filter). Runs 15:00 local every day. The backfill script applies
    # a per-user delta filter (profile_delta_threshold) so users whose
    # message count since last profile hasn't moved enough are skipped —
    # the daily run only re-profiles the people who actually changed.
    # 2026-06-02: bumped from daily 15:00 -> every 6h (4x per day at
    # 03:00 / 09:00 / 15:00 / 21:00 local). With the new text-extraction
    # pipeline writing analyst_trades rows in real-time and the
    # wins-only +2 / 7d ledger, trader_score is now more responsive to
    # live trade activity. Daily refresh meant a user could rip 5
    # winning trades at 4 PM ET and his score wouldn't move until 3 PM
    # the next day. 6h cadence cuts that staleness to <6h. The
    # profile_delta_threshold gate still filters out users without
    # meaningful activity since their last refresh, so most 6h ticks
    # only re-profile a handful of users.
    # 2026-10-06 (owner, cost): once daily by default, see
    # settings.profile_refresh_hours.
    scheduler.add_job(
        _user_profile_refresh_job,
        trigger=CronTrigger(hour=settings.profile_refresh_hours, minute=0, timezone=tz),
        id="user_profile_refresh",
        name="User profiles: refresh active members",
        kwargs={"bot": bot},
        max_instances=1,
        misfire_grace_time=3600,
    )
    # Stored profiles take the current checks and the code-written
    # Personality and style section once after each deploy, not only after
    # the next nightly refresh (2026-12-01, scripts/profile_facts.py).
    from datetime import datetime as _dt2, timedelta as _td2
    scheduler.add_job(
        _profile_sweep_startup_job,
        trigger="date",
        run_date=_dt2.now(tz) + _td2(minutes=3),
        id="profile_sweep_startup",
        name="User profiles: startup sweep of stored profiles",
        max_instances=1,
        misfire_grace_time=600,
    )
    log.info(
        f"User-profile system active — ALL ingested channels, "
        f"refresh at hour(s) {settings.profile_refresh_hours} {settings.timezone} "
        f"(delta threshold: {settings.profile_delta_threshold} new msgs)"
    )

    # 2026-06-02: periodic chat catchup backstop. chat_ingestion's
    # run_chat_catchup runs on bot.on_ready / on_resumed only — if the
    # bot stays connected to Discord's gateway with no flap, no catchup
    # runs. Today's zhawk-thawghts perm-fix surfaced this: backfill
    # only happened on redeploy. Periodic backstop (every 4h) ensures
    # gap detection runs at most every 4h even on steady-state bots.
    # MAX(latest_stored_posted_at) resume keeps the scan cheap.
    scheduler.add_job(
        _chat_catchup_periodic_job,
        trigger=IntervalTrigger(hours=4),
        id="chat_catchup_periodic",
        name="chat ingestion: periodic catchup backstop",
        kwargs={"bot": bot},
        max_instances=1,
        misfire_grace_time=1800,
    )

    # /ask interaction log publisher — every 30 min, push any local
    # ask-logs/YYYY-MM-DD.md files to pulse-data branch for browseable QC.
    # Local append happens per-call inside _answer_with_gemini; this job
    # batches the commits so we don't hammer the GitHub API per question.
    if settings.github_token:
        scheduler.add_job(
            _ask_log_publish_job,
            trigger=IntervalTrigger(minutes=30),
            id="ask_log_publish",
            name="/ask interaction log: publish to pulse-data",
            max_instances=1,
            misfire_grace_time=600,
        )

    # Note: slur-count + trader-ranking are now computed as part of the
    # daily profile refresh (folded into backfill_user_profiles.py).
    # No separate metrics cron needed — the data lives on user_profiles.
        log.info(
            f"Analyst trade-log watcher active — channel "
            f"'{settings.analyst_channel_name}', daily expire sweep at 04:00 "
            f"{settings.timezone}, weekly purge Sunday 04:30 "
            f"(retention {settings.analyst_trade_retention_days}d)"
        )

    # /ask QC sub-agent — daily 03:00 ET grader. Reads yesterday's
    # /ask log, runs Gemini judge over each interaction, publishes
    # report to pulse-data:ask-qc/. Independent of github_token — we
    # still write locally for inspection even without a push target.
    # See ask_qc/ + docs/superpowers/specs/2026-06-02-ask-qc-subagent-design.md.
    scheduler.add_job(
        _ask_qc_job,
        trigger=CronTrigger(hour=3, minute=0, timezone=tz),
        id="ask_qc",
        name="/ask QC: grade yesterday's interactions",
        max_instances=1,
        misfire_grace_time=3600,
    )

    # Economic prints at release (2026-09-11, report/print_watch.py):
    # armed one minute before the 8:30 and 2:00 PM ET release slots on
    # weekdays; exits at once when the calendar lists nothing supported.
    if settings.print_alert_channel_id or settings.reminder_channel_id:
        from report.print_watch import print_watch_job
        for _slot, _h, _m in (("08:30", 8, 29), ("14:00", 13, 59)):
            scheduler.add_job(
                print_watch_job,
                trigger=CronTrigger(day_of_week="mon-fri", hour=_h, minute=_m, timezone=tz),
                id=f"print_watch_{_slot.replace(':', '')}",
                name=f"Economic prints at release ({_slot} ET slot)",
                kwargs={"bot": bot, "release_et": _slot},
                max_instances=1,
                misfire_grace_time=300,
            )
        # Startup catch-up (2026-12-09): a restart inside a release's polling
        # window drops the armed watch with the in-memory scheduler. When a
        # slot's release time passed less than PRINT_CATCHUP_MIN minutes ago,
        # the watch runs once a minute after boot. It exits at once when
        # nothing is scheduled today or the release was already posted.
        from datetime import datetime as _dt, timedelta as _td
        _now = _dt.now(tz)
        for _slot, _h, _m in (("08:30", 8, 30), ("14:00", 14, 0)):
            _since = (_now - _now.replace(hour=_h, minute=_m, second=0, microsecond=0)).total_seconds()
            if _now.weekday() < 5 and 0 <= _since <= PRINT_CATCHUP_MIN * 60:
                scheduler.add_job(
                    print_watch_job,
                    trigger="date",
                    run_date=_now + _td(seconds=60),
                    id=f"print_watch_catchup_{_slot.replace(':', '')}",
                    name=f"Economic prints: catch-up after a restart ({_slot} ET slot)",
                    kwargs={"bot": bot, "release_et": _slot, "catchup": True},
                    max_instances=1,
                    misfire_grace_time=300,
                )
        log.info("Print watch active — CPI, jobs report and FOMC posted at release")

    # Channel reminder system — daily 3:45 PM ET, posts due calendar
    # reminders (reminders/calendar.json) to REMINDER_CHANNEL_ID. The
    # job no-ops when the channel isn't configured, so registering it
    # unconditionally is safe.
    if settings.reminder_channel_id:
        from reminders.job import reminder_check_job
        scheduler.add_job(
            reminder_check_job,
            trigger=CronTrigger(hour=15, minute=45, timezone=tz),
            id="reminder_check",
            name="Channel reminders: post due calendar events",
            kwargs={"bot": bot},
            max_instances=1,
            misfire_grace_time=3600,
        )
        log.info(
            f"Reminder system active — daily 15:45 {settings.timezone} "
            f"to channel {settings.reminder_channel_id}"
        )

    # Sleeper player-name cache refresh (2026-08-20). The fantasy /ask
    # tool translates player IDs through db.sleeper_players; the dump is
    # ~15MB so it refreshes once daily here (05:30 local — quiet hour),
    # with a lazy backstop in the tool executor for cold caches.
    if (settings.sleeper_league_id or "").strip():
        scheduler.add_job(
            _sleeper_players_refresh_job,
            trigger=CronTrigger(hour=5, minute=30, timezone=tz),
            id="sleeper_players_refresh",
            name="Sleeper: refresh player-name cache",
            max_instances=1,
            misfire_grace_time=3600,
        )
        log.info(
            f"Sleeper fantasy tool active — league "
            f"{settings.sleeper_league_id}, player cache refresh daily "
            f"05:30 {settings.timezone}"
        )

    # The consensus for each coming report, recorded before Yahoo moves on
    # to the next quarter (report/report_consensus.py, 2026-11-14). 3:10 PM
    # ET: after-the-close names are still ahead, and the run reaches three
    # days out, so Friday's covers Monday. Batch process: a Yahoo read per
    # company, no Discord.
    scheduler.add_job(
        _report_consensus_job,
        trigger=CronTrigger(day_of_week="mon-fri", hour=15, minute=10, timezone=tz),
        id="report_consensus_capture",
        name="Earnings: record the consensus before each report",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=3600,
    )
    # How each /ask answer of the day was received, read from the room's
    # next 15 minutes (discord_bot/room_outcome.py, 2026-12-09). 4:20 AM
    # ET, a quiet hour. Batch process: Gemini and SQLite only.
    if settings.room_outcome_enabled:
        scheduler.add_job(
            _ask_outcome_read_job,
            trigger=CronTrigger(hour=4, minute=20, timezone=tz),
            id="ask_outcome_read",
            name="/ask: read how the room took each answer",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
        )
        # And once after each start of the batch process: the first one
        # stores the month's baseline, later ones pick up what a missed
        # night left unread. It reads only answers with no reading.
        from datetime import datetime as _dt3, timedelta as _td3
        scheduler.add_job(
            _ask_outcome_read_job,
            trigger="date",
            run_date=_dt3.now(tz) + _td3(minutes=4),
            id="ask_outcome_read_startup",
            name="/ask: read the answers with no reading yet (after start)",
            max_instances=1,
            misfire_grace_time=600,
        )
    # Daily Omnibeta calendar graphic. Posts at 3:00 PM ET Mon-Fri for
    # the NEXT trading day (owner call 2026-09-02; was 4:20 PM, before
    # that 00:00 UTC). An hour before the close so the BEFORE OPEN
    # column is a trade, not a fact: a name reporting before tomorrow's
    # open is only bettable during today's session, and options do not
    # trade after hours. Quotes are live at 3 PM, so implied moves
    # price. Friday's post covers Monday; holidays roll to the next
    # session via world_context.next_trading_day.
    scheduler.add_job(
        _daily_calendar_job,
        trigger=CronTrigger(day_of_week="mon-fri", hour=15, minute=0,
                            timezone=tz),
        id="daily_calendar",
        name="Daily Omnibeta calendar graphic",
        kwargs={"bot": bot},
        max_instances=1,
        misfire_grace_time=3600,
    )
    # Member nickname map (2026-09-24): a GROUP BY over all of
    # chat_messages, so it is built here, a minute after boot and then
    # hourly, and /ask only ever reads the cached map.
    from datetime import datetime as _dt_al, timedelta as _td_al
    scheduler.add_job(
        _refresh_member_aliases_job,
        trigger=IntervalTrigger(hours=1),
        next_run_time=_dt_al.now(tz) + _td_al(minutes=1),
        id="member_aliases_refresh",
        name="Members: refresh nickname map",
        max_instances=1,
        coalesce=True,
        # the boot run lands while catch-up keeps the loop busy; without
        # a grace period APScheduler drops it and /ask runs pinned-only
        # for an hour
        misfire_grace_time=1800,
    )
    # Member trade batch (2026-09-26): member text posts in the alert
    # channels, 30-minute batches instead of one Gemini call per message.
    scheduler.add_job(
        _member_trade_batch_job,
        trigger=IntervalTrigger(minutes=30),
        next_run_time=_dt_al.now(tz) + _td_al(minutes=4),
        id="member_trade_batch",
        name="Analyst log: member trade batch",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=1800,
    )
    # ForexFactory feed warm (2026-09-26): one request an hour keeps the
    # disk copy current, so the 3 PM calendar post does not depend on a
    # live request the feed may answer with 429.
    scheduler.add_job(
        _ff_warm_job,
        trigger=IntervalTrigger(hours=1),
        next_run_time=_dt_al.now(tz) + _td_al(minutes=3),
        id="ff_warm",
        name="Calendar: refresh the ForexFactory feed copy",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=1800,
    )
    # Racism board tags (2026-09-26): each chat message tagged once. A
    # run caps at 12,000 messages, so the 60-day backfill after the first
    # deploy takes about ten runs; after that a run tags one interval's
    # chat.
    scheduler.add_job(
        _race_tag_job,
        trigger=IntervalTrigger(minutes=15),
        next_run_time=_dt_al.now(tz) + _td_al(minutes=2),
        id="race_tag",
        name="Members: tag chat for the racism board",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=900,
    )
    # Owner-requested X test post, picked up from a flag file so the
    # work runs in this process rather than a second one against the
    # live DB. Idle cost is one stat() a minute.
    scheduler.add_job(
        _x_test_post_request_job,
        trigger=IntervalTrigger(seconds=60),
        id="x_test_post_request",
        name="X: owner-requested test post (flag file)",
        kwargs={"bot": bot},
        max_instances=1,
        coalesce=True,
    )
    # 7:30 AM ET refresh: rebuild today's sheet and, ONLY if the lineup
    # changed overnight (a session confirmed, a name added, a move now
    # priceable), edit the posted message in place. No second post.
    # OFF by default since 2026-09-02 (owner: "we don't need the
    # confirmation recheck, turn it off for now"); CALENDAR_REFRESH_ENABLED
    # turns it back on.
    if settings.calendar_refresh_enabled:
        scheduler.add_job(
            _calendar_refresh_job,
            trigger=CronTrigger(day_of_week="mon-fri", hour=7, minute=30,
                                timezone=tz),
            id="daily_calendar_refresh",
            name="Daily Omnibeta calendar refresh",
            kwargs={"bot": bot},
            max_instances=1,
            misfire_grace_time=1800,
        )
    log.info("Daily calendar graphic active — 3:00 PM ET post for the next "
             f"session; 7:30 AM ET in-place refresh "
             f"{'ON' if settings.calendar_refresh_enabled else 'OFF'}")

    # Shadow-pilot workflow dispatch from the worker's clock (2026-09-02):
    # GitHub's cron dropped most pilot runs on shakedown day 1. Off until
    # GITHUB_TOKEN carries Actions: read and write.
    if settings.pilot_dispatch_enabled:
        from github_bridge.workflow_dispatch import register_jobs as _register_dispatch
        _n = _register_dispatch(scheduler)
        log.info(f"Pilot workflow dispatch active: {_n} cron slot(s) on the worker clock")

    # Memory/cost fixes (2026-08-23): periodic malloc_trim + weekly
    # VACUUM. See memtrim.py and db.vacuum_db docstrings.
    scheduler.add_job(
        _malloc_trim_job,
        trigger=IntervalTrigger(minutes=15),
        id="malloc_trim",
        name="Memory: periodic malloc_trim",
        max_instances=1,
        misfire_grace_time=300,
    )
    scheduler.add_job(
        _db_vacuum_job,
        trigger=CronTrigger(day_of_week="sun", hour=4, minute=45,
                            timezone=tz),
        id="db_vacuum",
        name="DB: weekly VACUUM",
        max_instances=1,
        misfire_grace_time=3600,
    )
    # What each posted edition used (report/research_coverage.py). The
    # bridge runs it right after a post. This run repairs whatever a
    # restart between the post and the record left out.
    if settings.github_token:
        scheduler.add_job(
            _research_coverage_job,
            trigger=IntervalTrigger(minutes=15),
            id="research_coverage",
            name="Research coverage: posted editions against recorded ones",
            max_instances=1,
            misfire_grace_time=600,
        )
    # A proven copy outside Railway every night (scripts/db_backup.py,
    # 2026-12-15). The batch process makes it, and the bot process checks at
    # noon that a recent one exists, so a job that never ran is noticed.
    scheduler.add_job(
        _db_backup_job,
        trigger=CronTrigger(hour=3, minute=20, timezone=tz),
        id="db_backup",
        name="DB: nightly backup to the private repository",
        max_instances=1,
        misfire_grace_time=6 * 3600,
    )
    scheduler.add_job(
        _db_backup_watch_job,
        trigger=CronTrigger(hour=12, minute=0, timezone=tz),
        id="db_backup_watch",
        name="Watchdog: newest proven database backup",
        max_instances=1,
        misfire_grace_time=3600,
    )

    log.info(
        f"Scheduler configured: "
        f"poll every {settings.dropbox_poll_interval_minutes}min, "
        f"process every {settings.process_interval_minutes}min, "
        f"{'bridge active (Opus routine produces pulses)' if bridge_active else f'daily pulse at {settings.daily_pulse_hour}:{settings.daily_pulse_minute:02d} ET (Gemini)'}"
    )

    # Split between the bot and batch processes (scheduler/batch_proc.py).
    if role != "all":
        from scheduler.batch_proc import keeps_job
        dropped = [j.id for j in scheduler.get_jobs() if not keeps_job(j.id, role)]
        for job_id in dropped:
            scheduler.remove_job(job_id)
        log.info(f"Scheduler role {role}: {len(scheduler.get_jobs())} job(s), "
                 f"{len(dropped)} left to the other process")

    if scheduler.get_job("user_profile_refresh"):
        _schedule_missed_profile_refresh(scheduler, bot, tz)

    return scheduler


PROFILE_CATCHUP_DELAY_S = 120


def missed_profile_slot(hours: str, tz, last_run_utc, now):
    """The latest scheduled refresh time at or before `now` when no
    refresh has completed since it, else None. `hours` is the cron hour
    list ("21" or "3,9,15,21"); `last_run_utc` is a naive UTC datetime
    (pipeline_events) or None when no refresh was ever recorded."""
    from datetime import datetime, time, timedelta, timezone as _utc
    if last_run_utc is None:
        return None
    local = now.astimezone(tz)
    slots = []
    for h in (int(x) for x in str(hours).split(",") if x.strip()):
        for back in (0, 1):
            day = (local - timedelta(days=back)).date()
            naive = datetime.combine(day, time(hour=h))
            # pytz needs localize(); tzinfo= would give the zone's 1883 offset
            slot = tz.localize(naive) if hasattr(tz, "localize") else naive.replace(tzinfo=tz)
            if slot <= local:
                slots.append(slot)
    if not slots:
        return None
    slot = max(slots)
    return slot if last_run_utc.replace(tzinfo=_utc.utc) < slot else None


def _schedule_missed_profile_refresh(scheduler, bot, tz) -> None:
    """A refresh whose slot passed while no process was running it is run
    once, two minutes after start. The scheduler keeps its jobs in memory,
    so a restart forgets a slot it was in the middle of: on 2026-10-28 the
    01:00 UTC refresh was cut off by the 01:50 deploy and nothing ran that
    night (2026-10-30 audit M13)."""
    from datetime import datetime, timedelta, timezone as _utc
    try:
        import db
        rows = db.get_recent_pipeline_events("profile_refresh", limit=1)
        last = datetime.fromisoformat(rows[0]["created_at"]) if rows else None
        now = datetime.now(_utc.utc)
        slot = missed_profile_slot(settings.profile_refresh_hours, tz, last, now)
    except Exception as e:
        log.warning(f"User-profile refresh: missed-slot check failed: {e}")
        return
    if slot is None:
        return
    # One attempt per slot: a refresh that crashes the process would
    # otherwise be retried on every restart.
    try:
        tried = db.get_recent_pipeline_events("profile_refresh_catchup", limit=1)
        if tried and datetime.fromisoformat(tried[0]["created_at"]).replace(
                tzinfo=_utc.utc) >= slot:
            log.warning(f"User-profile refresh: the {slot:%Y-%m-%d %H:%M %Z} run was already "
                        f"retried once; waiting for the next slot")
            return
    except Exception as e:
        log.warning(f"User-profile refresh: catch-up history unreadable, not retrying: {e}")
        return
    log.warning(f"User-profile refresh: the {slot:%Y-%m-%d %H:%M %Z} run never completed; "
                f"running it in {PROFILE_CATCHUP_DELAY_S}s")
    from apscheduler.triggers.date import DateTrigger
    scheduler.add_job(
        _profile_refresh_catchup_job,
        trigger=DateTrigger(run_date=now + timedelta(seconds=PROFILE_CATCHUP_DELAY_S)),
        id="user_profile_refresh_catchup",
        name="User profiles: catch up a missed refresh",
        kwargs={"bot": bot, "slot": f"{slot:%b %d %H:%M %Z}"},
        max_instances=1,
        misfire_grace_time=3600,
    )


async def _profile_refresh_catchup_job(bot=None, slot: str = ""):
    import db
    from discord_bot.ops_alert import ops_alert
    db.record_pipeline_event("profile_refresh_catchup", "started", {"slot": slot})
    await ops_alert(f"Profile refresh for {slot} never completed (restart or crash); "
                    f"running it now.", dedupe_key="profile-refresh-catchup")
    await _user_profile_refresh_job(bot)


POLL_FAILURE_ALERT_AFTER = 2
_poll_failures = 0


def dropbox_polls_failing() -> bool:
    """Read by the bridge's context build, which runs in the same process as
    the poll (BATCH_JOB_IDS). A restart clears it until two polls fail again."""
    return _poll_failures >= POLL_FAILURE_ALERT_AFTER


def poll_failure_alert(failures: int, error) -> str:
    """The ops line once polls keep failing, '' before that. One failure can
    be a network blip. From 10-29 to 11-01 every poll failed and only the log
    knew."""
    if failures < POLL_FAILURE_ALERT_AFTER:
        return ""
    return (f"Dropbox poll has failed {failures} times in a row, so no new research "
            f"is coming in: {str(error)[:200]}")


async def _poll_dropbox_job():
    """Scheduled job: poll Dropbox for new PDFs (blocking I/O in thread)."""
    import asyncio
    global _poll_failures
    try:
        from dropbox_client.watcher import poll_and_download
        downloaded = await asyncio.to_thread(poll_and_download)
        _poll_failures = 0
        if downloaded:
            log.info(f"Dropbox poll: {len(downloaded)} new PDFs downloaded")
    except Exception as e:
        _poll_failures += 1
        log.error(f"Dropbox poll failed: {e}", exc_info=True)
        text = poll_failure_alert(_poll_failures, e)
        if text:
            from datetime import datetime, timezone
            from discord_bot.ops_alert import ops_alert
            await ops_alert(text, dedupe_key=f"dropbox-poll-failed-{datetime.now(timezone.utc):%Y-%m-%d}")


async def _process_queue_job():
    """Scheduled job: process pending PDFs in the queue."""
    try:
        from pipeline.orchestrator import process_pending_queue
        results = await process_pending_queue()
        if results:
            log.info(f"Queue processing: {len(results)} PDFs analyzed")
    except Exception as e:
        log.error(f"Queue processing failed: {e}", exc_info=True)


async def _daily_pulse_job(bot=None):
    """Scheduled job: generate and send Daily Market Pulse."""
    try:
        from pipeline.orchestrator import run_daily_pulse
        report = await run_daily_pulse(bot)
        if report:
            log.info(f"Daily pulse delivered: {report.pdf_count} reports")
        else:
            log.warning("Daily pulse: no reports available")
    except Exception as e:
        log.error(f"Daily pulse failed: {e}", exc_info=True)


async def _reanalyze_processor_job(bot=None):
    """Scheduled job: pick up the next pending/in-progress reanalyze job and
    run it to completion via the orchestrator's job-aware path.

    The orchestrator's `reanalyze_recent_pdfs(job_id=N)` reads the job row
    from DB, skips already-processed PDFs (resume after worker restart),
    and persists progress after each PDF. When the job completes, it posts
    a final status message to the originating Discord channel.

    `max_instances=1` on the scheduler entry means only one of these runs
    at a time — long jobs naturally block subsequent ticks until done,
    which is what we want (one reanalyze at a time, no overlap).
    """
    try:
        import db
        job = db.get_active_reanalyze_job()
        if not job:
            return  # nothing to do
        if job["status"] == "pending":
            db.start_reanalyze_job(job["id"])
            log.info(
                f"Reanalyze job {job['id']}: starting "
                f"(target {job['target_count']} PDFs, hours={job['hours']})"
            )
        else:
            log.info(
                f"Reanalyze job {job['id']}: resuming from prior state "
                f"(target {job['target_count']} PDFs)"
            )

        from pipeline.orchestrator import reanalyze_recent_pdfs
        try:
            stats = await reanalyze_recent_pdfs(
                hours=job["hours"], job_id=job["id"]
            )
        except Exception as e:
            log.error(
                f"Reanalyze job {job['id']} crashed: {e}", exc_info=True
            )
            db.fail_reanalyze_job(job["id"], f"{type(e).__name__}: {e}")
            await _post_reanalyze_completion_message(
                bot, job["id"], status="failed",
                error=f"{type(e).__name__}: {e}",
            )
            return

        # Job-aware orchestrator marked it complete itself — post the final
        # message back to Discord.
        await _post_reanalyze_completion_message(
            bot, job["id"], status="complete", stats=stats,
        )

    except Exception as e:
        log.error(f"Reanalyze processor job failed: {e}", exc_info=True)


async def _post_reanalyze_completion_message(
    bot,
    job_id: int,
    status: str,
    stats: dict | None = None,
    error: str | None = None,
) -> None:
    """Post a final completion (or failure) message to the Discord channel
    that originated the /reanalyze. Best-effort — a missing bot, channel,
    or message ID is logged and ignored. The job state is already
    persisted in DB regardless.
    """
    if bot is None:
        return
    import db
    job = db.get_reanalyze_job(job_id)
    if not job:
        return
    cid = job.get("discord_channel_id")
    if not cid:
        return
    try:
        channel = bot.get_channel(int(cid))
        if channel is None:
            log.warning(
                f"Reanalyze job {job_id}: completion channel {cid} not found in cache"
            )
            return
        if status == "complete":
            s = stats or {}
            content = (
                f"**Reanalyze job #{job_id} complete** ({job['hours']}h window)\n"
                f"Target: {job['target_count']} | "
                f"Processed: {s.get('processed', 0)} | "
                f"Failed: {s.get('failed', 0)}"
            )
            if s.get("bridge_queued"):
                content += f" | Bridge queued: {s['bridge_queued']}"
            content += (
                f"\nTokens: {s.get('input_tokens', 0):,} in / "
                f"{s.get('output_tokens', 0):,} out\n"
                f"New analysis rows appended alongside old ones. "
                f"Run `/pulse` to see synthesis with refreshed data."
            )
        else:
            content = (
                f"**Reanalyze job #{job_id} FAILED** ({job['hours']}h window)\n"
                f"Error: {(error or 'unknown')[:300]}\n"
                f"Progress preserved in DB. The job marked itself failed; "
                f"running `/reanalyze` again will start a fresh job."
            )
        # Try to edit the original status message if we have one; fall back
        # to a new post in the same channel.
        msg_id = job.get("discord_status_message_id")
        if msg_id:
            try:
                msg = await channel.fetch_message(int(msg_id))
                await msg.edit(content=content[:1900])
                return
            except Exception:
                pass  # fall through to new post
        await channel.send(content[:1900])
    except Exception as e:
        log.warning(
            f"Reanalyze job {job_id}: failed to post completion message: {e}"
        )


async def _bridge_post_pending_job(bot=None):
    """Scheduled job: poll GitHub bridge pending/, post any new pulses to Discord."""
    try:
        from github_bridge.jobs import post_pending_pulses_job
        await post_pending_pulses_job(bot=bot)
    except Exception as e:
        log.error(f"GitHub bridge post-pending failed: {e}", exc_info=True)


async def _ingest_feed_tick_job(bot=None):
    """Scheduled job: announce next pending HIGH/MEDIUM ingestion to the feed channel."""
    try:
        from discord_bot.ingestion_feed import announce_next_pending
        await announce_next_pending(bot=bot)
    except Exception as e:
        log.error(f"Ingestion feed tick failed: {e}", exc_info=True)


async def _claude_lane_pull_job():
    import asyncio
    try:
        from github_bridge import claude_lane
        await asyncio.to_thread(claude_lane.pull)
    except Exception as e:
        log.error(f"Claude lane pull failed: {e}", exc_info=True)


async def _claude_lane_fallback_job():
    try:
        from github_bridge import claude_lane
        await claude_lane.run_fallbacks()
    except Exception as e:
        log.error(f"Claude lane fallback failed: {e}", exc_info=True)


async def _claude_lane_sweep_job():
    try:
        from github_bridge import claude_lane
        await claude_lane.sweep_before_pulse()
    except Exception as e:
        log.error(f"Claude lane pre-pulse sweep failed: {e}", exc_info=True)


async def _bridge_dump_high_ingestion_job():
    """Scheduled job: package pending HIGH PDFs to the GitHub bridge.

    Sync function wrapped in asyncio.to_thread because it does blocking
    I/O (urllib calls to GitHub API + local PDF reads).
    """
    import asyncio
    try:
        from github_bridge.ingestion import dump_pending_high_ingestions_job
        await asyncio.to_thread(dump_pending_high_ingestions_job)
    except Exception as e:
        log.error(f"Bridge HIGH-ingestion dump failed: {e}", exc_info=True)


async def _bridge_pull_completed_ingestion_job():
    """Scheduled job: pull completed Opus analyses from the bridge into the DB."""
    import asyncio
    try:
        from github_bridge.ingestion import pull_completed_ingestions_job
        await asyncio.to_thread(pull_completed_ingestions_job)
    except Exception as e:
        log.error(f"Bridge HIGH-ingestion pull failed: {e}", exc_info=True)


async def _bridge_watchdog_timeout_job():
    """Scheduled job: convert stale 'committed' rows into 'fallback_to_gemini'."""
    import asyncio
    try:
        from github_bridge.ingestion import watchdog_timeout_committed_job
        await asyncio.to_thread(watchdog_timeout_committed_job)
    except Exception as e:
        log.error(f"Bridge watchdog failed: {e}", exc_info=True)


async def _bridge_fallback_sweeper_job():
    """Scheduled job: run Gemini deep-analysis on rows tagged fallback_to_gemini.

    The sweeper is itself async (calls async Gemini path) — no asyncio.to_thread.
    """
    try:
        from github_bridge.ingestion import fallback_sweeper_job
        await fallback_sweeper_job()
    except Exception as e:
        log.error(f"Bridge fallback sweeper failed: {e}", exc_info=True)


async def _ask_qc_job():
    """Daily 03:00 ET - grade yesterday's /ask interactions.

    Reads /data/ask-logs/{yesterday-UTC}.md, runs the Gemini judge
    over every interaction, renders a markdown report, writes it
    locally to /data/ask-qc/{date}.md, pushes to pulse-data:ask-qc/.

    Graceful degradation:
      - Missing log file -> log + exit
      - Empty log file (0 interactions) -> write stub locally,
        skip GitHub push
      - Gemini failures per interaction -> UNGRADED in report
      - GitHub push failure -> log WARNING, don't raise (local
        file is source of truth)

    Records a pipeline_events row on completion with the daily stats."""
    from pathlib import Path
    from datetime import datetime, timezone, timedelta
    from config import settings as _settings
    import db as _db

    try:
        # Yesterday UTC - the day whose log file is now closed
        now = datetime.now(timezone.utc)
        date = (now - timedelta(days=1)).strftime("%Y-%m-%d")

        base_dir = Path(_settings.pdf_download_dir).resolve().parent
        log_dir = base_dir / "ask-logs"
        qc_dir = base_dir / "ask-qc"
        qc_dir.mkdir(parents=True, exist_ok=True)

        log_path = log_dir / f"{date}.md"
        if not log_path.exists():
            log.info(f"ask-qc: no log for {date}, nothing to grade")
            return

        from ask_qc.parser import parse_ask_log
        from ask_qc.grader import grade_day
        from ask_qc.aggregator import render_report

        text = log_path.read_text(encoding="utf-8")
        interactions = parse_ask_log(text)
        log.info(f"ask-qc: grading {date} ({len(interactions)} interactions)")

        if not interactions:
            report = render_report(date, [])
            (qc_dir / f"{date}.md").write_text(report, encoding="utf-8")
            log.info(f"ask-qc: 0 interactions on {date}, wrote stub, skipping push")
            _db.record_pipeline_event(
                "ask_qc", "completed",
                {"date": date, "interactions_total": 0,
                 "interactions_graded": 0, "interactions_ungraded": 0,
                 "github_pushed": False},
            )
            return

        graded = await grade_day(interactions, sem_size=3)
        report = render_report(date, graded)
        (qc_dir / f"{date}.md").write_text(report, encoding="utf-8")

        # Push to pulse-data:ask-qc/. Best-effort; local file is source of truth.
        pushed = False
        if _settings.github_token:
            try:
                from github_bridge import client as gh_client
                gh_client.put_file(
                    path=f"ask-qc/{date}.md",
                    content=report,
                    message=f"ask-qc: snapshot {date}",
                )
                pushed = True
            except Exception as e:
                log.warning(f"ask-qc: GitHub push failed for {date}: {e}")

        # Verdict tallies for the pipeline_event row
        from collections import Counter
        counts = Counter(g.overall_verdict for g in graded)
        ungraded = counts.get("UNGRADED", 0)
        _db.record_pipeline_event(
            "ask_qc", "partial" if ungraded > 0 else "completed",
            {
                "date": date,
                "interactions_total": len(interactions),
                "interactions_graded": len(graded) - ungraded,
                "interactions_ungraded": ungraded,
                "clean": counts.get("CLEAN", 0),
                "concern": counts.get("CONCERN", 0),
                "fail": counts.get("FAIL", 0),
                "github_pushed": pushed,
            },
        )
        log.info(
            f"ask-qc: done {date} - {counts.get('CLEAN', 0)}/"
            f"{counts.get('CONCERN', 0)}/{counts.get('FAIL', 0)}/"
            f"{ungraded} (clean/concern/fail/ungraded), "
            f"pushed={pushed}"
        )
    except Exception as e:
        log.error(f"ask-qc job failed: {e}", exc_info=True)
        try:
            _db.record_pipeline_event(
                "ask_qc", "failed",
                {"error": f"{type(e).__name__}: {e}"},
            )
        except Exception:
            pass


async def _ask_log_publish_job():
    """Push today's (and yesterday's, near the boundary) /ask interaction
    log files from /data/ask-logs/ to pulse-data:ask-logs/ on GitHub for
    browseable QC. Runs every 30 min.

    Idempotent: rewrites whatever's at the path with the current local
    content. No-ops cheaply if the file is unchanged (GitHub's put_file
    still commits but the content blob sha stays the same).
    """
    try:
        from pathlib import Path
        from datetime import datetime, timezone, timedelta
        from config import settings as _settings
        from github_bridge import client as gh_client

        base_dir = Path(_settings.pdf_download_dir).resolve().parent
        log_dir = base_dir / "ask-logs"
        if not log_dir.exists():
            log.debug("ask-log publish: no local log dir, nothing to push")
            return

        # Push today's + yesterday's files — covers any late writes near
        # the UTC date boundary. Older days were already pushed (or never
        # written if the bot was down then) and don't need re-pushing.
        now = datetime.now(timezone.utc)
        today = now.strftime("%Y-%m-%d")
        yesterday = (now - timedelta(days=1)).strftime("%Y-%m-%d")
        targets = [today, yesterday]

        pushed = 0
        for date_str in targets:
            local_path = log_dir / f"{date_str}.md"
            if not local_path.exists():
                continue
            try:
                content = local_path.read_text(encoding="utf-8")
            except Exception as e:
                log.warning(f"ask-log publish: couldn't read {local_path}: {e}")
                continue
            if not content.strip():
                continue
            try:
                gh_client.put_file(
                    path=f"ask-logs/{date_str}.md",
                    content=content,
                    message=f"ask-log: snapshot {date_str}",
                )
                pushed += 1
            except Exception as e:
                log.warning(
                    f"ask-log publish: GitHub commit failed for {date_str}: {e}"
                )
        if pushed:
            log.info(f"ask-log publish: pushed {pushed} day file(s) to pulse-data")
    except Exception as e:
        log.error(f"ask-log publish job failed: {e}", exc_info=True)


async def _user_profile_refresh_job(bot=None, force: bool = False):
    """Daily cron (15:00 local / 3 PM ET). Re-runs the profile backfill for
    active users, then prunes anyone outside the top-N cutoff.

    The backfill upserts new + existing profiles for users above the
    20-message threshold AND in the top settings.max_user_profiles. After
    upsert, prune_user_profiles_to_top_n drops any older profiles whose
    activity has fallen below the cutoff so the table stays bounded.

    `force=True` (from /refresh_profiles force:true) bypasses the
    20-msg delta gate — every user above the 30-msg lifetime floor
    gets re-profiled. Used after a prompt change to refresh all
    existing dossiers in one shot.
    """
    # One refresh at a time across both processes: the nightly run is in the
    # batch process, /refresh_profiles runs in the bot process, and
    # max_instances only covers one scheduler.
    lock = _try_file_lock("profile-refresh.lock")
    if lock is False:
        log.warning("User-profile refresh: another refresh is running, skipped")
        return False
    try:
        from scripts.backfill_user_profiles import run as backfill_run
        import db
        # Channels=[] → backfill reads ALL chat_messages within the
        # window. Profile builder no longer scopes to profile_channels.
        log.info(
            f"User-profile refresh: scanning ALL ingested channels for "
            f"{settings.profile_window_days}d (force={force})"
        )
        await backfill_run(settings.profile_window_days, [], force=force)
        # Prune to top N by message_count_at_update
        pruned = db.prune_user_profiles_to_top_n(settings.max_user_profiles)
        if pruned:
            log.info(
                f"User-profile refresh: pruned {len(pruned)} below-cutoff "
                f"profiles: "
                f"{[p.get('display_name') or p.get('username') for p in pruned[:10]]}"
            )
        # Profiles nobody rewrote tonight get the current checks too
        # (2026-11-06: 104 stored bullets failed checks written after them).
        try:
            import asyncio
            from scripts import profile_guards
            swept = await asyncio.to_thread(profile_guards.sweep_stored)
            log.info(f"User-profile refresh: guard sweep {swept}")
        except Exception as e:
            log.warning(f"User-profile refresh: guard sweep failed: {e}")

        # Publish a markdown snapshot to GitHub (pulse-data branch) so
        # users can read the current dossier set without shell access.
        # pulse-data is intentionally NOT the working branch — committing
        # here doesn't trigger a Railway redeploy. Failure is non-fatal:
        # if the bridge is misconfigured, the in-DB profiles are still
        # the source of truth for /ask.
        if settings.github_token:
            try:
                from github_bridge import client as gh_client
                from datetime import datetime, timezone
                md = db.export_user_profiles_markdown()
                stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
                gh_client.put_file(
                    path="profile-snapshots/user-profiles-snapshot.md",
                    content=md,
                    message=f"profiles: daily snapshot {stamp}",
                )
                log.info(
                    "User-profile refresh: published snapshot to "
                    "pulse-data:profile-snapshots/user-profiles-snapshot.md"
                )
            except Exception as e:
                log.warning(
                    f"User-profile refresh: snapshot publish failed "
                    f"(non-fatal, DB profiles still current): {e}"
                )
    except Exception as e:
        log.error(f"User-profile refresh failed: {e}", exc_info=True)
    finally:
        if lock:
            lock.close()
    return True


async def _profile_sweep_startup_job():
    """One run of profile_guards.sweep_stored after boot, under the refresh
    lock so it never overlaps a refresh."""
    lock = _try_file_lock("profile-refresh.lock")
    if lock is False:
        log.info("User-profile startup sweep: a refresh is running, skipped")
        return
    try:
        import asyncio
        from scripts import profile_guards
        swept = await asyncio.to_thread(profile_guards.sweep_stored)
        log.info(f"User-profile startup sweep: {swept}")
    except Exception as e:
        log.warning(f"User-profile startup sweep failed: {e}")
    finally:
        if lock:
            lock.close()


def _try_file_lock(name: str):
    """An exclusive lock file next to the database, held until the returned
    file is closed. False when another process holds it, None where the
    platform has no fcntl (local Windows runs, which have one process)."""
    try:
        import fcntl
    except ImportError:
        return None
    from pathlib import Path
    f = open(Path(settings.db_path).parent / name, "a")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return False
    return f


async def _chat_catchup_periodic_job(bot=None):
    """Periodic backstop (every 4h) for the chat-ingestion catchup
    that normally only fires on bot.on_ready / on_resumed events.

    Today's zhawk-thawghts perm-fix surfaced the gap: when the bot
    stays connected to Discord's gateway with no flap, catchup never
    runs. A channel that becomes accessible mid-day (perm grant, name
    change, etc.) won't get backfilled until the bot restarts.

    Cheap: MAX(latest_stored_posted_at) per channel limits scan window.
    A typical 4h gap is ~50-200 messages per channel × 12 channels.
    Idempotent via UNIQUE(discord_message_id) — duplicates silently skip.
    """
    if bot is None:
        log.warning("chat_catchup_periodic: bot=None, skipping")
        return
    try:
        from chat_ingestion.watcher import run_chat_catchup
        # force=True bypasses the 2-min rate limit guard since periodic
        # invocations are at 4h spacing which the guard doesn't anticipate.
        n = await run_chat_catchup(bot, reason="periodic", force=True)
        log.info(f"chat_catchup_periodic: stored {n} new rows across channels")
    except Exception as e:
        log.error(f"chat_catchup_periodic failed: {e}", exc_info=True)


async def _chat_purge_job():
    """Daily cron (04:00 local). Deletes chat_messages rows older than
    settings.chat_retention_days. Logs the count purged. No-op when
    retention is 0 (purge disabled).

    The table grows ~8-15k rows/day across the configured channels.
    180 days = ~2M rows / ~400 MB on the /data volume — fine. Older
    history isn't useful for the profile-refresh windows (30d) or
    /ask claim verification (recent quotes), so dropping it keeps
    queries fast and storage bounded.
    """
    try:
        import db
        retention = int(getattr(settings, "chat_retention_days", 0) or 0)
        if retention <= 0:
            log.debug("chat_messages purge: retention=0, skipping")
            return
        deleted = db.purge_old_chat_messages(retention)
        if deleted > 0:
            log.info(
                f"chat_messages purge: deleted {deleted} rows older "
                f"than {retention} days"
            )
        else:
            log.debug(
                f"chat_messages purge: nothing older than {retention} days"
            )
    except Exception as e:
        log.error(f"chat_messages purge failed: {e}", exc_info=True)


async def _retention_purge_job():
    """Daily cron (04:15 local) — append-only table retention.

    Trims four tables that grow unbounded by design:

      pdf_analyses     — keeps the latest 2 rows per pdf_file_id.
                          Re-analyses leave history rows around for
                          forensics; only the most-recent two are
                          useful (current + immediate prior for diff).
      processing_log   — drops rows older than 30 days. Forensic
                          audit trail; no use case for older.
      pipeline_events  — drops rows older than 90 days. Same reasoning;
                          90 covers two QC review-cycles of history.
      daily_reports    — keeps `report_type='daily'` rows indefinitely
                          (small volume, ~1 per day), drops
                          `report_type='manual'` rows older than 30
                          days. Manual /pulse runs are test artifacts.

    Run sequentially with explicit COMMIT between each so a failure
    on one table doesn't roll back the others. Counts logged so
    operators can see retention biting (if a count jumps suddenly,
    something upstream is generating noise).
    """
    try:
        import db
        results = db.run_retention_purge()
        for table, count in (results or {}).items():
            if count > 0:
                log.info(f"retention purge: {table} dropped {count} rows")
            else:
                log.debug(f"retention purge: {table} clean")
    except Exception as e:
        log.error(f"retention purge job failed: {e}", exc_info=True)


def configured_channels() -> dict[str, str]:
    """Every channel entry the bot is configured with (an ID, or a name
    written the old way), mapped to what it is used for. Ingestion is all
    channels since 2026-10-04, so only the specific lists are here."""
    import channel_config
    out: dict[str, str] = {}
    for e in channel_config.parse(settings.chat_ingestion_channels):
        out[e] = "chat ingestion"
    for e in channel_config.parse(settings.chat_eager_ocr_channels):
        out.setdefault(e, "screenshot OCR and member trades")
    for c in settings.resolve_analyst_callers():
        if c.get("enabled"):
            key = str(c.get("channel_id") or c.get("channel") or "").lower()
            if key:
                out[key] = f"{c.get('display') or c.get('name')}'s trade log"
    for e in channel_config.parse(settings.pulse_command_channels):
        out.setdefault(e, "admin commands")
    return out


def missing_channels(configured: dict[str, str], live_ids: set[str],
                     live_names: set[str]) -> list[str]:
    """Configured entries that match no channel in the server, by ID or by
    (lowercase) name, as 'entry (use)' lines."""
    import channel_config
    return [f"{channel_config.label(e)} ({use})" for e, use in sorted(configured.items())
            if e not in live_ids and e not in live_names]


async def _channel_config_watchdog_job(bot=None):
    """Ops ping when a configured channel name no longer exists in the
    server. Channels are configured by name, so a rename in Discord cuts
    the bot off silently: kloh's alert channel was renamed around
    2026-10-02 and nothing it posted was read until an audit noticed on
    10-04. Daily, so a rename costs at most a day."""
    try:
        if bot is None or not getattr(bot, "guilds", None):
            return
        chans = [ch for g in bot.guilds for ch in g.channels]
        gone = missing_channels(configured_channels(),
                                {str(ch.id) for ch in chans},
                                {ch.name.lower() for ch in chans})
        if not gone:
            log.info("Channel config watchdog: every configured channel exists")
            return
        from discord_bot.ops_alert import ops_alert
        await ops_alert(
            "Channel config: these configured channels are not in the server "
            "(deleted, or a name entry whose channel was renamed), so the bot "
            "reads nothing from them: " + "; ".join(gone) + ". Update config.py "
            "(use channel IDs; channel_config.py).",
            dedupe_key="channel-config-" + ",".join(gone)[:80])
        log.warning(f"Channel config watchdog: missing {gone}")
    except Exception as e:
        log.error(f"Channel config watchdog failed: {e}")


# The feed is bursty, so a morning count is the wrong test: measured over
# 2026-08-25..10-02, 2026-09-22 had 0 PDFs by 11 AM ET and 281 by night,
# and four other normal days had under 15 by 11. What a stall looks like
# is a long gap since the LAST PDF: 2026-09-30 and 10-02 went over a day
# with none. Checked at 11:00 and 16:00 ET on market days.
RESEARCH_FEED_MAX_GAP_HOURS = 24
# The 16:00 check also pages when the market day itself has had no PDF at all
# (2026-11-05 audit: the 11-03 stall stayed under 24 h at both checks and paged
# a day late). Measured 2026-08-20..11-05, one market day (09-22) had none by
# 16:00 ET and then a normal day's research; every other such day was a stall.
RESEARCH_FEED_EMPTY_DAY_HOUR = 16


async def _research_feed_watchdog_job(bot=None):
    """Ops ping when the newest PDF is over RESEARCH_FEED_MAX_GAP_HOURS old,
    or, at the 16:00 ET run, when the market day has had no PDF at all.

    2026-09-30 to 10-02 the Dropbox feed delivered 0, 27 and 0 PDFs. The
    bot polled every 15 minutes, found nothing and said nothing, and the
    stall surfaced two days later as a failed Omnipulse editor run. The
    cause sits upstream of this repo (whatever fills /Current), so the
    check tests for the absence of a result, like the missing-pulse
    watchdog, and names the count so the owner can tell a slow morning
    from a dead feed."""
    try:
        import db
        from datetime import datetime
        from pytz import timezone as _tz, utc as _utc

        local_now = datetime.now(_tz(settings.timezone))
        today = local_now.strftime("%Y-%m-%d")
        if local_now.weekday() >= 5:
            return
        try:
            import world_context
            if world_context.is_us_market_holiday(today):
                return
        except Exception:
            pass
        # A file that was not a PDF is not research: 305 of them arrived on
        # 2026-10-27 and would have reset this clock.
        from dropbox_client.watcher import JUNK_MAX_BYTES, NOT_PDF_PREFIX
        last = db.get_connection().execute(
            "SELECT MAX(created_at) FROM pdf_files WHERE NOT (status = 'FAILED' AND "
            "(IFNULL(file_size_bytes, ?) < ? OR IFNULL(error_message, '') LIKE ?))",
            (JUNK_MAX_BYTES, JUNK_MAX_BYTES, NOT_PDF_PREFIX + "%")).fetchone()[0]
        gap_h = None
        last_dt = None
        if last:
            # created_at is SQLite's space format, UTC
            last_dt = datetime.strptime(last[:19].replace("T", " "), "%Y-%m-%d %H:%M:%S") \
                .replace(tzinfo=_utc)
            gap_h = market_gap_hours(last_dt, datetime.now(_utc), settings.timezone)
        text = research_feed_alert(gap_h)
        if not text:
            midnight = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
            text = empty_day_alert(local_now.hour, last_dt is not None and last_dt >= midnight)
        if not text:
            log.info(f"Research feed watchdog: last PDF {gap_h:.1f} h ago, fine")
            return
        from discord_bot.ops_alert import ops_alert
        await ops_alert(text, dedupe_key=f"research-feed-{today}")
        log.warning(f"Research feed watchdog: {text}")
    except Exception as e:
        log.error(f"Research feed watchdog failed: {e}")


def market_gap_hours(last_utc, now_utc, tz_name: str, is_closed=None) -> float:
    """Hours between two times, minus 24 for every whole calendar day in
    between (New York dates) that is a weekend or market holiday, so a
    Friday-afternoon PDF and a Monday-morning check read as about 20 hours,
    not 68. `is_closed(date_iso)` defaults to world_context's holiday list."""
    from datetime import timedelta
    from pytz import timezone as _tz
    if is_closed is None:
        def is_closed(d):
            try:
                import world_context
                return bool(world_context.is_us_market_holiday(d))
            except Exception:
                return False
    tz = _tz(tz_name)
    gap = (now_utc - last_utc).total_seconds() / 3600
    day = last_utc.astimezone(tz).date() + timedelta(days=1)
    end = now_utc.astimezone(tz).date()
    while day < end:
        if day.weekday() >= 5 or is_closed(day.isoformat()):
            gap -= 24
        day += timedelta(days=1)
    return max(gap, 0.0)


def research_feed_alert(gap_hours: float | None) -> str:
    """The ops line when the newest PDF is older than
    RESEARCH_FEED_MAX_GAP_HOURS (or there is none), '' otherwise."""
    if gap_hours is not None and gap_hours <= RESEARCH_FEED_MAX_GAP_HOURS:
        return ""
    age = "no PDF on record" if gap_hours is None else f"the last one arrived {gap_hours:.0f} hours ago"
    return (f"Research feed: no new PDF in Dropbox for over {RESEARCH_FEED_MAX_GAP_HOURS} "
            f"hours ({age}). Check for failed Dropbox polls in the worker log, then "
            f"whatever fills /Current. The pulse and Omnipulse run on this research.")


def empty_day_alert(local_hour: int, any_pdf_today: bool) -> str:
    """The ops line when it is RESEARCH_FEED_EMPTY_DAY_HOUR or later on a
    market day and no PDF has arrived since local midnight, '' otherwise."""
    if any_pdf_today or local_hour < RESEARCH_FEED_EMPTY_DAY_HOUR:
        return ""
    return ("Research feed: no new PDF in Dropbox today. Check for failed Dropbox polls "
            "in the worker log, then whatever fills /Current. The pulse and Omnipulse "
            "run on this research.")


async def _backup_pulse_job(bot=None):
    """Write the morning pulse with Gemini when the Claude routine has not
    delivered one by the backup time (owner, 2026-10-13).

    The routine runs on the owner's Claude subscription; if that usage runs
    out at 10:00 there is no pulse at all (2026-08-11 it ran out mid-run).
    This runs the same DRAFT/AUDIT prompts through Gemini, labels the result
    a backup under the headline, and records it as the day's scheduled
    pulse, so the next window starts from it. A routine pulse that lands
    after this still posts; the room then sees both, the backup first."""
    try:
        import db
        from datetime import datetime
        from pytz import timezone as _tz

        local_now = datetime.now(_tz(settings.timezone))
        today = local_now.strftime("%Y-%m-%d")
        if local_now.weekday() >= 5:
            return
        try:
            import world_context
            if world_context.is_us_market_holiday(today):
                return
        except Exception:
            pass
        if db.daily_pulse_delivered_on(today):
            log.info(f"Backup pulse: the routine delivered for {today}")
            return
        if db.watchdog_already_alerted("backup_pulse", today):
            log.info(f"Backup pulse: already ran for {today}")
            return
        # Recorded first, so a restart mid-run cannot post a second backup.
        db.log_event(None, "backup_pulse", "started", today)
        log.warning(f"Backup pulse: no scheduled pulse for {today} by "
                    f"{local_now:%H:%M} ET; writing one with Gemini")
        try:
            from discord_bot.ops_alert import ops_alert
            await ops_alert(
                f"⚠️ No pulse from the routine by {local_now:%H:%M} ET on {today}. "
                f"Posting the Gemini backup pulse. Check the routine (Claude usage?).",
                dedupe_key=f"backup_pulse:{today}")
        except Exception:
            pass
        from pipeline.orchestrator import run_daily_pulse
        report = await run_daily_pulse(bot, backup=True)
        if report:
            log.info(f"Backup pulse delivered: {report.pdf_count} reports")
        else:
            log.warning("Backup pulse: no analyses to write from")
    except Exception as e:
        log.error(f"Backup pulse failed: {e}", exc_info=True)


async def _missing_pulse_watchdog_job(bot=None):
    """Post to the pulse channels when a market-open weekday produced no
    scheduled pulse.

    Why this exists (2026-08-11): the Claude.ai routine that writes the
    pulse ran out of model credits mid-run. It wrote one progress stamp at
    STEP 2 and stopped. No pulse, no error artifact, no skip marker, no
    alert. The miss was found only because a human noticed the pulse was
    absent and went digging through the pulse-data branch.

    The routine's holiday path self-documents by committing a skip marker,
    but that only works while the agent is alive to commit it. Credit
    exhaustion, a crash, or a bootstrap failure all kill the agent before
    it can report anything. So the check has to live outside the routine,
    on the always-on worker, and it deliberately tests for the ABSENCE OF A
    RESULT rather than trying to detect any particular cause.

    scripts/routine_watcher.py looks like it covers this but does not: it
    is a manual tool a human invokes under the Monitor tool to watch a fire
    in real time. Nothing schedules it.
    """
    try:
        import db
        from datetime import datetime
        from pytz import timezone as _tz

        local_now = datetime.now(_tz(settings.timezone))
        today = local_now.strftime("%Y-%m-%d")

        # Weekends never fire a pulse. The cron already restricts to
        # mon-fri; this is belt-and-braces for a misfire replay.
        if local_now.weekday() >= 5:
            return

        # Market holidays are an expected miss, not a failure.
        try:
            import world_context
            holiday = world_context.is_us_market_holiday(today)
        except Exception:
            holiday = False
        if holiday:
            log.info(f"Missing-pulse watchdog: {today} is {holiday} — no "
                     f"pulse expected, staying quiet")
            return

        if db.daily_pulse_delivered_on(today):
            log.info(f"Missing-pulse watchdog: pulse delivered for {today}")
            return

        if db.watchdog_already_alerted("pulse_watchdog", today):
            log.info(f"Missing-pulse watchdog: already alerted for {today}")
            return

        log.warning(f"Missing-pulse watchdog: NO scheduled pulse for {today}")

        # Record before posting. A send failure must not re-alert on the
        # next worker restart; the log line above is the durable signal.
        try:
            db.log_event(None, "pulse_watchdog", "missing", today)
        except Exception as e:
            log.error(f"Missing-pulse watchdog: could not record alert: {e}")

        if bot is None:
            return
        raw = (settings.discord_channel_id or "").strip()
        channel_ids = [c.strip() for c in raw.split(",") if c.strip()]
        if not channel_ids:
            return

        body = (
            f"⚠️ **No market pulse today ({today}).** The synthesis routine "
            f"did not deliver one. Markets were open, so this is a failure, "
            f"not a scheduled skip.\n"
            f"Research already ingested is not lost — the next successful "
            f"run covers the full window back to the last pulse."
        )
        for cid in channel_ids:
            try:
                ch = bot.get_channel(int(cid))
                if ch is None:
                    ch = await bot.fetch_channel(int(cid))
                await ch.send(body[:1900])
            except Exception as e:
                log.error(f"Missing-pulse watchdog: send to {cid} failed: {e}")
    except Exception as e:
        log.error(f"Missing-pulse watchdog failed: {e}", exc_info=True)


def purge_message(purged: list[dict], retention: int) -> str:
    """The line the weekly purge reports: how many rows left the trade log,
    which rows the rule takes, and the ten tickers with the most."""
    from db_parts.analyst import PURGE_MIN_AGE_DAYS
    by_ticker: dict[str, int] = {}
    for r in purged:
        tk = r.get("ticker") or "?"
        by_ticker[tk] = by_ticker.get(tk, 0) + 1
    top = sorted(by_ticker.items(), key=lambda x: (-x[1], x[0]))
    tickers = ", ".join(f"{tk}×{n}" for tk, n in top[:10])
    more = f", and {len(top) - 10} more tickers" if len(top) > 10 else ""
    rows = "row" if len(purged) == 1 else "rows"
    return (f"🧹 **Analyst log purge:** deleted {len(purged)} {rows} from the trade log. Each was "
            f"posted more than {PURGE_MIN_AGE_DAYS} days ago for a contract that expired more than "
            f"{retention} days ago with no exit posted. By ticker: {tickers}{more}.")


async def _analyst_purge_job(bot=None):
    """Weekly cron (Sunday 04:30 local). Hard-deletes analyst_trades rows
    that are marked expired_unknown, have been past expiry for more than
    settings.analyst_trade_retention_days and were posted more than
    db_parts.analyst.PURGE_MIN_AGE_DAYS ago. Reports the count to the ops channel
    (test-channel) when anything was purged.

    Until 2026-12-13 the report went to the channel the trade-logged posts
    go to (ANALYST_TEST_ANNOUNCE_CHANNEL, the stocks room on the worker),
    because the two shared one setting (owner: "make the message go to
    test channel instead of stock channel").
    """
    try:
        import db
        # Published books ride along on this cron. A correction lands
        # within minutes of the book or not at all, so anything older
        # than a few days is dead weight. Unconditional: it is not
        # governed by analyst_trade_retention_days and must still run
        # when trade retention is disabled.
        try:
            dropped = db.prune_bot_book_posts(keep_days=3)
            if dropped:
                log.info(f"Book-post prune: deleted {dropped} rows")
        except Exception as e:
            log.warning(f"Book-post prune failed (non-fatal): {e}")

        retention = settings.analyst_trade_retention_days
        if retention <= 0:
            return
        purged = db.purge_old_expired_analyst_trades(days_after_expiry=retention)
        if not purged:
            log.info("Analyst purge: nothing to delete")
            return
        log.info(f"Analyst purge: deleted {len(purged)} rows")
        from datetime import datetime, timezone
        from discord_bot.ops_alert import ops_alert
        await ops_alert(purge_message(purged, retention),
                        dedupe_key=f"analyst-purge-{datetime.now(timezone.utc):%Y-%m-%d}")
    except Exception as e:
        log.error(f"Analyst purge failed: {e}", exc_info=True)


async def _recheck_expiry_closes() -> int | None:
    """Correct the expiry-day closes stored from a stale price read, once
    (owner, 2026-12-09; analyst_log/expiry_outcome.corrections has the
    rule). Returns the rows corrected, None when the recheck is already
    done or cannot run. A file beside the database marks it done, and it
    is written only when every row's bars could be read."""
    import asyncio
    from pathlib import Path
    import db
    from analyst_log import expiry_outcome, strike_check
    marker = Path(settings.db_path).parent / "expiry-close-recheck-2026-12.done"
    if strike_check._offline() or marker.exists():
        return None
    rows = db.expiry_closes_stored(expiry_outcome.RECHECK_FROM, expiry_outcome.RECHECK_TO)
    fixes, unread = await asyncio.to_thread(expiry_outcome.corrections, rows)
    stored = db.correct_expiry_closes(fixes)
    log.info(f"Analyst expire sweep: recheck of {len(rows)} stored expiry closes corrected "
             f"{stored}, {unread} could not be read")
    if not unread:
        marker.write_text(f"{len(rows)} rows read, {stored} corrected\n", encoding="utf-8")
    return stored


async def _analyst_expire_sweep_job(bot=None):
    """Daily cron: mark any analyst-trade row whose expiry has passed as
    'expired_unknown'. Posts a summary to the announce channel if anything
    was marked. Handles the case-C failure mode where the analyst forgets to
    post a close — once the contract expires we drop it from the
    "currently open" view by setting inferred_status.
    """
    try:
        import db
        expired_rows = db.mark_expired_analyst_positions()
    except Exception as e:
        log.error(f"Analyst expire sweep failed: {e}", exc_info=True)
        return
    # What each no-exit position's contract was worth at expiry: the
    # underlying's close on expiry day, stored once (2026-11-20,
    # analyst_log/expiry_outcome.py). The price feed blocks, so it runs in
    # a thread. The first run fills the rows already marked.
    try:
        missing = db.expired_rows_missing_close()
        if missing:
            import asyncio
            from analyst_log import expiry_outcome
            closes = await asyncio.to_thread(expiry_outcome.closes_for, missing)
            stored = db.set_expiry_closes(closes)
            log.info(f"Analyst expire sweep: stored the expiry-day close on {stored} of "
                     f"{len(missing)} rows with no exit posted")
    except Exception as e:
        log.error(f"Analyst expire sweep: expiry closes failed: {e}", exc_info=True)
    try:
        await _recheck_expiry_closes()
    except Exception as e:
        log.error(f"Analyst expire sweep: expiry close recheck failed: {e}", exc_info=True)
    try:
        if not expired_rows:
            log.info("Analyst expire sweep: nothing to mark")
            return
        log.info(
            f"Analyst expire sweep: marked {len(expired_rows)} rows as "
            f"expired_unknown (announcement disabled)"
        )
        # Announcement disabled per user preference — the expire-sweep
        # logic still runs (positions get dropped from "currently open"
        # via the inferred_status flag), but no embed gets posted. If
        # you want to see what was marked, check the log line above or
        # query analyst_trades WHERE inferred_status='expired_unknown'.
        return
    except Exception as e:
        log.error(f"Analyst expire sweep failed: {e}", exc_info=True)


async def _sleeper_players_refresh_job():
    """Daily refresh of the sleeper_players id->name cache. Failure is
    non-fatal: the fantasy tool's lazy backstop retries on next use and
    a stale cache still translates almost every id."""
    import asyncio as _asyncio
    import db
    from report import sleeper_data
    try:
        rows = await _asyncio.to_thread(sleeper_data.fetch_players_trimmed)
        n = await _asyncio.to_thread(db.upsert_sleeper_players, rows)
        log.info(f"Sleeper players cache refreshed: {n} rows")
    except Exception as e:
        log.error(f"Sleeper players cache refresh failed: {e}")


CALENDAR_PNG_DIR = "/data/calendar-posts"
CALENDAR_PNG_KEEP_DAYS = 60


def _keep_calendar_png(date_iso: str, png: bytes) -> None:
    """Keep the posted sheet on the volume for the quality audit
    (.claude/skills/quality-audit, 2026-10-02): the bot cannot read its
    own message back from the calendar channel (Discord 403), and a
    rebuild hours later prices different moves. About 200 KB a day,
    pruned after CALENDAR_PNG_KEEP_DAYS. Never fails the job."""
    import os
    import time as _time
    try:
        os.makedirs(CALENDAR_PNG_DIR, exist_ok=True)
        with open(os.path.join(CALENDAR_PNG_DIR, f"{date_iso}.png"), "wb") as f:
            f.write(png)
        cutoff = _time.time() - CALENDAR_PNG_KEEP_DAYS * 86400
        for name in os.listdir(CALENDAR_PNG_DIR):
            path = os.path.join(CALENDAR_PNG_DIR, name)
            if os.path.getmtime(path) < cutoff:
                os.remove(path)
    except Exception as e:
        log.warning(f"Calendar {date_iso}: could not keep the posted PNG: {e}")


async def _ask_outcome_read_job():
    """Read the room's reaction to every /ask answer not yet read. A run
    whose every call failed pings ops, because a silent gap here would read
    as a day with no complaints."""
    from discord_bot import room_outcome
    try:
        out = await room_outcome.run()
    except Exception as e:
        log.error(f"ask outcome read failed: {e}", exc_info=True)
        out = {"error": str(e)}
    log.info(f"ask outcome read: {out}")
    if out.get("error") or (out.get("failed") and not out.get("judged")):
        try:
            from discord_bot.ops_alert import ops_alert
            await ops_alert("The nightly read of how /ask answers were received failed "
                            f"({str(out.get('error') or 'every call failed')[:120]}). The outcome "
                            "measure has no row for those answers until the next run.",
                            dedupe_key="ask-outcome-read")
        except Exception as e:
            log.warning(f"ask outcome read: ops alert failed ({e})")


async def _report_consensus_job():
    """Record Yahoo's estimates for the companies about to report. A run
    that stores nothing while the calendar lists names, or cannot read the
    calendar at all, pings ops: the result lines would fall back to an
    estimate read off a news line."""
    import asyncio as _asyncio
    from report import report_consensus
    try:
        out = await _asyncio.to_thread(report_consensus.capture)
    except Exception as e:
        log.error(f"report consensus capture failed: {e}", exc_info=True)
        out = {"error": str(e)}
    log.info(f"report consensus capture: {out}")
    problem = ""
    if out.get("error"):
        problem = f"failed ({out['error'][:120]})"
    elif out.get("feed_down") and not out.get("dates"):
        problem = "could not read the earnings calendar"
    elif out.get("names") and not out.get("stored"):
        problem = f"stored nothing for {out['names']} companies (Yahoo gave no estimates)"
    if problem:
        try:
            from discord_bot.ops_alert import ops_alert
            await ops_alert(f"Report consensus capture {problem}. Revenue beat or miss lines "
                            "for the coming reports will use a news line or show growth only.",
                            dedupe_key="report-consensus-capture")
        except Exception as e:
            log.warning(f"report consensus: ops alert failed ({e})")


async def _daily_calendar_job(bot=None):
    """Nightly Omnibeta calendar graphic (2026-08-20, spec
    docs/superpowers/specs/2026-08-15-daily-calendar-graphic-design.md).
    Fires 00:00 UTC Mon-Fri = Sun-Thu evening ET; covers the UTC
    calendar date at fire time, which is the next US session. Never
    skips silently and never posts a misleading empty sheet."""
    import asyncio as _asyncio
    from datetime import datetime, timezone as _tz
    import db
    from report.calendar_data import build_calendar_day
    from report.calendar_render import render_calendar_png
    from discord_bot.sender import send_file_to_channels

    import pytz as _pytz
    from world_context import next_trading_day
    from report.calendar_data import lineup_signature
    today_et = datetime.now(_pytz.timezone(settings.timezone)).strftime("%Y-%m-%d")
    date_iso = next_trading_day(today_et)
    try:
        if db.calendar_already_posted(date_iso):
            log.info(f"Calendar {date_iso}: already posted — skipping")
            return

        # build_calendar_day does paced Finnhub I/O (up to ~4 min on a
        # cold cap cache) — keep it off the event loop.
        day = await _asyncio.to_thread(build_calendar_day, date_iso)

        if not day.earnings_available and not day.econ_available:
            # Both feeds down: plain honest line, no empty sheet (§6).
            db.record_pipeline_event(
                "calendar_watchdog", "failed",
                payload=f"{date_iso}: both feeds unavailable",
            )
            log.error(f"Calendar {date_iso}: both data feeds unavailable")
            if bot is not None:
                from discord_bot.sender import send_plain_messages
                # The sheet moved to the omni-calendar channel on
                # 2026-08-28; the failure notice must follow it, or the
                # calendar channel goes silent while a pulse channel
                # gets an apology for a sheet it never carried.
                raw = (settings.calendar_channel_ids
                       or settings.discord_channel_id or "").strip()
                for cid in [c.strip() for c in raw.split(",") if c.strip()]:
                    try:
                        ch = bot.get_channel(int(cid)) or \
                            await bot.fetch_channel(int(cid))
                        await send_plain_messages(ch, [
                            "Tonight's calendar could not be built "
                            "(data feeds unavailable)."
                        ])
                    except Exception as e:
                        log.error(f"Calendar fallback send {cid}: {e}")
            return

        png = await _asyncio.to_thread(render_calendar_png, day)
        if not day.earnings_available:
            log.error(f"Calendar {date_iso}: earnings feed down — "
                      f"posted econ-only sheet")
        if not day.econ_available:
            log.error(f"Calendar {date_iso}: econ feed down — "
                      f"posted earnings-only sheet")
        elif getattr(day, "econ_partial_reason", "") == "schedule_only":
            log.warning(f"Calendar {date_iso}: no economic feed answered, rows are the agencies' "
                        f"schedule only ({len(day.econ)} listed)")

        if bot is None:
            log.warning(f"Calendar {date_iso}: no bot instance — rendered "
                        f"but not posted")
            return
        from discord_bot.sender import send_file_collect_ids
        posts = await send_file_collect_ids(
            bot, png, f"omnibeta-calendar-{date_iso}.png",
            channel_ids=settings.calendar_channel_ids,
        )
        sent = len(posts)
        if sent:
            from report.calendar_data import lineup_json
            try:
                db.record_calendar_posts(date_iso, posts, lineup_signature(day),
                                         lineup_json(day))
            except Exception as e:
                log.error(f"Calendar {date_iso}: could not record posts: {e}")
            _keep_calendar_png(date_iso, png)
            db.record_pipeline_event(
                "calendar_posted", "completed",
                payload=f"{date_iso}: {sent} channel(s), "
                        f"{len(day.bmo)}+{len(day.amc)} names, "
                        f"{len(day.econ)} econ",
            )
            log.info(f"Calendar {date_iso}: posted to {sent} channel(s)")
            # X (2026-09-11): the same sheet, after Discord succeeded.
            # Dry run until X_POST_ENABLED; a failure here never
            # touches the Discord post.
            try:
                from report import x_client
                await _asyncio.to_thread(x_client.post_calendar, date_iso, day, png)
            except Exception as e:
                log.error(f"Calendar {date_iso}: X post failed (non-fatal): {e}")
        else:
            log.error(f"Calendar {date_iso}: send failed on all channels")
    except Exception as e:
        log.error(f"Calendar job failed for {date_iso}: {e}", exc_info=True)


async def _member_trade_batch_job():
    """Member text posts in the alert channels, read in batches
    (analyst_log/member_batch.py)."""
    import asyncio as _asyncio
    from analyst_log import member_batch
    try:
        results = await _asyncio.to_thread(member_batch.run)
    except Exception as e:
        log.warning(f"member trade batch failed: {e}")
        return
    for r in results:
        if r.get("messages"):
            log.info(f"member trade batch: {r}")


async def _ff_warm_job():
    """Keep the ForexFactory disk copy current (report.news_data)."""
    import asyncio as _asyncio
    from report import news_data
    try:
        n = await _asyncio.to_thread(news_data.warm_ff_feed)
        log.info(f"ForexFactory warm: {n} rows")
    except Exception as e:
        log.warning(f"ForexFactory warm failed: {e}")


async def _race_tag_job():
    """Tag new chat messages for the racism board (discord_bot.race_tagger).
    Runs off the loop; the first runs after a deploy backfill 60 days."""
    import asyncio as _asyncio
    from discord_bot import race_tagger
    try:
        stats = await _asyncio.to_thread(race_tagger.tag_pending)
    except Exception as e:
        log.warning(f"race tagger run failed: {e}")
        return
    if stats.get("pending"):
        log.info(f"race tagger: {stats}")


async def _refresh_member_aliases_job():
    import asyncio as _asyncio
    import db
    n = await _asyncio.to_thread(db.refresh_member_aliases)
    if n >= 0:
        log.info(f"member aliases: {n} surfaces")


X_REQUEST_FLAG = "post-calendar"


def _x_request_dir():
    from pathlib import Path
    return Path(settings.db_path).resolve().parent / "x-requests"


async def _x_test_post_request_job(bot=None):
    """Owner-requested public test post of the next calendar to X, run
    INSIDE the worker (2026-09-21).

    `scripts/x_post_test.py --post` built the calendar from a second
    process, and build_calendar_day opens the live DB and writes to it
    (market-cap and logo caches). CLAUDE.md forbids that: on 2026-09-04
    a second process hung on the schema lock for 30 minutes while the
    worker logged `database is locked` 16 times. So the request is a
    file: `touch /data/x-requests/post-calendar` from a shell (no DB),
    and this job picks it up within a minute, deletes the flag BEFORE
    posting so it can never fire twice, and writes the outcome to
    `post-calendar.result`.

    It posts the next trading day's sheet, the same one the 3 PM job
    posts, through the same caption and ledger. `force=True` bypasses
    X_POST_ENABLED for this one call only. The ledger then stops the
    nightly job from posting that date a second time.
    """
    import asyncio as _asyncio
    from datetime import datetime
    import pytz as _pytz
    d = _x_request_dir()
    flag = d / X_REQUEST_FLAG
    if not flag.exists():
        return
    result = d / f"{X_REQUEST_FLAG}.result"
    try:
        flag.unlink()
    except Exception as e:
        log.error(f"x-request: could not clear the flag, not posting: {e}")
        return
    try:
        from world_context import next_trading_day
        from report.calendar_data import build_calendar_day
        from report.calendar_render import render_calendar_png
        from report.calendar_caption import calendar_caption
        from report import x_client
        today_et = datetime.now(_pytz.timezone(settings.timezone)).strftime("%Y-%m-%d")
        date_iso = next_trading_day(today_et)
        day = await _asyncio.to_thread(build_calendar_day, date_iso)
        png = await _asyncio.to_thread(render_calendar_png, day)
        text = calendar_caption(day)
        pid = await _asyncio.to_thread(
            x_client.post_image, text, png,
            key="calendar", date_iso=date_iso, force=True)
        outcome = (f"posted {date_iso}: https://x.com/i/status/{pid}" if pid
                   else f"FAILED {date_iso} (already posted, or X refused; "
                        f"see `x:` log lines)")
        result.write_text(f"{outcome}\n\ncaption ({len(text)} chars):\n{text}\n",
                          encoding="utf-8")
        log.info(f"x-request: {outcome}")
    except Exception as e:
        log.error(f"x-request: test post failed: {e}", exc_info=True)
        try:
            result.write_text(f"ERROR: {e}\n", encoding="utf-8")
        except Exception:
            pass


async def _calendar_refresh_job(bot=None):
    """7:30 AM ET: rebuild today's sheet; if the lineup changed since the
    4:20 PM post, edit the posted message(s) in place. Silent when
    nothing changed, when today has no sheet, or on a holiday."""
    import asyncio as _asyncio
    from datetime import datetime
    import pytz as _pytz
    import db
    from world_context import is_us_market_holiday
    from report.calendar_data import build_calendar_day, lineup_signature
    from report.calendar_render import render_calendar_png
    from discord_bot.sender import edit_file_message

    date_iso = datetime.now(_pytz.timezone(settings.timezone)).strftime("%Y-%m-%d")
    try:
        if is_us_market_holiday(date_iso):
            return
        posts = db.get_calendar_posts(date_iso)
        if not posts:
            log.info(f"Calendar refresh {date_iso}: no posted sheet to refresh")
            return
        day = await _asyncio.to_thread(build_calendar_day, date_iso)
        if not day.earnings_available and not day.econ_available:
            log.error(f"Calendar refresh {date_iso}: feeds down, keeping the evening sheet")
            return
        sig = lineup_signature(day)
        if all(p["lineup_hash"] == sig for p in posts):
            log.info(f"Calendar refresh {date_iso}: lineup unchanged")
            return
        if bot is None:
            log.warning(f"Calendar refresh {date_iso}: lineup changed but no bot instance")
            return
        png = await _asyncio.to_thread(render_calendar_png, day)
        edited = 0
        for p in posts:
            ok = await edit_file_message(
                bot, p["channel_id"], p["message_id"], png,
                f"omnibeta-calendar-{date_iso}.png")
            edited += 1 if ok else 0
        if edited:
            db.mark_calendar_refreshed(date_iso, sig)
            db.record_pipeline_event(
                "calendar_refreshed", "completed",
                payload=f"{date_iso}: edited {edited}/{len(posts)} message(s), "
                        f"{len(day.bmo)}+{len(day.amc)} names")
            log.info(f"Calendar refresh {date_iso}: edited {edited} message(s)")
        else:
            log.error(f"Calendar refresh {date_iso}: every edit failed")
    except Exception as e:
        log.error(f"Calendar refresh failed for {date_iso}: {e}", exc_info=True)


async def _malloc_trim_job():
    """15-min safety trim (2026-08-23 cost fix): return freed heap to
    the OS so steady-state RSS reflects live objects, not the high-water
    mark of the last heavy job. Railway bills the difference."""
    try:
        import memtrim
        memtrim.trim_and_log("periodic")
    except Exception as e:
        log.debug(f"malloc trim job: {e}")


async def _research_coverage_job():
    import asyncio as _asyncio
    from report import research_coverage
    res = await _asyncio.to_thread(research_coverage.reconcile)
    if res.get("recorded") or res.get("published"):
        log.info(f"research coverage: {res}")


async def _db_backup_job():
    """Nightly: snapshot, store, download and prove, rotate."""
    import asyncio as _asyncio
    from discord_bot.ops_alert import ops_alert
    try:
        from scripts import db_backup
        store = db_backup.ReleaseStore(settings.github_token)
        res = await _asyncio.to_thread(db_backup.run, settings.db_path, store)
        log.info(f"database backup proven: {res}")
    except Exception as e:
        log.error(f"database backup failed: {e}", exc_info=True)
        await ops_alert(f"🔴 Tonight's database backup FAILED: {type(e).__name__}: {str(e)[:200]}. "
                        "Earlier copies are untouched.", dedupe_key="db-backup-failed")


async def _db_backup_watch_job():
    """Noon: page when the newest proven backup is too old, whatever the
    reason. Runs in the other process, so a dead batch process is caught."""
    from discord_bot.ops_alert import ops_alert
    from scripts import db_backup
    why = db_backup.stale_reason(settings.db_path)
    if why:
        log.error(f"database backup watchdog: {why}")
        await ops_alert(f"🔴 Database backup watchdog: {why}.", dedupe_key="db-backup-stale")


async def _db_vacuum_job():
    """Weekly VACUUM (Sunday 04:45 local, after the 04:15 retention
    purge). Reclaims freed pages so the DB file — and the OS page cache
    Railway meters as container memory — shrinks."""
    try:
        import db
        import asyncio as _asyncio
        res = await _asyncio.to_thread(db.vacuum_db)
        log.info(f"weekly VACUUM: {res}")
    except Exception as e:
        log.error(f"weekly VACUUM failed: {e}")
