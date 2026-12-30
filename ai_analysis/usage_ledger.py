"""One row per Gemini call, whoever made it (2026-09-29).

Until now only the PDF pipeline wrote down what it spent. The /ask
pipeline, the profile refresh, the alert-channel trade classifier, the
member trade batches, the screenshot OCR and the racism tagger all
called Gemini without a record, so the monthly bill could only be
split by feature with estimates from call counts. Every live client is
now built with `make_client(caller)`, which wraps the client's
generate_content (sync and async) so each response's usage_metadata
lands in `gemini_calls` with the caller's name. `db.gemini_spend(days)`
turns that into dollars per feature; /status shows the last 7 days.

Recording never raises: a ledger failure must not fail the call it
was measuring.

`as_caller(name)` narrows the label inside one client, e.g. the PDF
client records `pdf_triage` and `pdf_deep` separately.

Every call is counted, the tests' and probes' included (2026-12-16). A
second process may not write the live database, so its rows go to a file
beside it, which `db.gemini_spend` adds in as development spending.
`use_side_file()` sends them there from the start. Embeddings
carry no token count in the API's reply, so `record_embedding` estimates
one from the text's length.

The same wrappers adapt each request to its model (`modernize_config`):
no sampling fields from Gemini 3.5 on, a thinking level instead of a
budget from 3.6 on. Older models get requests unchanged.

`begin_turn()` collects the calls of one /ask turn (2026-12-30): each row
carries the turn's id in `ref`, and the turn's ledger record and ask log
say what every call used, thinking included, and why it stopped.
"""
from __future__ import annotations

import contextvars
import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger(__name__)

_caller_var: contextvars.ContextVar[str] = contextvars.ContextVar(
    "gemini_caller", default="")

# USD per million tokens (input, output), AI Studio paid tier. Thinking
# tokens bill as output. Prefix match so a dated or -preview variant
# prices like its family; an unknown model prices at the 3.1 rates and
# is reported with its own name so the gap is visible.
# Source: Google's pricing page (ai.google.dev/gemini-api/docs/pricing),
# Standard tab, paid tier, read 2026-12-10.
PRICES_PER_M: dict[str, tuple[float, float]] = {
    "gemini-3.1-flash-lite": (0.25, 1.50),
    "gemini-3.5-flash-lite": (0.30, 2.50),
    # the nightly room-outcome judge (config.room_outcome_model). An
    # introductory rate: see PRICE_CHANGES for what replaces it.
    "gemini-3.8-flash": (0.75, 3.75),
    # the pulse's theme grouping (report/theme_clusterer.py). The embedding
    # rate matches the bill in NOTES.md: 6.9M tokens, $1.03.
    "gemini-embedding-001": (0.15, 0.0),
    "gemini-2.5-flash-lite": (0.10, 0.40),
}
# A price that changes on a known day: model -> [(first day, input,
# output)], oldest first. A call on or after a day is priced at that
# day's rate. The page gives 3.8 Flash's rate "through December 31,
# 2026" and the doubled one "starting January 1, 2027".
PRICE_CHANGES: dict[str, list[tuple[str, float, float]]] = {
    "gemini-3.8-flash": [("2027-01-01", 1.50, 7.50)],
}
_DEFAULT_PRICE = (0.25, 1.50)


def _family(model: str) -> str | None:
    """The table's key for a model: the longest key it starts with, so a
    "-lite" model is never priced as the model it is the lite form of."""
    m = (model or "").lower()
    return max((k for k in PRICES_PER_M if m.startswith(k)), key=len, default=None)


def price_per_m(model: str, day: str | None = None) -> tuple[float, float]:
    """(input, output) USD per million tokens for a call made on `day`
    (YYYY-MM-DD, the ledger's UTC date). With no day, the first rate."""
    k = _family(model)
    if k is None:
        return _DEFAULT_PRICE
    price = PRICES_PER_M[k]
    for start, pi, po in PRICE_CHANGES.get(k, ()):
        if day and str(day)[:10] >= start:
            price = (pi, po)
    return price


def cost_usd(model: str, input_tokens: int, output_tokens: int,
             day: str | None = None) -> float:
    pi, po = price_per_m(model, day)
    return (input_tokens or 0) / 1e6 * pi + (output_tokens or 0) / 1e6 * po


