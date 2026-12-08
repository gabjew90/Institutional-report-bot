"""Measure the structured request reading (discord_bot/ask_request.py) over
the logged /ask questions, beside the router. Run on the worker, read-only:

    railway ssh "/opt/venv/bin/python scripts/ask_request_probe.py [N]"

It reads the ask logs (files) and the member names (a read-only SQLite
connection, never `db`), and calls Gemini with a bare client, because a
second process must not write the spend ledger. Every fifth question is read
twice, to see how often a second reading differs. Output: gzip+base64 JSON
lines between B64START and B64END on standard output, counts on standard
error. The rows carry members' questions, so the output belongs in a
scratch folder and never in this repository.

`ASK_REQUEST_MODULE_DIR` points at a folder holding a newer ask_request.py
than the deployed one (a draft under test).
"""
import asyncio
import base64
import gzip
import json
import os
import sqlite3
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, "/app")
sys.path.insert(0, "/app/scripts")
os.chdir("/app")
_draft = os.environ.get("ASK_REQUEST_MODULE_DIR")
if _draft:
    sys.path.insert(0, _draft)
    import ask_request as RQ          # the draft
else:
    from discord_bot import ask_request as RQ
import ask_scoreboard as S
from discord_bot import ask_router as R
import db  # noqa: F401  the facade first (import order); no connection is opened here
from db_parts import chat as C
from google import genai
from google.genai import types
from config import settings

SAFETY = [types.SafetySetting(category=c, threshold=types.HarmBlockThreshold.BLOCK_NONE) for c in (
    types.HarmCategory.HARM_CATEGORY_HARASSMENT, types.HarmCategory.HARM_CATEGORY_HATE_SPEECH,
    types.HarmCategory.HARM_CATEGORY_SEXUALLY_EXPLICIT, types.HarmCategory.HARM_CATEGORY_DANGEROUS_CONTENT)]
client = genai.Client(api_key=settings.google_ask_api_key or settings.google_api_key)
sem = asyncio.Semaphore(6)


def alias_map() -> dict:
    """Names a member goes by, from the profile table and the pinned
    aliases. The live bot's map also folds in display-name history."""
    amap = {k.lower(): v for k, v in dict(C.PINNED_ALIASES).items()}
    con = sqlite3.connect("file:/data/reports.db?mode=ro", uri=True, timeout=5)
    con.execute("PRAGMA query_only=1")
    for uid, username, display in con.execute("SELECT user_id, username, display_name FROM user_profiles"):
        for name in (username, display):
            name = (name or "").strip().lower()
            if len(name) >= 2 and name not in amap:
                amap[name] = uid
    con.close()
    return amap


async def read(question: str, channel: str, football: bool, members: list, about: list) -> dict:
    async with sem:
        t0 = time.monotonic()
        out = await RQ.read(question, channel, football_channel=football, members=members, about=about,
                            safety_settings=SAFETY, client=client, timeout=20)
        return {"reading": out, "secs": round(time.monotonic() - t0, 2)}


async def main():
    es = [e for e in S.load("/data/ask-logs", datetime(2026, 9, 1, tzinfo=timezone.utc)) if e.get("question")]
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else len(es)
    es = es[-limit:] if limit < len(es) else es
    amap = alias_map()
    rows, calls = [], []
    for e in es:
        q, ch = e["question"], e["channel"]
        asker = R.asker_text(q)
        try:
            named = C.members_named_in_text(asker, aliases=amap)
            surfaces = sorted({s for ss in named.values() for s in ss})
        except Exception:
            surfaces = []
        football = R.in_fantasy_channel(ch)
        try:
            r = R.classify(q, fantasy_enabled=True, channel_name=ch, names_member=bool(surfaces))
            router = {"shape": r.shape, "reason": r.reason, "tickers": r.tickers,
                      "prefetch": [t for t, _ in r.prefetch]}
        except Exception as ex:
            router = {"error": repr(ex)[:120]}
        rows.append({"ts": e["ts"], "channel": ch, "q": asker[:500],
                     "reply": "[MESSAGE BEING REPLIED TO" in q, "kind": e.get("kind"),
                     "logged_shape": e.get("shape"), "members_in": surfaces, "football": football,
                     "router": router})
        # live, the stored record of the replied-to answer comes first
        about = R.reply_parent_tickers(q) if rows[-1]["reply"] else []
        rows[-1]["about_in"] = about
        calls.append((q, ch, football, surfaces, about))
    t0 = time.monotonic()
    first = await asyncio.gather(*[read(*c) for c in calls])
    again_idx = list(range(0, len(calls), 5))
    again = await asyncio.gather(*[read(*calls[i]) for i in again_idx])
    for row, m in zip(rows, first):
        row["model"] = m
    for i, m in zip(again_idx, again):
        rows[i]["model2"] = m
    none = sum(1 for m in first if not m["reading"])
    sys.stderr.write(f"{len(rows)} questions, {none} with no reading, {len(again_idx)} read twice, "
                     f"{time.monotonic() - t0:.0f}s wall\n")
    blob = "\n".join(json.dumps(r, ensure_ascii=False) for r in rows).encode("utf-8")
    sys.stdout.write("B64START\n" + base64.b64encode(gzip.compress(blob)).decode() + "\nB64END\n")


asyncio.run(main())
