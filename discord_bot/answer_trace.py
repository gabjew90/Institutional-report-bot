"""Where every fact in a posted /ask answer came from, worked out in code
(2026-11-29, owner: the evidence-ledger plan, step 0).

The audits had no number to measure a change by. The outcome measure counts
answers the asker corrected or asked again, and three audits in a row it read
0 while the room had corrected the bot. Most wrong answers are never
corrected. This module looks at what was posted instead: for each answer it
lists the facts of three kinds an audit checks by hand, and says whether each
one is in what the turn saw.

- figures: every number in a line the model wrote, against the tool
  payloads, the injected blocks, Google's backed passages, the chat context
  and the question (`figure_provenance.check`, the same matcher and the same
  allowance for arithmetic on the asker's figures as the live guard)
- denials: a sentence that says something does not exist ("there's no real
  news", "holds no stake"), against the turn's own data only, never the chat
  (`absence_claims`)
- quotes: a span in double quotes of two words or more, against everything
  the turn saw, chat included, after case and punctuation are set aside

Lines that code posted (an answer block, the stock body, a desk line) are
counted apart and not checked: they are rendered from the payloads, and a
growth rate code computed from two of them is in no payload as written.

`trace` returns the counts and the facts with no source. Phase 10 of /ask
writes them on the ask log's Trace line, and `write_ledger` keeps the whole
turn (every tool result in full, the injected blocks, the grounding passages)
in /data/ask-ledger/, on the worker only: the ask log copy on pulse-data
keeps its current contents. Pure functions apart from `write_ledger`, and
total: a failure inside gives an empty trace, never an exception.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

log = logging.getLogger(__name__)

# the lines under an answer that are not part of it
_FOOTER_RE = re.compile(
    r"^\s*(?:Sources?:|Data:|\[\d+\]\s|→?\s*⚠️|_?Not financial advice|NFA\b|Evidence:)", re.I)
# a quote opens at the start of a line or after a space, bracket or bold
# marker, so an inch mark ("a 65\" TV") does not open one
_QUOTE_RE = re.compile(r"(?:(?<=^)|(?<=[\s(\[*]))[\"“]([^\"“”\n]{3,240})[\"”]", re.M)
LEDGER_DAYS = 45


def _norm(s: str) -> str:
    """Lowercase words only: quotes, apostrophes, dashes and markdown set aside."""
    s = (s or "").lower().replace("’", "'").replace("‘", "'")
    s = re.sub(r"\*\*|__|`", "", s)
    return " ".join(re.findall(r"[a-z0-9$%]+(?:'[a-z]+)?", s))


def body(answer: str) -> str:
    """The answer without the footers and the unverified-hedge line."""
    out = []
    for line in (answer or "").splitlines():
        if _FOOTER_RE.match(line):
            continue
        out.append(line)
    return "\n".join(out).strip()


def code_lines(meta: dict) -> list[str]:
    """Every line code posted this turn: answer blocks, the stock body and
    its desk lines."""
    out: list[str] = []
    for b in (meta or {}).get("answer_blocks") or []:
        out += [ln for ln in b.get("lines") or [] if ln]
    sb = (meta or {}).get("stock_body") or {}
    out += [ln for ln in sb.get("lines") or [] if ln]
    for d in sb.get("desks") or []:
        if isinstance(d, dict) and d.get("line"):
            out.append(d["line"])
    # members' messages posted as written (discord_bot/room_lines.py)
    out += [ln for ln in (meta or {}).get("room_said_lines") or [] if ln]
    # where the market stands, on a news turn about a coin, fund or index
    # (discord_bot/market_direction.py)
    if (meta or {}).get("market_line"):
        out.append(meta["market_line"])
    return out


def _split(text: str) -> list[str]:
    return [p for p in re.split(r"\n\s*\n|\n(?=\s*→)", text or "") if p.strip()]


def quotes(text: str) -> list[str]:
    """Spans in double quotes of two words or more."""
    out = []
    for m in _QUOTE_RE.finditer(text or ""):
        q = m.group(1).strip()
        if len(_norm(q).split()) >= 2:
            out.append(q)
    return out


def trace(answer: str, evidence: str, *, data_evidence: str = "",
          posted: list[str] | None = None, question: str = "") -> dict:
    """The facts in `answer` and which of them have a source.

    `evidence`: everything the turn saw (payloads, injected blocks, backed
    passages, chat context, question). `data_evidence`: the same without the
    chat context and the bot's earlier answers, for denials. `posted`: the
    lines code wrote. `question`: the asker's own words, for arithmetic."""
    out = {"lines": 0, "code": 0, "figures": 0, "unsourced_figures": [],
           "denials": 0, "unsourced_denials": [], "quotes": 0, "unsourced_quotes": []}
    try:
        from discord_bot import absence_claims, figure_provenance
        posted_norm = {_norm(p) for p in posted or [] if _norm(p)}
        lines = _split(body(answer))
        model_lines = []
        for ln in lines:
            if _norm(ln) in posted_norm:
                out["code"] += 1
            else:
                model_lines.append(ln)
        out["lines"] = len(lines)
        text = "\n\n".join(model_lines)
        if not text:
            return out
        rep = figure_provenance.check(text, evidence or "", question or "")
        out["figures"] = len(rep.figures)
        out["unsourced_figures"] = [f.token for f in rep.unsourced]
        dens = absence_claims.denials(text)
        out["denials"] = len(dens)
        out["unsourced_denials"] = [s for s, noun in dens
                                    if not absence_claims.supported(noun, data_evidence or "")]
        qs = quotes(text)
        # the bot's own earlier answers are in the prompt, and a quote it
        # made up before must not back the same quote now
        ev = _norm("\n".join(ln for ln in (evidence or "").splitlines()
                             if not ln.lstrip().startswith("[YOU said earlier")))
        out["quotes"] = len(qs)
        out["unsourced_quotes"] = [q for q in qs if _norm(q) not in ev]
    except Exception as e:  # the measure must never take an answer down
        log.warning(f"answer trace failed (non-fatal): {type(e).__name__}: {e}")
        out["error"] = type(e).__name__
    return out