def usage_of(response) -> dict | None:
    """Token counts from a response, or None when it carries none."""
    um = getattr(response, "usage_metadata", None)
    if um is None:
        return None
    g = lambda k: int(getattr(um, k, 0) or 0)  # noqa: E731
    return {
        # What Google's own tools (search, Python) feed back to the model is
        # billed as input and reported apart from the prompt. Left out until
        # 2026-12-30: on days with such calls the bill showed 5% to 13% more
        # input than the ledger, with output and cached input equal to the token.
        "input_tokens": g("prompt_token_count") + g("tool_use_prompt_token_count"),
        "output_tokens": g("candidates_token_count") + g("thoughts_token_count"),
        "thinking_tokens": g("thoughts_token_count"),
        "cached_tokens": g("cached_content_token_count"),
    }


def total_tokens(response) -> int:
    """Input, output and thinking of one response, for a budget tally."""
    u = usage_of(response)
    return u["input_tokens"] + u["output_tokens"] if u else 0


class Turn:
    """One /ask turn's calls, in the order they finished."""
    __slots__ = ("id", "calls")

    def __init__(self):
        # also the id of the turn's record in /data/ask-ledger/
        self.id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")[:-3]
        self.calls: list[dict] = []

    def summary(self) -> str:
        """The ask log's Tokens line. `ask` is the model that writes the
        answer, the rest are the helpers around it."""
        if not self.calls:
            return ""
        main = [c for c in self.calls if c["caller"] == "ask"]
        rest = [c for c in self.calls if c["caller"] != "ask"]
        steps = "; ".join(
            f"{c['input']:,} in, {c['thinking']:,} thinking, {c['output']:,} out"
            + (f" ({c['finish']})" if c["finish"] not in ("", "STOP") else "")
            for c in main)
        bits = [f"id {self.id}", f"answer calls {len(main)}" + (f": {steps}" if steps else "")]
        if rest:
            bits.append(f"helper calls {len(rest)}: {sum(c['input'] for c in rest):,} in, "
                        f"{sum(c['thinking'] + c['output'] for c in rest):,} out")
        return " · ".join(bits)


_turn_var: contextvars.ContextVar[Turn | None] = contextvars.ContextVar(
    "gemini_turn", default=None)


def begin_turn() -> Turn:
    """Start collecting. Tasks and threads started from here on write to the
    same turn, because a context copy keeps the reference."""
    turn = Turn()
    _turn_var.set(turn)
    return turn


def current_turn() -> Turn | None:
    return _turn_var.get()


def _note_call(turn: Turn, caller: str, model: str, response, config, ms: int | None) -> None:
    um = getattr(response, "usage_metadata", None)
    g = lambda k: int(getattr(um, k, 0) or 0)  # noqa: E731
    try:
        fr = response.candidates[0].finish_reason
        finish = getattr(fr, "name", None) or str(fr or "")
    except (AttributeError, IndexError, TypeError):
        finish = "no candidate"
    tc = _get(config, "thinking_config") if config is not None else None
    level = _get(tc, "thinking_level") if tc is not None else None
    turn.calls.append({
        "caller": caller, "model": model, "input": g("prompt_token_count"),
        "cached": g("cached_content_token_count"), "thinking": g("thoughts_token_count"),
        "output": g("candidates_token_count"),
        # what Google's own tools (search, Python) fed back to the model
        "tool_input": g("tool_use_prompt_token_count"),
        "finish": finish, "ms": ms,
        "thinking_level": getattr(level, "value", level),
        "thinking_budget": _get(tc, "thinking_budget") if tc is not None else None,
        "max_output": _get(config, "max_output_tokens") if config is not None else None})


_side_file: Path | None = None


def side_file_path() -> Path:
    """Beside the database: /data on the worker."""
    from config import settings
    return Path(settings.db_path).resolve().parent / "gemini-side-calls.jsonl"


def use_side_file(path: Path | str | None = None) -> None:
    """For a process that is not the bot: its calls go to a file."""
    global _side_file
    _side_file = Path(path) if path else side_file_path()


def write_side_row(row: dict) -> None:
    """One call as a line, whoever measured it (scripts/ask_live.py stubs the
    database's own recorder and hands its rows here)."""
    at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    with open(_side_file or side_file_path(), "a", encoding="utf-8") as f:
        f.write(json.dumps({"called_at": at, **row}) + "\n")


