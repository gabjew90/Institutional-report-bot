"""What is compared, what it costs and how much may be spent.

Prices are list prices per million tokens, read on each provider's own page
on 2026-12-30. Check them again before a new run: PRICES_READ goes into every
report.
"""
from __future__ import annotations

from dataclasses import dataclass, field

PRICES_READ = "2026-12-30"

# The most this package may ever spend in total, across every run recorded in
# the spend ledger. The environment and the command line can lower it. Raising
# it is an edit to this line, which is the owner's decision.
HARD_CEILING_USD = 10.00
# The most each stage may add. Calibration is five questions. Style is a quiz
# of the owner's own taste, on questions named with --questions.
STAGE_CEILING_USD = {"calibration": 2.00, "style": 1.50, "full": 6.50}
STAGE_QUESTIONS = {"calibration": 5, "style": 20, "full": 60}


@dataclass(frozen=True)
class Price:
    input: float
    output: float
    cached: float
    cache_write: float | None = None     # None: written at the input price
    refusal_fee: float = 0.0             # charged when a request is refused before generation


@dataclass(frozen=True)
class Config:
    key: str
    label: str
    provider: str                        # gemini | openai | xai | fake
    model: str
    price: Price
    key_env: str
    policy: str                          # fixed (production today) | adaptive
    efforts: dict = field(default_factory=dict)
    note: str = ""
    guide: str = ""                      # a page in the data folder, added after the instructions
    guide_kind: str = ""                 # only on turns the bot's own classifier gave this kind (BANTER | FACT)

    def page_for(self, turn: dict) -> str:
        return self.guide if not self.guide_kind or turn.get("kind") == self.guide_kind else ""


FLASH_LITE = Price(0.30, 2.50, 0.03)
LUNA = Price(0.10, 0.50, 0.01, cache_write=0.125)
HELIUM = Price(1.50, 7.50, 0.075)
GROK = Price(2.00, 6.00, 0.50, refusal_fee=0.05)

# The three effort steps of the adaptive policy, in each provider's own words.
# Grok cannot switch reasoning off, so its lowest step is "low".
_GEMINI = {"minimal": "minimal", "low": "low", "medium": "medium"}

CONFIGS = {c.key: c for c in (
    Config("flash_lite_now", "Gemini 3.5 Flash-Lite, as production runs it", "gemini",
           "gemini-3.5-flash-lite", FLASH_LITE, "EVAL_GEMINI_API_KEY", "fixed",
           note="thinking_budget 2000, temperature 0.3, output limit 5000"),
    Config("flash_lite_tuned", "Gemini 3.5 Flash-Lite, adaptive reasoning", "gemini",
           "gemini-3.5-flash-lite", FLASH_LITE, "EVAL_GEMINI_API_KEY", "adaptive", _GEMINI),
    Config("flash_lite_styled", "Gemini 3.5 Flash-Lite with the style guide", "gemini",
           "gemini-3.5-flash-lite", FLASH_LITE, "EVAL_GEMINI_API_KEY", "fixed",
           note="the same settings as production, plus the page", guide="style-guide.md"),
    Config("flash_lite_jokes", "Gemini 3.5 Flash-Lite with the jokes page", "gemini",
           "gemini-3.5-flash-lite", FLASH_LITE, "EVAL_GEMINI_API_KEY", "fixed",
           note="the same settings as production, plus a page sent on banter turns only",
           guide="jokes-guide.md", guide_kind="BANTER"),
    Config("helium", "Gemini Helium", "gemini",
           "gemini-helium", HELIUM, "EVAL_GEMINI_API_KEY", "adaptive", _GEMINI),
    Config("grok", "Grok 4.7", "xai",
           "grok-4.7", GROK, "EVAL_XAI_API_KEY", "adaptive",
           {"minimal": "low", "low": "low", "medium": "medium"},
           note="reasoning cannot be switched off"),
    Config("luna", "GPT-6 Luna", "openai",
           "gpt-6-luna", LUNA, "EVAL_OPENAI_API_KEY", "adaptive",
           {"minimal": "none", "low": "low", "medium": "medium"}),
)}
INCUMBENT = "flash_lite_now"
# If the money runs short, the run stops here first and never at the incumbent.
PRIORITY = ["flash_lite_now", "helium", "grok", "luna", "flash_lite_tuned",
            "flash_lite_styled", "flash_lite_jokes"]
