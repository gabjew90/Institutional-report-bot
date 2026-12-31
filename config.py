"""Central configuration loaded from environment variables."""

import runtime_env  # noqa: F401  thread limits, before anything imports numpy

from pydantic_settings import BaseSettings
from pydantic import Field


class Settings(BaseSettings):
    # Dropbox
    dropbox_app_key: str = ""
    dropbox_app_secret: str = ""
    dropbox_refresh_token: str = ""
    dropbox_folder_path: str = "/Current"
    # /Current is a folder shared with this account, read by its id (2026-11-01) so
    # the bot does not depend on it being mounted. Stored paths still start with
    # dropbox_folder_path. Empty = read that path from the account's own tree.
    dropbox_shared_folder_id: str = "9196985312"  # Current

    # Google Gemini
    google_api_key: str = ""
    # Optional separate API key used ONLY for /ask + @mention Gemini calls.
    # Falls back to google_api_key when empty. Useful when /ask should run on
    # a free-tier Google AI Studio account while the PDF pipeline keeps using
    # a paid-tier key on a different account. Same access shape; just a
    # different billing/quota bucket.
    google_ask_api_key: str = ""
    # Optional model override for /ask only. Empty = use settings.gemini_model.
    # Set to e.g. "gemini-2.5-flash" if the primary model is preview-only and
    # not available on the free-tier ask key.
    ask_gemini_model: str = ""
    # Optional model override for USER-PROFILE generation only. Empty = use
    # settings.gemini_model. Added 2026-07-29: the anchor-receipts mandate
    # needs stronger instruction-following than the PDF pipeline's lite
    # tier (49/49 first-pass lint trips on 3.1-flash-lite).
    profile_gemini_model: str = ""

    # Finnhub (optional — enables live market news + economic calendar)
    finnhub_api_key: str = ""

    # FRED / St. Louis Fed (optional — free key from
    # fred.stlouisfed.org → My Account → API Keys). Extends the economic
    # calendar beyond ForexFactory's this-week window (US release dates
    # weeks ahead) and fills actual printed values for released US data.
    # Added 2026-06-13 after Finnhub gated /calendar/economic behind a
    # paid entitlement. Empty = FRED layer dormant.
    fred_api_key: str = ""

    # Sleeper fantasy league (optional — enables the lookup_fantasy_league
    # /ask tool). No API key needed; Sleeper's API is public read-only.
    # Empty = tool not registered. 2026 league: 1395566811415588864
    # ("Omnibeta Degens").
    sleeper_league_id: str = ""

    # Daily query cap per Discord user for /ask + @mention. Resets at UTC
    # midnight. Set to 0 to disable the cap (not recommended).
    # The /ask backend is Gemini with Google Search grounding (reuses
    # GOOGLE_API_KEY); free-tier is 5000 grounded prompts/month, shared
    # across the Google AI Studio account.
    ask_daily_quota_per_user: int = 40
    # A model reads the questions the regex router cannot place
    # (discord_bot/ask_reader.py, 2026-11-22). ASK_READER_ENABLED=false
    # returns /ask to the router alone.
    ask_reader_enabled: bool = True
    # The structured reading of every question (who or what it is about and
    # which fact is asked), recorded on the turn's ledger record and nothing
    # else: no route and no answer reads it yet (discord_bot/ask_request.py,
    # 2026-12-08). ASK_REQUEST_SHADOW=false stops the extra call.
    ask_request_shadow: bool = True
    # In the football channel that reading names the league fact asked for
    # and code builds its data plan (ask_router.apply_league_reading,
    # 2026-12-08). False returns the league plan to the patterns.
    ask_league_plan_enabled: bool = True
    # On a question that names a stock and matches no pattern, the same
    # reading names the fact asked for and code picks the plan: a view keeps
    # the rundown, a fact with a route of its own gets that route, any other
    # fact gets the stock's data with no rundown
    # (ask_router.apply_stock_reading, 2026-12-09). False returns every such
    # question to the rundown.
    ask_stock_plan_enabled: bool = True
    # A question about a reported event or deal on a stock: code searches for
    # the event and posts what it finds (discord_bot/event_search.py,
    # 2026-12-12). Runs only while ask_request_shadow is on.
    ask_event_plan_enabled: bool = True
    # A ticker taken from a bare word or the message replied to, and a reply
    # called a reaction, stand only when the same reading does not contradict
    # them (ask_router.apply_ticker_veto, 2026-12-19). Runs only while
    # ask_request_shadow is on. False returns them to the patterns.
    ask_ticker_veto_enabled: bool = True
    # A message that asks for nothing (a joke, a gif, a reaction) gets the
    # jokes page on top of the instructions (discord_bot/jokes_guide.py,
    # 2026-12-30). Runs only while ask_request_shadow is on.
    # ASK_JOKES_GUIDE_ENABLED=false takes the page away.
    ask_jokes_guide_enabled: bool = True
    # The nightly read of how each /ask answer was received
    # (discord_bot/room_outcome.py). false stops the job.
    room_outcome_enabled: bool = True
    # Its judge. An empty value uses the /ask model, which is the
    # owner's choice since 2026-12-11 ("Stay on flash lite"). Measured
    # 2026-12-09 against two blind reviewers on 123 answers: the /ask
    # model caught 29 of 39 that did not land with 7 false alarms,
    # gemini-3.8-flash 33 with 2 (the judge from 12-09 to 12-11).
    room_outcome_model: str = ""
    room_outcome_thinking: str = "MEDIUM"
    # gemini-3.1-flash-lite (GA). Previously defaulted to a non-existent
    # "gemini-3.1-lite" alias — that name 404s on the v1beta API; only
    # downstream paths that overrode via env var were working. Preview
    # variants (-preview suffix) are deprecated for our use case and
    # have historically introduced silent regressions when Google
    # rolls them forward.
    gemini_model: str = "gemini-3.1-flash-lite"
    gemini_triage_model: str = "gemini-3.1-flash-lite"
    gemini_max_tokens: int = 4096
    gemini_max_concurrent: int = 5

    # Discord
    discord_bot_token: str = ""
    # Comma-separated list of channel IDs. Single ID also works (e.g. "123").
    # The scheduled pulse will be posted to every channel listed here.
    discord_channel_id: str = ""
    # Password guard for destructive / token-heavy commands (/load, /reanalyze).
    # Empty = no gate; any string = required to match the `password` slash arg.
    command_password: str = ""
    # Comma-separated channel IDs (a name still works) where pulse/admin
    # slash commands are allowed. Applies to /pulse, /load, /reanalyze,
    # /clearqueue, /seedcursor, /status, /reprocess. /ask is intentionally
    # NOT gated. Empty = no restriction. Owner, 2026-10-04: test-channel.
    pulse_command_channels: str = "1458515262168109253"
    # Comma-separated Discord AUTHOR IDs the /ask bot must never insult,
    # clap back at, or use sarcasm toward, and must defend and praise
    # (with material that actually exists — no invented achievements).
    # IDs, never display names: this room renames constantly and
    # name-keying split one member into three on the trade scoreboard.
    protected_user_ids: str = ""
    # Comma-separated exact Discord USERNAMES (the @handle, not display
    # name) awaiting protection for members who haven't joined yet. The
    # first ingested message from a listed username pins its permanent
    # author_id into the protected_users table (one-shot; first sighting
    # wins). Once promoted, the username entry here can be removed.
    protected_pending_usernames: str = ""

    # Analyst alert-log watcher. When a message is posted in any
    # configured caller's channel with image attachments, the watcher
    # OCRs each image via Gemini and writes a structured row to
    # analyst_trades. See analyst_log/ for the implementation.
    #
    # LEGACY single-caller config — still honored as a fallback when
    # analyst_callers (below) is empty. If you set both, the registry
    # takes precedence and these are ignored.
    analyst_channel_name: str = ""
    analyst_primary_author: str = ""
    # How many days past expiry to keep trade rows before hard-deleting.
    # The daily auto-expire job marks rows as expired_unknown; the weekly
    # purge job (Sundays 04:30 local) deletes rows whose expiry was more
    # than this many days ago. Set to 0 to disable purging entirely.
    analyst_trade_retention_days: int = 14
    # Member (non-caller) text posts in the alert channels are read in
    # 30-minute batches by analyst_log/member_batch.py instead of one
    # Gemini call per message (2026-09-26). False puts them back on the
    # live per-message path.
    member_trade_batch_enabled: bool = True
    # Multi-caller registry. Each caller dict carries:
    #   name     — canonical lowercase ID stored in analyst_trades.caller
    #              and used for filtering query functions. NEVER change
    #              an existing caller's name without migrating the DB.
    #   display  — human-readable name used in /ask context blocks
    #              ("ABE'S RECENT TRADES" etc).
    #   username — Discord username (author.name) to match for incoming
    #              messages. Case-insensitive.
    #   channel  — channel name where this caller's alerts appear. Bot
    #              listens on this exact channel name.
    #   enabled  — when False, the caller is wired up but messages are
    #              ignored. Useful for staged rollout — add a caller,
    #              verify infra, then flip to true.
    #
    # Each call to `_resolve_analyst_callers()` returns this list with
    # the legacy single-caller config synthesized in as a fallback.
    #   announce_channel — optional override for where this caller's
    #              log embeds get posted. If unset, falls back to the
    #              global `analyst_test_announce_channel`. Useful when
    #              a caller should announce to a dedicated channel
    #              (e.g. f.jamal's own test-channel sandbox).
    analyst_callers: list[dict] = [
        {
            "name": "abe",
            "display": "Abe",
            "username": "abullish_xyz",
            "channel": "🥷🏽-abe-alerts-🥷🏽",
            "channel_id": 1317587853282119747,
            "enabled": True,
        },
        {
            "name": "bankerkyle",
            "display": "BK",
            "username": "bankerkyle",
            "channel": "💅🏾-kyle-alerts-💅🏾",
            "channel_id": 1420507457708621824,
            "enabled": True,
        },
        {
            "name": "f.jamal",
            "display": "Jamal",
            "username": "f.jamal",
            "channel": "test-channel",
            "channel_id": 1458515262168109253,
            "announce_channel": "test-channel",
            # Disabled 2026-05-28 — Jamal was a test caller; /ask
            # was showing his RECENT TRADES block in every response
            # alongside Abe and BK. Removing him from /ask context
            # while keeping the config intact in case he comes back.
            # Effect: analyst_log watcher no longer scans his
            # channel; chat_messages ingestion of test-channel
            # stops too (unless test-channel is added to
            # chat_ingestion_channels or chat_eager_ocr_channels
            # explicitly).
            "enabled": False,
        },
    ]

    # Chat-message ingestion: comma-separated channel names whose
    # messages get persisted to chat_messages. Empty string = derive
    # from profile_channels + analyst_callers' channels (the union of
    # every channel the bot already cares about). Used by:
    #   - /ask verbatim quote lookups (find_user_messages_matching)
    #   - Future: profile-refresh pipeline (read local DB instead of
    #     re-scanning Discord history every cron)
    #   - Future: claim-verification helpers in the bot's responses
    chat_ingestion_channels: str = ""

    # Retention for chat_messages — daily cron deletes rows older than
    # this many days to keep the table bounded. 0 = no purge (table
    # grows forever). 180 default = ~6 months of history retained,
    # plenty for profile-refresh windows + claim verification without
    # bloating the DB.
    # What to do with @-mentions and replies-to-bot found by the
    # startup catch-up, i.e. messages that arrived while the bot was
    # down (every deploy is such a window, and every push deploys).
    #   "log"    -- warn in the logs only (default, safest)
    #   "ack"    -- post ONE line in the channel naming the miss
    #   "answer" -- re-dispatch them through the normal handler
    catchup_missed_trigger_mode: str = "log"
    chat_retention_days: int = 180

    # Comma-separated channel names where ingest_message OCRs image
    # attachments immediately (Phase 2) rather than waiting for /ask
    # to lazily fetch them. Targeted at channels where image content
    # carries the primary signal (gain/loss screenshots, charts, etc.)
    # and is worth surfacing to downstream consumers ASAP.
    #
    # Channels in this list are auto-added to the chat ingestion union
    # (no need to also list them in chat_ingestion_channels). OCR runs
    # as a background asyncio task so on_message returns immediately.
    # Channel IDs since 2026-10-04 (a name still works); see
    # channel_config.py, which owns every channel check.
    chat_eager_ocr_channels: str = (
        # Closed-trade P&L screenshots (everyone posts here)
        "1404879999239979251,"            # 💲-gain-loss-porn-💲
        # Caller-owned alert channels (1:1 user → channel — every post is
        # an entry commitment from that user, structurally no-cherry-pick)
        "1415429535268343919,"            # 🦉-big-gloh-alerts-🦉 (kloh)
        "1415073939184422973,"            # 🧙🏻‍♀️-wiz-of-cemini-alerts-🐸
        "1498438283380789248,"            # 🫦-zhawk-thawghts-🗣
        # 2026-07-11 review fix: abe-alerts + kyle-alerts were MISSING —
        # 47 and 7 attachment messages in 30d with ZERO chat-store OCR,
        # so profile claim-verification and /ask context couldn't read
        # the two most-followed callers' own screenshots. (The analyst
        # LEDGER still processed them via caller-mode watching; the gap
        # was only in chat_messages.image_ocr_*.)
        "1317587853282119747,"            # 🥷🏽-abe-alerts-🥷🏽
        "1420507457708621824,"            # 💅🏾-kyle-alerts-💅🏾
        # Shared alert channels (multiple posters; each post is still an
        # entry commitment, just not 1:1 to a single caller)
        "1408508350202908845,"            # 🕰️-member-alerts-🕰️
        "1405199403286794393,"            # 🐄-spot-bag-alerts-🐄
        "1407763027339509950,"            # 🪙-crypto-alerts-🪙
        # 2026-07-11 review fix: the main room is where members actually
        # post their P&L screenshots (879 attachment msgs in 30d vs 51
        # in gain-loss-porn) — none reached the ledger, starving member
        # receipts and outcome coverage. Eager OCR here also routes
        # images through member-mode trade extraction (memes/gifs
        # no-op). Cost: ~30 imgs/day through Flash-Lite vision ≈
        # single-digit dollars/month.
        "1317587853282119745"             # 💬-stonks-yapping-💬
    )
    # Owner, 2026-10-04: read every channel except test-channel, new ones
    # included automatically. chat_ingestion_channels (when set) still
    # narrows ingestion to its list.
    # Excluded (owner, 2026-10-04): test-channel, the four private
    # channels (out even if the bot is later given access) and the eight
    # webhook-feed channels (their webhook posts are never stored anyway;
    # listing them keeps member comments there out too).
    chat_ingest_all_channels: bool = True
    chat_ingest_exclude: str = (
        "1458515262168109253,"            # test-channel
        "1433287712810467432,"            # 👨🏻-must-read-macro-takes
        "1404927980685230212,"            # 👨🏻-private-all-in
        "1480543318378152069,"            # 👨🏻-private-tribute-labs
        "1432569389273710613,"            # 👨🏻-time-sensitive-private
        "1317611433235841126,"            # 👔-equities-ideas-👔 (feed)
        "1405990577006186506,"            # 🧱-crypto-ideas-⛓️ (feed)
        "1317740920258428959,"            # 🌶️-unusual-options-🌶️ (feed)
        "1404891421558702201,"            # 🗞️-news-flow-🗞️ (feed)
        "1414778066160451705,"            # 💡-prediction-market-signals-💡 (feed)
        "1430048837858361384,"            # 🌚-skylit-ideas-🌚 (feed)
        "1317596144007643156,"            # 🎰-earnings-gambling-🎰 (feed)
        "1317599860748324914"             # 👩🏻-pocket-watching-👨🏻 (feed)
    )

    # Per-/ask cap on lazy OCR — how many image-bearing messages will
    # be OCR'd inline during a single /ask. Each OCR call adds ~1-3s
    # latency. Cache hits don't count toward this cap (already done).
    ask_image_ocr_max_per_call: int = 3

    # Backpressure cap on EAGER OCR — the live-on_message path spawns
    # one asyncio.create_task per image attachment. Without a cap, a
    # burst of 50+ images (common during open / close / earnings) would
    # fire 50+ concurrent Gemini OCR calls and either trip rate limits
    # or starve other Gemini work (PDF analysis, /ask). The semaphore
    # caps in-flight eager OCR at this value — tasks queue rather than
    # being dropped, so coverage is preserved.
    eager_ocr_max_concurrent: int = 3

    # How long Discord CDN attachment URLs stay fresh after issuance.
    # The OCR helper uses this to decide whether to attempt the direct
    # URL first or skip straight to channel.fetch_message() for a
    # fresh signed URL. Discord's current expiry is 24h; we use a
    # conservative 20h to leave headroom for clock skew.
    chat_attachment_url_freshness_hours: int = 20

    # Default chat-ingestion channels — the bot persists messages from
    # these into chat_messages by default (when chat_ingestion_channels
    # is not set as an override). Five "yapping" rooms + six alert
    # rooms, all the channels the bot already cares about. Fantasy
    # football added 2026-08-19 (owner request): recorded like the other
    # yapping rooms so it feeds chat_messages, /ask history search, and
    # the profile builder.
    #
    # Historically this field also scoped the profile-builder to these
    # 8 channels. That filter was removed: the profile builder now
    # reads ALL chat_messages (including image_ocr_text), so this field
    # only controls ingestion defaults today. Kept the name for
    # backward-compat with the PROFILE_CHANNELS env var on existing
    # Railway deploys.
    # Only consulted when chat_ingest_all_channels is off. Channel IDs.
    profile_channels: str = (
        "1317587853282119745,"            # 💬-stonks-yapping-💬
        "1317606449341534222,"            # ₿-crypto-yapping-₿
        "1410655131631878174,"            # 🏃-fitness-yapping-🏋
        "1317744932974235658,"            # 🎲-gambling-yapping-🎲
        "1537498564090134538,"            # 🏈-fantasy-football-yapping-🏈
        "1415073939184422973,"            # 🧙🏻‍♀️-wiz-of-cemini-alerts-🐸
        "1415429535268343919,"            # 🦉-big-gloh-alerts-🦉 (kloh)
        "1498438283380789248,"            # 🫦-zhawk-thawghts-🗣
        "1408508350202908845,"            # 🕰️-member-alerts-🕰️
        "1405199403286794393,"            # 🐄-spot-bag-alerts-🐄
        "1407763027339509950"             # 🪙-crypto-alerts-🪙
    )
    # How many days of history to use for each refresh pass.
    profile_window_days: int = 30
    # Hard cap on total profiles (top N by message count). 0 = no cap;
    # use the message-count threshold instead. Defaulted to 0 since the
    # threshold approach is cleaner — it adapts to user activity rather
    # than imposing an arbitrary count limit.
    max_user_profiles: int = 0
    # Minimum messages a user must have in the refresh window to be
    # profiled. Below this they're treated as lurkers and skipped — the
    # profile would be generic guesswork without enough signal. Default
    # 100 over the 30-day window ≈ 3 messages/day, which is the rough
    # cutoff for "established regular vs casual passer-by." Adjust based
    # on how many profiles you want to maintain.
    profile_min_messages: int = 30
    # How many of each user's most-recent messages to feed into Gemini
    # for profile generation. Higher = richer profile but more tokens.
    # At 500 even a 4000+ msg/week heavy yapper gets ~3 days of context
    # captured (vs ~6-12 hours at the prior 100). Token cost is still
    # trivial (~$0.01 per user).
    profile_sample_size: int = 500
    # Delta-based skip threshold for the daily refresh: a user with an
    # existing profile is only re-profiled if they have at least this
    # many NEW messages (timestamp > stored last_seen_message_at) since
    # their last profile. Below the threshold, the existing profile is
    # treated as still-fresh and the user is skipped. Brand-new users
    # (no profile yet) bypass this check and use profile_min_messages
    # as their cold-start gate. Lower = more frequent refreshes but more
    # token spend; higher = less drift-tracking but cheaper.
    #
    # Lowered 50 → 20 because at 50 active callers who post mostly in
    # their own caller channels (not in profile_channels) were going 2+
    # days without a refresh — profile_channels covers yapping channels
    # but not caller alert channels, so caller activity didn't count
    # toward delta. 20 = ~half a day of typical yapping for an active
    # member, catches drift sooner without much extra token spend.
    profile_delta_threshold: int = 20
    # Hours (America/New_York, comma-separated) the profile refresh runs.
    # Owner call 2026-10-06 for cost: once a day at 21:00, after the
    # close, so trader_score (written only on a rebuild, and what trader
    # ranks sort by) includes the day's trades. It was "3,9,15,21" from
    # 2026-06-02; at ~45 rebuild calls a weekday the refresh was about a
    # quarter of the Gemini bill.
    profile_refresh_hours: str = "21"
    # Who writes the nightly profiles (2026-11-29, owner: "member profile
    # refresh should go onto Claude as well"). "gemini" is the old path.
    # "claude_lane" sends every eligible member's prompt through the
    # private repository to the profile-lane workflow (Claude Sonnet on a
    # runner) and waits up to profile_lane_deadline_minutes for the drafts;
    # a member with no usable draft is written by Gemini as before, and the
    # nightly checks and storage are the same for both writers.
    profile_backend: str = "gemini"
    profile_lane_deadline_minutes: int = 40
    # Profile bullets in Voice, takes and Recent personal life are the
    # member's own message plus a tag written by code (the day, and what the
    # message answered), not the writer's bracketed reading (owner,
    # 2026-11-29). scripts/profile_guards.py reads it; the nightly sweep
    # converts stored profiles. Setting it false keeps converted profiles as
    # they are until the writer redoes them.
    profile_quote_tags: bool = False
    # Image OCR for user profiles. When True, the backfill downloads up
    # to profile_image_cap most-recent images per user and sends them
    # alongside the text to Gemini (multipart). Vision extracts specific
    # tickers, dollar PnLs, and positions from screenshots that the
    # text-only path leaves as generic "[image]" markers.
    #
    # DISABLED 2026-05-18 — vision A/B showed truncation issues.
    # Note: the original comment claimed gemini-3.1-flash-lite (GA) was
    # strictly worse than -preview for long structured output; that was
    # corrected on 2026-05-28 after re-testing both models. Both produce
    # full 8K-char structured output now. The vision-OFF preference
    # remains for cost / token-output simplicity, NOT because the GA
    # model is broken. The image-OCR code path stays intact in case
    # it's re-enabled later.
    profile_image_ocr_enabled: bool = False
    profile_image_cap: int = 20
    # Vision-capable model — currently UNUSED (profile_image_ocr_enabled
    # is False). Kept as configuration so re-enabling vision is a
    # one-line setting flip rather than a code change.
    gemini_vision_model: str = "gemini-3.1-flash-lite"
    # Channel name where the watcher posts log-change announcements
    # ("📝 Logged: abe CLOSE NVDA 150C 5/29 ..."). Same announcements
    # are also used by the daily auto-expire cron. Empty = no announcements
    # (DB writes still happen).
    analyst_test_announce_channel: str = "test"

    # Scheduling
    timezone: str = "America/New_York"
    # Scheduled pulse fires at this time in the configured timezone
    daily_pulse_hour: int = 10  # 10 AM ET (moved from 9, 2026-07-02 — jobs-day actuals land pre-pulse)
    daily_pulse_minute: int = 0
    # Backup pulse (2026-10-13): if no scheduled pulse has posted by this
    # time ET on a market day, the worker writes one with Gemini.
    backup_pulse_hour: int = 10
    backup_pulse_minute: int = 45
    # The bridge's check that a pending pulse is the text the routine's
    # gates passed (github_bridge/pulse_gate.py): "record" pages ops on a
    # failure and posts, "enforce" refuses the pulse, "off" skips it.
    pulse_gate_mode: str = "record"
    dropbox_poll_interval_minutes: int = 15
    process_interval_minutes: int = 5

    # Processing
    max_pages_per_pdf: int = 8
    image_dpi: int = 200
    max_retry_count: int = 3
    pdf_download_dir: str = "data/pdfs"
    db_path: str = "data/reports.db"

    # Logging
    log_level: str = "INFO"

    # HTTP API (used by the Opus routine to fetch pulse context + post results)
    # Railway sets $PORT automatically; this is the fallback for local dev.
    http_port: int = Field(default=8080, alias="PORT")
    # Random shared secret embedded in routine prompts. Empty = HTTP API disabled.
    pulse_api_token: str = ""

    # GitHub-as-bridge config — used because the cloud Claude Code sandbox's
    # egress allowlist blocks Railway and Discord but allows github.com.
    # Empty token = bridge disabled (jobs skip themselves).
    github_token: str = ""
    github_repo: str = "gabjew90/Institutional-report-bot"
    github_bridge_branch: str = "pulse-data"
    bridge_dump_interval_minutes: int = 15
    bridge_post_poll_interval_seconds: int = 60

    # Real-time ingestion feed — posts a Discord embed for each newly-analyzed
    # HIGH/MEDIUM PDF, trickled 1-per-interval. Empty = feed disabled.
    discord_ingest_feed_channel_id: str = ""

    # Daily calendar graphic destination. Comma-separated channel ids,
    # same shape as DISCORD_CHANNEL_ID. EMPTY FALLS BACK to
    # DISCORD_CHANNEL_ID, which is the behaviour that shipped before
    # this setting existed -- an unset value must never silently stop
    # the calendar from posting anywhere. Set it to route the sheet to a
    # dedicated channel instead of the pulse channels.
    calendar_channel_ids: str = ""
    # True returns the long sheet that ran until the shorter one replaced it
    # (report/calendar_post.py): 15 names a session and every release.
    calendar_full_sheet: bool = False
    # 7:30 AM ET in-place refresh of the posted sheet. Off by owner call
    # 2026-09-02 ("we don't need the confirmation recheck"); the job and
    # its tests stay so it can be turned back on with one variable.
    calendar_refresh_enabled: bool = False

    # Channel reminder system — the daily 3:45 PM ET job posts due
    # calendar reminders (reminders/calendar.json) to this channel.
    # Empty = reminders disabled. Single channel id (not comma list).
    # Shadow pilot: publish HIGH source text to the pilot-data branch
    # for the Actions readers. DEFAULT OFF — flipped on at day -2 of
    # the shakedown, so deploying the code cannot start filling a
    # branch. HIGH only; the pilot is HIGH-only by design.
    pilot_publish_enabled: bool = False
    # Dispatch the pilot workflows from the worker's clock instead of
    # relying on GitHub's cron, which dropped most runs on shakedown
    # day 1 (2026-09-02). Needs Actions: read and write on GITHUB_TOKEN.
    pilot_dispatch_enabled: bool = False

    # Ops alerts — a single channel id that receives immediate one-line
    # alerts when an /ask turn CRASHES (interaction_type=failed). Added
    # 2026-08-28: three ungrounded asks died on an UnboundLocalError for
    # 14 hours and the fastest detector in the system was the owner.
    # The nightly QC grades answer QUALITY on a day's delay; a crash is
    # a deterministic signal that deserves a same-minute ping. Empty =
    # disabled. Rate-limited in code so a crash loop cannot spam.
    ops_alert_channel_id: str = ""

    reminder_channel_id: str = ""
    # Economic prints posted at release (report/print_watch.py,
    # 2026-09-11). Empty = post to the reminder channel; the watch is
    # off when both are empty. BLS_API_KEY is optional (25 requests a
    # day unregistered, 500 registered) and free to register.
    print_alert_channel_id: str = ""
    bls_api_key: str = ""
    # BEA (PCE price index, 2026-09-17). Required for the PCE print: BEA
    # has no unregistered tier. Free at apps.bea.gov/API/signup.
    bea_api_key: str = ""
    # X (Twitter) posting, report/x_client.py (2026-09-11). Four keys
    # from the X developer portal for the posting account (OAuth 1.0a,
    # app permission Read and Write). Nothing is sent while
    # X_POST_ENABLED is false: the calendar job logs a dry run instead.
    x_api_key: str = ""
    x_api_secret: str = ""
    x_access_token: str = ""
    x_access_secret: str = ""
    x_post_enabled: bool = False
    ingest_feed_interval_seconds: int = 60
    # Startup backlog threshold: if more than N HIGH/MEDIUM PDFs are queued
    # for announcement at boot, post a single summary card instead of trickling
    # them all. Treats reboots after extended downtime as "backfill" not "live".
    ingest_feed_backlog_threshold: int = 20

    # HIGH-priority deep analysis backend. Default is the existing Gemini path.
    # "claude_lane" (2026-10-06, github_bridge/claude_lane.py) hands HIGH
    # PDFs to the Claude analysis lane on pilot-data instead; Gemini runs
    # when the lane gives up, after claude_lane_timeout_minutes, or at the
    # sweep 30 minutes before the scheduled pulse.
    # Acceptable values: "gemini" | "claude_lane"
    high_ingestion_backend: str = "gemini"
    # MEDIUM deep analysis backend (2026-10-27, owner): "claude_lane" hands
    # MEDIUM PDFs to the same lane, behind the HIGH notes in each run;
    # same timeout and fallbacks. Acceptable values: "gemini" | "claude_lane"
    medium_ingestion_backend: str = "gemini"
    # Who sets a note's priority (2026-11-28, owner: "triage to Claude").
    # "claude_lane" hands every note to the lane before any Gemini call: the
    # lane's run triages it with the same prompt, then analyses it when it is
    # HIGH or MEDIUM (github_bridge/claude_lane.py, hand_off_untriaged).
    # Gemini triages when the lane cannot take a note, gives up on it, runs
    # past claude_lane_timeout_minutes, or in the pulse window.
    # Acceptable values: "gemini" | "claude_lane"
    triage_backend: str = "gemini"
    # Batch process (2026-10-27): PDF ingestion, the Claude lane, the bridge's
    # pulse-context build and the profile refresh run in a child process so
    # their CPU and memory cannot starve the Discord connection
    # (scheduler/batch_proc.py). False runs every job in one process again.
    batch_process_enabled: bool = True
    # The batch process ends itself when it is idle and holds more than this
    # many MB, and its supervisor starts a fresh one (scheduler/batch_proc.py,
    # Recycling). A fresh one is about 150 MB, a working day about 320 MB, and
    # the nightly profile refresh leaves about 620 MB behind. 0 turns it off.
    # 550 since 2026-12-19: with a large research upload inside the 96-hour
    # context window a fresh process sits at 460-480 MB after the context
    # build, and at 400 it recycled every 20 minutes and paged ops.
    batch_recycle_rss_mb: int = 550
    claude_lane_timeout_minutes: int = 120

    # Source priority list (comma-separated, highest priority first)
    # Tier 1 sources — always HIGH priority regardless of content
    tier1_sources: str = "Goldman Sachs,JPMorgan,Bank of America,Morgan Stanley"
    # Tier 2 sources — HIGH if topic matches, otherwise MEDIUM
    tier2_sources: str = "Citi,UBS,Barclays,Deutsche Bank,The Market Ear,Bernstein,RBC"
    # HIGH priority topics (applied to all sources)
    high_priority_topics: str = "macro,us_equities,crypto,oil,gold,commodities,derivatives,vol_commentary,morning_briefing,sales_trading,strategy"

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8"}

    @property
    def priority_source_list(self) -> list[str]:
        return [s.strip().lower() for s in self.high_priority_sources.split(",") if s.strip()]

    @property
    def pulse_command_channel_names(self) -> list[str]:
        """Lowercase channel-name allowlist for pulse/admin commands.
        Empty list = no restriction.
        """
        return [s.strip().lower() for s in self.pulse_command_channels.split(",") if s.strip()]

    @property
    def protected_user_id_set(self) -> set[int]:
        """Author IDs on the protected list. Junk tokens are ignored so a
        stray typo in the env var can't crash the bot at boot."""
        out: set[int] = set()
        for tok in self.protected_user_ids.split(","):
            tok = tok.strip()
            if tok.isdigit():
                out.add(int(tok))
        return out

    @property
    def protected_pending_username_set(self) -> set[str]:
        """Lowercased pending-protection usernames. Empty set when unset."""
        return {
            t.strip().lower()
            for t in self.protected_pending_usernames.split(",")
            if t.strip()
        }

    def resolve_analyst_callers(self) -> list[dict]:
        """Return the effective list of analyst-caller dicts.

        Behavior:
        - If `analyst_callers` is non-empty, return entries with `enabled=True`.
        - Otherwise (legacy single-caller deployment): synthesize a one-entry
          list from `analyst_channel_name` + `analyst_primary_author`. Both
          must be set for the legacy fallback to fire; otherwise return [].

        The returned dicts always have the four required keys present:
        name, display, username, channel. `enabled` is True for all
        returned entries (already filtered).
        """
        if self.analyst_callers:
            out = []
            for c in self.analyst_callers:
                if not c.get("enabled", True):
                    continue
                # Defensive: ensure all required keys are populated
                if not all(c.get(k) for k in ("name", "username", "channel")):
                    continue
                announce = c.get("announce_channel")
                out.append({
                    "name": str(c["name"]).strip().lower(),
                    "display": str(c.get("display") or c["name"]),
                    "username": str(c["username"]).strip(),
                    "channel": str(c["channel"]).strip(),
                    # permanent Discord ID; channel_config matches on it
                    # first so a renamed channel keeps its caller
                    "channel_id": (int(c["channel_id"])
                                   if str(c.get("channel_id") or "").isdigit() else None),
                    "announce_channel": (
                        str(announce).strip() if announce else None
                    ),
                    "enabled": True,
                })
            return out
        # Legacy fallback: synthesize from the two old fields if both set
        if self.analyst_channel_name and self.analyst_primary_author:
            return [{
                "name": self.analyst_primary_author.strip().lower(),
                "display": self.analyst_primary_author,
                "username": self.analyst_primary_author.strip(),
                "channel": self.analyst_channel_name.strip(),
                "enabled": True,
            }]
        return []

    def resolve_chat_ingestion_channels(self) -> set[str]:
        """Channel names to ingest into chat_messages.

        Behavior:
          - If chat_ingestion_channels is set (comma-separated), use that
            verbatim.
          - Otherwise default to the union of profile_channels and every
            registered analyst caller's channel — every channel the bot
            already cares about. New caller channels and profile channels
            get ingested automatically without a config change.
        """
        if self.chat_ingestion_channels.strip():
            return {
                s.strip() for s in self.chat_ingestion_channels.split(",")
                if s.strip()
            }
        channels: set[str] = set()
        for raw in (self.profile_channels or "").split(","):
            raw = raw.strip()
            if raw:
                channels.add(raw)
        for c in self.resolve_analyst_callers():
            ch = (c.get("channel") or "").strip()
            if ch:
                channels.add(ch)
        # Eager-OCR channels are also auto-included — they need their
        # messages stored so the OCR pass has a chat_messages row to
        # write back to.
        for raw in (self.chat_eager_ocr_channels or "").split(","):
            raw = raw.strip()
            if raw:
                channels.add(raw)
        return channels

    def resolve_chat_eager_ocr_channels(self) -> set[str]:
        """Channel names that get image attachments OCR'd at ingest time
        (Phase 2). Empty by default for everywhere else; lazy OCR
        handles the rest on demand.
        """
        return {
            s.strip() for s in (self.chat_eager_ocr_channels or "").split(",")
            if s.strip()
        }

    def caller_by_channel(self, channel) -> dict | None:
        """The caller who owns this channel: a channel object or ID (by
        channel_id) or a name. Delegates to channel_config."""
        if not channel:
            return None
        import channel_config
        return channel_config.caller_for(channel)

    @property
    def discord_channel_ids(self) -> list[int]:
        """Parse DISCORD_CHANNEL_ID (may be a single ID or comma-separated list)."""
        out: list[int] = []
        for raw in self.discord_channel_id.split(","):
            raw = raw.strip()
            if not raw:
                continue
            try:
                out.append(int(raw))
            except ValueError:
                continue
        return out


settings = Settings()