def side_rows(since: str) -> list[dict]:
    """The file's calls at or after `since` ("YYYY-MM-DD HH:MM:SS", UTC)."""
    out = []
    try:
        for line in side_file_path().read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if str(row.get("called_at") or "") >= since:
                out.append(row)
    except OSError:
        pass
    return out


def _store(row: dict) -> None:
    if _side_file is not None:
        write_side_row(row)
        return
    import db
    try:
        db.record_gemini_call(**row)
    except db.LiveDatabaseError:      # a script beside the bot that did not ask for the side file
        write_side_row(row)


def record(caller: str, model: str, response, ref: str | None = None,
           config=None, ms: int | None = None) -> None:
    turn = _turn_var.get()
    if turn is not None:
        ref = ref or turn.id
        try:
            _note_call(turn, caller or "unknown", model or "", response, config, ms)
        except Exception as e:
            log.debug(f"gemini ledger: turn note failed ({e})")
    try:
        u = usage_of(response)
        if not u:
            return
        _store({"caller": caller or "unknown", "model": model or "", "ref": ref, **u})
    except Exception as e:  # never fail the measured call
        log.debug(f"gemini ledger: record failed ({e})")


def record_embedding(caller: str, model: str, strings: list[str]) -> None:
    """An embedding request, at four characters a token."""
    try:
        _store({"caller": caller, "model": model, "ref": "estimated",
                "input_tokens": sum(len(s) for s in strings) // 4, "output_tokens": 0,
                "thinking_tokens": 0, "cached_tokens": 0})
    except Exception as e:
        log.debug(f"gemini ledger: record failed ({e})")


class as_caller:
    """Label every call made inside the block `name`. Works under both
    `with` and `async with`, so it can share an `async with limiter, ...`
    line without re-indenting the call."""

    def __init__(self, name: str):
        self.name = name
        self._tok = None

    def __enter__(self):
        self._tok = _caller_var.set(self.name)
        return self

    def __exit__(self, *exc):
        _caller_var.reset(self._tok)
        return False

    async def __aenter__(self):
        return self.__enter__()

    async def __aexit__(self, *exc):
        return self.__exit__(*exc)


def _model_arg(args, kwargs) -> str:
    m = kwargs.get("model")
    if m is None and args:
        m = args[0]
    return str(m or "")


# Deprecated request parameters. Two cut-offs, because Google set two.
# Sampling (corrected 2026-12-30): Gemini 3.5 Flash, 3.5 Flash-Lite and
# everything newer ignore temperature/top_p/top_k and answer 200 with no
# warning (ai.google.dev, "What's new in Gemini 3.6 Flash and 3.5
# Flash-Lite"). This file said 3.5 still honoured them, so /ask's 0.3, its
# classifier's 0 and its retry's 0.7 looked like settings and were none.
# They are dropped here so a request shows what the model acts on. Models
# before 3.5 honour them: OCR at 0 and the profile writer's warmer retry run
# on 3.1 and are unchanged.
# Thinking: from 3.6 on a budget becomes a level, and newer models refuse a
# budget with a 400. 3.5 Flash-Lite still takes a budget, and changing its
# budgets to levels changes how long it thinks, so that waits for a test.
_SAMPLING_FIELDS = ("temperature", "top_p", "top_k")
_SAMPLING_IGNORED_FROM = (3, 5)
_LEGACY_BEFORE = (3, 6)
_logged_models: set[str] = set()


def _version(model: str) -> tuple[int, int] | None:
    import re
    m = re.match(r"(?:models/)?gemini-(\d+)(?:\.(\d+))?", (model or "").lower())
    return (int(m.group(1)), int(m.group(2) or 0)) if m else None


def needs_modern_params(model: str) -> bool:
    """True for Gemini 3.6 and later, and for an unversioned Gemini alias
    ("gemini-flash-latest"), which points at the newest model. Anything
    else is left alone."""
    v = _version(model)
    if v is None:
        name = (model or "").lower().removeprefix("models/")
        return name.startswith("gemini-")
    return v >= _LEGACY_BEFORE


def ignores_sampling(model: str) -> bool:
    """True for Gemini 3.5 and later, and for an unversioned alias."""
    v = _version(model)
    return v >= _SAMPLING_IGNORED_FROM if v else needs_modern_params(model)


