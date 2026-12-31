"""Deterministic /ask router: question shape -> mandatory prefetch -> tool policy.

WHY (2026-09-02, owner: "recommend your long term structural fixes").
Every fabrication and mis-routing finding in the ask-QC queue is one of
two shapes: the model answered a data question from memory, or it
reached for the wrong tool (a slate question to Google, an
earnings-odds question through four chat searches). Both are decided
BEFORE the model writes a word, so the fix belongs before the model:

1. classify the question into a shape with code;
2. for a factual shape, call its tool ourselves and inject the result
   as the authoritative block (the earnings-slate prefetch, generalised);
3. declare only the tools that shape may use, so chat search is not
   reachable from a price question and Google is not reachable from a
   ledger question.

The Gemini intent classifier stays for the shapes this router does not
recognise (banter, opinion, open web questions). The post-hoc grounding
nets and validators stay as the backstop; each shape that lands here
retires prompt text under the /ask enforcement policy.

Deterministic first: everything in this module is regex and tables,
unit-tested against the room's real questions.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

from discord_bot import chat_recap as _chat_recap
from discord_bot import follow_up as _follow_up
from discord_bot import listed_symbols as _listed

# --------------------------------------------------------------- shapes

EARNINGS_SLATE = "earnings_slate"
EARNINGS_DATE = "earnings_date"
PRICE = "price"
OPTIONS_CHAIN = "options_chain"
ECON_CALENDAR = "econ_calendar"
PRICE_HISTORY = "price_history"
COMPANY_PROFILE = "company_profile"
MEMBER_LEDGER = "member_ledger"
CHAT_HISTORY = "chat_history"
FANTASY = "fantasy"
HISTORICAL_STAT = "historical_stat"
NEWS_EVENT = "news_event"
ROOM_CROWDING = "room_crowding"
BANTER = "banter"
# A view on one stock ("what do you think of MU into earnings"). The
# bank research is prefetched so the answer leads with named desks, not
# with the room's own chatter (2026-09-30).
TICKER_OPINION = "ticker_opinion"
# A question under a factual answer about one stock that names no stock and
# fits no other shape: the stock's data, no outline, answer what was asked
# (discord_bot/follow_up.py, 2026-11-02).
FOLLOW_UP = "follow_up"
UNKNOWN = "unknown"
CHART = "chart"

# A ledger or chat lookup is a data question too: it gets the straight-
# answer directive and the asker-mockery strip, not the banter path
# (2026-09-02 review: both shapes were hard-coded BANTER).
FACTUAL_SHAPES = {EARNINGS_SLATE, EARNINGS_DATE, PRICE, OPTIONS_CHAIN, ECON_CALENDAR,
                  PRICE_HISTORY, COMPANY_PROFILE, HISTORICAL_STAT, NEWS_EVENT, FANTASY,
                  MEMBER_LEDGER, CHAT_HISTORY, ROOM_CROWDING, FOLLOW_UP}

# Tool names as declared in discord_bot/ask_tools.py
T_GOOGLE = "google_search"
T_CHAT = "search_chat_messages"
T_PROFILE = "lookup_user_profile"
T_TRADES = "lookup_trade_log"
T_PRICE = "lookup_market_price"
T_CHAIN = "lookup_options_chain"
T_ECON = "lookup_economic_calendar"
T_EDATE = "lookup_earnings_date"
T_SLATE = "lookup_earnings_slate"
T_QUERY = "query_data"
T_HISTORY = "lookup_price_history"
T_FANTASY = "lookup_fantasy_league"
T_ROOM = "lookup_room_positions"
T_RESEARCH = "lookup_research"
T_SNAPSHOT = "lookup_ticker_snapshot"
T_AUCTION = "lookup_treasury_auctions"
# Prefetch only, never declared to the model (it already has Google):
# discord_bot/news_tool.py runs the grounded search in code.
T_NEWS = "ticker_news"
NEWS_PROFILE_DAYS = 90
# Prefetch only: discord_bot/primer_tool.py, the stored business primer.
T_PRIMER = "ticker_primer"
# Prefetch only: discord_bot/margin_math.py with live prices (2026-10-26 A16).
T_MARGIN = "margin_math"
# Prefetch only: discord_bot/event_returns.py, event dates by search and
# returns from the closes (2026-10-27).
T_EVENTS = "event_returns"
# Prefetch only: discord_bot/price_stats.py, a moving average, a change over
# a window or a weekday average, computed from the closes (2026-11-21).
T_STATS = "price_stats"
# Prefetch only: discord_bot/chat_recap.py reads the whole window (2026-11-02).
T_RECAP = "chat_recap"
# Prefetch only: discord_bot/asked_fact.py, one search run in code for a fact
# no feed carries: the clock time of a report and of its call (2026-11-21).
T_FACT = "asked_fact"
# Prefetch only: the conversation that names a stock, read from the chat log
# (discord_bot/room_lines.py)
T_ROOM_SAID = "room_said"
# Prefetch only: discord_bot/event_search.py, one search run in code for the
# reported event or deal a question is about (2026-12-12).
T_EVENT = "event_search"
# Draws a chart from named data (discord_bot/chart_tool.py, 2026-12-30).
# Offered only on a turn that asks for a chart or an analysis, or that
# replies to a chart (Route.chart).
T_DRAW = "draw_chart"
ALL_TOOLS = {T_GOOGLE, T_CHAT, T_PROFILE, T_TRADES, T_PRICE, T_CHAIN, T_ECON, T_EDATE,
             T_SLATE, T_QUERY, T_HISTORY, T_FANTASY, T_ROOM, T_RESEARCH, T_SNAPSHOT,
             T_AUCTION, T_DRAW}

# Which function tools a shape may see. Google is a separate flag.
# Chat search is a ROOM tool: it appears only where the question is
# about the room (ledger, chat history, fantasy, banter). A stock or
# market question cannot be answered from the room's own chatter, which
# is what the catch-all used to allow (2026-09-30, "what do you think of
# MU upcoming earnings" searched the room for MU earnings).
# Every single-stock shape carries the snapshot and the bank research
# (owner, 2026-09-30: a ticker question, whatever its shape, should say
# what the business is and what drives the number). An options question
# is a view on the stock with a chain attached, so it gets the same
# research, earnings date and Google as a view question; it used to see
# the chain and the price only, and "should i slam calls on ACN
# earnings" never reached Goldman's consensus-short preview.
_STOCK = {T_SNAPSHOT, T_RESEARCH}
TOOL_POLICY: dict[str, set[str]] = {
    EARNINGS_SLATE: {T_SLATE, T_EDATE, T_PRICE},
    EARNINGS_DATE: {T_EDATE, T_PRICE, T_CHAIN} | _STOCK,
    PRICE: {T_PRICE, T_HISTORY, T_CHAIN} | _STOCK,
    OPTIONS_CHAIN: {T_CHAIN, T_PRICE, T_EDATE} | _STOCK,
    ECON_CALENDAR: {T_ECON, T_SLATE, T_AUCTION, T_PRICE},
    PRICE_HISTORY: {T_HISTORY, T_PRICE} | _STOCK,
    COMPANY_PROFILE: {T_PRICE} | _STOCK,
    # no raw SQL on a member record: the trade log computes it (2026-10-26 A6)
    MEMBER_LEDGER: {T_TRADES, T_PROFILE, T_PRICE, T_CHAT},
    CHAT_HISTORY: {T_CHAT, T_PROFILE, T_QUERY, T_TRADES},
    FANTASY: {T_FANTASY, T_CHAT},
    HISTORICAL_STAT: {T_HISTORY},
    NEWS_EVENT: {T_PRICE, T_EDATE, T_CHAIN} | _STOCK,
    ROOM_CROWDING: {T_ROOM, T_TRADES, T_QUERY, T_PRICE},
    TICKER_OPINION: {T_EDATE, T_PRICE, T_CHAIN} | _STOCK,
    FOLLOW_UP: {T_EDATE, T_PRICE, T_CHAIN, T_HISTORY} | _STOCK,
    BANTER: ALL_TOOLS - {T_GOOGLE, T_DRAW},
    UNKNOWN: ALL_TOOLS - {T_GOOGLE, T_CHAT, T_DRAW},
    # A chart can be about anything, and its data must be fetchable: on
    # 2026-12-30 a chart asked under a room count had no price tool, and the
    # model drew S&P 500 closes from memory.
    CHART: ALL_TOOLS - {T_GOOGLE},
}
GOOGLE_POLICY: dict[str, bool] = {
    EARNINGS_SLATE: False, EARNINGS_DATE: True, PRICE: True, OPTIONS_CHAIN: True,
    ECON_CALENDAR: True, PRICE_HISTORY: False, COMPANY_PROFILE: True, TICKER_OPINION: True,
    FOLLOW_UP: True,
    # Google is allowed on FANTASY: half the questions in that channel are
    # NFL news (injuries, player outlooks) that the league tool cannot
    # answer. League STATE still comes only from the injected payload,
    # the same split the PRICE shape uses (2026-09-03).
    MEMBER_LEDGER: False, CHAT_HISTORY: False, FANTASY: True,
    HISTORICAL_STAT: True, NEWS_EVENT: True, ROOM_CROWDING: False, BANTER: True, UNKNOWN: True,
}


@dataclass
class Route:
    shape: str
    tickers: list[str] = field(default_factory=list)
    prefetch: list[tuple[str, dict]] = field(default_factory=list)  # (tool, args)
    reason: str = ""
    # Set by the caller when the asker handed over another member's
    # question ("weigh in on this"): whose question the answer is about.
    deferred_author: str = ""
    # That member's question, kept for the stored turn so a pushback under
    # the answer can ask it again (follow_up.record).
    deferred_question: str = ""
    # Set by the caller when a subjectless question ("what happened") took
    # its subject from the asker's own last messages.
    context_tickers: list[str] = field(default_factory=list)
    # A stock question that asks for a fact ("is Amazon on net negative
    # cashflow?", "what is ELMT stock") rather than a view. Set by classify.
    factual: bool = False
    # A reply to the bot's own answer (discord_bot/follow_up.py): its kind, the
    # stock it inherited, the question a complaint asks again, and the factual
    # register a complaint gets whatever the shape.
    follow_up: str = ""
    follow_symbol: str = ""
    follow_asked: str = ""
    reask: str = ""
    force_fact: bool = False
    # (needs_web, is_factual) from the flag classifier when phase 0 already
    # ran it beside the reader (discord_bot/ask_reader.py): phase 1 reads it
    # here and does not call the classifier a second time.
    flags: tuple | None = None
    # The facts the structured reading says the question asks for, when that
    # reading chose this route's data plan (apply_league_reading). The line
    # renderers pick their view from it instead of from the asker's wording.
    asked: list[str] = field(default_factory=list)
    # The same reading says the question is about the asker's own team.
    about_asker: bool = False
    # The shape the patterns chose, when the reading replaced it
    # (apply_stock_reading). The room measure keeps counting the answer
    # under it, so a target set on a shape is not met by moving questions
    # out of the shape.
    pattern_shape: str = ""
    # "asked": the asker wants a chart, or changes one. "analysis": an
    # analysis that may draw one. "earlier": a reply under a chart, which may
    # ask to change it. Set by the caller (chart_route).
    chart: str = ""

    @property
    def deterministic(self) -> bool:
        return self.shape not in (BANTER, UNKNOWN)

    @property
    def is_factual(self) -> bool:
        return (self.force_fact or self.shape in FACTUAL_SHAPES
                or (self.shape == TICKER_OPINION and self.factual))

    @property
    def needs_web(self) -> bool:
        return GOOGLE_POLICY.get(self.shape, True) and self.shape in (
            NEWS_EVENT, HISTORICAL_STAT, COMPANY_PROFILE, TICKER_OPINION, FOLLOW_UP)

    def allowed_tools(self) -> set[str]:
        return (set(TOOL_POLICY.get(self.shape, ALL_TOOLS - {T_GOOGLE, T_DRAW}))
                | ({T_DRAW} if self.chart else set()))

    def google_allowed(self) -> bool:
        return GOOGLE_POLICY.get(self.shape, True)


# --------------------------------------------------------------- tickers

_CASHTAG_RE = re.compile(r"\$([A-Za-z]{1,5}(?:\.[A-Za-z])?)\b")
_BARE_RE = re.compile(r"\b([A-Z]{2,5}(?:\.[A-Z])?)\b")
# A member mention as the bot receives it: "@BK (bankerkyle)", "@Wizard of
# Alt (wizard_of_alt)", or a bare "@2pale". A display name of several words
# is taken only when the token in parentheses looks like a username (a digit,
# dot or underscore), so "@BK is long NVDA (calls)" loses "@BK" and keeps NVDA.
_MENTION_RE = re.compile(
    r"@[^\n@()]{1,40}?\s\((?=[^)]*[_.\d])[A-Za-z0-9_.]{2,32}\)"
    r"|@[^\s@()]{1,40}(?:\s\([A-Za-z0-9_.]{2,32}\))?")
_NOT_TICKERS = {
    "AI", "IT", "US", "USA", "UK", "EU", "CEO", "CFO", "ETF", "IPO", "PMI", "GDP", "CPI",
    "PCE", "PPI", "NFP", "FOMC", "FED", "ISM", "EPS", "ATH", "ATL", "YTD", "QTD", "MTD",
    "AMC", "BMO", "PM", "AM", "ET", "EST", "EDT", "PT", "PST", "PDT", "UTC", "OTM", "ITM",
    "ATM", "IV", "OI", "DTE", "LOL", "LMAO", "OK", "OKAY", "IMO", "TBH", "FYI", "PNL",
    "TA", "FA", "DD", "NY", "NYC", "LA", "SF", "TX", "CA", "DM", "RSI", "MACD", "EMA",
    "SMA", "VWAP", "NDX", "SPX", "VIX", "DJIA", "DOW", "NASDAQ", "NYSE", "SEC", "IRS",
    "MAG", "GOAT", "WSB", "X", "TV", "PC", "AI", "API", "ID", "HR", "PR", "IR", "VP",
    "MD", "PHD", "PPP", "QE", "QT", "ZIRP", "YOLO", "FOMO", "ADR", "REIT", "ROI", "PE",
    "EV", "EBITDA", "ROIC", "FCF", "BTC", "ETH", "SOL",
    # The price backstop's own stopword set, folded in 2026-09-17 (review
    # of 6cd427e5): currency codes, agencies, cloud units, reporting
    # shorthand, and shouted words. USD is a real ETF ticker, which is
    # exactly why "1.08 USD" must not become a quote.
    "USD", "EUR", "GBP", "JPY", "YOY", "QOQ", "FDA", "DOJ", "FTC", "AWS", "GCP", "OCI",
    "LLM", "OPEC", "BLS", "BEA", "REV", "RPO", "OTC", "EOD", "MCAP", "AH", "COO", "CTO",
    "ETFS", "PLUS", "AND", "THE", "FOR", "NOT", "ALL",
    # The stock outline's slot labels and hardware acronyms (2026-10-10
    # audit: the price backstop priced PRICE, NEWS and GPU on an NBIS
    # answer). GPU, CPU, TPU and NPU are not listed US stocks; DRAM, HBM
    # and ARR are (the room trades DRAM), so they stay tickers.
    "PRICE", "NEWS", "RESULT", "UPCOMING", "DRIVER", "DESK", "OPTIONS", "POSITIONING",
    "GPU", "GPUS", "CPU", "CPUS", "TPU", "NPU",
    # Reporting and business shorthand that no US exchange lists
    # (2026-11-09, the dead-ticker check dropped "Operating Cash Flow
    # (TTM)"). Listed ones (EBIT, ROE, NIM, ARR, HBM, DRAM) quote, so the
    # dead-ticker check never drops them and they stay tickers.
    "TTM", "NTM", "OCF", "CAGR", "ROA", "TAM", "SOM", "MRR", "ARPU", "GAAP", "WFE",
    "ASI", "NAV", "AUM", "BPS", "CAPEX", "COGS", "DCF", "FY", "CY", "DPS", "FFO",
    "AFFO", "NOI", "GMV", "ASP", "LTV", "KPI", "SKU", "NAND", "FPGA", "SAAS", "ERP",
}
_CRYPTO = {"BTC", "ETH", "SOL"}
# Index names the price tool quotes in Yahoo's caret form. They stay
# tickers here (a "what's SPX at" is a price question) and are mapped
# when the prefetch is built.
INDEX_SYMBOLS = {"SPX": "^GSPC", "NDX": "^NDX", "VIX": "^VIX", "DOW": "^DJI",
                 "DJIA": "^DJI", "RUT": "^RUT"}
_KEEP = _CRYPTO | set(INDEX_SYMBOLS)
_LOWER_KEEP_RE = re.compile(r"\b(btc|eth|sol|spx|ndx|vix|dow|rut)\b", re.I)


# Company names the room types instead of tickers (2026-10-26 audit A3:
# "WHAT ABOUT SPACEX BRO" got "spacex is private"; the router had taken
# WHAT, ABOUT and BRO as tickers). Whole words, any case.
COMPANY_TICKERS = {
    "spacex": "SPCX", "space x": "SPCX", "nvidia": "NVDA", "tesla": "TSLA", "apple": "AAPL",
    "microsoft": "MSFT", "amazon": "AMZN", "google": "GOOGL", "alphabet": "GOOGL",
    "facebook": "META", "netflix": "NFLX", "micron": "MU", "broadcom": "AVGO",
    "palantir": "PLTR", "coinbase": "COIN", "robinhood": "HOOD", "oracle": "ORCL",
    "intel": "INTC", "salesforce": "CRM", "nebius": "NBIS", "coreweave": "CRWV",
    "sandisk": "SNDK", "western digital": "WDC", "seagate": "STX", "boeing": "BA",
    "walmart": "WMT", "costco": "COST", "disney": "DIS", "starbucks": "SBUX",
    "jpmorgan": "JPM", "goldman": "GS", "berkshire": "BRK.B", "snowflake": "SNOW",
    "shopify": "SHOP", "uber": "UBER", "airbnb": "ABNB", "rivian": "RIVN", "lucid": "LCID",
}
_COMPANY_RE = re.compile(r"\b(" + "|".join(sorted(map(re.escape, COMPANY_TICKERS), key=len, reverse=True))
                         + r")\b", re.I)
_COMPANY_SYMBOLS = frozenset(COMPANY_TICKERS.values())


def company_tickers(text: str) -> list[str]:
    out: list[str] = []
    for m in _COMPANY_RE.finditer(text or ""):
        t = COMPANY_TICKERS[m.group(1).lower()]
        if t not in out:
            out.append(t)
    return out


# Five letters ending in F or Y: an OTC foreign share or ADR (KRKNF, TCEHY).
# Nasdaq's directory lists exchange securities only.
_OTC_RE = re.compile(r"^[A-Z]{4}[FY]$")
_ROOM_WORDS_PATH = os.path.join(os.path.dirname(_listed.SNAPSHOT), "room_words.txt")
_room_words_cache: frozenset[str] | None = None


def _room_words() -> frozenset[str]:
    """Listed symbols the room types as words ("tho", "ppl", "ngl"),
    measured from its chat by scripts/build_room_words.py."""
    global _room_words_cache
    if _room_words_cache is None:
        try:
            with open(_ROOM_WORDS_PATH, encoding="utf-8") as f:
                _room_words_cache = frozenset(w.strip() for w in f if w.strip())
        except OSError:
            _room_words_cache = frozenset()
    return _room_words_cache


# A listed symbol that is also an English word, as the room uses it
# (assets/room_tickers.txt: word, times typed in lowercase, times typed as a
# ticker in a cashtag or a chart command; scripts/build_room_words.py
# --tickers). "has" is typed 1,570 times and never as a ticker; "mu" 331
# times against 672 as one. Until 2026-11-21 any English word a symbol is
# listed under was a ticker beside a company word, so "name everyone that
# has earnings this evening" was answered about Hasbro, and none was a
# ticker without a lead-in, so "how much has amd dropped" named no stock.
_ROOM_TICKERS_PATH = os.path.join(os.path.dirname(_listed.SNAPSHOT), "room_tickers.txt")
_room_tickers_cache: dict[str, tuple[int, int]] | None = None
SLOT_WORD_MIN_USES = 50     # typed this often in the room ...
SLOT_TICKER_RATIO = 0.03    # ... and as a ticker under 3 times in 100: a word, even beside "earnings"
FREE_TICKER_RATIO = 0.75    # typed as a ticker nearly as often as as a word ...
FREE_TICKER_MIN = 10        # ... and at least this often (100 for two letters): a ticker with no lead-in
FREE_TICKER_MIN_2 = 100


def _room_tickers() -> dict[str, tuple[int, int]]:
    global _room_tickers_cache
    if _room_tickers_cache is None:
        out: dict[str, tuple[int, int]] = {}
        try:
            with open(_ROOM_TICKERS_PATH, encoding="utf-8") as f:
                for ln in f:
                    parts = ln.split()
                    if len(parts) == 3 and not ln.startswith("#"):
                        out[parts[0]] = (int(parts[1]), int(parts[2]))
        except (OSError, ValueError):
            out = {}
        _room_tickers_cache = out
    return _room_tickers_cache


def word_in_slot(tok: str) -> bool:
    """A lowercase token the room types as a word and almost never as a
    ticker: not a symbol even in a ticker slot ("has earnings", "main
    earnings"). A word the room rarely types at all stays a ticker there
    ("plug earnings")."""
    low, ev = _room_tickers().get((tok or "").lower(), (0, 0))
    return tok == tok.lower() and low >= SLOT_WORD_MIN_USES and ev < SLOT_TICKER_RATIO * low


def free_ticker(tok: str) -> bool:
    """An English word the room types as a ticker about as often as as a
    word ("amd", "mu", "spy", "meta", "hood"): a ticker in a stock question
    with no lead-in."""
    low, ev = _room_tickers().get((tok or "").lower(), (0, 0))
    need = FREE_TICKER_MIN_2 if len(tok or "") <= 2 else FREE_TICKER_MIN
    return ev >= need and ev >= FREE_TICKER_RATIO * max(1, low)


def listed(t: str) -> bool:
    """A symbol the room could mean: on a US exchange (Nasdaq's directory,
    discord_bot/listed_symbols.py), an index or coin the router knows, a
    named company's ticker, or an OTC foreign symbol. 2026-10-30 audit,
    design note 1: DOD, EXXON and TTM were looked up as stocks. True for
    everything when no table is loaded, as before the table existed."""
    t = (t or "").upper()
    if t in _KEEP or t in _COMPANY_SYMBOLS or _OTC_RE.match(t):
        return True
    ok = _listed.is_listed(t)
    return ok is None or ok


def not_a_ticker(tok: str) -> bool:
    """An acronym or ordinary word the router never reads as a symbol,
    whatever its case. The one list for the router and the dead-ticker
    check (2026-11-09: the check read only _COMMON_WORDS and dropped a
    line over "(TTM)")."""
    t = (tok or "").upper()
    return (t in _NOT_TICKERS and t not in _KEEP) or t.lower() in _COMMON_WORDS


def _is_word(tok: str) -> bool:
    w = tok.lower()
    words = _listed.english_words()
    return (w in _COMMON_WORDS or w in words or w in _room_words() or tok.upper() in _NOT_TICKERS
            # The word list holds base forms: "ants", "drives". Lowercase
            # only: a capitalised "Brinks" may be a company's name.
            or (tok == w and len(w) > 3 and w.endswith("s")
                and (w[:-1] in words or (w.endswith("es") and w[:-2] in words))))


def _resolve(tok: str) -> str | None:
    """The listed symbol a token in a ticker slot stands for: itself, or the
    one company whose name starts with it ("Exxon" -> XOM). None when
    nothing is listed under it."""
    t = tok.upper()
    if listed(t):
        return t
    return None if _is_word(tok) else _listed.by_name(tok)


# A lowercase symbol with no lead-in ("how has rddt performed", "what does
# elmt do"): any listed one that is not a word, in a stock question.
_FREE_RE = re.compile(r"(?<![$A-Za-z'])([a-z]{2,5})(?![A-Za-z'])")


def _free_lowercase(text: str) -> list[str]:
    out: list[str] = []
    # a link's path is not the asker's words
    for m in _FREE_RE.finditer(re.sub(r"https?://\S+", " ", text or "")):
        w = m.group(1)
        # An English word counts only when the room types it as a ticker
        # ("amd", "mu"); two letters only then.
        if w in _COMMON_WORDS or w.upper() in _NOT_TICKERS:
            continue
        if (len(w) == 2 or _is_word(w)) and not free_ticker(w):
            continue
        if not _listed.is_listed(w.upper()):
            continue
        if w.upper() not in out:
            out.append(w.upper())
    return out


def _shouting(text: str) -> bool:
    """Mostly capital letters over several words: the capitals are tone, not
    tickers ("ARE YOU RETARDED. SPACEX IS PUBLIC")."""
    letters = [c for c in text or "" if c.isalpha()]
    words = re.findall(r"[A-Za-z]{2,}", text or "")
    return len(words) >= 3 and letters and sum(c.isupper() for c in letters) / len(letters) > 0.7


def price_symbol(t: str) -> str:
    return INDEX_SYMBOLS.get(t, t)


def extract_tickers(text: str, *, lowercase: bool = True,
                    all_tiers: bool = False) -> list[str]:
    """Cashtags first; bare uppercase tokens only when nothing is
    cashtagged; lowercase lead-in guesses only when `lowercase` and
    nothing else matched. Never a stopword. Order preserved, deduplicated.

    `all_tiers` keeps the bare-token pass even when a cashtag matched:
    the price backstop needs every symbol a sentence asserts a level
    for ("$SPX at 6500 while NVDA sits at $180"), where a question
    router wants the one the asker tagged.

    A token nothing is listed under (DOD, EXXON, a coin) is kept only when
    no listed one is found, so "what does elmt do? How much stake does
    DOD have in it?" is about ELMT. A capitalised company name in a ticker
    slot becomes its symbol ("When is Exxon earnings" -> XOM)."""
    # "@BK (bankerkyle)" is a member, not Bank of New York Mellon (2026-12-08:
    # "what are the odds of @BK (bankerkyle) missing the playoffs?" got a
    # rundown on the bank's stock).
    text = _MENTION_RE.sub(" ", text or "")
    out: list[str] = []
    for m in _CASHTAG_RE.finditer(text):
        t = m.group(1).upper()
        if t not in out:
            out.append(t)
    if out and not all_tiers:
        return out
    # A company named in words ("spacex", "nvidia") is as good as its ticker.
    for t in company_tickers(text):
        if t not in out:
            out.append(t)
    if out and not all_tiers:
        return out
    weak: list[str] = []
    shouting = _shouting(text)
    for m in _BARE_RE.finditer(text):
        t = m.group(1)
        if t in _NOT_TICKERS and t not in _KEEP:
            continue
        if shouting and t not in _KEEP:
            continue        # capitals are tone here, not symbols
        r = _resolve(t)
        if r and r not in out:
            out.append(r)
        elif not r and t not in weak:
            weak.append(t)
    if out:
        return out
    if all_tiers:
        return weak
    for m in _LOWER_KEEP_RE.finditer(text):
        t = m.group(1).upper()
        if t not in out:
            out.append(t)
    if out:
        return out
    if not lowercase:
        return weak
    # The room types tickers in lowercase ("why is mrvl down off avgo
    # earnings", "explain pltr death"). With no cashtag and no uppercase
    # token, take the 2-5 letter word that follows a lead-in verb, unless
    # it is an English word we know.
    for m in list(_LOWER_LEADIN_RE.finditer(text)) + list(_LOWER_TRAILING_RE.finditer(text)):
        t = m.group(1).upper()
        if t in _NOT_TICKERS or t.lower() in _COMMON_WORDS or word_in_slot(m.group(1)):
            continue
        r = _resolve(m.group(1))
        if r and r not in out:
            out.append(r)
        elif not r and t not in weak and not _is_word(m.group(1)):
            # an English word nothing is listed under is a word ("what is
            # the least valuable company" priced LEAST, 2026-11-18)
            weak.append(t)
    for t in lower_context_tickers(text, weak):
        if t not in out:
            out.append(t)
    if not out and stock_intent(text):
        out = _free_lowercase(text)
    return out or weak


# "think of mu" / "thoughts on mu" joined the lead-ins 2026-09-30: the
# bare opinion question typed in lowercase had no ticker and fell to the
# catch-all, so the research prefetch never ran.
_LOWER_LEADIN_RE = re.compile(
    r"\b(?:why\s+(?:is|are|did|was)|explain|what(?:'s|s| is)|how(?:'s|s| is)|is|odds|off|about|on|in"
    # "what happened to twst" (2026-10-06: the price came from Google only)
    r"|happened\s+(?:to|with)|news\s+(?:on|for|about|regarding|driving|behind|moving)"
    # "news driving nuai", "how do we feel about hood" (2026-10-26 audit A20)
    r"|feel\s+(?:about|on)"
    r"|think\s+(?:of|about)|thoughts?\s+on|(?:bullish|bearish)\s+on|(?:take|view|read)\s+on)\s+"
    r"(?:the\s+)?([a-z]{2,5})\b", re.I)
# A lowercase ticker next to a company word: "lawsuit for arm", "investor
# day mentions for amat", "elmt earnings" (2026-10-18 audit A7: arm and
# amat got no news or price tool, and the bot said the Arm jury was still
# deliberating a day after its verdict).
_COMPANY_WORD = (r"(?:lawsuit|suit|case|verdict|ruling|investor\s+day|analyst\s+day|earnings|guidance"
                 r"|mentions?|news|stock|shares|deal|merger|acquisition|buyback|offering|lock-?up"
                 r"|downgrade|upgrade|price\s+target|ceo|cfo|contract|filing|dividend"
                 r"|valuation|forward\s+p/?e|p/?e(?:\s+ratio)?|price\s+to\s+sales)")
_LOWER_CONTEXT_RE = re.compile(
    r"\b" + _COMPANY_WORD + r"\s+(?:for|on|of|from|against|with|at)\s+(?:the\s+)?([a-z]{2,5})\b"
    # a lookahead, so "this lawsuit" does not consume "lawsuit for arm"
    r"|\b([a-z]{2,5})(?:'s)?\s+(?=" + _COMPANY_WORD + r"\b)"
    # "spcx is reporting after close on 10/20" (audit A9)
    r"|^\s*([a-z]{2,5})\s+(?:is|are)\s+report(?:s|ing)\b"
    # "when's ibm report", "what time apld report earnings" (2026-10-28
    # scoreboard: no ticker, so the date shape never fired)
    # A company named in words or with a capital: "when does Avgo report",
    # "when's applovin earnings" (2026-11-21: neither named a stock). This
    # slot's subject is a company, so a name of up to 12 letters is tried.
    r"|\b(?:when'?s|when\s+(?:does|is|will|do|did)|what\s+(?:specific\s+|exact\s+)?time\s+(?:does|is|will|did)?)"
    r"\s*([a-z]{2,12})\s+(?:report|earnings)"
    # "Your forgot spcx", "what about aapl" (2026-10-26 audit A3)
    r"|\b(?:forgot|forget|missed|left\s+out|leaving\s+out|what\s+about|how\s+about)\s+\$?([a-z]{2,5})\b",
    re.I)


# Words that sit in front of "news", "stock" or "earnings" as adjectives
# ("fake news", "meme stock", "great earnings"): never a ticker there.
_ADJ_BEFORE_COMPANY_WORD = {
    "fake", "meme", "penny", "great", "strong", "weak", "solid", "huge", "breaking",
    "sad", "insane", "fav", "fave", "top", "blue", "chip", "growth", "small", "mid",
    "large", "tiny", "latest", "recent", "same", "whose", "which", "own", "dumb",
    "smart", "shit", "trash", "garbage", "awful", "decent", "mixed", "terrible",
    "amazing", "insider", "breakout", "boring", "safe", "risky", "cheap", "expensive",
    "your", "their", "any", "more", "less", "most", "such", "what", "much",
}


def lower_context_tickers(text: str, weak: list[str] | None = None) -> list[str]:
    """Lowercase tokens named next to a company word, never a known word,
    and only ones something is listed under. An unlisted one ("pepe news",
    a coin) goes into `weak` when the caller passes it."""
    out: list[str] = []
    for m in _LOWER_CONTEXT_RE.finditer(text or ""):
        idx, tok = next((i, g) for i, g in enumerate(m.groups(), 1) if g)
        # the when-does-X-report slot (group 4) takes a capitalised name too
        named = idx == 4 and (tok == tok.lower() or tok == tok.capitalize())
        if ((tok != tok.lower() and not named) or tok.upper() in _NOT_TICKERS
                or tok.lower() in _COMMON_WORDS or tok.lower() in _ADJ_BEFORE_COMPANY_WORD
                or word_in_slot(tok.lower())):
            continue
        if len(tok) > 5:
            # a name, never an unknown symbol, and never a word of the day
            # that starts a company's name ("when is morning earnings" is
            # not Morningstar's; the word list holds five letters at most)
            t = None if tok.lower() in _NOT_NAMES else _listed.by_name(tok)
            if t and t not in out:
                out.append(t)
            continue
        t = _resolve(tok)
        if t:
            # "amd,qcom,arm earnings expectations": the names listed in
            # front of it are asked about too (2026-11-03: ARM alone was read)
            for s in [*_listed_before(text, m.start(idx)), t]:
                if s not in out:
                    out.append(s)
        elif weak is not None and tok.upper() not in weak and not _is_word(tok):
            weak.append(tok.upper())
    return out


_NOT_NAMES = frozenset(
    "morning evening tonight tomorrow yesterday monday tuesday wednesday thursday friday saturday sunday "
    "weekly monthly quarterly annual premarket afterhours market markets earnings everyone anyone someone "
    "nobody another company companies national american general united global international premier "
    "liberty frontier express energy capital financial digital".split())
_LIST_BEFORE_RE = re.compile(r"((?:\$?[A-Za-z]{2,5}\s*(?:,|/|&|\band\b|\bor\b)\s*){1,4})$")


def _listed_before(text: str, start: int) -> list[str]:
    """The symbols listed just in front of a ticker ("amd, qcom and" before
    "arm"), in order. Each must be listed, and an English word among them
    must be one the room types as a ticker at least now and then."""
    m = _LIST_BEFORE_RE.search((text or "")[:start])
    out: list[str] = []
    for tok in re.findall(r"[A-Za-z]{2,5}", m.group(1)) if m else []:
        w = tok.lower()
        if w in ("and", "or") or w in _COMMON_WORDS or tok.upper() in _NOT_TICKERS or word_in_slot(w):
            continue
        if _is_word(w) and _room_tickers().get(w, (0, 0))[1] < 3:
            continue
        if _listed.is_listed(tok.upper()) and tok.upper() not in out:
            out.append(tok.upper())
    return out


# "mu thoughts?" / "mu bull or bear?": the ticker precedes the view word,
# which closes the question. Shared with _trailing_view so the uppercase
# and lowercase paths accept the same phrasings.
_TRAILING_VIEW = r"(?:thoughts|bull\s+or\s+bear|long\s+or\s+short)[?!.]*\s*$"
_LOWER_TRAILING_RE = re.compile(r"\b([a-z]{2,5})\s+" + _TRAILING_VIEW, re.I)
_COMMON_WORDS = {
    "the", "market", "gold", "oil", "this", "that", "it", "he", "she", "they", "we", "my",
    "our", "your", "his", "her", "abe", "kyle", "bk", "jamal", "room", "fed", "rate", "rates",
    "bond", "bonds", "crypto", "btc", "eth", "sol", "tech", "semis", "chips", "china", "japan",
    "death", "dump", "rip", "move", "drop", "pop", "crash", "news", "today", "tmrw", "week",
    "down", "up", "off", "on", "in", "at", "for", "with", "and", "or", "to", "of", "a", "an",
    "was", "were", "is", "are", "did", "does", "do", "so", "not", "no", "yes", "all", "some",
    "big", "small", "cap", "caps", "vol", "vix", "dollar", "yield", "yields", "stock", "stocks",
    "call", "calls", "put", "puts", "trade", "trades", "print", "beat", "miss", "odds", "guy",
    "guys", "man", "bro", "lol", "lmao", "wtf", "omg", "bruh", "smh", "idk", "imo", "tbh",
    "what", "who", "when", "where", "why", "how", "me",
    "you", "him", "them", "there", "here", "now", "then", "still", "just", "even", "only",
    # 2026-09-02 review: "what's the price of gold" made PRICE the ticker
    # and "when is the next fed meeting" made NEXT one, which then
    # blocked the econ route. Ordinary 2-5 letter words after a lead-in.
    "price", "level", "quote", "next", "last", "first", "best", "worst", "going",
    "doing", "mean", "deal", "plan", "point", "data", "same", "much", "many", "more",
    "less", "good", "bad", "new", "old", "real", "true", "sure", "time", "year", "day",
    "days", "hour", "open", "close", "high", "low", "long", "short", "buy", "sell",
    "hold", "way", "thing", "lot", "bit", "kind", "sort", "type", "case", "risk",
    "play", "setup", "story", "take", "read", "view", "idea", "sense", "cost", "worth",
    "value", "cash", "money", "bank", "banks", "gas", "fund", "funds", "etf", "etfs",
    "index", "space", "name", "names", "note", "notes", "war", "jobs", "job", "world",
    "these", "those", "any", "each", "every", "such", "over", "under", "into", "than",
    "again", "after", "before", "jan", "feb", "mar", "apr", "may", "jun", "jul", "aug",
    "sep", "sept", "oct", "nov", "dec", "march", "april", "june", "july", "cpi", "pce",
    "gdp", "nfp", "ppi", "ism", "fomc", "eps", "ath", "ytd", "vs", "per", "like",
    # 2026-09-30 review: adjectives that precede a trailing "thoughts?"
    # ("quick thoughts?", "bear thoughts") are not tickers.
    "quick", "bear", "bull", "bears", "bulls", "final", "honest", "other", "early",
    "wild", "crazy", "nice", "few", "two", "three", "ur", "yall", "hot", "fresh",
    "score",
}


# --------------------------------------------------------------- shape regexes

_SLATE_RE = re.compile(
    r"\b(?:who(?:'s|s| is| are)?\s+(?:all\s+)?report(?:s|ing)?"
    r"|(?:reports?|reporting|earnings?)\b.{0,40}?\b(?:today|tonight|tomorrow|tmrw?|this\s+(?:evening|afternoon|morning)"
    r"|this\s+week|next\s+week|after\s+(?:the\s+)?(?:close|bell)|before\s+(?:the\s+)?(?:open|bell)"
    r"|on\s+deck|slate|lineup|calendar))\b", re.I)
# A request for the list itself, which a named company does not narrow:
# "who reports tonight besides NVDA", "what earnings should we play today
# for HPE like returns".
_WHO_REPORTS_RE = re.compile(
    r"\b(?:who(?:'s|s| is| are| else)?\b|what\s+else|what\s+(?:earnings|econ|data|names|companies|stocks)"
    r"|which|do\s+we\s+have|anyone|anything|any\s+(?:other|big|good)"
    r"|besides|other\s+than|except|aside\s+from|beyond|slate|lineup|list)\b", re.I)
# A session word beside "earnings" ("earnings after hours? list them", "what
# earnings we have after 4pm", "was this morning earnings decent") is the
# slate only when no ticker is named: "TSLA earnings after hours move" is
# about TSLA (2026-10-28 scoreboard).
# "ah" since 2026-12-09 (audit run 16 A22: "full list of ah earnings" went to
# the catch-all). Not "amc": "how were amc earnings" may be the company.
_SLATE_SESSION_RE = re.compile(
    r"\bearnings?\b.{0,40}?\b(?:after\s*hours?|after\s+\d{1,2}\s*(?:pm|p\.m\.)|pre-?market|ah)\b"
    r"|\b(?:this\s+morning|tonight|today|tomorrow|after\s*hours?|pre-?market|ah)(?:'?s)?\s+earnings?\b", re.I)
_EDATE_RE = re.compile(
    # "when are MU earnings", "when MP earnings", "what specific time does
    # lennar report" and "nvda earnings time" took the view shape until
    # 2026-11-21, so the date did not lead.
    r"\b(?:(?:when\s+(?:does|is|do|will|are|did)|when'?s|what\s+(?:specific\s+|exact\s+)?time(?:\s+(?:does|is|do|will|did|are))?)"
    r"\b.{0,30}?\b(?:report|earnings)"
    r"|when\s+\$?[A-Za-z]{1,5}\s+(?:earnings|reports?)"
    r"|earnings\s+(?:date|time|day)|(?:date|time|day)(?:\s*/\s*(?:date|time))?\s+(?:of|for)\s+\S+\s+earnings"
    r"|next\s+(?:quarter|earnings|report)"
    r"|earnings\s+(?:expectations?|estimates?|consensus|previews?)"
    r"|(?:what\s+(?:was|were)|how\s+(?:was|were))\s+\S+\s+earnings"
    r"|did\s+\S+\s+report(?:ed)?|has\s+\S+\s+reported"
    r"|did\s+\S+\s+(?:beat|miss)|(?:beat|miss)\s+(?:last\s+quarter|earnings|estimates)"
    r"|(?:expected|consensus|estimates?)\s+(?:for|on)\s+\S+\s+earnings"
    r"|what(?:'s| is)\s+expected\s+for)\b", re.I)
_PRICE_RE = re.compile(
    # "price target" is another fact (2026-12-09): the quote was posted as the
    # whole answer to "what is its price target"
    r"\b(?:what(?:'s| is|s)\s+(?:the\s+)?\S+\s+(?:at|trading\s+at|price(?!\s+targets?\b)|doing|going\s+for)"
    r"|price\s+(?:of|on|for)\b|how(?:'s| is)\s+\S+\s+(?:doing|looking|trading)"
    r"|is\s+\S+\s+(?:green|red|up|down)\b|\b(?:after\s*hours?|premarket|pre-market)\s+(?:print|move|price)"
    r"|current\s+(?:price|level|quote)|where(?:'s| is)\s+\S+\s+(?:at|trading)"
    r"|^\s*\$?\w{2,5}\s+(?:price|quote|level)\s*\??\s*$|quote\s+(?:on\s+|for\s+|me\s+)?\$?[a-z]{1,5}\b)", re.I)
_CHAIN_RE = re.compile(
    r"\b(?:options?\s+chain|open\s+interest|\bOI\b|put[/ -]call|implied\s+(?:vol|move)|expected\s+move|\bIV\b"
    r"|straddle|strangle|max\s+pain|gamma|\d{2,5}\s?[cp]\b|(?:calls?|puts?)\s+(?:on|for|into|through|before|ahead\s+of)\s+\S+"
    r"|\b\d+(?:\.\d+)?\s?(?:c|p|calls?|puts?)\s+(?:exp|expir))", re.I)
_ECON_RE = re.compile(
    r"\b(?:CPI|PCE|PPI|GDP|NFP|non-?farm|payrolls|jobs\s+(?:report|number)|ISM|FOMC|Fed\s+(?:meeting|decision|rate)"
    r"|rate\s+(?:cut|hike|decision)|fed\b.{0,24}?\b(?:cut|cutting|hik|meeting|decision|pause)"
    r"|retail\s+sales|jobless|unemployment|econ(?:omic)?\s+(?:calendar|data|events?|prints?)"
    r"|data\s+(?:this\s+week|today|tomorrow)|powell|warsh"
    # "what data comes out tomorrow", "any big data releases rest of week",
    # "upcoming market events in the next 10 trading days", "odds fed dont
    # raise rates" (2026-10-28 scoreboard: all fell to the catch-all)
    r"|(?:data|econ\w*)\s+(?:comes?\s+out|is\s+out|releases?|drops?|pieces?)"
    r"|events\b[^?\n]{0,40}\b(?:this\s+week|next\s+week|coming\s+up|rest\s+of\s+(?:the\s+)?week"
    r"|next\s+\d+\s+(?:trading\s+)?days|today|tomorrow)|upcoming\s+(?:\w+\s+){0,2}events"
    r"|(?:raise|raising|hike|hiking|cut|cutting)\s+(?:interest\s+)?rates"
    r"|(?:interest\s+)?rates?\s+(?:raised|hiked|cut))\b", re.I)
# All-time highs, computed by lookup_price_history (2026-10-28 scoreboard:
# "how far off all time highs for WDC, SNDK, MU" fell to the catch-all).
_ATH = r"all[\s-]*time[\s-]*highs?|\bath\b|record\s+highs?"
_ATH_RE = re.compile(_ATH, re.I)
_HISTORY_RE = re.compile(
    r"\b(?:how\s+(?:has|did|have)\s+\S+\s+(?:done|performed|traded)|since\s+(?:january|the\s+start|ipo|\d{4})"
    r"|(?:last|past)\s+(?:\d+\s+)?(?:days?|weeks?|months?|years?)\s+(?:chart|performance|return|move)"
    r"|ytd\b|year\s+to\s+date|(?:1|3|6|12)[- ]?month\s+(?:return|performance)|from\s+\$?\d+\s+to\s+\$?\d+"
    r"|" + _ATH + r")\b", re.I)
SEVERAL_PROFILES = "several companies' profiles"
TARGET_FIELD = "one snapshot field: price target"
_PROFILE_SEVERAL_RE = re.compile(
    r"\bwhat\s+(?:does|do|did)\b.{0,80}?\b(?:do|make|sell)\b(?!\s+(?:you|u|we|i)\b)"
    r"|\bwhat\s+(?:are|is)\b.{0,60}?\b(?:compan(?:y|ies)|business(?:es)?)\b", re.I)
_PROFILE_RE = re.compile(
    # The end-anchored forms use a lookahead: a closing \b cannot match
    # after "?", so "what is NVDA?" missed the shape until 2026-10-30.
    # "Who is X" asks about a person ("who is BK?", "who is sam?" are
    # members, BK and SAM are listed), so only a cashtag makes it a stock.
    r"\b(?:what\s+(?:does|do)\s+\S+\s+(?:do|make|sell)"
    r"|what\s+is\s+\S+(?:\s+(?:stock|company|ticker))?(?=\s*\?*\s*$)|tell\s+me\s+about\s+\S+"
    r"|who\s+(?:is|are)\s+\$\S+(?=\s*\?*\s*$)|what\s+(?:kind|type)\s+of\s+company)\b", re.I)
_LEDGER_RE = re.compile(
    r"\b(?:(?:abe|kyle|bk|jamal|his|her|their|my|\w+'s)\s+(?:trades?|book|holdings?|positions?|calls?|win\s*rate|track\s+record|p&?l|pnl|record|ledger|open\s+positions?)"
    r"|win\s*rate|track\s+record|full\s*port(?:ed)?\s+into|current\s+holdings|open\s+positions|trade\s+log"
    # "do I have any open calls", "what calls do I have open" (2026-10-28)
    r"|\b(?:i|we)\s+(?:\w+\s+){0,2}open\s+(?:calls?|puts?|trades?|plays?)"
    r"|(?:calls?|puts?|trades?|plays?)\s+(?:do|did)\s+(?:i|we)\s+(?:have|got)\s+open)\b", re.I)
# A named caller's trades with a few words between ("has abe won a goog
# trade", "what's abe glw play", "abes and kyles current positions").
# At least one word between, and plural calls/puts only: "follow Abe plays",
# "kyle calls me" and "Abe makes the call" are banter. Not in the football
# channel, where "kyle accepted the trade" is the league.
_MEMBER_TRADE_RE = re.compile(
    r"\b(?:abe|kyle|bk|jamal)(?:'?s)?\b(?:\s+\w+){1,3}?\s+(?:trades?|plays?|puts|calls|positions?)\b", re.I)
_CHAT_RE = re.compile(
    r"\b(?:who\s+said|what\s+did\s+\S+\s+say|room\s+(?:saying|think|consensus)|what(?:'s| is)\s+the\s+room"
    r"|(?:earlier|yesterday|last\s+week)\s+(?:someone|\S+)\s+(?:said|posted|called)"
    r"|quote\s+(?:from\s+)?(?:abe|kyle|bk|jamal|him|her|them|me|\w+'s)\b"
    r"|messages?\s+(?:from|about)|how\s+many\s+(?:\w+\s+)?messages"
    # "summary of this chat for the last 3 hours", "summarize Owen's
    # messages" (2026-10-28 scoreboard)
    r"|summar(?:y|ize|ise)\b[^?\n]{0,30}\b(?:chat|messages|convo|conversation)"
    # "how many times" is the room's history only when someone said or
    # posted something ("how many times do I need to 10x $100" is math,
    # 2026-10-10 audit)
    r"|how\s+many\s+times\b[^?\n]{0,60}\b(?:said|say|says|posted|post|typed|mentioned|used|called|asked)"
    # "what was the day that I called those soxl sellers..." and "in this
    # discord" are about the room's own messages (2026-10-18 audit A6/A18:
    # both fell to the catch-all, which has no chat search; one ended in an
    # empty reply).
    r"|(?:what|which)\s+(?:\w+\s+){0,3}(?:day|date|time)\b[^?\n]{0,40}\b(?:i|you|he|she|they|we|\w+)\s+(?:called|said|posted|wrote|typed)"
    r"|when\s+did\s+(?:i|he|she|they|we|\w+)\s+(?:call|say|post|write|type)\b"
    r"|in\s+(?:this|the|our)\s+(?:discord|server|chat|room|group)|in\s+here)\b",
    re.I)
# "what did powell say" is a news question, not a room-history one; the
# chat shape would strip Google and every market tool (2026-09-02 review).
_PUBLIC_FIGURE_RE = re.compile(
    r"\b(?:powell|warsh|fed|trump|musk|elon|jensen|huang|bessent|dimon|zuck(?:erberg)?"
    r"|altman|buffett|lutnick|hassett|waller|the\s+(?:president|treasury|ecb|boj|white\s+house))\b", re.I)
_FANTASY_RE = re.compile(
    r"\b(?:fantasy|sleeper|waiver|matchups?|roster|standings|league|faab"
    # Bare "draft" is a league question in this room. DraftKings is not.
    r"|draft(?!\s*kings)\b(?!\s*kings)"
    r"|start\s+or\s+sit|sit\s+or\s+start|who\s+(?:should|do|would)\s+i\s+start"
    r"|free\s+agent|add[/\s]drop|pick\s*up\s+(?:off\s+)?(?:the\s+)?(?:waivers?|wire)"
    r"|flex\s+(?:spot|play|start)|points?\s+against|playoff\s+(?:odds|seed|picture)"
    # "MHJ or Sutton in non PPR" (2026-09-13, gambling channel) went
    # UNKNOWN and the model spent its tool call on lookup_market_price
    # with the asker's message words as tickers. PPR is a fantasy word.
    r"|(?:non[\s-]*)?ppr|half[\s-]*ppr"
    # "my team" and "first place" are NOT gate words: in a trading room
    # they collide ("my team is bleeding on this trade", "first place in
    # the s&p sectors") and the fantasy shape strips Google and every
    # market tool, so a false positive is expensive.
    r"|trending\s+(?:adds?|drops?)|project(?:ed|ions?)\s+points?)\b", re.I)

# Which Sleeper topic answers the question. The old code prefetched
# standings for every fantasy question, so a waiver or draft ask got
# standings injected as authoritative, and pre-season standings are all
# zeros (2026-09-03 review, same defect class as the week-slate prefetch).
_TOPIC_RES: list[tuple[str, "re.Pattern"]] = [
    ("draft", re.compile(r"\bdraft(?!\s*kings)\b", re.I)),
    # How good a roster is: its best lineup at full health and with who is
    # playing now (report/roster_strength.py, 2026-11-26). "Assuming every
    # person on each team's roster is fully healthy, who currently has the
    # best team?" read as a roster question, got one manager's week, and was
    # answered with the three highest season point totals.
    ("strength", re.compile(
        r"\b(?:(?:best|worst|strongest|weakest|deepest|scariest|most\s+(?:stacked|talented|loaded))"
        r"\s+(?:overall\s+)?(?:team|roster|squad)s?"
        r"|(?:team|roster|squad)\s+is\s+(?:the\s+)?(?:best|worst|strongest|weakest|most\s+stacked)"
        # A health word alone is not here: "is CMC fully healthy" is about
        # one player.
        r"|power\s+rank\w*"
        r"|how\s+much\s+better\s+is\s+\S+(?:\s+\S+)?\s+(?:team|roster|squad)"
        r"|(?:team|roster|squad)\s+(?:is\s+)?(?:better|worse|stronger|weaker)\s+than"
        r"|compare\s+(?:\S+\s+){1,5}?(?:teams?|rosters?|squads?)"
        r"|rank\s+(?:the|all|every|each)\s+(?:teams?|rosters?|squads?))\b", re.I)),
    # A trade weighed, proposed or priced: what it does to each side's best
    # lineup (report/roster_strength.py :: trade, 2026-11-27). "should I
    # trade bowers for both Derrick Henry and LaPorta" went to one week's
    # projections. The retrospective wording ("who traded for him", "the
    # trade deadline") stays with transactions below.
    ("trade", re.compile(
        # "trade X for Y", not "any trade offers for me" or "trade deadline
        # is set for week 12", which are the log of moves
        r"\b(?:trad(?:e|ing)\s+(?!offers?\b|deadline\b|block\b|talks?\b|activity\b|history\b|rumou?rs?\b)"
        r"(?:\S+\s+){1,5}?for\s+\S"
        # "return" and "deal" alone are not here: a kick return is a great
        # return, and a deal is anything
        r"|(?:fair|good|bad|even|lopsided|dumb|terrible|great)\s+(?:trade|offer)\b"
        r"|(?:trade|offer)\s+(?:is|was|seems?|looks?|sounds?)?\s*(?:fair|good|bad|even|lopsided|worth)"
        r"|(?:accept|take|decline|reject|veto)\s+(?:the|this|that|his|her|their)\s+(?:trade|offer|deal)"
        r"|who\s+w(?:ins|on)\s+(?:the|that|this)\s+trade|trade\s+value"
        r"|what\s+(?:could|can|would|should)\s+(?:i|we|he|she|they)\s+get\s+for"
        # "should I move him to flex" is a lineup question
        r"|should\s+(?:i|we|he|she|they)\s+trade\b)", re.I)),
    # "should I pick him up" wants to know if he is hot, not who moved
    # last week, so add/pickup goes to trending and the retrospective
    # wording goes to transactions.
    ("trending", re.compile(
        r"\b(?:trending|most\s+added|hot\s+(?:pick|add)|everyone\s+(?:adding|dropping)"
        r"|should\s+i\s+(?:pick\s*up|add|grab|claim|stash)|worth\s+(?:adding|picking|grabbing|a\s+claim)"
        r"|pick\s*up\s+\w+\s*\?)\b", re.I)),
    ("transactions", re.compile(
        r"\b(?:waivers?|faab|free\s+agent|add[/\s]drop|dropped|who\s+(?:picked|added|dropped)"
        r"|pick(?:ed)?\s*up|traded?\s+(?:for|away|to)|trade\s+(?:offer|deadline)|wire)\b", re.I)),
    ("projections", re.compile(
        r"\b(?:project(?:ed|ions?)|outlook|rest\s+of\s+season|\bros\b"
        r"|start\s+or\s+sit|sit\s+or\s+start|who\s+(?:should|do|would)\s+i\s+start"
        r"|rank(?:ed|ings?)?|tiers?|best\s+(?:qb|rb|wr|te|flex|option|play)"
        r"|compare|versus|\bvs\.?\b|who(?:'s|s| is)\s+better|better\s+(?:start|play|option|than)"
        r"|flex\s+(?:spot|play|start)|bench|lineup)\b", re.I)),
    ("matchups", re.compile(
        r"\b(?:matchups?|who\s+(?:am|is)\s+\w+\s+playing|score(?:s|board)?\s+(?:this|last)\s+week"
        r"|score\s+of\s+my\s+game|am\s+i\s+(?:winning|losing)|still\s+close"
        r"|(?:winning|wins?)\s+(?:this|my|the)\s+(?:week|match)|gonna\s+win\s+(?:the\s+)?match"
        r"|beat\s+\w+\s+this\s+week)\b", re.I)),
    ("roster", re.compile(
        r"\b(?:roster|squad|whos?\s+on\s+\w+(?:'s)?\s+team|my\s+team"
        r"|who\s+should\s+i\s+drop|drop\s+for\b)\b", re.I)),
    ("league", re.compile(
        r"\b(?:league\s+(?:settings?|rules?|scoring|size|members)"
        r"|who(?:'s|s| is| are)\s+in\s+the\s+league)\b", re.I)),
    # The league table: standings for any week played, remaining schedules,
    # playoff odds. Computed in report/league_table.py and posted as lines
    # (discord_bot/league_lines.py, 2026-11-19); until then each of these
    # was assembled by the model from the current standings payload.
    ("table", re.compile(
        r"\b(?:standings?|records?|first\s+place|last\s+place"
        r"|who(?:'s|s| is)\s+(?:winning|leading|best|worst)"
        r"|(?:gonna|going\s+to)\s+win\s+(?:the\s+)?(?:league|championship|it\s+all)"
        # "how can I make sure I win this league" (2026-12-08) matched no
        # topic and the model worked a rival's margins out of the standings
        r"|win\s+(?:the|this|our|my)\s+(?:league|championship|title|chip|ship)"
        r"|playoffs?|post\s?season|clinch\w*|eliminated|seeds?|seeding"
        r"|strength\s+of\s+schedule|(?:remaining|toughest|hardest|easiest|softest)\s+schedules?"
        r"|schedule\s+(?:strength|difficulty)|(?:hardest|toughest|easiest)\s+(?:road|path|remaining)"
        r"|points?\s+(?:for|against)|(?:most|fewest|least)\s+points"
        r"|(?:top|bottom)\s+\d{1,2}\s+(?:teams?|seeds?|spots?|managers?|at|after|through|thru|as\s+of|in\s+(?:the\s+)?(?:league|standings))"
        r"|who(?:'s|s| is| are)\s+in\s+(?:the\s+)?(?:top|bottom)\s+\d{1,2}"
        r"|(?:toughest|hardest|easiest|softest)\s+(?:remaining\s+)?schedules?"
        r"|how(?:'s|s| is)\s+(?:the|our)\s+league(?:\s+looking)?)\b", re.I)),
]
_ONE_WEEK_RE = re.compile(r"\b(?:this|last|next)\s+week\b|\btonight\b|\btoday\b|\byesterday\b", re.I)
# "through week 6", "after week 6", "week 6 standings": the week a table
# question is about.
_TABLE_WEEK_RE = re.compile(r"\bweek\s+(\d{1,2})\b", re.I)

# "my", "I", "me": the asker is asking about their own team, and the
# pipeline knows who they are, so the roster and projection lookups can
# be aimed at them instead of coming back "could not match a manager".
_FIRST_PERSON_RE = re.compile(r"\b(?:my|mine|i|me|i'?m)\b", re.I)
# Topics whose payload narrows usefully when a manager is named.
_MEMBER_TOPICS = {"roster", "projections"}


# Channel context (2026-09-03, owner: "if the asker is asking in the
# football channel, it's gonna be about the sleeper fantasy"). Matched on
# the name so a rename that keeps the words, or a second football
# channel, needs no config change.
_FANTASY_CHANNEL_RE = re.compile(r"(?:fantasy|football)", re.I)

# Inside that channel the bar for "this is a league question" drops:
# these words are too generic to gate on globally (start, bench, points,
# my team) but in the football channel there is nothing else they can
# mean. Only consulted when the question is otherwise UNKNOWN, so a
# price or earnings question asked in that channel keeps its own shape.
_FOOTBALL_RE = re.compile(
    r"\b(?:nfl|qb|rb|wr|te|dst|d/st|kicker|touchdown|tds?|snap\s+count|target\s+share"
    r"|injur(?:y|ed|ies)|questionable|doubtful|\bir\b|bye\s+week|handcuff|stream(?:er|ing)?"
    r"|start|sit|bench|flex|line\s*up|points?|matchups?|trad(?:e|es|ed|ing)|drop(?:ped|s)?|what\s+(?:could|can|would|should)\s+(?:i|we)\s+get\s+for|add(?:ed|s)?|pick(?:ed)?\s*up|claim"
    # "am i winning", "whats the score of my game", "do i have any zero
    # players", "who's projected lowest" (2026-10-28 scoreboard)
    r"|scor(?:e|es|ing)|players?|projected|projections?|swap|best\s+team|worst\s+team"
    # "what's my avg PPG" was answered about PPG Industries (2026-12-07)
    r"|ppg|points\s+per\s+game"
    r"|win\s+(?:it\s+all|the\s+(?:whole\s+thing|league|title|chip))"
    r"|am\s+i\s+(?:winning|losing|ahead|behind)|my\s+(?:game|opponent|guys)"
    r"|bust|boom|sleeper|breakout|my\s+team|first\s+place|last\s+place"
    r"|outlook|rank(?:ed|ings?)?|tiers?|compare|versus|\bvs\.?\b|better"
    r"|gonna\s+win|whos?\s+winning|waiver|claim|stash|grab"
    r"|who(?:'s|s| is)\s+(?:winning|losing|best|worst)|record|standings?|playoffs?"
    # league-table words (2026-11-16: "toughest schedule over the next 5
    # weeks" and "top 6 at the end of week 6" matched nothing here)
    r"|schedules?|seeds?|seeding|clinch\w*|eliminated|top\s+\d{1,2}|week\s+\d{1,2}|league"
    r"|sunday|monday\s+night|thursday\s+night|red\s*zone|snaps?|targets?|carries"
    # Team names (2026-10-04: "what % chance of winning did Jamal have
    # before this Panthers?" matched nothing). Bare "chance" is not here:
    # "gimme a second chance" (a sex joke, 2026-10-07) got BK's Week 5
    # matchup. Win-chance phrasings go through _WIN_CHANCE_RE.
    r"|odds|probabilit(?:y|ies)|win\s*(?:pct|percentage)"
    # "how do I know if I'm doing well" in the football channel is about
    # the asker's team; it got trading advice (2026-10-07).
    r"|how\s+(?:am\s+i|are\s+we|is\s+my\s+team|'?s\s+my\s+team)\s+(?:doing|looking)"
    r"|(?:am\s+i|i'?m|i\s+am|we'?re)\s+doing\s+(?:well|good|ok(?:ay)?|bad(?:ly)?|great|terrible|alright)"
    r"|cardinals|falcons|ravens|bills|panthers|bears|bengals|browns|cowboys|broncos"
    r"|lions|packers|texans|colts|jaguars|jags|chiefs|raiders|chargers|rams|dolphins"
    r"|vikings|patriots|pats|saints|giants|jets|eagles|steelers|49ers|niners|seahawks"
    r"|buccaneers|bucs|titans|commanders)\b", re.I)


_WIN_CHANCE_RE = re.compile(
    r"\b(?:(?:chances?|odds|probabilit(?:y|ies))\s+(?:of|to|at|for)\s+(?:win|winning|pull)"
    r"|win(?:ning)?\s+(?:chances?|odds|probabilit(?:y|ies)|pct|percentage)"
    r"|how\s+likely\s+(?:am\s+i|are\s+we|is\s+\w+)\s+to\s+win"
    r"|gonna\s+win|going\s+to\s+win|pull\s+(?:it\s+)?out\s+(?:a\s+|the\s+)?w(?:in)?)\b", re.I)


# "weigh in on this", "thoughts?", "answer him": the asker hands the bot
# someone else's question by replying to it. Route on THAT question and
# answer about ITS author (2026-10-04: BK replied "Weigh in on this." to
# 2Pale's "Any chance my fantasy team is gonna pull out a win?", the bot
# fetched BK's week first and told BK "you're 0-3 with a league-low 270",
# which was 2Pale's record).
_DEFERRAL_RE = re.compile(
    r"^\s*(?:<@!?\d+>\s*)?(?:weigh\s+in|thoughts|answer\s+(?:this|him|her|them|that|it)"
    r"|what\s+do\s+(?:you|u)\s+think|wdyt|ruling|verdict|settle\s+this|you\s+tell\s+(?:him|her|them)"
    r"|help\s+(?:him|her|them)|explain\s+(?:it\s+)?to\s+(?:him|her|them))"
    # only filler may follow: "thoughts on puka?" is a question of its own
    r"(?:\s+(?:on|about|for|with)\s+(?:this|that|it|him|her|them))?"
    r"(?:\s+(?:here|bot|omniwiz|pls|please|lol|bro))*\s*[?.!]*\s*$",
    re.I)
_REPLY_BLOCK_RE = re.compile(
    r"\[MESSAGE BEING REPLIED TO — from (?P<who>[^\]]*?) — user_id (?P<uid>\d+)\]\s*\n"
    r"\"(?P<parent>.*?)\"\s*\n\n\[[^\]\n]*message to you\]\s*\n(?P<own>.*)\Z", re.S)


# A question that names nothing: "what happened", "wtf is going on", "why".
# Its subject is whatever the asker was just looking at (2026-10-02:
# spockbones asked "what happened" right after "Fc stx 5" and "Fc wdc 5",
# and the bot answered with a Cornell story other members had posted).
_SUBJECTLESS_RE = re.compile(
    r"^\s*(?:wtf\s+|what\s+the\s+(?:hell|fuck)\s+)?"
    r"(?:what(?:'s|s| is)?\s+(?:just\s+)?(?:happened|happening|going\s+on)"
    r"|why(?:\s+(?:is|are|did)\s+(?:it|they|this|these|that))?\s*(?:up|down|dumping|ripping|moving)?"
    r"|what\s+happened\s+(?:here|there|today|just\s+now)"
    r"|happened|(?:is\s+)?going\s+on)\s*[?!.]*\s*$", re.I)
_CHART_CMD_RE = re.compile(r"^\s*fc\s+\$?([A-Za-z]{1,5})\b", re.I)


def is_subjectless(question: str) -> bool:
    """The asker's own words name no subject at all."""
    last = _last_line(question)
    return bool(_SUBJECTLESS_RE.match(last)) and not extract_tickers(last)


def recent_subject(messages: list[str], limit: int = 3) -> list[str]:
    """Tickers from the asker's own recent messages, newest first: a chart
    command ('Fc stx 5') or a ticker written in caps or as a cashtag."""
    out: list[str] = []
    for text in messages or []:
        m = _CHART_CMD_RE.match(text or "")
        found = [m.group(1).upper()] if m else extract_tickers(text or "", lowercase=False)
        for t in found:
            if t not in out:
                out.append(t)
        if len(out) >= limit:
            break
    return out[:limit]


def subject_note(tickers: list[str]) -> str:
    """The prompt block that names what a subjectless question is about."""
    cash = ", ".join(f"${t}" for t in tickers)
    return (f"SUBJECT FROM CONTEXT: the asker's question names nothing, and their own "
            f"last messages were about {cash}. Answer about {cash}, not about other "
            f"topics in the chat.")


def deferred_note(author: str) -> str:
    """The prompt block for a handed-over question."""
    return (f"HANDED-OVER QUESTION: the asker is passing on {author}'s question "
            f"(the message they replied to). Answer it about {author}: name "
            f"{author} and use {author}'s numbers. Do not say 'you' for "
            f"{author}'s team or record, and do not give the asker's own "
            f"figures as {author}'s.")


def deferred_question(question: str, bot_user_id: int | None = None) -> dict | None:
    """When the asker's whole message defers to the message they replied
    to, return {'question', 'author', 'user_id'} for that message. None
    otherwise, and never for a reply to the bot's own message."""
    m = _REPLY_BLOCK_RE.search(question or "")
    if not m:
        return None
    uid = int(m.group("uid"))
    if bot_user_id is not None and uid == int(bot_user_id):
        return None
    if not _DEFERRAL_RE.match(_last_line(question)):
        return None
    return {"question": m.group("parent").strip(), "author": m.group("who").strip(),
            "user_id": uid}

# A ledger question in the football channel means the league record, not
# the trade log, unless it names trading material.
_TRADING_LEDGER_RE = re.compile(
    r"\b(?:trades?|trade\s+log|book|holdings?|positions?|calls?|puts?|p&?l|pnl"
    r"|ported|portfolio|shares?|options?|tickers?)\b", re.I)


def in_fantasy_channel(channel_name: str | None, channel_id: int | None = None) -> bool:
    """The league channel, by its ID (a rename cannot break that), or any
    channel whose name says fantasy or football."""
    if channel_id:
        import channel_config
        if int(channel_id) == channel_config.FANTASY_CHANNEL_ID:
            return True
    return bool(_FANTASY_CHANNEL_RE.search(channel_name or ""))


_TOPIC_FROM_WORDS = object()


def _as_fantasy(r: "Route", q: str, reason: str, *,
                default_topic: str | None = "standings",
                asker_manager: str = "", topic=_TOPIC_FROM_WORDS,
                with_table: bool = False, with_players: bool = False,
                with_matchups: bool = False) -> "Route":
    """Set the fantasy shape and the prefetch its topic calls for.

    `default_topic=None` for the channel fallback: a question that landed
    here only because it was asked in the football channel is a weak
    signal, and player-news asks ("any injury news on CMC") have no
    league topic at all. Injecting standings there would label an
    irrelevant payload authoritative.

    topic='roster' is never prefetched: it needs a manager the router
    cannot resolve, and prefetching injected 'could not match a manager'
    as the authoritative block.

    `topic` given: the structured reading named the fact asked for and the
    wording is not consulted (apply_league_reading). `with_table` adds the
    league table beside a manager's week, `with_players` the projections
    of the players the words name, wherever they are rostered, and
    `with_matchups` every game of the week (a question about another
    manager's game: the asker's own week does not hold it)."""
    from_words = topic is _TOPIC_FROM_WORDS
    if from_words:
        topic = fantasy_topic(q, default=default_topic)
    r.shape, r.reason = FANTASY, f"{reason} -> topic {topic or 'none'}"
    if topic == "strength":
        # Every roster against every other. The asker's own week is not
        # part of it, and with it in front the answer led with the asker.
        # `member` only marks whose row is always shown.
        r.prefetch = [(T_FANTASY, {"topic": "strength", **({"member": asker_manager} if asker_manager else {})})]
        return r
    if topic == "trade":
        # The players are read from the asker's words by the tool, which
        # knows the rosters. `member` puts the asker's side first.
        r.prefetch = [(T_FANTASY, {"topic": "trade", "players": q,
                                   **({"member": asker_manager} if asker_manager else {})})]
        return r
    prefetch: list[tuple[str, dict]] = []
    # A manager asking anything about the league gets their whole week
    # first (roster with projections and slots, this week's opponent,
    # record, standings). The model analyses from that instead of
    # guessing which slice to ask for (2026-09-03, owner). Draft,
    # transactions, trending and league settings are not in it, so
    # those topics still ride alongside.
    table_args: dict = {"topic": "table"}
    wk = _TABLE_WEEK_RE.search(q or "")
    if wk and 1 <= int(wk.group(1)) <= 18:
        table_args["week"] = int(wk.group(1))
    if asker_manager:
        prefetch.append((T_FANTASY, {"topic": "situation", "member": asker_manager}))
        if topic in ("draft", "transactions", "trending", "league"):
            prefetch.append((T_FANTASY, {"topic": topic}))
        elif topic == "table" or with_table:
            # a manager asking about the league gets the table as well
            prefetch.append((T_FANTASY, {**table_args, "member": asker_manager}))
    else:
        args: dict = table_args if topic == "table" else {"topic": topic}
        if topic and (topic != "roster"):
            prefetch.append((T_FANTASY, args))
        if with_table and topic != "table":
            prefetch.append((T_FANTASY, table_args))
    # A start/sit question names players: their projections, wherever they
    # are rostered (2026-10-11 audit: Wilson vs Odunze for another manager
    # was answered from memory, since only the asker's own week was fetched).
    # Which team has the lowest or highest score this week is a ranking of
    # every team: all the week's games, whoever asks (2026-12-09, the
    # answer of 12-08 that named one team and left the asker's lower one out).
    from discord_bot import league_lines as _league_lines
    if _league_lines.week_rank_wanted(q):
        prefetch = [(t, a) for t, a in prefetch if not (t == T_FANTASY and a.get("topic") == "matchups")]
        prefetch.append((T_FANTASY, {"topic": "matchups", **({"member": asker_manager} if asker_manager else {})}))
    if with_matchups and not any(t == T_FANTASY and a.get("topic") == "matchups" for t, a in prefetch):
        prefetch.append((T_FANTASY, {"topic": "matchups"}))
    if ((_START_SIT_RE.search(q) if from_words else with_players)
            and not any(t == T_FANTASY and a.get("topic") == "projections" for t, a in prefetch)):
        prefetch.append((T_FANTASY, {"topic": "projections", "players": q}))
    r.prefetch = prefetch
    return r


_START_SIT_RE = re.compile(
    # "start" as a lineup word, not "when does the game start"
    r"\b(?:start(?!s?\s*(?:at|time)\b)(?<!game\sstart)(?<!kick\sstart)|sit"
    r"|better\s+(?:pick|play|start|option|flex)|instead\s+of|flex"
    r"|swap|who\s+should\s+(?:i|he|she|they)\s+(?:start|play))\b", re.I)


def fantasy_topic(question: str, *, default: str | None = "standings") -> str | None:
    """The Sleeper topic that answers this question. `default` is the
    fallback when no topic word appears, not the answer for everything."""
    for topic, rx in _TOPIC_RES:
        if rx.search(question or ""):
            # "who has the best team this week" is about one week's lineups
            # and projections, not a roster's season
            if topic == "strength" and _ONE_WEEK_RE.search(question or ""):
                continue
            return topic
    return default
_STAT_RE = re.compile(
    r"\b(?:how\s+(?:has|does|did)\s+the\s+market\s+(?:do|perform|trade)|market\s+(?:performed?|history|historically)"
    r"|historically|on\s+average|average\s+(?:return|move|gain|loss)|last\s+time\s+(?:both|that|the|\S+\s+and)"
    r"|(?:seasonal|seasonality)|(?:september|october|december|january)\s+(?:effect|returns?|performance)"
    r"|(?:how\s+often|what\s+percent(?:age)?\s+of)\b)", re.I)
# A question about why something moved or what happened to it. The subject
# may be two or three names ("why are CRWD and ZS down" matched nothing
# until 2026-11-21, when the subject had to be one token).
_CAUSE = (
    r"why\s+(?:is|are|did|was|were|has|have)\s+\S+(?:(?:\s*,\s*|\s+(?:and|&|or)\s+)\S+){0,3}\s+"
    r"(?:both\s+)?(?:been\s+)?(?:trading\s+)?(?:up|down|ripping|dumping|green|red|off|tanking|mooning|falling|rising|moving"
    r"|dropping|dropped|crashing|bleeding|sliding|sinking|plunging|selling\s+off|pumping|surging|jumping|soaring|rallying|spiking"
    # base forms after "did" and "going up/down" ("why did googl dump",
    # "why is MRNA going down", 2026-10-26 audit A20)
    r"|dump|tank|drop|crash|rip|pump|moon|fall|sell\s+off|go\s+(?:up|down)|going\s+(?:up|down))"
    r"|(?:news|what(?:'s|s|\s+is))\s+(?:driving|behind|moving)\s+\$?[A-Za-z]{1,5}\b"
    r"|what\s+(?:just\s+)?happened\s+(?:to|with)\b"
    r"|explain\s+\S+\s+(?:death|dump|rip|crash|move|drop|pop)|what(?:'s| is)\s+(?:going\s+on|the\s+news)\s+with")
_CAUSE_RE = re.compile(r"\b(?:" + _CAUSE + r")\b", re.I)
# The same question also asking for something a cause does not answer: the
# desks, the odds, a trade, the report date. It keeps the full rundown.
_CAUSE_MORE_RE = re.compile(
    r"\b(?:analysts?|desks?|banks?|street|price\s+targets?|targets?|ratings?|upgrad\w*|downgrad\w*"
    r"|odds|probability|chances?|should\s+i|worth\s+buying|calls?|puts?|options?|strikes?"
    r"|when\s+(?:do|does|is|are|will)|earnings\s+date|next\s+(?:earnings|report|print)|outlook|guidance)\b", re.I)
# A move further back than the news search reaches (its window is a week):
# "what happened to GM in August where the share price went from 72$ to 92$".
_CAUSE_PAST_RE = re.compile(
    r"\b(?:(?:in|during|since|back\s+in|last|early|late|mid)\s+(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may"
    r"|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
    r"|(?:19|20)\d\d|last\s+(?:month|quarter|year)|\d+\s+(?:weeks?|months?|years?)\s+ago"
    r"|(?:in|during)\s+q[1-4]|this\s+(?:month|quarter|year)|ytd)\b", re.I)


# The market as a whole, asked about now: why it is moving, what it is
# doing, a summary of the session.
_MARKET_NAME = (r"(?:(?:the\s+)?(?:stock\s+)?markets?|stocks|equities|indices|indexes|(?:the\s+)?tape"
                r"|s&p(?:\s*500)?|nasdaq|the\s+dow)")
_MARKET_TODAY_RE = re.compile(
    r"\b(?:why|what(?:'s|s|\s+is)?\s+(?:happening|going\s+on)|how(?:'s|s|\s+is|\s+are))\b.{0,30}?\b"
    + _MARKET_NAME + r"\b"
    r"|\b" + _MARKET_NAME + r"\b.{0,30}?\b(?:today|so\s+far|right\s+now|rn|this\s+(?:morning|afternoon)"
    r"|dying|bleeding|tanking|dumping|ripping|selling\s+off|crashing)\b"
    r"|\b(?:summary|recap|tldr|tl;dr|rundown)\b.{0,30}?\b" + _MARKET_NAME + r"\b", re.I)
# Not this: another quantity, the market's hours, a forecast, history.
_MARKET_OTHER_RE = re.compile(
    r"\b(?:volume|breadth|gamma|gex|flows?|positioning|valuation|multiple|market\s+cap|mcap|hours?"
    r"|opens?|opened|closed?|closes|holiday|schedule|over\s+there|will|gonna|going\s+to|tomorrow|next"
    r"|before|after|should|predict\w*|bubble|top|bottom|korea\w*|japan\w*|china|chinese|europe\w*"
    r"|historical\w*|average|usually|typically"
    # a view asked for is the model's to give ("what do you think of the market today")
    r"|think|thoughts?|opinion|view|take|feel|bullish|bearish|outlook)\b", re.I)
MARKET_SYMBOLS = ["SPX", "NDX", "VIX"]
# "airline stocks", "chip names": one part of the market, not the market.
# "why are airline stocks ripping this morning?" was answered with the three
# index closes and "the news lines give no reason for it" (2026-12-11).
_SECTOR_OF_RE = re.compile(r"\b([a-z][a-z&.\-]{1,14})\s+(?:stocks|equities|names)\b", re.I)
_NOT_A_SECTOR = frozenset(
    "the us american all why are is do does did will have has r y how were was when most my our these those "
    "global and but so of what which reason today now even just still like if that because cause yall guys "
    "bro lol".split())


def names_sector(asked: str) -> bool:
    """A word in front of "stocks" that picks out a part of the market."""
    return any(w.lower() not in _NOT_A_SECTOR for w in _SECTOR_OF_RE.findall(asked or ""))


def asks_market(asked: str) -> bool:
    """The asker's words ask what the US market is doing now or why."""
    q = asked or ""
    return (bool(_MARKET_TODAY_RE.search(q)) and not _MARKET_OTHER_RE.search(q)
            and not _CAUSE_MORE_RE.search(q) and not _CAUSE_PAST_RE.search(q) and not _STAT_RE.search(q)
            and not names_sector(q))


def market_prefetch() -> list:
    """The index quotes and the code-run search for what moved the market."""
    return [(T_PRICE, {"symbols": [price_symbol(s) for s in MARKET_SYMBOLS]}),
            (T_NEWS, {"symbol": MARKET_SYMBOLS[0], "market": True})]


# Words in the asker's own message that put a news question in a market:
# a coin, the market, a fund, a rate. "how does this affect fartcoin" under
# a post about strikes on Iran (2026-11-30) named a coin no feed lists.
_MARKETISH_RE = re.compile(
    # not "market cap": a company's size is no question about the market
    r"coin\b|\b(?:crypto|tokens?|bitcoin|btc|eth|ether|solana|sol|alts?|memecoins?|markets?(?!\s*caps?\b)|stocks?"
    r"|equities|risk|futures|spy|qqq|spx|ndx|nasdaq|s&p|dow|indices|indexes|vix|portfolio|calls?|puts?|bonds?"
    r"|yields?|treasur\w*|oil|crude|gold|dollar|dxy)\b", re.I)
# the quotes that already say where the broad market is
_BROAD_PRICED = {"^GSPC", "^NDX", "SPY", "QQQ", "^IXIC", "SPX", "NDX"}


def with_market_quotes(r: Route, question: str) -> Route:
    """A news question about a coin, a fund, an index or the market, with no
    stock in it, also fetches the S&P 500, Nasdaq-100 and VIX quotes, so a
    sentence on which way the market is moving has the market's own quote
    to be checked against (discord_bot/market_direction.py, 2026-12-01).
    A question about a stock has the stock's news, and one about something
    outside markets (an election) gets nothing."""
    if r.shape != NEWS_EVENT or r.reason in ("a fund's holdings",) or any(is_stock(t) for t in r.tickers):
        return r
    priced = {str(s).upper() for t, a in r.prefetch if t == T_PRICE for s in (a or {}).get("symbols") or []}
    if priced & _BROAD_PRICED:
        return r
    if not r.tickers and not _MARKETISH_RE.search(asker_text(question)):
        return r
    # `market_context`: bot.py posts these quotes as one line above the answer
    r.prefetch.append((T_PRICE, {"symbols": [price_symbol(s) for s in MARKET_SYMBOLS], "market_context": True}))
    return r


def with_reaction_quotes(r: Route) -> Route:
    """A question about an economic print the system posted today also
    fetches the index quotes: the market's reaction is then the feed's line,
    posted by code, and not a move read out of an article (2026-12-10: a
    harness answer gave "SPX -1.8%" on a day the index closed 2.9% lower).
    bot.py decides the print is today's and the session has opened
    (discord_bot/dated_facts.reaction_due), and posts the line only for a
    session that is open or closed today."""
    if r.shape != ECON_CALENDAR or any(t == T_PRICE for t, _ in r.prefetch):
        return r
    r.prefetch.append((T_PRICE, {"symbols": [price_symbol(s) for s in MARKET_SYMBOLS],
                                 "market_context": True, "today_only": True}))
    return r


# Read only once the turn is already a news question with a quote fetched
# (bot.py asks this after the route is set): any "why ..." and any plain
# request for the news is then a cause question, whatever its move word.
# "why is aaoi dead", "why unh dumped ?", "sls news", "any news on elmt"
# reached the news shape through the reader and got the five-arrow
# rundown (2026-11-22 harness). Not part of _NEWS_RE: "why is BK so bad
# at trading" must not route as news on this alone.
_CAUSE_LOOSE_RE = re.compile(
    # not "why would / should / does ...": that asks for an explanation, and
    # a news line is not one
    r"^\s*(?:and\s+|so\s+|but\s+|ok\s+)?why\b(?!\s+(?:would|should|could|can|do|does|don'?t|doesn'?t|wouldn'?t)\b)"
    r"|\b(?:any|what|whats|what's|latest|the)\s+news\b|\bnews\s+(?:on|for|from|about|regarding)\b"
    r"|^\s*\$?[A-Za-z]{1,5}\s+news\s*\??\s*$", re.I)


def asks_cause(asked: str) -> bool:
    """The asker's words ask why something moved or what happened to it
    in the last days, and nothing more (discord_bot/move_cause.py)."""
    q = asked or ""
    return (bool(_CAUSE_RE.search(q) or _CAUSE_LOOSE_RE.search(q))
            and not _CAUSE_MORE_RE.search(q) and not _CAUSE_PAST_RE.search(q))


_NEWS_RE = re.compile(
    r"\b(?:" + _CAUSE +
    r"|headlines?|odds\s+\S+\s+(?:beats?|misses?)|(?:beat|miss)\s+odds"
    # Figures a reader expects sourced, not recalled (2026-09-03 ask
    # log: a Kalshi/Polymarket probability and an NVDA shares-outstanding
    # count were answered from memory with no tool and no search after
    # the intent classifier called them banter). Web on, FACT register.
    r"|(?:probability|odds|chances?)\s+(?:of|that|on|according)|according\s+to\s+(?:kalshi|polymarket|the\s+\w+)"
    r"|shares\s+outstanding|market\s+cap(?:italization)?\b|(?:shares?\s+|free\s+)float\b|float\s+(?:of|for)\s+\$?[A-Za-z]{1,5}\b"
    r"|why\s+didn'?t\s+you\s+(?:tell|mention|flag|say)|(?:was|is)\s+there\s+(?:a|an)\s+\w+\s+(?:event|meeting|call|print)\s+today"
    # Elections and votes are news (2026-10-10 audit: "How many votes did
    # Hitler Mussolini win by today in Peru" went to banter with no search
    # and was answered "zero"; he had won a mayoral race by 25 votes).
    r"|how\s+many\s+votes|votes?\s+did\s+\S+|who\s+(?:won|wins|is\s+winning)\s+(?:the\s+)?"
    r"(?:election|race|vote|primary|runoff|referendum|mayor\w*|governor\w*|senate|house\s+seat)"
    r"|(?:election|runoff|primary|referendum)\s+results?"
    r")\b", re.I)
# One field of a company's numbers (2026-10-18 audit A20).
# Word-bounded in itself: price_block and stock_body search it bare, and "is
# Wingstop more of a McDonald's type stock" was read as asking for a P/E
# ("ty-pe"), so a valuation line was posted (2026-12-14, audit run 18 A1).
_VALUATION = (r"\b(?:(?:forward\s+)?p\s*/\s*e\b|(?:forward\s+)?pe(?:\s+ratio)?\b"
              r"|price[\s-]+to[\s-]+(?:sales|earnings)"
              r"|p\s*/\s*s\b|valuation|earnings\s+multiple|(?:what|which)\s+multiple)")
_SNAPSHOT_FIELD_RE = re.compile(
    r"\b(?:shares\s+outstanding|share\s+count|(?:shares?\s+|free\s+)?float\b|market\s+cap(?:italization)?|mcap|mkt\s+cap"
    r"|short\s+interest|how\s+many\s+shares|fundamentals?"
    # the snapshot's trailing four quarters: this question got the stock
    # rundown with no cash flow in it (2026-11-02, "AAPL free cash flow and
    # operating cash flow, trailing 12 months")
    r"|(?:free\s+|operating\s+)?cash\s*flows?|fcf|capex|capital\s+(?:spending|expenditures?)"
    # Yahoo's analyst targets, in the snapshot since 2026-12-09
    r"|price\s+targets?|target\s+price|analysts?\s+targets?"
    # valuation, computed in the snapshot (2026-10-26 audit A12)
    r"|" + _VALUATION + r")", re.I)
# A fund's positions (2026-10-18 audit A10). The fund word may sit in the
# message replied to ("Private fund status: VARA ...").
_HOLDINGS_RE = re.compile(
    r"\b(?:positions?|holdings?|13-?f|portfolio|stakes?|what\s+(?:does|do|is|are)\s+\S+\s+(?:hold|holding|own|owning))\b",
    re.I)
_FUND_WORD_RE = re.compile(
    r"\b(?:fund|funds|hedge|capital\s+management|asset\s+management|advisors|partners|13-?f|family\s+office)\b",
    re.I)
# Market-wide volume (2026-10-18 audit A15).
_VOLUME_RE = re.compile(
    r"\bvolume\b[^?\n]{0,40}\b(?:stocks?|market|today|so\s+far|spy|qqq|tape)\b"
    r"|\b(?:stocks?|market|today'?s?|tape)\b[^?\n]{0,30}\bvolume\b", re.I)


def _parent_text(question: str) -> str:
    m = _REPLY_BLOCK_RE.search(question or "")
    return m.group("parent") if m else ""


_MENTION_ONLY_RE = re.compile(r"^\s*(?:(?:<@!?\d+>|@[\w.]+(?:\s+\([\w.]+\))?)[\s,]*)+[?!.]*\s*$")


def mention_only(question: str) -> str:
    """The tagged name when the asker's whole message is an @-mention under
    a reply, else "". 2026-10-18 audit A19: bulch tagged abe under the bot's
    ASML answer and got an NBIS analysis built from abe's quoted messages."""
    if "[MESSAGE BEING REPLIED TO" not in (question or ""):
        return ""
    own = _last_line(question)
    if not _MENTION_ONLY_RE.match(own):
        return ""
    m = re.search(r"@([\w.]+)", own)
    return m.group(1) if m else "them"


def mention_only_note(name: str) -> str:
    return (f"TAGGED UNDER A MESSAGE: the asker's whole message is a tag of {name} under the "
            f"message they replied to. Answer that message for {name}: restate its point for "
            f"them in a line or two. Do not answer anything in the quoted recent messages.")


# A correction that states an event is checked, not argued from memory
# (2026-10-10 audit: "Wrong. Hitler Mussolini won." got a second joke). A
# correction about the asker ("nope you lost") or a named room member
# ("nope abe lost that trade", see classify's names_member) is banter.
_CORRECTION_RE = re.compile(
    r"^(?:wrong|false|incorrect|nope|not\s+true|that'?s\s+(?:wrong|false|not\s+true)|fake(?:\s+news)?)\b"
    r"(?![\s.,!]{0,4}(?:you|u|i|we|ur|your|my)\b)"
    r"[^\n]{0,80}\b(?:won|wins|lost|elected|died|passed\s+away|resigned|signed|announced|happened"
    r"|released|reported|confirmed)\b", re.I)
# The room's own book, aggregated (2026-09-04): "what's everyone piled
# into". Must be tested BEFORE the chat shape, whose `what's the room`
# alternative otherwise claims it and searches chat text for ticker
# mentions instead of counting logged positions.
# "What is the room in" asked about now reads the last 3 days of entries, not
# 14 (2026-10-07: "heading into tomorrow" was answered from two weeks).
_NOW_WINDOW_RE = re.compile(
    r"\b(?:right\s+now|today|tonight|tomorrow|tmrw|this\s+week|currently|rn|heading\s+into)\b")
# Every open position in the room, not only the crowded ones: "what open
# positions does the chat have rn" listed two callers' books from raw SQL
# and left out the members (2026-10-26 audit A23).
_ROOM_LIST_RE = re.compile(
    r"(?:open\s+)?positions?\s+(?:does|do|did)\s+(?:the\s+)?(?:chat|room|everyone|we|y'?all)"
    r"\s+(?:have|hold|got)|(?:chat|room)(?:'s)?\s+open\s+positions"
    r"|what(?:'s|s|\s+is)\s+everyone\s+(?:holding|in)\b", re.I)
_CROWD_RE = re.compile(
    r"\b(?:piled\s+into|crowded\s+(?:position|trade|name|into)|most\s+crowded"
    # Subject then a position verb. Bare "we ... in" is excluded: "are we
    # in a recession" is a macro question, not the room's book. "we all
    # in" and "same trade/boat" still qualify.
    r"|(?:everyone|everybody|most\s+(?:people|of\s+the\s+room|of\s+us)|the\s+(?:whole\s+)?room|we\s+all)\s+"
    r"(?:all\s+)?(?:in|holding|long|short|positioned\s+in|piled\s+in(?:to)?|loaded\s+(?:in|up\s+on))\b"
    r"|same\s+(?:trade|play|position|boat)|room(?:'s)?\s+(?:book|positioning|positions|exposure)"
    r"|what(?:'s| is)\s+the\s+room\s+(?:in|holding|long|short)"
    # "who's in NVDA", never "who is in the top 5" (2026-11-30, a fantasy
    # standings question answered with the room's open positions)
    r"|who(?:'s| is|s)\s+(?:all\s+)?in\s+"
    r"(?!(?:the|a|an|my|our|your|his|her|their|this|that|these|those|it|first|last|top|1st)\b)"
    r"\$?[A-Za-z]{1,5}\b)", re.I)
# Why the ROOM holds a view (2026-10-02: "why they all bullish cbrs" and
# "I'm asking why r people in. Chat bullish" were answered from web news,
# with an invented "heavy retail flow" line; the answer was in the room's
# own positions and messages).
# "people" and "everyone" alone are market participants ("why are people
# buying gold"); only a room marker makes them the room.
_ROOM_WHO = (r"(?:y'?all|yall|the\s+room|(?:the\s+)?chat|they\s+all|u\s+guys|you\s+guys"
             r"|(?:people|everyone|everybody|ppl)\s+(?:in\s+(?:here|chat|the\s+room)|here)"
             r"|(?:people|ppl)\s+in\b(?=.*\bchat\b))")
_ROOM_OPINION_RE = re.compile(
    rf"\bwhy\s+(?:are|r|is|do|does)?\s*{_ROOM_WHO}"
    rf"|\b{_ROOM_WHO}\s+(?:so\s+|all\s+)?(?:bullish|bearish|buying|loading|piling)\b", re.I)
_TOKEN_RE = re.compile(
    r"\b(?:tokens?|coins?|memecoins?|shitcoins?|altcoins?|wallets?|airdrops?|on-?chain"
    r"|pump\.?fun|contract\s+address)\b", re.I)
_EVENT_WORD = (r"(?:unlocks?|lock-?ups?|lockup\s+expir\w*|earnings|prints?|reports?|splits?|ipo"
               r"|fomc|fed\s+(?:meetings?|decisions?|days?)|cpi(?:\s+prints?)?|dividends?|offerings?)")
# "which beats sold off": a question over several prints. "NVDA beat and
# still dropped, why" is about today's move and stays a news question.
_BEAT_MOVE = (r"\b(?:which|what)\b[^?.\n]{0,20}?\b(?:beats|misses)\b[^?.\n]{0,25}?\b(?:sold\s+off|sell\s+off"
              r"|dumped|dropped|fell|tanked|ripped|rallied|popped|went\s+(?:up|down))\b")
_EVENT_RETURN_RE = re.compile(
    r"\b(?:returns?|performance|perform(?:ed)?|moves?|reactions?)\b[^?.\n]{0,40}?\b(?:after|following|post)\b"
    r"[^?.\n]{0,40}?\b" + _EVENT_WORD + r"\b"
    r"|\bhow\s+(?:did|does)\s+\S+\s+(?:do|trade|move|perform)\s+after\s+(?:the\s+)?(?:last\s+)?(?:few\s+)?"
    + _EVENT_WORD + r"\b"
    # "how has rddt performed last 3 earnings", and "which earnings beats
    # sold off?" under that answer (2026-10-30 audit A9)
    r"|\b(?:perform(?:ed|ance)?|done|traded|reacted|moved)\b[^?.\n]{0,30}?\b(?:last|past|previous|recent)\s+"
    r"(?:\d{1,2}\s+|few\s+|couple\s+(?:of\s+)?|several\s+)?" + _EVENT_WORD + r"\b"
    r"|" + _BEAT_MOVE, re.I)
_TOKEN_WORD = r"(?:token|coin|memecoin|shitcoin|altcoin)"
_EVENT_COUNT_RE = re.compile(r"\blast\s+(\d{1,2}|few|couple|several)\b", re.I)


def event_args(q: str, symbol: str) -> dict:
    """The event-returns prefetch's arguments: the event as the asker named
    it and how many of them ("last few" is four)."""
    m = re.search(r"\b" + _EVENT_WORD + r"\b", q, re.I)
    if not m and re.search(_BEAT_MOVE, q, re.I):
        return {"symbol": symbol, "event": "earnings", "count": 6}
    c = _EVENT_COUNT_RE.search(q)
    word = (c.group(1).lower() if c else "")
    count = int(word) if word.isdigit() else {"couple": 2, "few": 4, "several": 5}.get(word, 6)
    return {"symbol": symbol, "event": m.group(0).lower() if m else "events", "count": count}


def _token_tickers(q: str, tickers: list[str], parent: str) -> list[str]:
    """Tickers the asker means as a coin: the token word sits next to the
    ticker ("$tree token", "the TREE coin"), or the replied-to message is
    about a token and the asker wrote the ticker as a cashtag. A token word
    elsewhere ("should I buy NVDA or coins") prices nothing as a coin."""
    out = [t for t in tickers
           if re.search(r"(?<![A-Za-z])\$?" + re.escape(t) + r"\s+" + _TOKEN_WORD + r"s?\b"
                        r"|\b" + _TOKEN_WORD + r"s?\s+\$?" + re.escape(t) + r"\b", q, re.I)]
    if not out and _TOKEN_RE.search(parent or ""):
        out = [t for t in tickers if re.search(r"\$" + re.escape(t) + r"\b", q, re.I)]
    return out[:5]


_SINGLE_TICKER_OPINION_RE = re.compile(r"\b(?:thoughts?\s+on|bullish|bearish|buy|sell|long|short)\b", re.I)
# A view on a named stock. "how is X looking" stays a price question
# (_PRICE_RE), so only the "how does X look" form is here.
_OPINION_RE = re.compile(
    r"\b(?:what\s+do\s+(?:you|u|ya)\s+think\s+(?:of|about|on)|thoughts?\s+on"
    r"|how\s+(?:do|does)\s+(?:we|you|u|ya|yall|y'all|everyone|the\s+room)\s+feel\s+(?:about|on)"
    r"|(?:your|ur)\s+(?:take|read|view|opinion)\s+on|opinion\s+on|(?:bullish|bearish)\s+on"
    r"|how\s+(?:does|do)\s+\S+\s+look(?:ing)?\b|should\s+i\s+(?:buy|sell|hold|short|long|add|trim)"
    r"|worth\s+(?:buying|a\s+buy|holding|a\s+look)|(?:into|going\s+into|ahead\s+of)\s+(?:the\s+)?(?:print|earnings|er|report)"
    # "is hood a good short here" (2026-10-10 audit: no research or
    # outline ran, and the answer invented a "$106 support floor")
    r"|is\s+\$?[A-Za-z.]{1,6}\s+(?:a\s+)?(?:good\s+|great\s+|solid\s+|decent\s+|smart\s+)?(?:buy|sell|short|long|hold)"
    r"|(?:good|bad|decent)\s+(?:short|long|buy|entry|spot)\s+(?:here|now|at|rn)"
    r"|how\s+(?:do|does|will)\s+\S+\s+(?:do|hold\s+up|fare|trade)\s+(?:into|on|after)\s+earnings)\b", re.I)


def _trailing_view(q: str, tickers: list[str]) -> str | None:
    """The ticker that directly precedes a closing view word ("MU
    thoughts?", "$MU bull or bear?"), or None. Tied to the ticker so a
    price question that happens to end in "thoughts?" is not claimed."""
    for t in tickers:
        if re.search(r"(?<![A-Za-z])\$?" + re.escape(t) + r"\s+" + _TRAILING_VIEW, q, re.I):
            return t
    return None


# Funds and indices have no business line, float or bank coverage.
_NOT_STOCKS = {"SPY", "QQQ", "IWM", "DIA", "TLT", "GLD", "SLV", "USO", "UVXY", "VXX", "SQQQ",
               "TQQQ", "SOXL", "SOXS", "SMH", "SOXX", "XLE", "XLF", "XLK", "ARKK", "IBIT", "HYG",
               "EEM", "FXI", "KRE", "GDX", "VOO", "VTI"}
_BARE_TICKER_Q_RE = re.compile(r"^\s*\$?[A-Za-z]{1,5}\s*[?!.]*\s*$")
_RESULT_Q_RE = re.compile(
    r"\b(?:beat|beats|miss|missed|did|results?|reported|guid(?:e|ance)|numbers|how\s+(?:did|was|were)"
    r"|what\s+(?:was|were))\b", re.I)


def is_stock(sym: str) -> bool:
    s = (sym or "").upper()
    return bool(s) and s not in _CRYPTO and s not in INDEX_SYMBOLS and s not in _NOT_STOCKS


MAX_CAUSE_SYMBOLS = 3        # news searches run in code for one "why did they move" question
MAX_EARNINGS_SYMBOLS = 5     # companies in one "when do they report" question


def _stock_prefetch(sym: str, *, research: bool = True, news: bool | None = None,
                    news_days: int = 0) -> list:
    """Bank research, recent news and the snapshot for a single stock;
    nothing for a fund, an index or a coin. News follows research unless
    set: a price read does not need it, a view or a print does.
    `news_days` widens the news search past the last week."""
    if not is_stock(sym):
        return []
    want_news = research if news is None else news
    out = []
    if research:
        out.append((T_RESEARCH, {"symbol": sym, "days": 14}))
    if want_news:
        out.append((T_NEWS, {"symbol": sym, **({"days": news_days} if news_days else {})}))
    out.append((T_SNAPSHOT, {"symbol": sym}))
    # A price or date lookup does not wait on a cold primer build; it
    # starts one for the next question.
    out.append((T_PRIMER, {"symbol": sym, "wait": bool(research)}))
    return out


_VERBATIM_BLOCK_RE = re.compile(
    r"\[VERBATIM RECENT MESSAGES[^\]]*\]\s*\n(?:[ \t]+.*(?:\n|$))*\s*")


def _last_line(question: str) -> str:
    """The actual ask: after any reply/verbatim context blocks. A quoted
    member block can sit between '[X's message to you]' and the asker's
    words (2026-10-04, 'Weigh in on this.'), so it is stripped here too:
    routing must read the asker, not the people quoted to them.

    Curly quotes become straight ones: phones send "Abe’s" and "I’m", and
    every pattern here is written with "'" (2026-10-06/07: "Abe’s record"
    missed the ledger, "I’m doing well" missed the football channel)."""
    q = (question or "").strip()
    m = re.search(r"\[[^\]]*message to you\]\s*\n(.*)$", q, re.S)
    if m:
        return _straight(_VERBATIM_BLOCK_RE.sub("", m.group(1)).strip())
    if q.startswith("["):
        q = re.sub(r"^\[.*?\]\s*\n?", "", q, flags=re.S).strip()
        if "\n\n" in q:
            q = q.split("\n\n")[-1].strip()
    return _straight(q)


# "What % of the S&P is tech" (owner, 2026-10-10: answering the official
# Information Technology sector alone was called a terrible answer, since
# the room counts Alphabet, Meta and Amazon as tech).
_INDEX_RE = r"(?:s\s*&\s*p(?:\s*500)?|sp\s*500|spx|spy|the\s+index)"
_SHARE_WORD = r"(?:%|\b(?:percent(?:age)?|share|weight(?:ing)?|how\s+much|portion|chunk)\b)"
_TECH_WORD = r"\btech(?:nology|s)?\b"   # not "technically"
_TECH_SHARE_RE = re.compile(
    rf"{_SHARE_WORD}[^?\n]{{0,30}}(?<!my\s)\b{_INDEX_RE}\b[^?\n]{{0,25}}{_TECH_WORD}"
    rf"|{_TECH_WORD}[^?\n]{{0,20}}{_SHARE_WORD}[^?\n]{{0,20}}(?<!my\s)\b{_INDEX_RE}\b", re.I)


def is_tech_share_question(question: str) -> bool:
    return bool(_TECH_SHARE_RE.search(asker_text(question)))


# "What would the S&P gain for the year be if you removed the top 10"
# (2026-10-11 audit: answered with an equal-weight range, no number).
_EX_TOP_RE = re.compile(
    rf"\b(?:without|excluding|ex|exclude|remove[ds]?|removing|minus|strip(?:ping)?\s+out|take\s+out)"
    rf"\s+(?:the\s+)?(?:top|biggest|largest)\s+(?:10|ten)\b[^?\n]{{0,60}}\b{_INDEX_RE}\b"
    rf"|\b{_INDEX_RE}\b[^?\n]{{0,60}}\b(?:without|excluding|ex|minus|remove[ds]?|removing)"
    rf"\s+(?:the\s+)?(?:top|biggest|largest)\s+(?:10|ten)\b", re.I)


def is_ex_top_question(question: str) -> bool:
    return bool(_EX_TOP_RE.search(asker_text(question)))


def ex_top_note(question: str, data: dict | None = None) -> str:
    """The note for a "the S&P without its top 10" question, or ''."""
    if not is_ex_top_question(question):
        return ""
    if not data:
        return ("S&P 500 WITHOUT ITS TOP 10: the computed figures are unavailable "
                "right now. Say so; do not give an equal-weight index or any range "
                "as the answer.")
    names = ", ".join(f"{h['symbol']} {h['ytd_pct']:+}%" for h in data["top_holdings"])
    return (
        f"S&P 500 WITHOUT ITS TOP 10, computed from SPY's holdings and Yahoo prices "
        f"through {data['as_of']}. Authoritative: quote these, do not search. SPY "
        f"year to date: {data['spx_ytd_pct']:+}%. Its ten largest holdings "
        f"(Alphabet's two share classes count as two) added "
        f"{data['top_contribution_pts']} points of that: {names}. The other "
        f"holdings together: {data['ex_top_ytd_pct']:+}% year to date. Lead with "
        f"that number, then the contribution, and say it is an estimate that "
        f"backs out each name's start-of-year weight and ignores index changes "
        f"during the year.")


def tech_share_note(question: str, data: dict | None = None) -> str:
    """The note for a "how much of the S&P is tech" question, or ''.
    `data` is report.index_weights.tech_share(): the figures computed in
    code, which the answer quotes. Without it the answer searches."""
    if not is_tech_share_question(question):
        return ""
    if data:
        adds = data["adds"]
        parts = " + ".join(f"{n} {v}%" for n, v in adds.items())
        return (
            "TECH SHARE OF THE S&P 500, computed from SPY's latest holdings "
            "(Yahoo). Authoritative: quote these figures, do not search for "
            f"others. Broad tech: {data['broad']}% = tech sector "
            f"{data['tech']}% + {parts} (Alphabet is both share classes). "
            f"The tech sector alone: {data['tech']}%. Give the broad figure "
            "first with the companies added, then the sector alone, and say "
            "Alphabet and Meta are filed under communication services and "
            "Amazon under consumer discretionary. Name SPY's latest "
            "reported holdings as the source and give no date: Yahoo does "
            "not say which day they are from.")
    return (
        "TECH SHARE OF THE S&P 500: give two figures, each from a search and "
        "dated. First the broad tech share: the Information Technology "
        "sector's weight plus Alphabet (both share classes), Meta and Amazon, "
        "each with its own weight, written as the sum so it adds up "
        "(together the three are roughly 10 to 13 points), and saying the official sector scheme "
        "files them under Communication Services and Consumer Discretionary. "
        "Then the Information Technology sector's weight on its own.")


def asker_text(question: str) -> str:
    """The asker's own typed words, without the reply parent or the quoted
    member blocks. Every check that decides something from "what the asker
    said" reads this (2026-10-10 audit: the slur-count shortcut scored a
    quoted block of another member's messages, which held "how many
    times" and a slur, and answered BK's "thoughts?" with a slur tally)."""
    return _last_line(question)


_CURLY = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"'})


def _straight(q: str) -> str:
    return q.translate(_CURLY)


# A stock question that asks for a fact: it opens with a question word and
# asks no view. "will" and "can" open predictions ("will MU rip"), and "do
# you think" is a view.
_FACT_OPEN_RE = re.compile(
    r"^\s*(?:what|what'?s|whats|when|when'?s|where|which|who|how\s+(?:much|many|big|long|often|has|have"
    r"|did|does|is|are|was)|is|are|does|did|has|have|was|were)\b", re.I)
_VIEW_ASK_RE = re.compile(r"\b(?:you|u|ya)\s+think\b|\bshould\s+(?:i|we)\b|\bworth\b", re.I)


def is_fact_question(q: str, tickers: list[str] | None = None) -> bool:
    return bool(_FACT_OPEN_RE.search(q or "")) and not (
        _OPINION_RE.search(q) or _SINGLE_TICKER_OPINION_RE.search(q) or _VIEW_ASK_RE.search(q)
        or (tickers and _trailing_view(q, tickers)))


def _route_asked(text: str, symbol: str, kw: dict) -> Route:
    """Shape `text` as if it named `symbol`, through the normal shapes. What
    only the catch-all at the bottom would claim is the follow-up shape: the
    stock's data with no outline, since a narrow question is not a request for
    the rundown."""
    if symbol and symbol not in extract_tickers(text):
        text = f"{text} ${symbol}"
    r = _classify(text, **kw)
    if not symbol:
        return r
    if r.shape == TICKER_OPINION and r.reason == "ticker with no other shape":
        r.shape, r.reason = FOLLOW_UP, "question about the stock the replied-to answer covered"
    elif r.shape == UNKNOWN and not r.prefetch:
        # a fund or an index: its price, and the reply is not said to be about it
        r.tickers = [symbol]
        r.prefetch = [(T_PRICE, {"symbols": [price_symbol(symbol)]})]
        return r
    r.follow_symbol = symbol
    return r


def _named_in_reply(own: str) -> list[str]:
    """Stocks a reply really names. A lowercase English word is the extractor's
    guess ("what's the float" read as FLOAT), and the answer's own stock beats it."""
    capitals = set(extract_tickers(own, lowercase=False))
    words = _listed.english_words()
    out = [t for t in extract_tickers(own) if t in capitals or t.lower() not in words]
    # A company named in words right before the figure asked for, with the
    # ending a reply gives it: "now what is teslas forward p/e" under an
    # answer about another stock kept that stock (2026-12-01). Only in that
    # place: any word of a reply would match too many listed names ("invest",
    # "should").
    low = (own or "").lower().replace("\u2019", "'")
    for m in re.finditer(r"\b([a-z]{4,})(?:'s)?\s+", low):
        if not (_SNAPSHOT_FIELD_RE.match(low, m.end())
                or re.match(r"(?:stock|shares|earnings|price)\b", low[m.end():])):
            continue
        w = m.group(1)
        if w in words:
            continue
        for cand in (w, w[:-1] if w.endswith("s") else ""):
            sym = _listed.by_name(cand) if cand else None
            # the whole first word of the listed name, not a prefix of it:
            # "should" is not Shoulder Innovations
            if sym and is_stock(sym) and _listed._first_word(_listed.name(sym)) == cand:
                if sym not in out:
                    out.append(sym)
                break
    return out


def _follow_up_route(question: str, turn: dict, kw: dict) -> Route | None:
    """The route for a reply to the bot's own answer, or None to route it as
    any other message. `turn` is what that answer was about."""
    own = _last_line(question)
    data_words = stock_intent(own) and not _shouting(own)
    kind = _follow_up.kind(own, data_words=data_words)
    symbol = _follow_up.subject(turn)
    named = _named_in_reply(own)
    if symbol and named and symbol not in named:
        # the reply names another company: it is about that one
        symbol = named[0]
    # Under a league answer, a complaint or a pushback ("I'm projected 90.25
    # right now", "what about" a manager) asks the original question again, so the
    # lines are computed again from every team (2026-12-09). Until then a
    # complaint there was routed on its own words, and the answer of 12-08
    # that left a team out was not looked at again.
    if turn.get("shape") == FANTASY and turn.get("factual"):
        asked = turn.get("asked") or ""
        if ((kind == _follow_up.COMPLAINT or _follow_up.league_pushback(own))
                and asked and not _DEFERRAL_RE.match(asked)):
            r = _classify(asked, carry=False, **kw)
            if r.shape == FANTASY:
                facts = [f for f in (turn.get("league_asked") or []) if f in LEAGUE_TOPIC]
                if facts:
                    # the plan the reading chose for the original question
                    r = apply_league_reading(
                        r, asked, {"request": True, "domain": "league", "asked": facts,
                                   "members": ["ASKER"] if turn.get("about_asker") else []},
                        asker_manager=kw.get("asker_manager") or "")
                r.reask, r.follow_up, r.force_fact = asked, _follow_up.COMPLAINT, True
                return r
    # Under a price-statistic answer, a reply that disputes a day
    # ("Dec 3 was red", "Dec 2 closed 7393") computes the statistic again
    # and posts the closes of the days it names (2026-12-11). On 12-10 the
    # first such reply was read as a reaction and got a jab, and the next
    # three answers argued one day's close from the model's reading of bars.
    if turn.get("shape") == PRICE_HISTORY and turn.get("factual"):
        from discord_bot import price_stats as _ps
        asked = turn.get("asked") or ""
        # (a complaint in other words is asked again by the branch below)
        if asked and not _DEFERRAL_RE.match(asked) and _ps.pushback(own):
            r = _classify(asked, carry=False, **kw)
            if r.reason == "price statistic" and r.prefetch:
                spec = dict(r.prefetch[0][1])
                # the reply's own series when it names one ("SPY closed red")
                other = _ps.symbol_of(own, named, lower=False)
                if other and other[0] != spec.get("series"):
                    spec.update(symbol=_ps._ROUTER_FORM.get(other[0], other[0]), series=other[0], name=other[1])
                days = _ps.days_named(own)
                if days:
                    spec["days"] = days
                r.prefetch = [(r.prefetch[0][0], spec)]
                r.reask, r.follow_up, r.force_fact = asked, _follow_up.COMPLAINT, True
                return r
    if kind == _follow_up.COMPLAINT and turn.get("factual"):
        asked = turn.get("asked") or ""
        # What the reply names decides, a shape its own words earned stands,
        # and "weigh in on this" is no question to ask again.
        r = _classify(question, carry=False, **kw)
        if not (named or r.shape != UNKNOWN or not asked or turn.get("shape") == FANTASY
                or _DEFERRAL_RE.match(asked)):
            r = _route_asked(asked, symbol, kw)
            r.reask = asked
        r.follow_up, r.force_fact = kind, True
        return r
    if not symbol or kw.get("names_member") or mention_only(question):
        return None
    r = _classify(question, carry=False, **kw)
    guessed = bool(r.tickers) and not named and set(r.tickers) <= set(extract_tickers(own))
    # A shape the asker's own words earned stands: "what's CPI tomorrow" under
    # an Apple answer is about CPI, "what about VST" about VST.
    if not guessed and (r.tickers or r.shape not in (UNKNOWN, NEWS_EVENT)):
        return None if r.shape == UNKNOWN else r
    if kind != _follow_up.REACTION and not _follow_up.carries_on(own, data_words):
        return None
    if kind == _follow_up.REACTION:
        r.tickers = [symbol]
        r.reason = "reaction to an answer about a ticker: price only"
        r.prefetch = [(T_PRICE, {"symbols": [price_symbol(symbol)]})]
    else:
        r = _route_asked(own, symbol, kw)
    r.follow_up, r.follow_asked = kind, turn.get("asked") or ""
    return r


def classify(question: str, *, fantasy_enabled: bool = False,
             channel_name: str = "", asker_manager: str = "",
             channel_id: int | None = None, names_member: bool = False,
             turn: dict | None = None) -> Route:
    """Shape a question deterministically. Order matters: the more
    specific shape wins, and the ledger/chat shapes beat the data shapes
    when a member is named ("Abe's win rate on semi calls" is a ledger
    question even though it says 'calls')."""
    kw = dict(fantasy_enabled=fantasy_enabled, channel_name=channel_name,
              asker_manager=asker_manager, channel_id=channel_id, names_member=names_member)
    # `turn`: the replied-to answer's record, when the reply is to the bot
    r = (_follow_up_route(question, turn, kw) if turn else None) or _classify(question, **kw)
    # A fact asked about a stock gets the factual register, not banter
    # (2026-10-30 audit A17: "is Amazon on net negative cashflow?" ran as
    # banter).
    if r.shape == TICKER_OPINION:
        r.factual = is_fact_question(_last_line(question), r.tickers)
    # The clock time of a report or its call (a complaint asks the earlier
    # question again: its words decide)
    r = _with_clock_time(r, r.reask or _last_line(question))
    # What the room said about the stock: the conversation is read from the
    # chat log in code, and the messages the model picks are posted as written
    # (discord_bot/room_lines.py, 2026-11-29 audit A2). Any shape, a reply
    # under a stock answer included, when the asker's own words ask it.
    from discord_bot import room_lines as _rl
    _rl_sym = next((t for t in r.tickers if is_stock(t)), "")
    if _rl_sym and _rl.asks(asker_text(question)) and not any(t == T_ROOM_SAID for t, _ in r.prefetch):
        r.prefetch.append((T_ROOM_SAID, {"symbol": _rl_sym, "asked": asker_text(question)[:300]}))
    return with_market_quotes(r, question)


# ----------------------------------------------- a model's reading, checked
# discord_bot/ask_reader.py: where the patterns here placed nothing, or fell
# back to "a view on the stock" because a ticker was named, one structured
# model call says what kind of question it is and which tickers it names.
# The functions below decide whether that reading is used, check its
# tickers, and build the data plan this router builds for that kind.

_FALLBACK_VIEW_REASONS = ("ticker with no other shape", "ticker from the replied-to message")
# an index or a coin named in words
_KEEP_NAMES = {"SPX": r"s&p|spx", "NDX": r"nasdaq|ndx", "VIX": r"vix|volatility index", "DOW": r"dow",
               "DJIA": r"dow", "RUT": r"russell|rut", "BTC": r"bitcoin|btc", "ETH": r"ethereum|eth",
               "SOL": r"solana|sol"}


_FIGURE_CHANGE_RE = re.compile(r"\b(?:why|lost|lose|losing|gained?|added|shed|wiped|erased)\b", re.I)
# the asker themself, or the room as a whole
_SELF_OR_ROOM_RE = re.compile(
    r"\b(?:i|i'?m|my|mine|me|myself|we|our|this\s+(?:discord|room|server|chat|channel)|the\s+room"
    r"|callers?|alerts?)\b", re.I)


def reading_wanted(r: Route) -> bool:
    """A route a model's reading may improve: the plain catch-all (nothing
    recognised, no reply logic at work), or the fallback view on a stock."""
    if r.follow_up or r.reask:
        return False
    if r.shape == UNKNOWN:
        return not r.prefetch and not r.reason
    return r.shape == TICKER_OPINION and r.reason in _FALLBACK_VIEW_REASONS


def reading_tickers(tickers: list[str], question: str) -> list[str]:
    """The reading's tickers that hold up: listed (or an index or coin this
    router knows), and named in the message itself, by symbol or by the
    company's name. The model reads context well and can also supply a
    symbol nobody typed ("CFTC" for a question under a legal answer)."""
    text = question or ""
    out: list[str] = []
    for t in tickers or []:
        # letters only: one reading came back as "CB RS"
        t = "".join(c for c in (t or "").upper() if c.isalnum() or c == ".")
        if not t or t in out:
            continue
        if t in _KEEP:
            if re.search(r"\b(?:" + _KEEP_NAMES.get(t, re.escape(t.lower())) + r")\b", text, re.I):
                out.append(t)
            continue
        if not_a_ticker(t) or not (t in _COMPANY_SYMBOLS or _listed.is_listed(t)):
            continue
        # A symbol that is also a word the room types must be written as a
        # symbol: in capitals or with a cashtag.
        wordy = _is_word(t.lower()) and not free_ticker(t.lower())
        sym = r"(?<![A-Za-z])\$?" + re.escape(t) + r"(?![A-Za-z])"
        if re.search(sym, text, 0 if wordy else re.I):
            out.append(t)
            continue
        first = re.split(r"[\s,.]+", (_listed.name(t) or "").strip())[0]
        named = [k for k, v in COMPANY_TICKERS.items() if v == t]
        # a phone types the apostrophe of "McDonald's" as a curly one
        name_rx = re.escape(first).replace("'", "['\u2019]")
        if ((len(first) >= 4 and first.lower() not in _NOT_NAMES
             and re.search(r"\b" + name_rx + r"\b", text, re.I))
                or any(re.search(r"\b" + re.escape(k) + r"\b", text, re.I) for k in named)):
            out.append(t)
    return out


_PAST_MOVE_RE = re.compile(r"\b(?:was|were|had)\b.{0,30}\b(?:implied|expected)\s+move", re.I)


def _options_prefetch(sym: str, ql: str) -> list[tuple[str, dict]]:
    """The options route's data: the chain, the stock's data, and the report
    date when the question is about a print."""
    earnings = is_stock(sym) and bool(re.search(r"\b(?:earnings|print|report|er)\b", ql))
    # About a print: the chain must be the first expiry that covers it
    # (2026-10-06: GS's earnings move was priced on the Oct 9 expiry
    # for an Oct 13 report).
    chain_args = {"symbol": sym, "through_earnings": True} if earnings else {"symbol": sym}
    out = [(T_CHAIN, chain_args)] + _stock_prefetch(sym)
    if earnings:
        out.append((T_EDATE, {"symbol": sym}))
    return out


def _with_clock_time(r: Route, text: str) -> Route:
    """The clock time of a report or its call: no feed carries one, so one
    search for exactly that runs in code (discord_bot/asked_fact.py). Only
    on a turn that already fetches the stock's own data."""
    if r.shape in (EARNINGS_DATE, TICKER_OPINION, FOLLOW_UP) and any(
            t == T_SNAPSHOT for t, _ in r.prefetch) and not any(t == T_FACT for t, _ in r.prefetch):
        from discord_bot import asked_fact as _af
        sym = next((str(a.get("symbol") or "") for t, a in r.prefetch if t == T_SNAPSHOT), "")
        fact = _af.parse(text, r.shape, sym)
        if fact:
            r.prefetch.append((T_FACT, fact))
    return r


def _route_for_kind(kind: str, tickers: list[str], q: str, *, result: bool = False) -> Route | None:
    """The route this router builds for `kind`, from tickers already
    checked. None when the kind needs a ticker and there is none. `result`:
    the question is about a report that is out, whatever its wording."""
    stocks = [t for t in tickers if is_stock(t)]
    r = Route(shape=UNKNOWN, tickers=list(tickers))
    if kind == EARNINGS_DATE:
        if not stocks:
            return None
        several = stocks[:MAX_EARNINGS_SYMBOLS]
        if len(several) >= 2 and not _RESULT_Q_RE.search(q):
            r.shape, r.reason, r.tickers = EARNINGS_DATE, "several companies' reports", several
            r.prefetch = [(T_EDATE, {"symbol": t, "several": True}) for t in several]
            return r
        r.shape, r.reason, r.tickers = EARNINGS_DATE, "one company's report", stocks[:1]
        r.prefetch = [(T_EDATE, {"symbol": stocks[0]}),
                      (T_PRICE, {"symbols": [price_symbol(stocks[0])]})] + _stock_prefetch(
            stocks[0], research=False, news=bool(result or _RESULT_Q_RE.search(q)))
        return r
    if kind == OPTIONS_CHAIN:
        if not tickers:
            return None
        r.shape, r.reason, r.tickers = OPTIONS_CHAIN, "options words + ticker", tickers[:1]
        r.prefetch = _options_prefetch(tickers[0], q.lower())
        return r
    if kind == PRICE:
        if not tickers:
            return None
        r.shape, r.reason = PRICE, "a price or one company figure"
        r.prefetch = [(T_PRICE, {"symbols": [price_symbol(t) for t in tickers[:6]]})]
        if len(tickers) == 1:
            r.prefetch += _stock_prefetch(tickers[0], research=False)
        return r
    if kind == PRICE_HISTORY:
        if not tickers:
            return None
        from discord_bot import price_stats as _ps
        stat = _ps.parse(q, tickers)
        r.shape = PRICE_HISTORY
        if stat:
            r.reason, r.prefetch = "price statistic", [(T_STATS, stat)]
        else:
            r.reason = "price history"
            r.prefetch = [(T_HISTORY, {"symbol": tickers[0]})] + _stock_prefetch(tickers[0], research=False)
        return r
    if kind == COMPANY_PROFILE:
        if not stocks:
            return None
        r.shape, r.reason, r.tickers = COMPANY_PROFILE, "what the company is", stocks[:1]
        r.prefetch = ([(T_PRICE, {"symbols": [price_symbol(stocks[0])]})]
                      + _stock_prefetch(stocks[0], news_days=NEWS_PROFILE_DAYS))
        return r
    if kind == NEWS_EVENT:
        r.shape, r.reason = NEWS_EVENT, "why or what happened"
        if tickers:
            r.prefetch = [(T_PRICE, {"symbols": [price_symbol(t) for t in tickers[:4]]})]
            if len(tickers) == 1:
                r.prefetch += _stock_prefetch(tickers[0])
            else:
                r.prefetch += [(T_NEWS, {"symbol": t}) for t in stocks[:MAX_CAUSE_SYMBOLS]]
        elif asks_market(q):
            r.reason, r.prefetch = "the market today", market_prefetch()
        return r
    if kind in (MEMBER_LEDGER, CHAT_HISTORY):
        r.shape, r.reason, r.tickers = kind, "the room's own record", []
        return r
    return None


def apply_reading(r: Route, question: str, reading: dict | None, *, names_member: bool = False) -> Route:
    """The route after a model's reading of the question, or `r` itself
    when the reading is not used. `reading` is ask_reader.read's result."""
    if not reading or not reading_wanted(r):
        return r
    from discord_bot import ask_reader as _rd
    q = _EARN_TYPO_RE.sub("earnings", _last_line(question))
    kind = reading.get("kind") or ""
    view = r.shape == TICKER_OPINION
    named = reading_tickers(reading.get("tickers") or [], question)
    if view:
        if kind in _rd.NOT_A_QUESTION:
            # Not a question about the stock ("i now own 2000 shares what %
            # is that", "Is ry gay ?" where RY is a listed bank and Ry a
            # member): the catch-all answers what was asked, with the price
            # when the model agrees a ticker is named. No stock rundown.
            out = Route(shape=UNKNOWN, tickers=named[:1],
                        reason="reader: not a question about the stock")
            if named:
                out.prefetch = [(T_PRICE, {"symbols": [price_symbol(named[0])]})]
            return out
        if kind not in _rd.VIEW_KINDS:
            return r
    else:
        # A statement or a reaction stays with the catch-all: there the
        # model named a kind wrongly as often as rightly.
        if kind not in _rd.UNPLACED_KINDS or not _rd.asks(q):
            return r
        if names_member and kind not in (MEMBER_LEDGER, CHAT_HISTORY):
            return r                      # a question about a member is the room's
    # The model's tickers only, never the router's own: its fallback view
    # may rest on a word it read as a symbol ("give me a TLDR; why is tech
    # getting hammered" read TLDR).
    tickers = named
    # The price kind posts the quote and the company figures as the body of
    # the answer, so the question must ask for one in the router's own
    # terms: the model also calls "what was their revenue each year since
    # 2021" and "how much avgo does pelosi own" a price.
    if kind == PRICE and (not (_PRICE_RE.search(q) or _SNAPSHOT_FIELD_RE.search(q))
                          # a change in a figure is not the figure ("how much
                          # mcap has nvda lost"), as in the router's own rule
                          or _FIGURE_CHANGE_RE.search(q)):
        return r
    # A member's record is about a member, the asker or the room: "show me
    # pelosis portfolio breakdown" is none of them, and that kind has no
    # web search.
    if kind == MEMBER_LEDGER and not (names_member or _SELF_OR_ROOM_RE.search(
            re.sub(r"\b(?:show|give|tell|get|let|send)\s+me\b", " ", q, flags=re.I))):
        return r
    out = _route_for_kind(kind, tickers, q)
    if out is None:
        return r
    out.reason = "reader: " + out.reason
    return with_market_quotes(out, question)


# ---- the league plan chosen by the structured reading (2026-12-08) ----------
#
# In the football channel the patterns above pick the league topic from the
# asker's wording, and got it wrong or found none on half the logged league
# questions: "how many points do i have", "what's my score" and "who has
# Parker Washington" matched no topic, and "where does my team rank" went to
# projections on the word "rank". The structured reading of the question
# (discord_bot/ask_request.py) names the fact asked for from a closed list.
# Each league fact maps to one data plan here, and the same fact picks the
# lines code posts (discord_bot/league_lines.py). This is the first domain
# where the reading chooses the plan (owner, 2026-12-08).

# asked fact -> the league tool's topic
LEAGUE_TOPIC: dict[str, str] = {
    "league_standings": "table", "league_points": "table",
    "league_playoffs": "table", "league_schedule": "table",
    "league_matchup": "matchups", "league_projection": "projections",
    "league_strength": "strength", "league_trade": "trade",
    "league_lineup": "projections", "league_roster": "roster",
    "league_moves": "transactions",
}
# Facts answered from the finished weeks: the table rides beside the
# asker's week, so last week's result and a team's totals are in the turn.
_LEAGUE_WITH_TABLE = {"league_matchup", "league_points", "league_standings",
                      "league_playoffs", "league_schedule"}
# Facts about named players: their projections and who rosters them.
_LEAGUE_WITH_PLAYERS = {"league_lineup", "league_roster"}


def league_reading_wanted(r: Route, *, fantasy_enabled: bool, channel_name: str = "",
                          channel_id: int | None = None) -> bool:
    """Whether phase 0 waits for the structured reading to choose the league
    plan: a question in the football channel that the patterns placed as a
    league question or did not place at all. Any other shape the patterns
    recognised there (a price, a chat count, a trade record) keeps its route."""
    if not fantasy_enabled or not in_fantasy_channel(channel_name, channel_id):
        return False
    if r.reask:
        return False
    return r.shape in (FANTASY, UNKNOWN)


def league_facts(reading: dict | None) -> list[str]:
    """The league facts a reading asks for, in its order. [] when the
    reading is no request about the league or its first fact is not a
    league fact ("is AJ Brown ok" is about the NFL first, whatever follows)."""
    if not reading or not reading.get("request") or reading.get("domain") != "league":
        return []
    asked = reading.get("asked") or []
    if not asked or asked[0] not in LEAGUE_TOPIC:
        return []
    return [a for a in asked if a in LEAGUE_TOPIC]


def apply_league_reading(r: Route, question: str, reading: dict | None, *,
                         asker_manager: str = "") -> Route:
    """The league route for the fact the reading names, or `r` itself when
    the reading names no league fact (a reaction, an NFL or other-sport
    question, a failed call): the patterns' route stands then."""
    facts = league_facts(reading)
    if not facts:
        return r
    first = facts[0]
    topic = LEAGUE_TOPIC[first]
    q = _last_line(question)
    # "how good is my roster this week" is one week's lineups, as the
    # patterns read it (fantasy_topic)
    if topic == "strength" and _ONE_WEEK_RE.search(q):
        topic = "projections"
    # The roster ranking and the trade measure are posted as the whole
    # reply, so the wording has to say so as well: "how knowledgeable are
    # you at fantasy football" and "rate my team in another league" were
    # read as roster strength. Without it the manager's week is the data.
    if topic in ("strength", "trade") and fantasy_topic(q, default=None) != topic:
        topic = None
    about_asker = any(str(m).strip().upper() == "ASKER" for m in (reading.get("members") or []))
    out = Route(shape=UNKNOWN, tickers=[])
    from discord_bot import league_lines as _league_lines
    out = _as_fantasy(out, q, f"reading: {first}", asker_manager=asker_manager, topic=topic,
                      # words that name the playoffs, first place or the title
                      # are answered from the table, whatever fact came first
                      with_table=first in _LEAGUE_WITH_TABLE or _league_lines.reach(q),
                      with_players=first in _LEAGUE_WITH_PLAYERS,
                      with_matchups=(first in ("league_matchup", "league_projection")
                                     and not about_asker))
    out.asked = facts
    out.about_asker = about_asker
    # Whose question a handed-over turn is about carries over. The reply
    # logic's reading of the turn does not: it inherited a stock from the
    # answer above ("reaction to a message about a ticker: price only" on
    # "Is Mahomes gonna f me?"), and this is a league question.
    out.deferred_author, out.flags = r.deferred_author, r.flags
    return out


# ---- the stock plan chosen by the structured reading (2026-12-09) ------------
#
# A question that names a stock and matches no pattern falls back to a view
# on the stock: the whole rundown (price, report, news, business line,
# desks). Of the 73 logged stock requests answered that way, the structured
# reading (discord_bot/ask_request.py) finds a view asked for in 14. The
# others ask one thing: when the lock-up ends, how much debt, what a named
# purchase is worth now, the news, how much call premium traded. The
# rundown buried or left out the thing asked, and stock views were the shape
# that landed worst in the room (7 of 18 did not land, 11-09 to 12-08).
#
# So on the fallback view the reading's first asked fact picks the plan: a
# fact with a route of its own gets that route (the news, the report, what
# the company does, the chain, a price statistic), a view keeps the rundown,
# and any other fact gets the stock's data with no rundown, which is the
# follow-up shape: code posts only the lines the words ask for and the model
# answers the one question.
STOCK_FACT_KIND: dict[str, str] = {
    "news": NEWS_EVENT, "move_cause": NEWS_EVENT,
    "what_it_does": COMPANY_PROFILE,
    "earnings_date": EARNINGS_DATE, "earnings_time": EARNINGS_DATE,
    "earnings_expectation": EARNINGS_DATE, "earnings_result": EARNINGS_DATE,
    "price_stat": PRICE_HISTORY,
    "implied_move": OPTIONS_CHAIN, "options_contract": OPTIONS_CHAIN,
}
# Option volume, premium or open interest: the chain beside the stock's
# data, and no rundown. The options route posts the report date, the implied
# move and the news, and in the harness "how much call premium on FRMI
# today" got those and nothing about premium.
_CHAIN_NO_RUNDOWN = {"options_flow"}
# Facts that are no question about the stock itself: the reader's own
# handling of the fallback view stands for those. A company said to be
# missing from a slate ("you forgot spcx again") keeps the rundown, which
# carries its report: two blind reviewers preferred it.
_NOT_STOCK_FACTS = {"none", "member_talk", "member_record", "member_positions", "chat_recap",
                    "chat_count", "chat_quote", "room_rank", "earnings_slate"}
# "What about nutex", "how about NBIS", "what about aaoi and iren": the
# words ask nothing of their own, and the fact the reading names is a guess
# from what came before. The fallback view stands.
_BARE_MENTION_RE = re.compile(
    r"^\s*(?:and\s+)?(?:(?:what|how)\s+about|what\s+of|and)\s+\$?[\w.&'-]+(?:\s*(?:,|and|&)\s*\$?[\w.&'-]+){0,2}"
    r"\s*\??\s*$", re.I)


# How many companies a comparison's plan fetches.
MAX_PLAN_COMPANIES = 3


def stock_reading_wanted(r: Route) -> bool:
    """Whether phase 0 waits for the structured reading to choose the stock
    plan: the fallback view on a stock, with no reply logic at work."""
    return reading_wanted(r) and r.shape == TICKER_OPINION


def stock_fact(r: Route, reading: dict | None) -> str:
    """The first fact a reading asks of the route's stock, or '' when the
    reading is no request about that stock."""
    if not reading or not reading.get("request") or reading.get("domain") != "stock":
        return ""
    asked = [a for a in (reading.get("asked") or []) if isinstance(a, str)]
    named = {str(t).upper().lstrip("$") for t in (reading.get("tickers") or [])}
    if not asked or not r.tickers or r.tickers[0].upper() not in named:
        return ""
    return "" if asked[0] in _NOT_STOCK_FACTS else asked[0]


def apply_stock_reading(r: Route, question: str, reading: dict | None) -> Route:
    """The route for the fact the reading says is asked of the stock, or `r`
    itself when the fallback view stands: a view is asked for, the reading
    is no request about this stock, the call failed, or the symbol is a fund
    or a coin."""
    if not stock_reading_wanted(r):
        return r
    fact = stock_fact(r, reading)
    sym = r.tickers[0] if r.tickers else ""
    if not fact or not is_stock(sym):
        return r
    q = _EARN_TYPO_RE.sub("earnings", _last_line(question))
    if _BARE_MENTION_RE.match(q):
        return r
    kind = STOCK_FACT_KIND.get(fact)
    # Several companies, each named in the message: the question is about
    # all of them, and the first one the reading names is its subject. "Is
    # Wingstop more of a McDonald's type stock or more of a cava type stock"
    # was planned on CAVA alone, the one symbol the patterns read, and the
    # answer was about Cava (2026-12-14, audit run 18 A1). Each company's
    # data is fetched and nothing is posted as one stock's rundown: the
    # one-stock body and outline stand down on more than one snapshot. A
    # fact with a route of its own keeps that route.
    named = [t for t in reading_tickers((reading or {}).get("tickers") or [], question) if is_stock(t)]
    if sym not in named:
        named.append(sym)
    if len(named) > 1 and (fact == "view" or (kind is None and fact != "price")):
        several = named[:MAX_PLAN_COMPANIES]
        notes = [(T_RESEARCH, {"symbol": t, "days": 14}) for t in several] if fact == "view" else []
        out = Route(shape=FOLLOW_UP, tickers=several,
                    prefetch=[(T_PRICE, {"symbols": [price_symbol(t) for t in several]})]
                    + [(T_SNAPSHOT, {"symbol": t}) for t in several] + notes,
                    reason=f"reading: {fact}, {len(several)} companies' data and no rundown")
        out.asked = [a for a in (reading.get("asked") or []) if isinstance(a, str)]
        out.pattern_shape = r.pattern_shape or r.shape
        out.deferred_author, out.deferred_question = r.deferred_author, r.deferred_question
        out.context_tickers, out.flags = list(r.context_tickers), r.flags
        return with_market_quotes(out, question)
    if fact == "view":
        return r
    if fact == "price":
        # The price kind posts the quote as the answer, so the words must
        # ask for one, as in apply_reading. A bare "what about vst" is read
        # as a price for want of anything else: the fallback view stands.
        if not _PRICE_RE.search(q) or _FIGURE_CHANGE_RE.search(q):
            return r
        kind = PRICE
    # "What WAS the implied move" is asked after the print: the chain now
    # prices the next expiry (the router's own rule), so no chain route.
    if kind == OPTIONS_CHAIN and _PAST_MOVE_RE.search(q):
        kind = None
    # Other companies the reading names, when the message names them too:
    # the report and the news routes answer for several.
    tickers = [sym]
    if kind in (EARNINGS_DATE, NEWS_EVENT):
        tickers += [t for t in reading_tickers(reading.get("tickers") or [], question)
                    if t != sym and is_stock(t)]
    out = _route_for_kind(kind, tickers, q, result=fact == "earnings_result") if kind else None
    if out is None:
        # The stock's data and no rundown.
        chain = [(T_CHAIN, {"symbol": sym})] if fact in _CHAIN_NO_RUNDOWN else []
        out = Route(shape=FOLLOW_UP, tickers=[sym], prefetch=chain + list(r.prefetch),
                    reason=f"reading: {fact}, the stock's data and no rundown")
    else:
        out.reason = f"reading: {fact}, {out.reason}"
    out.asked = [a for a in (reading.get("asked") or []) if isinstance(a, str)]
    out.pattern_shape = r.pattern_shape or r.shape
    out.deferred_author, out.deferred_question = r.deferred_author, r.deferred_question
    out.context_tickers, out.flags = list(r.context_tickers), r.flags
    out = _with_clock_time(out, q)
    return with_market_quotes(out, question)


# The shapes whose turn carries a stock's data: there the model does not
# search for the event itself (discord_bot/event_search.py).
_EVENT_SHAPES = (NEWS_EVENT, FOLLOW_UP, TICKER_OPINION, COMPANY_PROFILE)


def _event_symbol(r: Route, turn: dict | None) -> str:
    """The stock an event question is about: the route's, else the one the
    replied-to answer about an event covered."""
    for t in [*r.tickers, *((turn or {}).get("tickers") or [] if (turn or {}).get("event") else [])]:
        if is_stock(str(t)):
            return str(t).upper()
    return ""


def event_reading_wanted(r: Route, turn: dict | None = None) -> bool:
    """Whether phase 0 waits for the structured reading to decide if the
    question is about a reported event or deal: a turn about one stock that
    carries the stock's data, or a reply under an answer about an event."""
    if any(t == T_EVENT for t, _ in r.prefetch) or not _event_symbol(r, turn):
        return False
    if (turn or {}).get("event") and (r.follow_up or r.reask):
        return True
    return r.shape in _EVENT_SHAPES and r.follow_up != _follow_up.COMPLAINT


def apply_event_reading(r: Route, question: str, reading: dict | None,
                        turn: dict | None = None) -> Route:
    """The route for a question about a reported event or deal on a stock:
    code searches for that event and posts what it finds, and the stock's
    rundown is not fetched (discord_bot/event_search.py). `r` itself when
    the reading asks for something else, is no request, or failed.

    Under an answer that was itself about an event, a reply that asks a
    figure, the news or an explanation is still about the event, and a
    complaint asks the event again."""
    from discord_bot import event_search as E
    if not event_reading_wanted(r, turn):
        return r
    sym = _event_symbol(r, turn)
    under = bool((turn or {}).get("event"))
    asked = [a for a in ((reading or {}).get("asked") or []) if isinstance(a, str)]
    if under and r.follow_up == _follow_up.COMPLAINT:
        fact = "deal"                     # the question complained about is asked again
    else:
        if not reading or not reading.get("request") or not asked:
            return r
        if reading.get("domain") not in ("stock", "general", "market"):
            return r
        named = {str(t).upper().lstrip("$") for t in (reading.get("tickers") or [])}
        if named and sym not in named:
            return r                      # about another company
        if not named and not under:
            return r
        fact = asked[0]
        if fact not in (E.FOLLOW_FACTS if under else E.EVENT_FACTS):
            return r
    args = E.args_for(sym, question, reading, turn)
    if r.reask:
        # a complaint: the question first asked, then what the reply says
        args["ask"] = E._one_line(f"{r.reask} ({args['ask']})" if args["ask"] else r.reask, E.ASK_MAX)
    # The stock's week of news stays in the turn: when the event search
    # does not come back or nothing vouches for what it found, the model
    # answers from that and from its own search, as it did before.
    news = next((a for t, a in r.prefetch if t == T_NEWS and str((a or {}).get("symbol") or "").upper() == sym),
                {"symbol": sym})
    out = Route(shape=FOLLOW_UP, tickers=[sym],
                prefetch=[(T_EVENT, args), (T_SNAPSHOT, {"symbol": sym}), (T_NEWS, dict(news))],
                reason=f"reading: {fact}, the event searched in code")
    out.asked = asked
    out.pattern_shape = r.pattern_shape or r.shape
    out.follow_up, out.follow_symbol, out.follow_asked = r.follow_up, r.follow_symbol, r.follow_asked
    out.reask, out.force_fact = r.reask, True
    out.deferred_author, out.deferred_question = r.deferred_author, r.deferred_question
    out.context_tickers, out.flags = list(r.context_tickers), r.flags
    return out


# ---- the reading's veto over a ticker it does not see (2026-12-19) ---------
#
# Two mechanisms of the patterns, each caught by the room on 2026-12-17/18
# while the structured reading of the same turn had it right:
#
# A. A listed symbol typed in capitals is a ticker. "is it worth trading any
#    0DTE today since its OPEX" was answered about the Tradr OPEX fund, its
#    follow-up "Right, is it worth to trade any 0dte today bc of this"
#    carried the fund over after the asker had said he meant quad witching,
#    and "what can you tell me about the PSA X5.7" (a pistol) about Public
#    Storage. The reading named no ticker and read the domain as the market
#    or a general fact each time. The stock plan above leaves a fund alone
#    and never sees a shape a pattern earned, so nothing used it. Over the
#    108 ledger turns with a reading, these were the only stock lookups the
#    reading named no ticker for (the others were index quotes).
# B. A reply under a message about a stock is a reaction unless its words
#    are a question about the stock. "check this please" under a member's
#    claim that Micron gave no guidance got the price only. The reading
#    called 8 of the 20 such turns in the ledger requests, and the replay
#    of 989 questions finds the same on 12-09, 12-11 (the warrant terms)
#    and 12-17.
#
# It overrides the patterns' ticker rule and their reaction rule only where
# the reading contradicts them, and the patterns decide every other route.
# A cashtag, an index, a coin or a fund under a reaction is never dropped.
_TICKER_VETO_REASONS = (*_FALLBACK_VIEW_REASONS, "what-does-X-do shape",
                        "question about the stock the replied-to answer covered")
_REACTION_REASONS = ("reaction to a message about a ticker: price only",
                     "reaction to an answer about a ticker: price only")


def ticker_veto_wanted(r: Route, question: str) -> bool:
    """Whether phase 0 waits for the structured reading to confirm the
    route's ticker: a ticker the patterns took from a bare word or from the
    message replied to, or a reply they called a reaction."""
    if r.reask or not r.tickers:
        return False
    if r.reason in _REACTION_REASONS:
        return is_stock(r.tickers[0])
    if r.reason not in _TICKER_VETO_REASONS or any(t in _KEEP for t in r.tickers):
        return False
    return not _tagged(r, question)


def _tagged(r: Route, question: str) -> bool:
    """A cashtag the asker typed, or one in the message replied to for the
    route's ticker."""
    tags = {m.upper() for m in _CASHTAG_RE.findall(f"{asker_text(question)} {_parent_text(question)}")}
    return bool({t.upper() for t in r.tickers} & tags or _CASHTAG_RE.search(asker_text(question) or ""))


def apply_ticker_veto(r: Route, question: str, reading: dict | None) -> Route:
    """`r`, or the route the reading calls for: the catch-all when it names
    no ticker and reads no stock question (A), the stock's own plan or the
    catch-all when it reads a reaction as a request (B). The catch-all of B
    has no reason, so the model reader below reads it as before."""
    if not ticker_veto_wanted(r, question) or not reading or not reading.get("request"):
        return r
    named = {str(t).upper().lstrip("$") for t in (reading.get("tickers") or [])}
    asked = [a for a in (reading.get("asked") or []) if isinstance(a, str)]
    if r.reason in _REACTION_REASONS:
        # a reaction the reading also calls one, or a request about the room
        if not asked or asked[0] in _NOT_STOCK_FACTS:
            return r
        sym = r.tickers[0]
        if reading.get("domain") == "stock" and (sym in named or not named):
            # the fallback view, whose fact the stock plan then picks
            out = Route(shape=TICKER_OPINION, tickers=[sym], reason="ticker from the replied-to message",
                        prefetch=_stock_prefetch(sym) + [(T_PRICE, {"symbols": [sym]})])
            out.factual = is_fact_question(asker_text(question), [sym])
        elif _tagged(r, question):
            return r
        else:
            out = Route(shape=UNKNOWN)
    else:
        if named or reading.get("domain") in ("stock", "crypto"):
            return r
        out = Route(shape=UNKNOWN, reason=f"reading: no ticker named, {', '.join(r.tickers)} dropped")
    out.pattern_shape = r.pattern_shape or r.shape
    out.deferred_author, out.deferred_question = r.deferred_author, r.deferred_question
    out.context_tickers, out.flags = list(r.context_tickers), r.flags
    return out


# "earn" and three to six letters that is not a word of its own
_EARN_TYPO_RE = re.compile(r"\bearn(?!ings?\b|ed\b|est\b|ers?\b|outs?\b|estly\b)[a-z]{3,6}\b", re.I)


def _classify(question: str, *, fantasy_enabled: bool = False,
              channel_name: str = "", asker_manager: str = "",
              channel_id: int | None = None, names_member: bool = False,
              carry: bool = True) -> Route:
    """`_classify_shapes`, then the football channel's rule: a question with
    a league word that a stock or news shape claimed without a cashtag or a
    market word is a league question. The channel rule inside
    `_classify_shapes` runs last, so "what's my avg PPG" and "what are the
    odds of BK missing the playoffs" were answered about PPG Industries and
    Bank of New York Mellon (2026-12-07 and 12-08)."""
    r = _classify_shapes(question, fantasy_enabled=fantasy_enabled, channel_name=channel_name,
                         asker_manager=asker_manager, channel_id=channel_id,
                         names_member=names_member, carry=carry)
    if (r.shape in (NEWS_EVENT, TICKER_OPINION, COMPANY_PROFILE, PRICE, PRICE_HISTORY,
                    HISTORICAL_STAT)
            and fantasy_enabled and in_fantasy_channel(channel_name, channel_id)):
        q = _EARN_TYPO_RE.sub("earnings", _last_line(question))
        if (_FOOTBALL_RE.search(q) and not _CASHTAG_RE.search(q)
                and not _MARKET_WORD_RE.search(q)):
            return _as_fantasy(Route(shape=UNKNOWN, tickers=[]), q,
                               f"league word in the football channel, ahead of {r.shape}",
                               default_topic=None, asker_manager=asker_manager)
    return r


def _classify_shapes(question: str, *, fantasy_enabled: bool = False,
                     channel_name: str = "", asker_manager: str = "",
                     channel_id: int | None = None, names_member: bool = False,
                     carry: bool = True) -> Route:
    # "what time are nvda earninfs released": a misspelt "earnings" is read
    # as the word, so the earnings shapes and the ticker slot beside it see it
    q = _EARN_TYPO_RE.sub("earnings", _last_line(question))
    ql = q.lower()
    in_channel = fantasy_enabled and in_fantasy_channel(channel_name, channel_id)
    tickers = extract_tickers(q)
    # Cashtag or uppercase only: a lowercase lead-in guess must not veto
    # the macro route ("when is the next fed meeting"). Nor does a capital
    # word nothing is listed under (DOD, 2026-10-30 audit A6).
    strong = [t for t in extract_tickers(q, lowercase=False)
              if listed(t) or re.search(r"\$" + re.escape(t) + r"\b", q, re.I)]
    r = Route(shape=UNKNOWN, tickers=tickers)
    if not q:
        r.shape = UNKNOWN
        return r
    if fantasy_enabled and _FANTASY_RE.search(q):
        return _as_fantasy(r, q, "fantasy words", asker_manager=asker_manager)
    # A reply under the bot's own league answer stays a league question,
    # whatever the reply says ("Weigh in on this." with a screenshot was
    # routed as a market question and answered with no league data,
    # 2026-10-18 audit F3).
    if in_channel and "Data: Sleeper league" in _parent_text(question):
        return _as_fantasy(r, q, "reply to a league answer", default_topic="matchups",
                           asker_manager=asker_manager)
    if _ROOM_LIST_RE.search(q):
        r.shape, r.reason = ROOM_CROWDING, "every open position in the room"
        r.prefetch = [(T_ROOM, {"days": 3 if _NOW_WINDOW_RE.search(ql) else 14, "min_members": 1})]
        return r
    if _LEDGER_RE.search(q):
        if in_channel and not _TRADING_LEDGER_RE.search(q):
            # "what's Declan's record" in the football channel is the
            # league standing, not the trade log.
            return _as_fantasy(r, q, "ledger words in the football channel",
                               asker_manager=asker_manager)
        r.shape, r.reason = MEMBER_LEDGER, "member ledger words"
        return r
    if not in_channel and _MEMBER_TRADE_RE.search(q):
        r.shape, r.reason = MEMBER_LEDGER, "a named caller's trades"
        return r
    # A member's own trading in a name ("when did Abe last buy GLW calls and
    # sell them for a profit") is the trade log, not a view on the stock
    # (2026-10-26 audit A18: it got the GLW outline).
    if (names_member or re.search(r"\b(?:abe|kyle|bk|jamal)\b", ql)) and re.search(
            r"\b(?:bought|sold|closed|opened|traded|played|took|buy|sell|entered|exited)\b", ql) and (
            tickers or re.search(r"\b(?:calls?|puts?|shares|position)\b", ql)
            # "gambles", "trades": "how many of @abe earnings gambles has opened
            # up in profit" reached this rule only because the username in the
            # mention, abullish_xyz, was read as the ticker XYZ. Not in the
            # football channel, where a trade is a league trade.
            or (not in_channel and re.search(r"\b(?:trades?|plays?|gambles?|bets?)\b", ql))):
        r.shape, r.reason = MEMBER_LEDGER, "a member's trades in a name"
        return r
    # A coin that shares a stock's symbol: "$tree token" under a wallet ad
    # got LendingTree's price and "no such token" (2026-10-26 audit A5).
    # "will he get a margin call at 4x on NBIS $175": the arithmetic, not
    # the stock outline (2026-10-26 audit A16)
    from discord_bot import margin_math as _mm
    margin = _mm.parse(q)
    if margin:
        r.shape, r.reason = PRICE, "margin math"
        r.tickers = [p["symbol"] for p in margin["positions"]] or tickers
        r.prefetch = [(T_MARGIN, margin)]
        return r
    # "1 week and 1 month returns after the last few SpaceX unlocks": the
    # dates by search and the returns from the closes, both in code
    # (discord_bot/event_returns.py, 2026-10-27)
    if _EVENT_RETURN_RE.search(q):
        # the stock can be the one the replied-to answer is about
        subject = tickers[:1] or reply_parent_tickers(question)[:1]
        if subject:
            r.shape, r.reason = HISTORICAL_STAT, "returns after dated events"
            r.tickers = subject
            r.prefetch = [(T_EVENTS, event_args(q, subject[0]))]
            return r
    coins = _token_tickers(q, tickers, _parent_text(question))
    if coins:
        r.shape, r.reason = PRICE, "a crypto token"
        r.tickers = coins
        r.prefetch = [(T_PRICE, {"symbols": coins, "crypto": True})]
        return r
    # "summarize the chat for the last 6 hours": the whole window, in code
    if not names_member and not strong and not lower_context_tickers(q) and _chat_recap.asks(q):
        recap_channel = _chat_recap.named_channel(q) or channel_id
        if recap_channel:
            r.shape, r.reason = CHAT_HISTORY, "chat recap"
            r.tickers = []
            r.prefetch = [(T_RECAP, {"hours": _chat_recap.window_hours(q), "channel_id": recap_channel})]
            return r
    # a "why" is about reasons even when it also names positions
    if _ROOM_OPINION_RE.search(q) and (re.search(r"\bwhy\b", ql) or not _CROWD_RE.search(q)):
        # WHY the room holds a view is in what it said: chat search, with
        # what it holds fetched up front. Crowding ("what's everyone in")
        # stays a count of logged positions, never a chat search.
        r.shape, r.reason = CHAT_HISTORY, "why the room holds a view"
        days = 3 if _NOW_WINDOW_RE.search(ql) else 14
        r.prefetch = [(T_ROOM, {"days": days})]
        return r
    if _CROWD_RE.search(q):
        r.shape, r.reason = ROOM_CROWDING, "room positioning words"
        days = 3 if _NOW_WINDOW_RE.search(ql) else 14
        r.prefetch = [(T_ROOM, {"days": days})]
        return r
    if _CHAT_RE.search(q) and not _PUBLIC_FIGURE_RE.search(q):
        r.shape, r.reason = CHAT_HISTORY, "room-history words"
        # "how many times has Abe said 'slam'": search before the first
        # model call. When the content filter blocked that call, the retry
        # dropped the tools and the bot said it could not search chat
        # (2026-10-06).
        term = _quoted_term(q)
        if term:
            r.prefetch = [(T_CHAT, {"keyword": term, "days": 90})]
        return r
    # A fund's holdings are in its 13F filings, found by search; the fund's
    # name is not a ticker (2026-10-18 audit A10: "What are VARAs positions"
    # priced VARA, had no Google, and said the fund files no 13Fs).
    if not strong and _HOLDINGS_RE.search(q) and (
            _FUND_WORD_RE.search(q) or _FUND_WORD_RE.search(_parent_text(question))):
        r.shape, r.reason = NEWS_EVENT, "a fund's holdings"
        r.tickers = []
        return r
    # "spcx is reporting after close on 10/20" states one company's date:
    # check that company, not the day's slate (2026-10-18 audit A9).
    stated = lower_context_tickers(q) or (tickers if re.search(r"\b(?:is|are)\s+reporting\b", ql) else [])
    if stated and re.search(r"\breport(?:s|ing)\b", ql) and len(stated) == 1:
        r.tickers = stated
        r.shape, r.reason = EARNINGS_DATE, "one company's stated report date"
        r.prefetch = [(T_EDATE, {"symbol": stated[0]}), (T_PRICE, {"symbols": [stated[0]]})] + \
            _stock_prefetch(stated[0], research=False)
        return r
    # Market volume: the index ETFs' volume against their average (2026-10-18
    # audit A15: "how is today's volume for stocks" got no volume figure).
    if _VOLUME_RE.search(q) and not tickers:
        r.shape, r.reason = PRICE, "market volume"
        r.tickers = ["SPY", "QQQ"]
        r.prefetch = [(T_PRICE, {"symbols": ["SPY", "QQQ"], "with_volume": True})]
        return r
    # The date shape needs a ticker, so without one a date phrasing ("what
    # time are earnings today") must not cost the question its slate.
    if ((_SLATE_RE.search(q) or (_SLATE_SESSION_RE.search(q) and not tickers))
            and not (_EDATE_RE.search(q) and tickers)):
        # "MSTR earnings after the bell." is about MSTR: one listed company
        # beside a session word is that company's print, not the day's
        # slate. "who reports tonight besides NVDA" still asks for the
        # list (2026-10-30 audit). A lowercase English word is no company
        # here ("which big companies has earnings" named Hasbro).
        words = _listed.english_words()
        named = [t for t in tickers if listed(t) and not (
            t not in strong and t.lower() in words
            and re.search(r"(?<![\w$])" + re.escape(t.lower()) + r"\b", q))]
        if len(named) == 1 and not _WHO_REPORTS_RE.search(q):
            sym = named[0]
            r.tickers = named
            date_check = bool(re.search(r"\b(?:is|are|does|do|will)\s+\$?\w+\s+report", ql))
            r.shape, r.reason = EARNINGS_DATE, "one company beside an earnings session word"
            r.prefetch = [(T_EDATE, {"symbol": sym}), (T_PRICE, {"symbols": [price_symbol(sym)]})] + \
                _stock_prefetch(sym, research=not date_check)
            return r
        wk = re.search(r"\b(this|next)\s+week\b", ql)
        if wk:
            # The slate answers a whole week in one call since 2026-10-18;
            # per-day calls made "next week" take 549 s (audit A1).
            r.shape, r.reason = EARNINGS_SLATE, f"{wk.group(1)} week slate"
            r.prefetch = [(T_SLATE, {"date": f"{wk.group(1)}_week"})]
            return r
        r.shape, r.reason = EARNINGS_SLATE, "who-reports shape"
        date = "tomorrow" if re.search(r"\b(tomorrow|tmrw?)\b", ql) else ""
        r.prefetch = [(T_SLATE, {"date": date})]
        return r
    # "what WAS the implied move" is a post-print question: the chain now
    # prices the next expiry, so the answer lives in chat or the web and
    # the shape must keep those tools (2026-09-03 ask log, LULU).
    _past_move = _PAST_MOVE_RE.search(ql)
    if _CHAIN_RE.search(q) and not _past_move and (tickers or re.search(r"\b(spy|qqq|iwm)\b", ql)):
        r.shape, r.reason = OPTIONS_CHAIN, "options words + ticker"
        sym = tickers[0] if tickers else re.search(r"\b(spy|qqq|iwm)\b", ql).group(1).upper()
        r.prefetch = _options_prefetch(sym, ql)
        return r
    trailing = _trailing_view(q, tickers) if tickers else None
    if tickers and (_OPINION_RE.search(q) or trailing):
        r.shape, r.reason = TICKER_OPINION, "view words + ticker"
        sym = trailing or tickers[0]
        r.prefetch = _stock_prefetch(sym) + [(T_PRICE, {"symbols": [price_symbol(sym)]})]
        if re.search(r"\b(?:earnings|print|report|er)\b", ql):
            r.prefetch.append((T_EDATE, {"symbol": sym}))
        return r
    if _EDATE_RE.search(q) and tickers:
        # Several companies' dates or expectations: each one's report and
        # consensus, posted as a line by code (answer_block). On 2026-11-03
        # "give me amd,qcom,arm earnings expectations" was read as ARM alone
        # and the answer left AMD out. A result question keeps the
        # one-stock path, which has the result lines.
        several = [t for t in tickers if is_stock(t)][:MAX_EARNINGS_SYMBOLS]
        if len(several) >= 2 and not _RESULT_Q_RE.search(q):
            r.shape, r.reason, r.tickers = EARNINGS_DATE, "several companies' reports", several
            r.prefetch = [(T_EDATE, {"symbol": t, "several": True}) for t in several]
            return r
        r.shape, r.reason = EARNINGS_DATE, "single-ticker earnings shape"
        # A result question ("did PLTR beat") needs the news; a date
        # lookup ("when does NVDA report") does not pay for a search.
        # The price too (2026-11-13): the other earnings routes fetch it, and
        # without it the answer's price line had no move beside it.
        r.prefetch = [(T_EDATE, {"symbol": tickers[0]}),
                      (T_PRICE, {"symbols": [price_symbol(tickers[0])]})] + _stock_prefetch(
            tickers[0], research=False, news=bool(_RESULT_Q_RE.search(q)))
        return r
    # In the football channel a win-chance question is about the league
    # before it is a prediction-market question (2026-10-04: "what % chance
    # of winning did Jamal have" took the news shape, no league data).
    if in_channel and _WIN_CHANCE_RE.search(q):
        r = _as_fantasy(r, q, "win-chance words in the football channel",
                        default_topic="matchups", asker_manager=asker_manager)
        # Every game with its win estimate: "what were Jamal's odds" is
        # about another manager's game, and situation holds only the
        # asker's.
        if (T_FANTASY, {"topic": "matchups"}) not in r.prefetch:
            r.prefetch.append((T_FANTASY, {"topic": "matchups"}))
        return r
    # One field of the company's numbers (shares outstanding, float, market
    # cap) is a data lookup: price and snapshot, no news and no outline, so
    # the business-line rewrite cannot give a segment as the cause of a move
    # nobody asked about (2026-10-18 audit A20).
    # not a cause and not a change ("how much mcap has nvda lost"): the
    # field as it stands answers neither
    # and only for something listed or written as a symbol (ACCH trades
    # over the counter): a lowercase word no feed knows ("ants opening
    # mcap") is left to the catch-all, which can search for it
    if (tickers and (listed(tickers[0]) or tickers[0] in extract_tickers(q, lowercase=False))
            and _SNAPSHOT_FIELD_RE.search(q)) and not re.search(
            r"\b(?:why|lost|lose|losing|gained?|added|shed|wiped|erased)\b", ql):
        r.shape, r.reason = PRICE, "one snapshot field"
        # A field asked of two or three stocks is fetched for each: "forward
        # P/E of SPCX vs TSLA" got SPCX's lines alone, twice (2026-12-01).
        several = [t for t in tickers[:3] if is_stock(t)]
        # "JPM price target on NVDA" names a bank and a stock, not two stocks
        on = re.search(r"\btargets?\s+(?:on|for|of)\s+\$?([a-z.]{1,6})\b", ql)
        if on and on.group(1).upper() in several:
            tickers = [on.group(1).upper()]
            several = list(tickers)
            r.tickers = tickers
        if len(several) > 1:
            r.reason = "one snapshot field, several stocks"
            r.prefetch = [(T_PRICE, {"symbols": [price_symbol(t) for t in several]})] + \
                [(T_SNAPSHOT, {"symbol": t}) for t in several]
            return r
        if re.search(r"\bprice\s+targets?\b|\btarget\s+price\b|\banalysts?\s+targets?\b", ql):
            # the desks' own targets are in the research notes: fetch them,
            # and the posted lines carry them beside Yahoo's (price_block)
            r.reason = TARGET_FIELD
            r.prefetch = [(T_PRICE, {"symbols": [price_symbol(tickers[0])]})] + \
                _stock_prefetch(tickers[0], research=True, news=False)
            return r
        r.prefetch = [(T_PRICE, {"symbols": [price_symbol(tickers[0])]})] + \
            _stock_prefetch(tickers[0], research=False)
        return r
    if _NEWS_RE.search(q):
        r.shape, r.reason = NEWS_EVENT, "why/what-happened/odds shape"
        if tickers:
            r.prefetch = [(T_PRICE, {"symbols": [price_symbol(t) for t in tickers[:4]]})]
            if len(tickers) == 1:
                r.prefetch += _stock_prefetch(tickers[0])
            elif _CAUSE_RE.search(q):
                # Two or three stocks: the news search on each, run in code.
                # With one stock it always ran; with two the turn had prices
                # only, the model did not search, and it made up the cause
                # ("what happened with CRWD and ZS after hours", 2026-11-20,
                # the evening CrowdStrike was reported in talks to buy Zscaler).
                r.prefetch += [(T_NEWS, {"symbol": t})
                               for t in [t for t in tickers if is_stock(t)][:MAX_CAUSE_SYMBOLS]]
            if re.search(r"\bodds\b|\bbeat|\bmiss", ql):
                r.prefetch.append((T_EDATE, {"symbol": tickers[0]}))
        else:
            # "why is memory down" names a group, not a ticker: price the
            # group's bellwethers and search the news on the first one
            # (2026-10-06: no tools ran, the move size was never given).
            basket = sector_basket(ql)
            if not basket and asks_market(q) and not names_member:
                r.reason = "the market today"
                r.prefetch = market_prefetch()
            if basket:
                r.tickers = basket
                # `basket`: the search is on the group's first name, not on a
                # stock the asker named (move_cause builds no body from it)
                r.prefetch = [(T_PRICE, {"symbols": basket}),
                              (T_NEWS, {"symbol": basket[0], "basket": True})]
        return r
    # `names_member`: the caller found a room member named in the asker's
    # words, so the correction is about the room, not the news.
    if _CORRECTION_RE.search(q) and not names_member:
        r.shape, r.reason = NEWS_EVENT, "correction states an event"
        return r
    # Treasury auction results come from TreasuryDirect (2026-10-07: "how
    # did the 10-year auction go" two minutes after the close got no result
    # and a market yield that read as the auction's).
    if _AUCTION_RE.search(q) and (auction_term(q) or _TREASURY_WORD_RE.search(q)):
        r.shape, r.reason = ECON_CALENDAR, "treasury auction"
        r.prefetch = [(T_AUCTION, {"term": auction_term(q)})]
        return r
    if _ECON_RE.search(q) and not strong:
        r.shape, r.reason = ECON_CALENDAR, "macro print words"
        r.prefetch = [(T_ECON, {"days": 7})]
        return r
    if _HISTORY_RE.search(q) and tickers and _ATH_RE.search(q):
        r.shape, r.reason = PRICE_HISTORY, "all-time high"
        r.prefetch = [(T_HISTORY, {"symbol": price_symbol(t), "all_time_high": True}) for t in tickers[:4]]
        return r
    # A moving average, the change over a window, a weekday's average move:
    # computed in code from the closes (discord_bot/price_stats.py,
    # 2026-11-21). A question that names a member is about the member.
    from discord_bot import price_stats as _ps
    stat = (None if names_member or _TECH_SHARE_RE.search(q) or _EX_TOP_RE.search(q)
            else _ps.parse(q, tickers))
    if stat:
        r.shape, r.reason = PRICE_HISTORY, "price statistic"
        # an index or coin read by name is no ticker for the turn after
        r.tickers = tickers or ([stat["symbol"]] if stat["symbol"].isalpha() else [])
        r.prefetch = [(T_STATS, stat)]
        return r
    if _HISTORY_RE.search(q) and tickers:
        r.shape, r.reason = PRICE_HISTORY, "history words + ticker"
        r.prefetch = [(T_HISTORY, {"symbol": tickers[0]})] + _stock_prefetch(tickers[0], research=False)
        return r
    if _TECH_SHARE_RE.search(q):
        # a current weight from a search; tech_share_note says which two
        r.shape, r.reason = HISTORICAL_STAT, "tech share of the index"
        return r
    if _EX_TOP_RE.search(q):
        r.shape, r.reason = HISTORICAL_STAT, "index return without its top 10"
        return r
    if _STAT_RE.search(q):
        r.shape, r.reason = HISTORICAL_STAT, "historical-statistic shape"
        return r
    if _PRICE_RE.search(q) and tickers:
        r.shape, r.reason = PRICE, "price shape + ticker"
        r.prefetch = [(T_PRICE, {"symbols": [price_symbol(t) for t in tickers[:6]]})]
        if len(tickers) == 1:
            r.prefetch += _stock_prefetch(tickers[0], research=False)
        return r
    # What several companies do: each one's own description from the feed
    # (2026-12-09: "What does MU and NBIS and SNDK even do?" got one stock's
    # rundown and never named the second).
    several = [t for t in tickers[:4] if is_stock(t)]
    if len(several) > 1 and _PROFILE_SEVERAL_RE.search(q) and not names_member:
        r.shape, r.reason, r.tickers = COMPANY_PROFILE, SEVERAL_PROFILES, several
        r.prefetch = [(T_PRICE, {"symbols": [price_symbol(t) for t in several]})] + \
            [(T_SNAPSHOT, {"symbol": t}) for t in several]
        return r
    if (_PROFILE_RE.search(q) and tickers and not names_member
            and not _SINGLE_TICKER_OPINION_RE.search(q)):
        r.shape, r.reason = COMPANY_PROFILE, "what-does-X-do shape"
        # "What is X" is answered by what defined the stock, which can be
        # weeks old (2026-10-30 audit A7: ELMT's DoD stake, 6 weeks back).
        r.prefetch = ([(T_PRICE, {"symbols": [price_symbol(tickers[0])]})]
                      + _stock_prefetch(tickers[0], news_days=NEWS_PROFILE_DAYS))
        return r
    # A bare ticker ("MU?", "$mu", "aeva??") is a view question: the room
    # asks that way and it fell to the catch-all with no data at all.
    # Cashtag or capitals only, and never a word we know ("BK?" is a
    # member, "WHAT?" is a word); a lowercase "huh?" stays banter.
    if (strong and is_stock(strong[0]) and _BARE_TICKER_Q_RE.match(q)
            and ("$" in q or strong[0].lower() not in _COMMON_WORDS)):
        tickers = strong
        r.shape, r.reason = TICKER_OPINION, "bare ticker"
        r.prefetch = _stock_prefetch(tickers[0]) + [(T_PRICE, {"symbols": [tickers[0]]})]
        return r
    # Last: in the football channel a question nothing else claimed is a
    # league question if it carries any football word. Words too generic
    # to gate on globally (start, bench, points, my team) are safe here.
    # Pure banter still falls through to the classifier.
    # A real symbol beside a cashtag or a market word is still a stock
    # question here ("any news on PPG stock", now that PPG is a league word).
    if in_channel and _FOOTBALL_RE.search(q) and not (
            strong and (_CASHTAG_RE.search(q) or _MARKET_WORD_RE.search(q))):
        return _as_fantasy(r, q, "football words in the football channel",
                           default_topic=None, asker_manager=asker_manager)
    # A stock question no pattern above claimed still gets the stock data
    # (2026-10-06: "why is WDC hammered today" and "any news on SNAP" fell
    # to the catch-all with no price, snapshot or dated news). Needs a
    # market word or a cashtag, or a question about a carried ticker, so
    # "WTF?" and a "lol" reply to a stock answer stay banter.
    # A follow-up that names no ticker takes the one in the message it
    # replies to (2026-10-07: "the earnings numbers" 16 minutes after APLD
    # printed got consensus, "so is dogshit" got no data on CRWV). Only
    # here, after every other shape had its turn with the asker's words.
    carried = False
    # a lowercase ticker beside a company word ("lawsuit for arm") is as
    # good as a capitalised one (2026-10-18 audit A7)
    named = [] if strong else lower_context_tickers(q)
    if named:
        strong = named
    # A company named in words is a deliberate subject ("WHAT ABOUT SPACEX").
    named = named or [t for t in company_tickers(q) if t in strong]
    # A lowercase listed symbol in a stock question: "is hood in a crypto
    # hole?" got no stock data at all (2026-10-30 audit A3).
    if not strong and not names_member and tickers and listed(tickers[0]) and (
            _MARKET_WORD_RE.search(q) or not _is_word(tickers[0])):
        strong = named = tickers[:1]
    # A question that names one listed stock in capitals and nothing else
    # (2026-11-20, audit run 13: "is NVDA gonna save us" and "what is ACH
    # net income" went to the catch-all with no stock data). The symbol
    # must be no English word and no member, and the message must ask
    # something. Not `named`: that also means "a company named under an
    # earnings answer", which this is not. A question after another
    # ticker ("like BRZU equivalent") is not about this one.
    asks_about_one = bool(
        len(strong) == 1 and not names_member and not _is_word(strong[0]) and not _shouting(q)
        and ("?" in q or _ASKS_RE.match(q)) and not _OTHER_THAN_RE.search(q))
    # Under the bot's earnings answer, a named company is an earnings-date
    # question (2026-10-26 audit A3: SPCX, the day it reported).
    if named and re.search(r"\b(?:earnings|reports?|reporting|after close|before (?:the )?open)\b",
                           _parent_text(question), re.I):
        r.tickers = named[:1]
        r.shape, r.reason = EARNINGS_DATE, "company named under an earnings answer"
        r.prefetch = [(T_EDATE, {"symbol": named[0]}), (T_PRICE, {"symbols": [named[0]]})] + \
            _stock_prefetch(named[0], research=False)
        return r
    # `carry` is off when the answer's own record names its stock: the regex on
    # its text below is for older answers and for replies to members.
    if not tickers and carry:
        parent = reply_parent_tickers(question)
        if parent:
            strong, carried = parent[:1], True
    # A ticker carried over from the replied-to message gets the full stock
    # read only for a real question about it. "Plz no! Again?", "Do I
    # close?" and "ASTS PUTS PRINTED RETARD" got a five-slot outline
    # (2026-10-26 audit A9); a reaction gets the price and nothing else.
    if (carried and strong and is_stock(strong[0])
            and not ((_MARKET_WORD_RE.search(q) or re.search(r"\b(?:buy|sell|dip|short|long)\b", ql)
                      # "when report": a weaker sign counts when the reply asks
                      or (_STOCK_HINT_RE.search(q) and ("?" in q or _ASKS_RE.match(q))))
                     and not _shouting(q))):
        r.tickers = strong
        r.reason = "reaction to a message about a ticker: price only"
        r.prefetch = [(T_PRICE, {"symbols": [strong[0]]})]
        r.shape = UNKNOWN
        return r
    if (strong and is_stock(strong[0]) and strong[0].lower() not in _COMMON_WORDS
            and ("$" in q or named or _MARKET_WORD_RE.search(q) or (carried and "?" in q)
                 or (carried and _STOCK_HINT_RE.search(q)) or (asks_about_one and not carried))):
        r.tickers = strong
        r.shape, r.reason = TICKER_OPINION, (
            "ticker from the replied-to message" if carried else "ticker with no other shape")
        r.prefetch = _stock_prefetch(strong[0]) + [(T_PRICE, {"symbols": [strong[0]]})]
        # "earn\w+" also reads a typo ("earninfs", "earnigns")
        if re.search(r"\b(?:earn\w+|print|report(?:ed|s)?|numbers|er)\b", ql):
            r.prefetch.append((T_EDATE, {"symbol": strong[0]}))
        return r
    # A reply to the bot's own trade-log post ("📝 Logged: OPEN TSLA 400C")
    # stays banter, but the trade's price comes from the feed, not a search
    # snippet (2026-10-10 audit: TSLA and RDDT were quoted from YouTube,
    # Kraken and Fidelity pages, RDDT "around $150" while it traded 153-156).
    logged = _LOGGED_PARENT_RE.search(question or "") if not tickers else None
    if logged:
        r.tickers = [logged.group(1)]
        r.prefetch = [(T_PRICE, {"symbols": [price_symbol(logged.group(1))]})]
    # The market as a whole, now: the index quotes from the feed and the
    # reasons from a search run in code (2026-11-21: "why are the markets
    # dying today" was answered with index moves read out of articles).
    elif not tickers and not names_member and asks_market(q):
        r.shape, r.reason = NEWS_EVENT, "the market today"
        r.prefetch = market_prefetch()
        return r
    r.shape = UNKNOWN
    return r


# The log post's layout: the action word, then the bolded symbol
# ("OPEN **TSLA 400C 10-16**", "TRIM **RDDT 160C 10-16**").
_LOGGED_PARENT_RE = re.compile(
    r"\[MESSAGE BEING REPLIED TO[^\]]*\]\s*\n\"📝 Logged:[^\n]*?"
    r"\b(?:OPEN|ADD|TRIM|CLOSE|EXIT)\s+\*\*\$?([A-Z][A-Z.]{0,5})\b")


# A message that opens the way a question does, with or without its "?".
_ASKS_RE = re.compile(
    r"\s*(?:is|are|was|were|will|would|can|could|should|does|do|did|has|have|what(?:'?s)?|why|how(?:'?s)?"
    r"|when(?:'?s)?|where|who(?:'?s)?|which|any|thoughts?|you\s+think)\b", re.I)
_OTHER_THAN_RE = re.compile(
    r"\b(?:like|equivalent|similar\s+to|alternatives?\s+to|instead\s+of|other\s+than|besides)\b", re.I)


# Words that make a capitalised token a stock question. Everyday words
# (up, down, red, buy, cash) are left out: "SV up early?" is about a member.
_MARKET_WORD_RE = re.compile(
    r"\b(?:rip(?:ping|ped)|dump(?:ing|ed)|hammered|smoked|nuked|tank(?:ing|ed)?"
    r"|moon(?:ing)?|crash(?:ing|ed)?|pump(?:ing|ed)?|squeez(?:e|ing)|stock|shares?"
    r"|earnings|revenue|sales|guidance|news|chart|calls?|puts?|price\s+target|pt"
    r"|(?:market\s+)?cap|worth|debt|valuation|float|dilution|offering|iv|options?"
    # "is hood in a crypto hole?" (2026-10-30 audit A3: no stock data ran)
    r"|crypto|bitcoin|cash\s*flow"
    r"|a\s+buy|a\s+sell|bull(?:ish)?|bear(?:ish)?)\b", re.I)


# Weaker signs of a stock question (2026-11-20, audit run 13: "whats the
# mcap of crwv", "did nbis report", "what time are nvda earninfs released"
# and "will tsla hold 400" carried no market word, so the lowercase symbol
# was never read). Kept apart from the market words: under a stock answer
# "reported" and "earned" are everyday words, and a reaction there gets the
# price only unless it also asks something.
_STOCK_HINT_RE = re.compile(
    r"\b(?:mcap|mkt\s+cap|earn[a-z]{3,6}|report(?:ed|s|ing)?"
    r"|(?:hold|break|reclaim|los)(?:s|es|ing)?\s+\$?\d+)\b", re.I)


def stock_intent(text: str) -> bool:
    """The question asks something about a stock, whatever the ticker: a
    market word or one of the stock shapes' phrasings. Decided before a
    lowercase symbol with no lead-in is taken as a ticker (2026-10-30
    audit, design note 1: intent first)."""
    q = text or ""
    return any(rx.search(q) for rx in (
        _MARKET_WORD_RE, _PROFILE_RE, _EDATE_RE, _PRICE_RE, _NEWS_RE, _OPINION_RE, _HISTORY_RE,
        _CHAIN_RE, _EVENT_RETURN_RE, _SNAPSHOT_FIELD_RE, _STOCK_HINT_RE))


def reply_parent_tickers(question: str) -> list[str]:
    """Tickers the replied-to message names, cashtag or capitals only.
    One or two distinct ones only: a wider answer is not one subject."""
    m = re.search(r"\[MESSAGE BEING REPLIED TO[^\]]*\]\s*\n(.*?)(?=\n\[[^\]\n]*message to you\]|\Z)",
                  question or "", re.S)
    if not m:
        return []
    text = m.group(1)
    if re.search(r"\[MESSAGE BEING REPLIED TO — from omniwiz\b", question or "", re.I):
        # The bot's own answers name agencies and acronyms in capitals ("a $36
        # million DLA contract"); only a cashtag, a "(TICKER)" or a bold
        # "**TICKER" is the subject (2026-10-18 audit A13: DLA was researched
        # and primed as the stock behind an ELMT answer).
        # "**S&P 500**" is not the stock S (2026-11-20: a reply under a
        # market recap was handed SentinelOne's price), and "**U.S. strike**"
        # is not the stock U (2026-12-28: a reply about memory stocks was
        # handed Unity's price)
        marked = re.findall(r"\$([A-Z]{1,5})\b|\(([A-Z]{1,5})\)|\*\*(?![A-Z]\.[A-Z])([A-Z]{1,5})\b(?!&)", text)
        text = " ".join(f"${next(g for g in t if g)}" for t in marked)
    elif not _MARKET_WORD_RE.search(text):
        # A pasted article that says Google indexes Discord ("per TC") is
        # not about GOOGL or TC (2026-10-30 audit A16): outside a message
        # about markets, a company named in words and a two-letter capital
        # are not tickers.
        text = re.sub(r"(?<!\$)\b[A-Z]{2}\b", " ", _COMPANY_RE.sub(" ", text))
    found = [t for t in extract_tickers(text, lowercase=False)
             if is_stock(t) and t.lower() not in _COMMON_WORDS
             and (listed(t) or "$" + t in text)]
    return found if 1 <= len(found) <= 2 else []


# Data a chart may be drawn from and that the router fetches better than the
# model asks for it: the league, a print, a trade record, a slate.
_CHART_PREFETCH = {T_FANTASY, T_ECON, T_TRADES, T_SLATE, T_AUCTION}


def chart_route(r: Route) -> Route:
    """The route of a turn that asks for a chart. Every tool, no stock
    rundown and no lines posted by code: the chart is the answer."""
    return Route(CHART, tickers=list(r.tickers), chart="asked",
                 prefetch=[(t, a) for t, a in r.prefetch if t in _CHART_PREFETCH],
                 reason=f"chart asked for ({r.reason or r.shape})",
                 pattern_shape=r.pattern_shape or r.shape)


def filter_tools(route: Route, tools: list, *, google_tool=None) -> list:
    """Keep only the FunctionDeclaration tools the shape allows; drop the
    Google tool when the policy says so. `tools` is the production list
    (types.Tool objects); an unknown declaration name is kept."""
    allowed = route.allowed_tools()
    out = []
    for t in tools:
        decls = getattr(t, "function_declarations", None)
        if decls:
            names = {d.name for d in decls}
            if names & allowed or not (names & ALL_TOOLS):
                out.append(t)
            continue
        if getattr(t, "google_search", None) is not None:
            if route.google_allowed():
                out.append(t)
            continue
        # code execution and anything else declaration-less stays
        out.append(t)
    return out


def inject_text(tool: str, result: dict, has_images: bool = False) -> str:
    """The authoritative block the model reads for a prefetched tool.

    `has_images` matters for exactly one shape today. A fantasy question
    prefetches the asker's OMNIBETA Sleeper roster and hands it over as
    authoritative, which is right until the asker attaches a screenshot
    of a DIFFERENT league and says "rate my team". On 2026-09-09 two of
    three such asks came back describing the same three Sleeper players
    (Mahomes, Etienne, Stevenson) for two different screenshots of two
    different leagues, and the asker re-asked with "using the screenshot
    attached" and got the same answer again. The payload outranked the
    picture it was supposed to be read beside.
    """
    import json as _json
    status = (result or {}).get("status", "ok")
    lead = {
        T_SLATE: "EARNINGS SLATE, system-fetched from the same feed as the calendar sheet. "
                 "Authoritative: answer from it, lead with the biggest names, never substitute a search list.",
        T_EDATE: "EARNINGS DATE, system-fetched from the earnings feed. Authoritative for date, timing and consensus.",
        T_PRICE: "LIVE PRICES, system-fetched. The number comes from here; Google may supply the why, never the price.",
        T_CHAIN: ("OPTIONS CHAIN, system-fetched. Every OI, volume, IV and strike figure comes from here or is "
                  "not stated. implied_move_dollars and implied_move_pct are the at-the-money straddle: the "
                  "move the market prices either way by that expiration. Say it that way; a bare IV "
                  "percentage means nothing to the reader."),
        T_ECON: ("ECONOMIC CALENDAR, system-fetched. Print dates, consensus and actuals come from here, never from memory. "
                 "A row with status past_no_data has NO print in the feed yet: say the number has not reached "
                 "the feed, give consensus and prior as such, and never fill the actual from memory or from the "
                 "previous month."),
        T_HISTORY: "PRICE HISTORY, system-fetched. Any period return or level path comes from here.",
        T_MARGIN: ("MARGIN MATH, computed by the system from the asker's own numbers and live prices. "
                   "Every figure in the answer comes from here: the equity ratio now, the drop from "
                   "entry that triggers a call at each maintenance level, and the assumption it rests on, "
                   "which the answer states."),
        T_RECAP: ("CHAT RECAP, read by the system from every stored message in the window. `sections` "
                  "are notes on consecutive stretches and `messages` is the text itself when it was "
                  "short. Write 3 to 6 arrows on what the room actually talked about, biggest thing "
                  "first, covering the whole window and not only its start. Name members and give "
                  "the tickers and numbers they wrote; `top_tickers` and `top_talkers` are counted "
                  "in code. Nothing outside this block. The system adds a line saying what was "
                  "read, so do not write one. status other than ok: say the recap could not be "
                  "read, and invent nothing."),
        T_FACT: ("REPORT TIME, from a web search the system ran just now for the announced clock "
                 "time of the earnings release and of its call. The system posts what it found as a "
                 "line of the reply: do not restate it, and never give a usual or typical time. "
                 "status other than ok: no announced time was found, so state no clock time."),
        T_EVENT: ("EVENT SEARCH, a web search the system ran just now for exactly the event asked "
                  "about. The system posts what it found as lines of the reply: do not restate them, "
                  "and state no term, price or date of the event that they do not carry. status "
                  "no_data: the search found no report of it, and the system says so. Never confirm "
                  "or deny the event from memory. Any other status: the search did not settle it, so "
                  "search the web yourself and name the publisher."),
        T_STATS: ("PRICE STATISTIC, computed by the system from Yahoo's daily closes. Every level, "
                  "percentage and date comes from here. status other than ok: say the statistic could "
                  "not be computed and why, never fill it in."),
        T_EVENTS: ("RETURNS AFTER EVENTS: the dates from a Google search the system ran, the returns "
                   "computed by the system from Yahoo's daily closes. Every date and return comes "
                   "from here. status other than ok: say what is missing, never fill it in."),
        T_RESEARCH: ("INSTITUTIONAL RESEARCH ON THE TICKER, system-fetched from the bank notes "
                     "the bot ingested. This is the primary source for a view question. One arrow "
                     "per bank view, and every arrow carries the desk's own numbers from the "
                     "`calls`, `earnings`, `insights` and `data_points` fields: the estimate the "
                     "desk expects against the Street figure, the target or margin or cash figure "
                     "it cites, the positioning it flags (consensus long, expectations high after "
                     "the last beat), and what it says would break the call. A direction with no "
                     "number is not an answer, and 'bullish on AI demand' or 'structural tightness' "
                     "is not a reason. Where desks disagree, state the disagreement and what each "
                     "side is counting on. Attribute every view to its bank. Say each view in your "
                     "own plain words, tied to the business line that moves the number (from the "
                     "TICKER SNAPSHOT): never carry a desk's shorthand or an acronym the payload "
                     "does not explain; if you cannot explain a term, leave it out. Answer the "
                     "question asked: on a general stock question an upcoming print is one arrow, "
                     "not the whole answer. A note dated before a print that has since happened "
                     "is a preview: say the print happened and give the result from Google. "
                     "The room's chat is not a source for this. status=no_data: say no bank "
                     "note covers the name and give the public view, never a made-up desk call."),
        T_NEWS: ("RECENT NEWS ON THE TICKER, from a Google search the system ran just now; "
                 "each line is dated and names its publisher. A result, guidance or event here "
                 "supersedes any bank note written before it: if the company has reported, lead "
                 "with what it reported against the estimates. Name the publisher for anything "
                 "you take from it. status=no_data: nothing dated was found; do not fill it in."),
        T_PRIMER: ("BUSINESS PRIMER, a stored plain-English description of the company built from "
                   "a web search. Use its DRIVERS line to say which part of the business is driving "
                   "the figure being discussed (a beat, a guide, a margin, a move) and why: name "
                   "that segment and what it sells, as the reason for the figure, not a list of "
                   "segments, and never a code or acronym."),
        T_SNAPSHOT: ("TICKER SNAPSHOT, system-fetched from Yahoo. What the company does and the "
                     "trading facts on it. Use the figures that bear on the question, each with "
                     "its date where it has one (short interest is exchange-reported twice a "
                     "month). Narrate, never grade: no 'low float', 'liquid', 'squeeze setup', "
                     "'safe' or 'risky'; the reader judges. Use the business line and industry to "
                     "say what drives any metric you discuss. Give an earnings figure as its "
                     "growth first (y/y, or the beat or miss against the estimate, both computed "
                     "here) with the dollar figure beside it; a dollar total alone tells the "
                     "reader nothing."),
        T_AUCTION: ("TREASURY AUCTIONS, system-fetched from TreasuryDirect: results (high yield = "
                    "where it cleared, bid-to-cover, who bought) with the previous auction of the "
                    "same tenor, and the schedule. Authoritative for any auction figure; a market "
                    "yield is not an auction result."),
        T_CHAT: ("CHAT SEARCH, system-fetched from the room's messages for the word the asker "
                 "named. Count and quote from these rows; the search ran, so never say you "
                 "cannot search chat."),
        T_ROOM: ("ROOM POSITIONING, system-fetched from the member trade ledger. Counts are distinct "
                 "members by author_id who LOGGED AN ENTRY (open/add); members_exited is who posted a "
                 "close. The ledger is entry-biased (exits are posted far less often than entries): "
                 "say 'N entered X' and give members_entered_not_exited as an upper bound, "
                 "never as who holds it now; when exits outnumber entries the story is the room "
                 "getting out. Do not add names from chat."),
        T_FANTASY: (
            "LEAGUE STATE, system-fetched from Sleeper for the topic named in the payload. "
            "Authoritative over chat and SQL for that topic. Answer the question that was asked "
            "from it, with the analysis it calls for (a start/sit is a call with the swap and the "
            "projection gap, a matchup read is lineup against lineup, an outlook names the stakes), "
            "not a recital of the rows. If the question needs a slice this payload lacks (draft "
            "picks, waivers, trending adds, another manager's roster), call lookup_fantasy_league "
            "again with that topic rather than answering from this one. "
            "Pre-season standings are all zeros and are not a draft result. "
            "Google may supply player news, injuries and outlooks, never league state. "
            "NUMBERS OR IT IS NOT AN ANSWER: every player you rate carries this "
            "week's projected points, a rank, or a record. For players NOT in this "
            "league (a screenshot of another league, names in the question), call "
            "lookup_fantasy_league topic=projections, which returns this week's "
            "pts_ppr for EVERY NFL player and not just this league's rosters, and "
            "rate them off those. 'Elite', 'high-floor' and 'league-winning' with no "
            "figure beside them are adjectives, not analysis."),
    }.get(tool, f"{tool.upper()}, system-fetched. Authoritative.")
    tail = (" status=error or empty means the source is unavailable: say so; do not fill the gap from memory."
            if status not in ("ok",) else "")
    if has_images:
        # Every prefetch is injected as authoritative, and none of them
        # were fetched by looking at the picture. A screenshot is part of
        # the question whatever it holds: a roster, a bet slip, a chart,
        # a fill, a stat line, an article.
        tail += (" AN IMAGE IS ATTACHED TO THIS TURN and is part of the "
                 "question. This payload was fetched by the system and "
                 "does not describe the image. Read the image and answer "
                 "about what it actually shows; where the two disagree, "
                 "the image is the subject and this payload is background.")
        if tool == T_FANTASY:
            tail += (" Specifically: this payload is the asker's OMNIBETA "
                     "league, so a roster in the image is a different team.")
    if tool == T_RESEARCH and (result or {}).get("status") == "ok":
        # A per-bank digest, not nested JSON: on 2026-09-30 the model
        # summarized "$56.3B / 86.5% GM / $35.71 EPS, JPM expects the
        # guide well above" down to "structural tightness" when it read
        # the raw dump. Figures written out in prose get copied.
        return f"[{lead}{tail}]\n" + render_research(result)[:7000]
    if tool == T_NEWS and (result or {}).get("status") == "ok":
        pubs = ", ".join(s.get("title") or "" for s in result.get("sources") or [] if s.get("title"))
        days = result.get("window_days") or 0
        head = (f"NEWS ON {result.get('symbol')}, the largest events of the last {days} days"
                if days > 7 else "NEWS ON THE US MARKET" if result.get("symbol") == "MARKET"
                else f"NEWS ON {result.get('symbol')}")
        moves = "; ".join(f"{m['date']} {m['pct']:+.1f}%" for m in result.get("moves") or [])
        return (f"[{lead}{tail}]\n{head}:\n{result.get('digest')}"
                + (f"\nLargest one-day moves in that time, from Yahoo's closes: {moves}" if moves else "")
                + (f"\n(searched: {pubs})" if pubs else
                   "\n(the search returned no links: attribute a line only to the publisher it "
                   "names, and do not present a line with no publisher as confirmed)"))
    if tool == T_ROOM_SAID:
        from discord_bot import room_lines as _rl
        return "[" + _rl.inject(result or {}) + "]"
    if tool == T_PRIMER:
        if (result or {}).get("status") == "ok":
            return f"[{lead}{tail}]\nBUSINESS OF {result.get('symbol')}:\n{result.get('primer')}"
        return ""        # not built yet: nothing to say, and nothing to imply
    if tool == T_SNAPSHOT:
        if (result or {}).get("status") == "ok":
            from report.ticker_snapshot import render as _render_snapshot
            return f"[{lead}{tail}]\n" + _render_snapshot(result)
        # A guessed symbol that is a word ("apple") or a fund: one quiet
        # line, not an authoritative "unavailable" block that reads as
        # "there is no data on this company".
        return (f"[TICKER SNAPSHOT: none for {(result or {}).get('symbol') or 'this symbol'} "
                f"({(result or {}).get('status')}); it may be a fund or not a ticker. "
                f"This says nothing about the company.]")
    return f"[{lead}{tail}]\n" + _json.dumps(result, default=str)[:6000]


FRESH_PRINT_DAYS = 3


def fresh_print(snapshot: dict | None, today=None, now=None) -> dict | None:
    """The snapshot's last report when it came out in the last
    FRESH_PRINT_DAYS (New York calendar) and carries an actual and an
    estimate. Failing that, a scheduled report whose time has already
    passed but whose figures Yahoo has not filled yet (the first hours
    after a release): returned with `actual` None, so the notes are still
    marked previews while the print guard, which needs the figure, stays
    off. Else None."""
    from datetime import date, datetime, timedelta, timezone
    from zoneinfo import ZoneInfo
    et_now = (now or datetime.now(timezone.utc)).astimezone(ZoneInfo("America/New_York"))
    today = today or et_now.date()
    growth = (snapshot or {}).get("growth") or {}
    sym = (snapshot or {}).get("symbol")

    def _date(row):
        try:
            return date.fromisoformat(str(row.get("date"))[:10])
        except ValueError:
            return None
    last = growth.get("last_report") or {}
    d = _date(last) if last else None
    if (d and last.get("actual") is not None and last.get("estimate") is not None
            and timedelta(0) <= today - d <= timedelta(days=FRESH_PRINT_DAYS)):
        return {**last, "symbol": sym}
    nxt = growth.get("next_report") or {}
    nd = _date(nxt) if nxt else None
    if nd and nd <= today and today - nd <= timedelta(days=FRESH_PRINT_DAYS):
        released = nd < today or (
            nxt.get("session") == "before the open" and et_now.hour * 60 + et_now.minute >= 570
        ) or (nxt.get("session") == "after the close" and et_now.hour * 60 + et_now.minute >= 975)
        if released:
            return {"date": nxt["date"], "session": nxt.get("session") or "", "actual": None,
                    "estimate": nxt.get("estimate"), "symbol": sym}
    return None


def _is_preview(note: dict, fresh: dict) -> bool:
    """Written before the report: dated earlier, or dated the same day as
    an after-the-close report."""
    pub, rep = str(note.get("published") or "")[:10], str(fresh.get("date") or "")[:10]
    if not pub or not rep:
        return False
    return pub < rep or (pub == rep and fresh.get("session") != "before the open")


def render_research(result: dict) -> str:
    """The research payload as one paragraph per note: bank, date, title,
    then its calls, earnings lines, insights, figures, trade ideas and
    risks about the ticker, each on its own line."""
    sym = result.get("symbol") or ""
    out = [f"BANK RESEARCH ON {sym}, last {result.get('days', 14)} days, "
           f"{len(result.get('notes') or [])} notes from {', '.join(result.get('banks') or [])}."]
    fresh = result.get("fresh_print") or {}
    if fresh:
        # 2026-09-30/10-01: MU was answered twice from "bullish into the
        # print" previews after it had reported. Marked in code, from the
        # report date, so the label does not depend on the model noticing.
        when = f"{fresh['date']} {fresh.get('session', '')}".rstrip()
        if fresh.get("actual") is not None and fresh.get("estimate") is not None:
            head = (f"RESULTS ARE OUT: {sym} reported {when}: EPS ${fresh['actual']:,.2f} vs "
                    f"${fresh['estimate']:,.2f} estimated.")
        else:
            # the clock knows the scheduled time, not the release (2026-11-17, NVDA)
            head = (f"{sym} WAS DUE TO REPORT {when} AND THAT TIME HAS PASSED. No feed carries the "
                    "result yet: state a result only when a news line gives its figures.")
        out.append(head + " Notes marked PREVIEW were written before that report: give them as "
                   "what the desks expected, set against the result, never as the outlook into a "
                   "print still to come.")
    for n in result.get("notes") or []:
        tag = " PREVIEW, written before the report" if fresh and _is_preview(n, fresh) else ""
        out.append(f"\n{n.get('source')} ({n.get('published')}){tag}: {n.get('title')}")
        for c in n.get("calls") or []:
            pt = c.get("price_target")
            bits = [c.get("action"), c.get("rating"),
                    f"PT {pt}" if pt and str(pt).upper() != "N/A" else None,
                    f"{c['conviction']} conviction" if c.get("conviction") else None]
            head = " · ".join(b for b in bits if b and b != "N/A")
            out.append(f"  call: {head}. {c.get('rationale') or ''}".rstrip())
        for e in n.get("earnings") or []:
            out.append(f"  earnings: {e}")
        for i in n.get("insights") or []:
            out.append(f"  insight: {i}")
        for d in n.get("data_points") or []:
            ctx = f" ({d['context']})" if d.get("context") else ""
            out.append(f"  figure: {d.get('figure')} {d.get('metric')}{ctx}")
        for t in n.get("trade_ideas") or []:
            out.append(f"  trade idea: {t.get('description')}. {t.get('rationale') or ''} "
                       f"Risk: {t.get('risk') or 'not stated'}.")
        for r in n.get("risks") or []:
            out.append(f"  risk: {r}")
    return "\n".join(out)


# A group the room names instead of a ticker -> its bellwethers, a stock
# first (the news search runs on it), the group's ETF last.
SECTOR_BASKETS: list[tuple["re.Pattern", list[str]]] = [
    (re.compile(r"\b(?:memory|dram|nand|hbm)\b"), ["MU", "SNDK", "WDC", "STX"]),
    (re.compile(r"\b(?:semis?|semiconductors?|chips?|chip\s+stocks)\b"), ["NVDA", "AVGO", "AMD", "SMH"]),
    (re.compile(r"\b(?:banks?|financials)\b"), ["JPM", "BAC", "GS", "XLF"]),
    (re.compile(r"\b(?:energy|oil\s+stocks|oil\s+names)\b"), ["XOM", "CVX", "XLE"]),
    (re.compile(r"\b(?:software|saas)\b"), ["MSFT", "CRM", "NOW", "IGV"]),
    (re.compile(r"\b(?:homebuilders?|housing\s+stocks)\b"), ["DHI", "LEN", "XHB"]),
    (re.compile(r"\b(?:quantum)\b"), ["IONQ", "RGTI", "QBTS"]),
    (re.compile(r"\b(?:nuclear|uranium)\b"), ["CCJ", "OKLO", "SMR"]),
    (re.compile(r"\b(?:solar)\b"), ["FSLR", "ENPH", "TAN"]),
    (re.compile(r"\b(?:biotech)\b"), ["XBI", "IBB"]),
    # "why is crypto dropping" (2026-10-18 audit A22: no price, no news)
    (re.compile(r"\b(?:crypto|cryptos|coins|alts|altcoins|bitcoin)\b"), ["BTC", "ETH", "SOL"]),
]


def sector_basket(ql: str) -> list[str]:
    for rx, syms in SECTOR_BASKETS:
        if rx.search(ql or ""):
            return list(syms)
    return []


# Double quotes, or single quotes that are not apostrophes ("Abe's crew
# said 'slam'" must give slam, not "s crew said ").
_QUOTED_RE = re.compile(r"[\"“]([^\"”]{2,30})[\"”]|(?<![A-Za-z])['‘]([^'’]{2,30})['’](?![A-Za-z])")
_SAID_WORD_RE = re.compile(
    r"\b(?:say|says|said|saying|type[ds]?|post(?:s|ed)?|use[ds]?|call(?:s|ed)?)\s+"
    r"(?:the\s+word\s+)?([a-z][a-z0-9]{2,20})\b", re.I)
_NOT_TERMS = {"that", "this", "something", "anything", "about", "it", "the", "what", "when"}


def _quoted_term(q: str) -> str:
    """The word a chat-count question asks about: quoted, or after say/said."""
    m = _QUOTED_RE.search(q or "")
    if m:
        return (m.group(1) or m.group(2)).strip()
    m = _SAID_WORD_RE.search(q or "")
    if m and m.group(1).lower() not in _NOT_TERMS:
        return m.group(1)
    return ""


_PROPER_RE = re.compile(r"(?<![.!?]\s)(?<!^)\b([A-Z][a-zA-Z]{3,})\b")


def subject_terms(question: str) -> list[str]:
    """Tickers and proper names the asker's own words name: the subjects an
    earlier answer may already have covered."""
    q = _last_line(question)
    out = [t for t in extract_tickers(q, lowercase=False) if t.lower() not in _COMMON_WORDS]
    for m in _PROPER_RE.finditer(q):
        w = m.group(1)
        if w.lower() not in _COMMON_WORDS and w not in out:
            out.append(w)
    return out[:4]


_AUCTION_RE = re.compile(r"\b(?:auction|auctions|bid[\s-]*to[\s-]*cover|tailed|stop[\s-]*through)\b", re.I)
_TENOR_RE = re.compile(r"\b(\d{1,2})\s*(?:-\s*)?(?:year|yr|y)\b|\b(\d{1,2})\s*(?:-\s*)?(?:week|wk)\b", re.I)


# An auction is a Treasury one only with a tenor or a bond word: "how much
# did the Christie's auction make" is not.
_TREASURY_WORD_RE = re.compile(
    r"\b(?:treasury|treasuries|bonds?|notes?|bills?|tips|tail(?:ed)?|bid[\s-]*to[\s-]*cover"
    r"|stop[\s-]*through|refunding)\b", re.I)


def auction_term(q: str) -> str:
    """'10-Year' from "10y auction", '13-Week' from "13 week bills", else ''."""
    m = _TENOR_RE.search(q or "")
    if not m:
        return ""
    return f"{m.group(1)}-Year" if m.group(1) else f"{m.group(2)}-Week"