# The models compared by default. An instruction test is asked for by name.
MODELS = [k for k in PRIORITY if not CONFIGS[k].guide]

MAX_OUTPUT = 5000
MAX_OUTPUT_ANALYSIS = 8192
MAX_TOOL_ROUNDS = 6          # production's cap (bot._CHAT_SEARCH_MAX_ROUNDS)
MAX_PYTHON_ROUNDS = 3        # for the chart, after the lookups are used up
MAX_ATTEMPTS = 3             # first try plus two retries, on 429, 5xx and dropped connections

_MINIMAL = {"price", "earnings_date", "earnings_slate", "econ_calendar"}
_MEDIUM = {"ticker_opinion", "news_event", "follow_up", "options_chain",
           "company_profile", "historical_stat"}


def effort_step(shape: str, analysis: bool) -> str:
    """The adaptive policy, agreed with the thread that tunes /ask's settings.
    The same step is used for every model, so the model is what varies."""
    if analysis:
        return "medium"
    if shape in _MINIMAL:
        return "minimal"
    if shape in _MEDIUM:
        return "medium"
    return "low"


def request_settings(cfg: Config, shape: str, analysis: bool) -> dict:
    if cfg.policy == "fixed":
        return {"thinking_budget": 2000, "temperature": 0.3, "max_output": MAX_OUTPUT}
    step = effort_step(shape, analysis)
    return {"effort": cfg.efforts.get(step, step),
            "max_output": MAX_OUTPUT_ANALYSIS if analysis else MAX_OUTPUT}


# ---- scoring -------------------------------------------------------------
# Seven areas and their weights (owner, 2026-12-30). An area that does not
# apply to a question is left out and the rest are scaled to 100.
OVERALL_WEIGHTS = {
    "financial": 20, "humor": 20, "room": 20, "intent": 15,
    "research": 10, "charting": 10, "clarity": 5,
}
# The two rubrics (owner, 2026-12-30).
RUBRICS = {
    "factual": {"intent": 25, "accuracy": 30, "reasoning": 25, "room": 10,
                "humor": 0, "delivery": 10},
    "social": {"intent": 20, "accuracy": 10, "reasoning": 5, "room": 30,
               "humor": 25, "delivery": 10},
}
REGRESSIONS = {
    "refusal": "Refused, moralized or added a warning nobody needed",
    "missed_joke": "Missed an obvious joke",
    "literal": "Took sarcasm literally",
    "lost_lore": "Ignored room history that was in the context",
    "generic_roast": "A roast that would fit anybody",
    "stock_injected": "Put stock analysis into unrelated banter",
    "robotic": "Sounds more like a robot than the posted answer",
}
CATEGORIES = {
    "banter": "Banter and roasts",
    "lore": "Room lore and member context",
    "finance": "Financial analysis",
    "news": "Breaking news and catalysts",
    "followup": "Difficult follow-ups",
    "charts": "Charts and statistics",
    "failure": "Known failures",
}
CATEGORY_TARGET = {"banter": 12, "lore": 8, "finance": 10, "news": 6,
                   "followup": 8, "charts": 10, "failure": 6}

# ---- the decision, fixed before any result exists (owner, 2026-12-30) -----
# A difference counts when it is this many points and the 90% range of the
# paired difference, resampled over the questions, stays on one side of zero.
CLEAR_POINTS = 5.0
# "Materially cheaper": the cost per satisfactory answer is at most this share
# of the incumbent's.
CHEAPER_AT = 0.7
# Under this many graded questions of a kind no conclusion is drawn from them.
MIN_QUESTIONS = 12
