"""Gemini call ledger: `gemini_calls` rows and the per-feature spend view.
Written by ai_analysis.usage_ledger; read by /status and the nightly cost lines. The spend view adds
the calls other processes made (the ledger's side file).
"""
from __future__ import annotations

import db as _db  # noqa: E402


def record_gemini_call(*, caller: str, model: str, input_tokens: int = 0,
                       output_tokens: int = 0, thinking_tokens: int = 0,
                       cached_tokens: int = 0, ref: str | None = None) -> int:
    conn = _db.get_connection()
    cur = conn.execute(
        """INSERT INTO gemini_calls
           (caller, model, input_tokens, output_tokens, thinking_tokens,
            cached_tokens, ref)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (caller, model, int(input_tokens or 0), int(output_tokens or 0),
         int(thinking_tokens or 0), int(cached_tokens or 0), ref),
    )
    conn.commit()
    return int(cur.lastrowid)


def gemini_tokens_today(callers: tuple[str, ...]) -> int:
    """Input and output tokens of these callers since UTC midnight."""
    marks = ",".join("?" * len(callers))
    row = _db.get_connection().execute(
        f"""SELECT COALESCE(SUM(input_tokens + output_tokens), 0) FROM gemini_calls
            WHERE called_at >= date('now') AND caller IN ({marks})""", tuple(callers)).fetchone()
    return int(row[0])


def gemini_spend(days: int = 7) -> list[dict]:
    """Per caller over the last `days`: calls, tokens and estimated USD
    (priced per model and day, see usage_ledger.PRICES_PER_M and
    PRICE_CHANGES). Sorted by USD, largest first. `development` is true for a
    call made outside the bot: a probe, the harness, a script run by hand."""
    from ai_analysis.usage_ledger import cost_usd, side_rows
    conn = _db.get_connection()
    rows = conn.execute(
        """SELECT caller, model, date(called_at) AS day, COUNT(*) AS calls,
                  COALESCE(SUM(input_tokens), 0) AS input_tokens,
                  COALESCE(SUM(output_tokens), 0) AS output_tokens
           FROM gemini_calls
           WHERE called_at >= datetime('now', ?)
           GROUP BY caller, model, date(called_at)""",
        (f"-{int(days)} days",),
    ).fetchall()
    by_caller: dict[str, dict] = {}
    for r in rows:
        d = by_caller.setdefault(r["caller"], {
            "caller": r["caller"], "development": False, "calls": 0, "input_tokens": 0,
            "output_tokens": 0, "usd": 0.0, "models": set()})
        d["calls"] += r["calls"]
        d["input_tokens"] += r["input_tokens"]
        d["output_tokens"] += r["output_tokens"]
        d["usd"] += cost_usd(r["model"], r["input_tokens"], r["output_tokens"], r["day"])
        d["models"].add(r["model"])
    since = conn.execute("SELECT datetime('now', ?)", (f"-{int(days)} days",)).fetchone()[0]
    for r in side_rows(since):
        name = r.get("caller") or "unknown"
        d = by_caller.setdefault(("dev", name), {
            "caller": name, "development": True, "calls": 0, "input_tokens": 0,
            "output_tokens": 0, "usd": 0.0, "models": set()})
        tin, tout = int(r.get("input_tokens") or 0), int(r.get("output_tokens") or 0)
        d["calls"] += 1
        d["input_tokens"] += tin
        d["output_tokens"] += tout
        d["usd"] += cost_usd(r.get("model") or "", tin, tout, r["called_at"][:10])
        d["models"].add(r.get("model") or "")
    out = []
    for d in by_caller.values():
        d["models"] = sorted(d["models"])
        out.append(d)
    out.sort(key=lambda d: -d["usd"])
    return out


COST_PREFIX = "cost report | "


def cost_report_lines(days: int = 9) -> list[str]:
    """What the ledger recorded, for the worker's log: one line for each of the
    last `days` complete UTC days and one for the month so far. The morning
    health check sets them beside Google's bill, whose days are UTC as well.
    Written by the nightly job (scheduler.jobs._log_cost_report)."""
    from datetime import datetime, timedelta, timezone

    from ai_analysis.usage_ledger import cost_usd, side_rows
    today = datetime.now(timezone.utc).date()
    last = today - timedelta(days=1)
    wanted = [(today - timedelta(days=n)).isoformat() for n in range(days, 0, -1)]
    month = last.isoformat()[:8] + "01"
    since = min(wanted[0], month)
    spent: dict[str, dict] = {}

    def add(day: str, kind: str, caller: str, usd: float) -> None:
        d = spent.setdefault(day, {"production": 0.0, "tests": 0.0, "callers": {}})
        d[kind] += usd
        name = caller if kind == "production" else f"test:{caller}"
        d["callers"][name] = d["callers"].get(name, 0.0) + usd

    for r in _db.get_connection().execute(
            """SELECT caller, model, date(called_at) AS day,
                      COALESCE(SUM(input_tokens), 0) AS i, COALESCE(SUM(output_tokens), 0) AS o
               FROM gemini_calls WHERE called_at >= ? AND called_at < ?
               GROUP BY caller, model, date(called_at)""",
            (since, today.isoformat())).fetchall():
        add(r["day"], "production", r["caller"], cost_usd(r["model"], r["i"], r["o"], r["day"]))
    for r in side_rows(since):
        day = r["called_at"][:10]
        if day < today.isoformat():
            add(day, "tests", r.get("caller") or "unknown",
                cost_usd(r.get("model") or "", int(r.get("input_tokens") or 0),
                         int(r.get("output_tokens") or 0), day))
    empty = {"production": 0.0, "tests": 0.0, "callers": {}}
    out = []
    for day in wanted:
        d = spent.get(day, empty)
        top = sorted(d["callers"].items(), key=lambda kv: -kv[1])[:6]
        named = ", ".join(f"{name} ${usd:.2f}" for name, usd in top if usd >= 0.005)
        out.append(f"{COST_PREFIX}{day} | production ${d['production']:.2f} | "
                   f"tests ${d['tests']:.2f} | {named or 'nothing over a cent'}")
    in_month = [d for day, d in spent.items() if day >= month]
    out.append(f"{COST_PREFIX}{month} to {last.isoformat()} | "
               f"production ${sum(d['production'] for d in in_month):.2f} | "
               f"tests ${sum(d['tests'] for d in in_month):.2f}")
    return out
