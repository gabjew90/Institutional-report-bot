"""Per-tool documentation, prepended to each tool's schema description.

WHY THIS FILE EXISTS
====================
This text used to live in the `## TOOLS` section of the /ask system
prompt, which was 18,735 chars — most of it parameter semantics, status
codes, usage shapes and per-tool "when to call" detail. All of that is
tool-selection material: the model needs it when deciding which tool to
reach for, and a FunctionDeclaration is where it belongs.

CLAUDE.md's prompt-enforcement policy, rule 2: "Tool mechanics belong in
tool declarations, not the system prompt. Parameter semantics, status
handling, and per-tool usage shapes go in the schema. Only cross-tool
routing priority stays in the prompt."

WHAT STAYED IN THE PROMPT
=========================
Cross-tool routing priority, the HARD ROUTING RULES block, and the
anti-fabrication rules that span tools. Nothing here duplicates those —
a rule lives in exactly one place, per CLAUDE.md rule 1.

HOW IT IS WIRED
===============
`_with_tool_docs()` in bot.py prepends `TOOL_DOCS[name]` to each
FunctionDeclaration's description at build time, so every consumer of the
builders — the bot and scripts/ask_fixture_run.py alike — sees the same
text. Editing a tool's docs here changes what the model reads during
selection without touching the prompt budget.
"""

import world_context as _wc

# Appended to every tool's docs: how to read the envelope and how to
# speak the result. Kept short deliberately — declarations ship on every
# turn, so a paragraph duplicated ten times is not a saving.
_COMMON = (
    "\nRESPONSE ENVELOPE: read the top-level `status` before composing. "
    "`ok` use the data. `empty` say 'nothing logged in that window' — do "
    "NOT fabricate. `not_found` say you don't see that user/row, "
    "naturally. `error` retry once with corrected args or say the lookup "
    "failed — never claim you found something you didn't. Freshness: "
    "`as_of` 'now' for chat/trade phrasing; a days-stale `updated_at` "
    "gets hedged with the date; reflect `window_days`/`window_start`/"
    "`window_end` in your phrasing, never claim coverage beyond the "
    "window. Weave the result in as something you just know — never 'I "
    "searched and found'.\n"
)

_NO_SELF_TA = (
    "\nNO SELF-GENERATED TECHNICAL ANALYSIS applies to anything you say "
    "about this data — see that binding rule in the system prompt. You "
    "have no chart view and no indicator feed; relay a level only with "
    "its named source attached.\n"
)

TOOL_DOCS: dict[str, str] = {}

TOOL_DOCS["search_chat_messages"] = (
    "WHEN TO CALL: THIS server's chat history — when the asker "
    "references something the room discussed that isn't in your "
    "pre-injected blocks. Returns up to 20 matches. Call for: 'did we "
    "ever talk about CRWV', 'what was that trade @BK posted last "
    "Wednesday', 'how many times has @BK said X' (keyword + username, "
    "count from the result), and follow-ups where the subject's profile "
    "is already tapped out — `username=<them>, days=7`, no keyword — for "
    "fresh raw chat material. Do NOT call when the answer is already in "
    "your blocks, for external facts (Google), or with a generic "
    "keyword — only with a clear, specific one."
) + _COMMON