def clean(t: dict) -> bool:
    """No fact without a source."""
    return not (t.get("unsourced_figures") or t.get("unsourced_denials")
                or t.get("unsourced_quotes"))


def _clip(s: str, n: int = 60) -> str:
    s = " ".join((s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


def summary(t: dict, ledger_id: str = "") -> str:
    """The ask log's Trace line, one line, read back by scripts/ask_trace.py."""
    if not t:
        return ""
    bits = [f"id {ledger_id}"] if ledger_id else []
    for kind, key in (("figures", "unsourced_figures"), ("denials", "unsourced_denials"),
                      ("quotes", "unsourced_quotes")):
        n, bad = t.get(kind, 0), t.get(key) or []
        bit = f"{kind} {n - len(bad)} of {n} sourced"
        if bad:
            bit += " (unsourced: " + "; ".join(_clip(b) for b in bad[:4]) + ")"
        bits.append(bit)
    bits.append(f"code lines {t.get('code', 0)} of {t.get('lines', 0)}")
    if t.get("error"):
        bits.append(f"error {t['error']}")
    return " · ".join(bits)


_SUMMARY_RE = re.compile(r"(figures|denials|quotes) (\d+) of (\d+) sourced")


def parse_summary(line: str) -> dict:
    """{kind: (sourced, total)} from a Trace line."""
    return {k: (int(a), int(b)) for k, a, b in _SUMMARY_RE.findall(line or "")}


def ledger_parts(contents, user_content: str = "") -> tuple[list[dict], list[str]]:
    """(every tool result in full, every injected text block) from the turn's
    `contents`. Duck-typed on the genai Content and Part objects."""
    tools, blocks = [], []
    for c in contents or []:
        if getattr(c, "role", None) == "model":
            continue
        for p in getattr(c, "parts", None) or []:
            fr = getattr(p, "function_response", None)
            if fr is not None:
                resp = getattr(fr, "response", None)
                try:
                    json.dumps(resp)
                except (TypeError, ValueError):
                    resp = str(resp)
                tools.append({"tool": getattr(fr, "name", "") or "", "result": resp})
                continue
            t = getattr(p, "text", None)
            if t and str(t) != (user_content or ""):
                blocks.append(str(t))
    return tools, blocks


def new_id() -> str:
    """Joins the ask log entry to its ledger record."""
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")[:-3]


def write_ledger(base_dir: Path, record: dict) -> Path | None:
    """Append one turn to /data/ask-ledger/<day>.jsonl and drop days older
    than LEDGER_DAYS. Returns the file, or None on a failure."""
    try:
        d = Path(base_dir) / "ask-ledger"
        d.mkdir(parents=True, exist_ok=True)
        now = datetime.now(timezone.utc)
        path = d / f"{now:%Y-%m-%d}.jsonl"
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
        cutoff = (now - timedelta(days=LEDGER_DAYS)).strftime("%Y-%m-%d")
        for old in d.glob("*.jsonl"):
            if old.stem < cutoff:
                old.unlink(missing_ok=True)
        return path
    except Exception as e:
        log.warning(f"ask ledger write failed (non-fatal): {type(e).__name__}: {e}")
        return None
