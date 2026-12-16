"""STEP 2: fetch the context the bridge dumped (pulse-context/latest.json on
pulse-data) to /tmp/ctx.json. Run by `pulse_driver.py start`, which writes
the failure marker when this exits non-zero.

With git, through the checkout of the repository that holds the file
(scripts/pulse_push.py :: home). Until 2026-12-16 it was an unauthenticated
download from the public repository."""
import json
import sys
import time
import traceback

from scripts import pulse_push

PATH = 'pulse-context/latest.json'


def fetch_with_retry(attempts: int = 3) -> bytes:
    """Fetch with backoff."""
    delays = [5, 15]
    for i in range(attempts):
        try:
            body = pulse_push.fetch_file(PATH)
            if body is None:
                raise RuntimeError(f'{PATH} is not on the branch')
            return body
        except Exception as e:
            print(f'attempt {i+1}/{attempts}: {type(e).__name__}: {e}')
            if i == attempts - 1:
                raise
            time.sleep(delays[i])


try:
    body = fetch_with_retry()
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