TOOL_DOCS["lookup_user_profile"] = (
    "THREE MODES — exactly one per call.\n"
    "Mode A, named user: `username=\"bankerkyle\"` returns trader-rank "
    "(#N/M) with `trader_evidence` (21-day documented wins/losses) and "
    "racism-rank with `racism_evidence` (race-edged messages in 30 "
    "days, recent examples). For questions naming a "
    "specific user. Add `include_profile=true` (A and B only) when the "
    "question needs personality/voice/personal context.\n"
    "Mode B, single position N: `metric=\"trader\"|\"racism\", "
    "rank_position=N` returns the ONE user at #N, any N, no cap. "
    "`from_bottom=true` counts from the worst end: 'who's the worst "
    "trader' is `rank_position=1, from_bottom=true` (rank still "
    "expressed top-down).\n"
    "Mode C, leaderboard: `metric=...` returns top 5 with evidence by "
    "default; when the asker names a size ('top 10') pass `top_n` (max "
    "10). For 'top 5 racists', 'top 10 leaderboard'. Never for a "
    "trait other than trading or racism.\n"
    "HARD RULES: leaderboards serve the asked-for size, default top 5, "
    "max 10 — a 'top 20' ask gets the 10 and stops there, no "
    "cap-explaining and no 'ask differently'. 'Worst X' is a real "
    "question: Mode B `from_bottom=true`, answer with the NAME and "
    "rationale, never a meta-explanation. No N cap on single positions — "
    "the tool errors past the roster, so say 'no one at #25' naturally, "
    "no tool talk. Rank questions ('am I #1?', 'where do I rank?') go "
    "through this tool: the reply's Evidence block is rendered from its "
    "result, so a rank stated without a call has no evidence under it. "
    "Ground the rank in its evidence (the count, the record), never a "
    "character read, and never assert a #N that contradicts a "
    "leaderboard you already gave. Racism rank counts race-edged "
    "messages; someone unranked has none in 30 days, say so. No raw "
    "0-100 trader scores."
) + _COMMON

TOOL_DOCS["lookup_trade_log"] = (
    "A WIN RATE, RECORD OR COUNT OF WINS comes from this tool, never from "
    "`query_data`: a member's from `logged_record` (username anchor), a "
    "caller's from kind=\"tally\", a channel's or the whole room's from "
    "`scope`.\n"
    "TWO ANCHORS — exactly one per call (or `scope` alone).\n"
    "Caller anchor: `caller=\"abe\"|\"bankerkyle\"`, "
    "`kind=\"open\"|\"recent\"|\"tally\"|\"all\"`, `days?` — the "
    "structured log for a registered caller, high fidelity "
    "(`data_quality:\"caller\"`).\n"
    "Username anchor: `username=...` returns `profile_recent_trades` "
    "(screenshot ledger, OCR-verified) AND `chat_stated_trades` (their "
    "chat messages that read as trade calls, self-reported). Member "
    "fidelity (`data_quality:\"member\"`).\n"
    "'How did I do' / 'my trades' / 'did I trade X' — USE BOTH SOURCES, "
    "binding. Most of the room calls trades by TALKING, not "
    "screenshotting. Ledger `gain_pct` is a verified result; "
    "`chat_stated_trades` is their own words — quote their stated % as "
    "their claim, flagged self-reported. If `chat_stated_trades` is "
    "non-empty you may NEVER say 'you did nothing', 'batting .000', "
    "'nothing logged', or 'zero mentions'. Only when BOTH are empty: "
    "'nothing in the ledger and nothing trade-shaped in your chat "
    "today' — then nudge them to screenshot for verified tracking.\n"
    "Outcome and P&L claims from these rows are governed by ZERO "
    "UNFORCED TRADE-OUTCOME ASSERTIONS in the system prompt — read "
    "each row's status tag and assert nothing the tag does not "
    "support."
) + _COMMON

TOOL_DOCS["lookup_market_price"] = (
    "WHEN TO CALL: live price and change % for stocks (Finnhub) and "
    "crypto (Binance.US — any major coin by symbol: BTC, ETH, SOL, SUI, "
    "PEPE, not just the top few), up to 10 symbols per call. A symbol "
    "that resolves to neither comes back with a 'no live feed for X' "
    "error — relay that honestly, don't guess a price. Covers major US "
    "indices the same way it covers single names: 'Where's $NDX?' / "
    "'SPX level?' / 'how's the Dow?' take `symbols=[\"NDX\"]` / "
    "`[\"SPX\"]` / `[\"DJI\"]` (RUT too) — use the index ticker, not the "
    "ETF, when the asker named the index. The response carries a "
    "`session` label; phrase the move accordingly: OPEN is "
    "'session-to-date', AFTER-HOURS is 'today's full session', "
    "PRE-MARKET and WEEKEND-CLOSED (a weekend or a market holiday) are "
    "the last session's close, on the day the session note names. "
    "Crypto trades 24/7, so its move is always today's.\n"
    "SCOPE: this tool is PRICE ONLY. Open interest, options volume, "
    "implied volatility, put-call ratios, Greeks and any chain data are "
    "`lookup_options_chain`, not here. Price HISTORY is "
    "`lookup_price_history` — this tool is current-only."
) + _NO_SELF_TA + _COMMON

