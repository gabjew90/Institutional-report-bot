"""STEP 2.2: when the context holds under MIN_PDFS notes, wait and fetch it
again (the bridge dumps every ~15 minutes) before the volume gate decides.
Run with `pulse_driver.py step volume_wait`."""
import json, time, urllib.request

MIN_PDFS = 10
MAX_WAITS = 9          # x 600s = 90 minutes max delay
WAIT_SECS = 600

URL ='https://raw.githubusercontent.com/gabjew90/Institutional-report-bot/pulse-data/pulse-context/latest.json'

ctx = json.load(open('/tmp/ctx.json'))
count = ctx.get('pdf_count') or 0
waited = 0
while count < MIN_PDFS and waited < MAX_WAITS:
    waited += 1
    print(f"volume gate: pdf_count={count} < {MIN_PDFS} — wait {waited}/{MAX_WAITS} ({WAIT_SECS}s), then re-fetch")
    time.sleep(WAIT_SECS)
    try:
        req = urllib.request.Request(URL)  # public repo, no token (see fetch_with_retry)
        with urllib.request.urlopen(req, timeout=20) as resp:
            body = resp.read()
        new_ctx = json.loads(body)
        new_count = new_ctx.get('pdf_count') or 0
        # The bridge only re-dumps when there are analyses in the window;
        # accept the refreshed context only when it isn't going BACKWARD.
        if new_count >= count:
            with open('/tmp/ctx.json', 'wb') as f:
                f.write(body)
            ctx, count = new_ctx, new_count
    except Exception as e:
        print(f"volume gate: re-fetch failed ({e}) — keeping current context")

if count < MIN_PDFS:
    # Wait budget exhausted — ship anyway (a late thin pulse beats no
    # pulse; could be a genuinely quiet day), but hand DRAFT a binding
    # note so the pulse doesn't overreach its evidence.
    note = (
        "[THIN-CORPUS NOTE — binding]\n"
        f"- Only {count} research PDFs are in this window (normal is 60+); "
        "the research feed ran late or light today. Ship FEWER, deeper "
        "themes (2-3 max), do not pad breadth, and do not present "
        "single-bank views as cross-desk consensus — with a corpus this "
        "thin, name the bank on every claim."
    )
    open('/tmp/thin_corpus_note.txt', 'w').write(note)
    print(f"volume gate: budget exhausted at pdf_count={count} — proceeding with thin-corpus note")
else:
    print(f"volume gate: pdf_count={count} — proceed")