def level_for_budget(budget: int | None) -> str | None:
    """None for a dynamic budget (-1) or none at all: the model default."""
    if budget is None or budget < 0:
        return None
    if budget == 0:
        return "MINIMAL"
    if budget <= 1024:
        return "LOW"
    if budget <= 8192:
        return "MEDIUM"
    return "HIGH"


def _get(obj, key):
    return obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)


def _with(obj, update: dict):
    if isinstance(obj, dict):
        out = dict(obj)
        out.update(update)
        return {k: v for k, v in out.items() if v is not None}
    return obj.model_copy(update=update)


def modernize_config(model: str, config):
    """The request config the model acts on. Unchanged for models before
    3.5 and for unknown names; never raises (the call then goes as built)."""
    if config is None or not ignores_sampling(model):
        return config
    try:
        update = {f: None for f in _SAMPLING_FIELDS if _get(config, f) is not None}
        tc = _get(config, "thinking_config")
        if (tc is not None and _get(tc, "thinking_budget") is not None
                and needs_modern_params(model)):
            level = _get(tc, "thinking_level") or level_for_budget(_get(tc, "thinking_budget"))
            if isinstance(tc, dict):
                update["thinking_config"] = _with(tc, {"thinking_budget": None,
                                                       "thinking_level": level})
            else:
                # rebuilt, not copied, so the level string is validated
                # into the SDK's enum
                fields = {k: v for k, v in tc.model_dump(exclude_none=True).items()
                          if k not in ("thinking_budget", "thinking_level")}
                if level is not None:
                    fields["thinking_level"] = level
                update["thinking_config"] = type(tc)(**fields)
        if not update:
            return config
        if model not in _logged_models:
            _logged_models.add(model)
            log.info(f"gemini params: {model} gets no sampling fields"
                     + (" and a thinking level instead of a budget"
                        if needs_modern_params(model) else ""))
        return _with(config, update)
    except Exception as e:
        log.warning(f"gemini params: could not adapt the config for {model}: {e}")
        return config


def _adapt(args, kwargs):
    model = _model_arg(args, kwargs)
    if "config" in kwargs:
        kwargs = {**kwargs, "config": modernize_config(model, kwargs["config"])}
    elif len(args) >= 3:
        args = (*args[:2], modernize_config(model, args[2]), *args[3:])
    return args, kwargs


def _config_arg(args, kwargs):
    return kwargs["config"] if "config" in kwargs else (args[2] if len(args) >= 3 else None)


def instrument(client, caller: str):
    """Wrap `client.models.generate_content` and the aio twin so every
    response is recorded under `caller` (or the `as_caller` label)."""
    # Each side is wrapped only when present: a test double standing in
    # for genai.Client may carry neither, and instrumenting must never
    # be the reason a client fails to build.
    aio = getattr(getattr(client, "aio", None), "models", None)
    orig_async = getattr(aio, "generate_content", None)
    if orig_async is not None:
        async def gen_async(*args, **kwargs):
            args, kwargs = _adapt(args, kwargs)
            t0 = time.monotonic()
            resp = await orig_async(*args, **kwargs)
            record(_caller_var.get() or caller, _model_arg(args, kwargs), resp,
                   config=_config_arg(args, kwargs), ms=int((time.monotonic() - t0) * 1000))
            return resp
        aio.generate_content = gen_async

    sync = getattr(client, "models", None)
    orig_sync = getattr(sync, "generate_content", None)
    if orig_sync is not None:
        def gen_sync(*args, **kwargs):
            args, kwargs = _adapt(args, kwargs)
            t0 = time.monotonic()
            resp = orig_sync(*args, **kwargs)
            record(_caller_var.get() or caller, _model_arg(args, kwargs), resp,
                   config=_config_arg(args, kwargs), ms=int((time.monotonic() - t0) * 1000))
            return resp
        sync.generate_content = gen_sync

    try:
        client._ledger_caller = caller
    except Exception:
        pass
    return client


def make_client(caller: str, api_key: str | None = None):
    """A google-genai Client whose calls are recorded under `caller`."""
    from google import genai
    from config import settings
    return instrument(genai.Client(api_key=api_key or settings.google_api_key), caller)
