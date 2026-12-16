"""What the day's pulse was written from, for the daily review (2026-12-16).

The review read `pulse-context/latest.json` as it stood hours later, after
the worker had rebuilt it, and said so thirteen days running: it could not
check a price. And it never saw the notes an Omnipulse cites. This fetches
both into one folder:

  context.json           the input dumped at the time the pulse's frontmatter names
  omnipulse-evidence.md  each sentence of the edition with the notes it cites

    TOKEN=... REPO=owner/name python scripts/pulse_review_inputs.py PULSE.md OUT_DIR

Read-only. What cannot be fetched is named, and the review then says
"insufficient evidence" for the claims that need it. Prints no content.
"""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

CONTEXT = "pulse-context/latest.json"


def get(path: str, raw: bool = False):
    req = urllib.request.Request(f"https://api.github.com/repos/{os.environ['REPO']}/{path}", headers={
        "Authorization": f"Bearer {os.environ['TOKEN']}",
        "Accept": "application/vnd.github.raw" if raw else "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        body = r.read()
    return body if raw else json.loads(body)


def context_at(dumped: str) -> bytes | None:
    """The input with exactly this dump time. It is committed within seconds
    of its build's end, and the next one is at least 15 minutes away."""
    at = datetime.fromisoformat(dumped.rstrip("Z")[:19])
    q = urllib.parse.urlencode({"sha": "pulse-data", "path": CONTEXT, "per_page": 5,
                                "since": f"{at.isoformat()}Z", "until": f"{(at + timedelta(minutes=14)).isoformat()}Z"})
    for c in reversed(get(f"commits?{q}")):
        body = get(f"contents/{CONTEXT}?ref={c['sha']}", raw=True)
        if json.loads(body).get("dumped_at_utc") == dumped:
            return body
    return None


def main(pulse: str, out: str) -> int:
    head = Path(pulse).read_text(encoding="utf-8")[:800]
    field = lambda k: (re.search(rf"^{k}: *(\S+)", head, re.M) or [None, ""])[1]      # noqa: E731
    Path(out).mkdir(parents=True, exist_ok=True)
    jobs = {"context.json": lambda: context_at(field("dumped_at_utc"))}
    if field("body_source") == "omnipulse":
        day = Path(pulse).name[:10]
        jobs["omnipulse-evidence.md"] = lambda: get(f"contents/pilot/shadow/{day}.evidence.md?ref=pilot-data", raw=True)
    for name, fetch in jobs.items():
        try:
            body = fetch()
        except Exception as e:
            body = None
            print(f"{name}: {type(e).__name__} {getattr(e, 'code', '')}".strip())
        if body:
            (Path(out) / name).write_bytes(body)
        print(f"{name}: {'found' if body else 'NOT AVAILABLE'}")
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:3]))
