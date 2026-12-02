"""STEP 2: fetch the context the bridge dumped (pulse-context/latest.json on
pulse-data) to /tmp/ctx.json. Run by `pulse_driver.py start`, which writes
the failure marker when this exits non-zero.

The raw host, with no Authorization header: the repository is public, and
the raw host answers 404 to a token it rejects (2026-09-29, all three
attempts 404'd with a token while the same URL returned 200 without one)."""
import json
import sys
import time
import traceback
import urllib.error
import urllib.request

URL = 'https://raw.githubusercontent.com/gabjew90/Institutional-report-bot/pulse-data/pulse-context/latest.json'


def fetch_with_retry(url: str, attempts: int = 3) -> bytes:
    """Fetch with backoff. A 404 can be transient when the bridge has just
    committed the context and the raw cache has not caught up."""
    delays = [5, 15, 30]
    last_err = None
    for i in range(attempts):
        try:
            with urllib.request.urlopen(urllib.request.Request(url), timeout=20) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            last_err = e
            print(f'attempt {i+1}/{attempts}: HTTP {e.code} {e.reason}')
            if i < attempts - 1 and e.code in (404, 502, 503, 504):
                time.sleep(delays[i])
                continue
            raise
        except Exception as e:
            last_err = e
            print(f'attempt {i+1}/{attempts}: {type(e).__name__}: {e}')
            if i < attempts - 1:
                time.sleep(delays[i])
                continue
            raise
    raise RuntimeError(f'fetch_with_retry exhausted: {last_err}')


try:
    body = fetch_with_retry(URL)
    ctx = json.loads(body)
    with open('/tmp/ctx.json', 'wb') as f:
        f.write(body)
    print(
        f"pdfs: {ctx['pdf_count']}  "
        f"window: {ctx.get('window_label')}  "
        f"session: {ctx.get('session_status')}  "
        f"themes: {len(ctx.get('theme_map', {}))}"
    )
    discovery = ctx.get('discovery_audit') or {}
    print(
        f"discovery: {len(discovery.get('promoted', []) or [])} promoted, "
        f"{len(discovery.get('near_miss', []) or [])} near-miss"
    )
except Exception as e:
    traceback.print_exc()
    print(f'FETCH FAILED: {type(e).__name__}: {e}')
    sys.exit(1)