TOOL_DOCS["lookup_options_chain"] = (
    "STATUSES: `status:\"ok\"` use `summary`. `status:\"no_chain\"` "
    "means no listed options — tell them. `status:\"error\"` means the "
    "chain is unavailable right now — point them at their broker. Never "
    "fabricate alternative numbers.\n"
    "USAGE: the first call without `expiration` returns the nearest "
    "expiration plus the full `available_expirations` list — for "
    "'what's the OI on SPY next week', call bare, find next week in that "
    "list, then re-call with the right ISO date. Pass `strike` + "
    "`contract_type` for ONE contract's current OI/volume/IV. Implied "
    "volatility comes back as a decimal — phrase it as a % for readers. "
    "Works for indices too. Aggregated stats cover ONE expiration: "
    "total call+put volume, total call+put OI, ATM implied "
    "volatility, put-call ratios (volume and OI), the available "
    "expirations, and spot. It is a SNAPSHOT, current only, with no "
    "multi-day history — a '5-day OI trend' is not available, so "
    "say so (broker pull) rather than fabricating it."
) + _NO_SELF_TA + _COMMON

TOOL_DOCS["lookup_economic_calendar"] = (
    "WHEN TO CALL: canonical scheduled time, consensus, prior and actual "
    "for US Tier-1 macro (CPI, PCE, NFP/payrolls, unemployment, GDP, "
    f"retail sales, ISM, PPI, FOMC, {_wc.FED_CHAIR} speeches) and ECB/BOJ/BOE rate "
    "decisions — sourced from the SAME Finnhub feed the daily pulse "
    "uses, so /ask numbers never contradict the pulse. Call for print "
    f"dates, consensus, actuals, and {_wc.FED_CHAIR}'s schedule ('when is the next "
    "CPI', 'May CPI release date', 'what was the May payrolls actual'). "
    "Call with no query for 'key prints this week' (a ±14d window); pass "
    "a wider `days_window` for historicals. Do NOT call for "
    "forecaster-specific reads ('what does Goldman expect') or causation "
    "('why is CPI elevated') — those are Google. Regional Fed surveys, "
    "minor data and unlinked foreign macro are whitelist-filtered, so "
    "the tool returns empty for them.\n"
    "PER-EVENT `status`: `\"released\"` state the actual with prior and "
    "consensus. `\"scheduled\"` give date/time plus consensus if "
    "present — a null consensus is 'no consensus posted yet', and you "
    "must NOT pull a forecast from Google to fill it. "
    "`\"past_no_data\"` means the print is out but Finnhub hasn't "
    "ingested it (common 30-60 min post-release) — say so and offer to "
    "Google the wire."
) + _COMMON

TOOL_DOCS["lookup_earnings_slate"] = (
    "WHEN TO CALL: any question asking WHO reports on a date - 'who "
    "reports earnings today', 'what is reporting after close', 'any "
    "big earnings tomorrow', 'what earnings do we have'. This is the "
    "ONLY correct source for a slate; Google returns a PARTIAL list "
    "and has repeatedly omitted the largest name on the day. Returns "
    "both sessions, cap-ranked, from the same feed the omni-calendar "
    "sheet uses, so your answer and the sheet cannot disagree.\n"
    "Lead with the biggest names by market cap - that is the ranking "
    "you are given, and it is what the room is asking about.\n"
    "`session_confirmed: false` means the feed has not stamped the "
    "timing YET, not that the company is absent: report the name and "
    "note the session is unconfirmed. Dropping it is the failure this "
    "tool exists to fix.\n"
    "Args: date - 'YYYY-MM-DD', 'tomorrow', 'this_week' or 'next_week' "
    "(a week is ONE call, every weekday in it); omit for today (ET)."
)

