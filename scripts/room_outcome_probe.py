"""Measure the room-outcome reading (discord_bot/room_outcome.py) over the
stored /ask answers. Run on the worker, read-only:

    railway ssh "/opt/venv/bin/python scripts/room_outcome_probe.py [DAYS]"

It reads `ask_bot_answers` and `chat_messages` through a read-only SQLite
connection (never `db.get_connection()`). Its Gemini calls go to the spend
ledger's side file, because a second process must not write the database.
Every fifth answer is read twice, to see how often a second reading differs.
Output: gzip+base64 JSON lines between B64START and B64END on standard
output, counts on standard error. The rows carry members' messages, so the
output belongs in a scratch folder and never in this repository.

`ROOM_OUTCOME_THINKING` and `ROOM_OUTCOME_MODEL` set the call under test.
Unset, they are the worker's settings (`room_outcome_thinking`,
`room_outcome_model`).
"""
import asyncio
import base64
import gzip
import json
import os
import sqlite3
import sys
import time
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
os.chdir(HERE)
import db  # noqa: F401,E402  the facade first (import order); no connection is opened here
from discord_bot import room_outcome as RO  # noqa: E402
from ai_analysis import usage_ledger  # noqa: E402
from config import settings  # noqa: E402

THINKING = os.environ.get("ROOM_OUTCOME_THINKING") or None
MODEL = os.environ.get("ROOM_OUTCOME_MODEL") or None
usage_ledger.use_side_file()
client = usage_ledger.make_client("probe_room_outcome", settings.google_ask_api_key or settings.google_api_key)
sem = asyncio.Semaphore(6)


async def read(a, msgs, ch, who, later) -> dict:
    async with sem:
        t0 = time.monotonic()
        r = await RO.read_one(client, a, msgs, channel_name=ch, asker_name=who, later=later, model=MODEL,
                              thinking=THINKING)
        return {"reading": r, "secs": round(time.monotonic() - t0, 2)}


async def main():
    days = float(sys.argv[1]) if len(sys.argv) > 1 else 30.0
    con = sqlite3.connect("file:/data/reports.db?mode=ro", uri=True, timeout=5)
    con.execute("PRAGMA query_only=1")
    now = datetime.now(timezone.utc)
    work = []
    for a in RO.answers(con, now - timedelta(days=days), now - timedelta(minutes=RO.WINDOW_MIN + 5)):
        work.append((a, RO.messages_after(con, a["channel_id"], a["answered_at"]), *RO.names(con, a),
                     RO.later_answers(con, a)))
    con.close()
    t0 = time.monotonic()
    first = await asyncio.gather(*[read(*w) for w in work])
    again_idx = [i for i in range(0, len(work), 5) if work[i][1]]
    again = await asyncio.gather(*[read(*work[i]) for i in again_idx])
    rows = []
    for (a, msgs, ch, who, later), m in zip(work, first):
        rows.append({"id": a["id"], "answered_at": a["answered_at"], "shape": a["shape"], "channel": ch,
                     "messages": len(msgs), "packet": RO.packet(a, msgs, ch, who, later),
                     "message_ids": [x["id"] for x in msgs], "model": m})
    for i, m in zip(again_idx, again):
        rows[i]["model2"] = m
    none = sum(1 for m in first if not m["reading"])
    sys.stderr.write(f"{len(rows)} answers, {sum(1 for w in work if w[1])} with chat after, {none} with no "
                     f"reading, {len(again_idx)} read twice, {time.monotonic() - t0:.0f}s wall, "
                     f"thinking {THINKING or settings.room_outcome_thinking}, "
                     f"model {MODEL or settings.room_outcome_model or 'the /ask model'}\n")
    blob = "\n".join(json.dumps(r, ensure_ascii=False) for r in rows).encode("utf-8")
    sys.stdout.write("B64START\n" + base64.b64encode(gzip.compress(blob)).decode() + "\nB64END\n")


asyncio.run(main())