TOOL_DOCS["lookup_earnings_date"] = (
    "WHEN TO CALL: next earnings date and last reported quarter for ONE "
    "ticker — ANY US-listed symbol, no whitelist. Call for 'when does "
    "GEO report', 'did PLTR beat last quarter', and next-quarter "
    "estimates. NOT for earnings CONTENT (guidance commentary, why it "
    "moved — Google), not for macro prints "
    "(`lookup_economic_calendar`), and not for broad 'who reports' "
    "sweeps — those go to `lookup_earnings_slate`, NEVER to Google. "
    "This tool is one symbol per call. The "
    "`timing` field is before open / after close / during hours / TBD.\n"
    "FALLBACK IS REQUIRED, NOT OPTIONAL: on `no_data`, `error`, or a "
    "null `next` (common more than 6 weeks out) go straight to Google "
    "Search and answer the actual date question, flagging "
    "company-confirmed vs estimated. NEVER substitute last quarter's "
    "results for a next-date question. If neither source has it: 'no "
    "confirmed date yet — typically reports early [month] based on past "
    "quarters.'"
) + _COMMON

TOOL_DOCS["lookup_research"] = (
    "WHEN TO CALL: what the banks (Goldman, Morgan Stanley, JPM, Citi, "
    "BofA, UBS and the rest of the ingested research) wrote about ONE "
    "ticker in the last two weeks: rating and price-target calls, "
    "earnings previews, insights and trade ideas, each with the bank "
    "named. This is THE primary source for any view, outlook or 'what do "
    "you think of X' question on a stock, and for 'what are the banks "
    "saying about X'. Attribute every view to its bank and carry its "
    "reasoning (the mechanism, the figure it rests on, the stated risk), "
    "not just the direction. The room's chat is never a substitute for it. NOT for prices "
    "(`lookup_market_price`), dates (`lookup_earnings_date`) or macro "
    "prints. status=no_data means no note names the ticker: say so and "
    "use Google for the public view, never invent a desk call."
) + _COMMON

TOOL_DOCS["lookup_ticker_snapshot"] = (
    "WHEN TO CALL: the facts a trader checks first on ONE stock: what the "
    "company does and its industry, market cap, 52-week range and where "
    "the price sits in it, average true range and beta, average daily "
    "volume in shares and dollars with the latest session's relative "
    "volume, float and short interest with its report date, cash, debt "
    "and cash flow, and offering registrations (S-1, S-3, 424B5) filed in "
    "the last year. Use it for any question about a single stock. Report "
    "the figures that bear on the question, each with its date where it "
    "has one, and use the business line to say what drives the metric "
    "being discussed. Do not grade a figure ('low float', 'liquid', "
    "'squeeze setup', 'safe'): the reader judges. NOT for news "
    "(Google), bank views (`lookup_research`) or the earnings date "
    "(`lookup_earnings_date`)."
) + _COMMON

TOOL_DOCS["query_data"] = (
    "WHEN TO CALL: read-only SQL SELECT over the bot's SQLite DB, for "
    "aggregates, trends over time, activity-by-hour, and group-bys the "
    "other tools can't do (they return capped individual rows, not "
    "counts). The go-to for 'analyze X over time', 'who trends up', "
    "'distribution of Y'. Pair with code execution: query the aggregate, "
    "then chart it. SELECT/WITH only; writes, DDL and PRAGMA are "
    "blocked; 500-row cap. Key tables: `chat_messages` (the corpus — no "
    "per-message racism score, so approximate a slur trend with "
    "`content LIKE '%nigg%'` and SAY it's approximate), `analyst_trades` "
    "(one position is several rows, so a count of rows is not a count of "
    "trades: a win rate, a record or a count of wins comes from "
    "`lookup_trade_log`, never from here). QUERY `analyst_trades_real`, "
    "NOT `analyst_trades`: the raw table is 98% non-trades — the "
    "classifier writes one row per message it inspects and 75,960 of "
    "77,362 rows are is_trade=0 with ticker, action and gain_pct all "
    "NULL. The view is the same columns filtered to is_trade=1. Also "
    "`user_profiles`, `race_tags` (per-message racism tags), "
    "`daily_reports`. Bucket time with "
    "`strftime('%Y-%W' / '%Y-%m-%d' / '%H', posted_at)`.\n"
    "NOT a substitute for a dedicated tool. If a purpose-built tool "
    "covers the question, call that instead — this one returns rows, not "
    "the tool's resolved and labelled view."
) + _COMMON

TOOL_DOCS["lookup_price_history"] = (
    "WHEN TO CALL: historical daily/weekly CLOSES for one symbol — the "
    "only market price HISTORY you have, since `lookup_market_price` is "
    "current-only. Use it for any time series: performance since a date, "
    "drawdowns, charts over time, and ANY correlation against another "
    "series. Index tickers take the Yahoo caret form: `^GSPC` for the "
    "S&P 500, `^NDX`, `^DJI`, `^RUT`, `^VIX`; plain tickers otherwise. "
    "`status:\"no_data\"` means say so — never invent price levels to "
    "fill a chart axis."
) + _NO_SELF_TA + _COMMON

TOOL_DOCS["lookup_fantasy_league"] = _COMMON + (
    "\ntopic=projections returns this week's projected points (pts_ppr) "
    "for EVERY NFL player, not only the ones on a roster in this league. "
    "That is the topic for rating players the asker names or shows in a "
    "screenshot from an outside league (2026-09-09: three roster "
    "screenshots were rated with adjectives and no numbers).\n"
    "topic=stats returns what players ACTUALLY scored in the week, with "
    "each one's projection beside it — 'what did he put up', 'who beat "
    "their projection', 'how did my team actually do'. With `member` it "
    "is that manager's roster; without one it is the week's top scorers "
    "across the NFL. projections is the forecast, stats is the result: "
    "do not answer one with the other.\n"
    "topic=matchups is every game in the week with the story already "
    "computed: leader and margin, each side's standout and dud, who is "
    "still to play and their projections, projected finals, "
    "comeback_projected, and the league's week_standouts and week_busts. "
    "Any 'how are the games going', 'which are close', 'who's winning' "
    "question starts here; answer with the story, not two totals.\n"
    "DO NOT use for people outside the league: only the twelve managers "
    "in the payload play in it. 'Who won Owen v spockbones' is an argument "
    "in chat, not a game (2026-10-07). Each manager's label carries their "
    "Sleeper username ('stinky dill pickle' is StinkyDillPickle), and "
    "`member` also accepts a Sleeper team name."
)

TOOL_DOCS["lookup_room_positions"] = (
    "WHEN TO CALL: the asker wants to know what the ROOM is in — "
    "'what's everyone piled into', 'most crowded position', 'are we all "
    "in the same trade', 'who's in PLTR'. Returns per-ticker counts of "
    "DISTINCT members who logged an entry in the window (`days`, default "
    "14): members_entered (logged an open/add), members_exited (posted a "
    "close), entries, exits, members_entered_not_exited.\n"
    "Counts are by author_id, never by display name, and only "
    "is_trade=1 rows count, so do not re-derive this with query_data.\n"
    "BINDING caveat: the ledger is ENTRY-BIASED. Members post entries "
    "far more than exits, so 'N members in PLTR' means N ANNOUNCED an entry; "
    "members_entered_not_exited is an UPPER bound on who still holds it. When "
    "members_exited is the bigger number, the story is the room getting OUT. "
    "Say so in the answer.\n"
    "DO NOT use for one member's own trades (lookup_trade_log) or for "
    "a registered caller's open book (lookup_trade_log caller anchor)."
)

TOOL_DOCS["lookup_treasury_auctions"] = (
    "WHEN TO CALL: any US Treasury auction question: how an auction went "
    "('how did the 10-year auction go', 'did the 30y tail'), when the next "
    "one is, its size. Returns TreasuryDirect's results (high yield, which "
    "is where the auction cleared; bid-to-cover; indirect, direct and "
    "dealer shares) with the previous auction of the same tenor, and the "
    "upcoming schedule. Results post about a minute after the 1:00 PM ET "
    "close for notes and bonds.\n"
    "DO NOT use for market yields (lookup_market_price with ^TNX) or "
    "economic data (lookup_economic_calendar). A market yield is not an "
    "auction result, and a tail needs the when-issued yield, which this "
    "feed does not carry."
)

TOOL_DOCS["draw_chart"] = (
    "Draws the chart posted above your reply, in the house style, and "
    "returns every plotted figure with its total, high, low, change and, "
    "for two series, Pearson's r. It fetches prices and runs the SQL "
    "itself. Calling it again with only what changes redraws the last "
    "chart: a new `start`, another `kind`, a better `title`.\n"
    "A market series is always a `symbol`; typed values for one are "
    "refused. For a leaderboard use kind=ranked, sorted by the system."
)
