import json, os, datetime

ctx = json.load(open('/tmp/ctx.json'))

# Adjudication file (may be empty if STEP 3.5 produced no validated themes)
adj_file = {}
if os.path.exists('/tmp/adjudication.json'):
    try:
        adj_file = json.load(open('/tmp/adjudication.json'))
    except Exception:
        adj_file = {}

# Lint report (final, post-SCRUB if SCRUB ran). Cap at 50 entries to keep
# the QC prompt under control on lint-heavy runs.
lint_report = []
if os.path.exists('/tmp/lint_report.json'):
    try:
        lint_report = json.load(open('/tmp/lint_report.json'))
    except Exception:
        lint_report = []
lint_summary = lint_report[:50]

# Intermediate artifacts. Each missing artifact gets a placeholder so the
# QC prompt always has the same shape.
def _read_or(path: str, default: str) -> str:
    if os.path.exists(path):
        try:
            return open(path).read()
        except Exception:
            return default
    return default

draft_md = _read_or('/tmp/draft.md', '(draft not produced)')
stitched_md = _read_or('/tmp/stitched.md', '(stitched not produced)')
final_md = _read_or('/tmp/final.md', '(final not produced)')
# Pre-SCRUB final.md = EDIT output before SCRUB rewrote sentences. Saved
# by STEP 5.7.2 before SCRUB overwrote /tmp/final.md. If SCRUB didn't run
# (zero hard lint issues), this file is absent and the EDIT output equals
# the final committed output — handoffs_summary marks SCRUB as skipped.
pre_scrub_md = _read_or('/tmp/pre_scrub_final.md', '(SCRUB did not run; EDIT output == final)')

# Phase-B discovery audit: what the discovery layer promoted vs near-miss.
# Empty if the synthesizer's discovery_audit was not surfaced in the
# context payload (older context dumps), in which case QC reviews
# coverage qualitatively without the structured data.
discovery_audit = ctx.get('discovery_audit') or {}

# Adjudication discard reasons in compact form
discarded = adj_file.get('discarded_themes', []) or []
discard_reasons = '; '.join(
    f"{(d.get('theme') or '?')}: {(d.get('reason') or '?')}"
    for d in discarded
) or '(none)'

# Sub-agent handoff summary — what each dispatched sub-agent received and
# returned. QC uses this to assess whether prompts were constructed
# correctly, whether sub-agents engaged with their inputs, and whether
# transformation magnitude (line/char delta) suggests a working pass.
def _sz(s: str) -> str:
    """Format size as '<chars> chars / <lines> lines'."""
    if not isinstance(s, str):
        return '?'
    return f"{len(s)} chars / {s.count(chr(10)) + 1} lines"

def _canon_number(tok: str) -> float | None:
    """Normalize a numeric token to a canonical float magnitude so that
    differently-formatted-but-equal values match: "$222 million" → 222e6,
    "$222M" → 222e6, "$3 billion" → 3e9, "$3B" → 3e9, "$81,086" → 81086,
    "4.4%" → 4.4, "50bps" → 50, "0.3x" → 0.3. Returns None if the token
    doesn't parse (the caller falls back to exact-string matching).
    """
    import re as _re
    t = tok.strip().lower().replace(',', '').replace('$', '').replace('+', '')
    m = _re.match(r'^(-?\d+(?:\.\d+)?)\s*(million|billion|thousand|trillion|m|b|k|t|bps?|x|%)?\b', t)
    if not m:
        return None
    val = float(m.group(1))
    unit = m.group(2) or ''
    mult = {
        'thousand': 1e3, 'k': 1e3,
        'million': 1e6, 'm': 1e6,
        'billion': 1e9, 'b': 1e9,
        'trillion': 1e12, 't': 1e12,
    }.get(unit, 1.0)
    return val * mult

def _extract_numbers(text: str) -> set[str]:
    """Extract numeric tokens worth fact-checking. Filters to financial
    units (dollar amounts incl. spelled-out "million/billion", percentages,
    basis points, year-like 4-digit numbers, multiples) since those are the
    high-leverage hallucination targets. Skips short integers (1, 2, 3) and
    decimal-only floats which are too generic to track.
    """
    import re as _re
    patterns = [
        r'\$\s?[\d,]+\.?\d*\s*(?:million|billion|trillion|thousand)?\b',  # $222 million, $755B-style handled below too
        r'\$[\d,]+\.?\d*[BMKTbmkt]?',        # $755B, $1.8B, $1,234
        r'[+-]?\d+\.?\d*\s*%',                # +5%, -0.3%, 4.4 %
        r'\d+\s*bp[s]?\b',                    # 50bps, 25 bp
        r'\b\d{4,}\b',                        # 4+ digit numbers (years, levels like 5800)
        r'\d+\.\d+x\b',                       # multiples like 0.3x, 5.4x
    ]
    out: set[str] = set()
    for p in patterns:
        out.update(m.strip() for m in _re.findall(p, text))
    return out

def _edit_introduced_numbers() -> tuple[list[str], int]:
    """Return (truly_unverified_numbers, count_explained_by_live_data).

    Compares post-SCRUB final.md against the EDIT input (stitched.md) and
    the live-data context (market/news/calendars/corpus). A number in
    final that isn't in either set is a candidate hallucination — BUT
    before flagging it, we also check whether its CANONICAL MAGNITUDE
    matches any allowed value within a rounding tolerance. This kills the
    false positives the prior version produced: "$222 million" in the
    news_snapshot vs "$222M" in the final, or "$81,086" in the
    market_snapshot vs "$81,100" rounded in the RECAP. Only numbers that
    don't match by EXACT STRING and don't match by CANONICAL MAGNITUDE
    (within ±1%) get flagged.
    """
    stitched = _read_or('/tmp/stitched.md', '')
    final = _read_or('/tmp/final.md', '')
    if not stitched or not final:
        return [], 0
    stitched_nums = _extract_numbers(stitched)
    final_nums = _extract_numbers(final)
    live_blob = '\n'.join([
        ctx.get('market_snapshot') or '',
        ctx.get('news_snapshot') or '',
        ctx.get('economic_calendar') or '',
        ctx.get('earnings_calendar') or '',
        ctx.get('analyses_json') or '',  # corpus contents — analyst-cited numbers
    ])
    live_nums = _extract_numbers(live_blob)
    allowed_strings = stitched_nums | live_nums
    # Canonical magnitudes of every allowed value, for rounding-tolerant match.
    allowed_canon = []
    for s in allowed_strings:
        c = _canon_number(s)
        if c is not None:
            allowed_canon.append(c)

    new_in_final = final_nums - stitched_nums
    explained = 0
    truly_unverified: list[str] = []
    for tok in sorted(new_in_final):
        if tok in live_nums:
            explained += 1
            continue
        c = _canon_number(tok)
        if c is not None and any(
            abs(c - a) <= max(abs(a), abs(c)) * 0.01  # ±1% tolerance
            for a in allowed_canon
        ):
            explained += 1
            continue
        truly_unverified.append(tok)
    return truly_unverified, explained

# Adjudication: count dispatched and outcome
n_dispatched = len(adj_file.get('themes', []) or []) + len(discarded)
adj_themes_list = ', '.join(
    (t.get('theme') or '?') for t in (adj_file.get('themes', []) or [])
) or '(none validated)'

# Pre-SCRUB exists iff SCRUB ran (STEP 5.7.2 made the copy before
# overwriting /tmp/final.md).
scrub_ran = os.path.exists('/tmp/pre_scrub_final.md')

# Pre-EDIT artifact (what EDIT received) is the post-STITCH stitched.md.
# Post-EDIT artifact is /tmp/pre_scrub_final.md (if SCRUB ran) OR
# /tmp/final.md (if SCRUB skipped).
post_edit_md = pre_scrub_md if scrub_ran else final_md

# Sub-agent prompt files (saved by their respective steps before dispatch)
edit_prompt = _read_or('/tmp/agent_io/edit-prompt.txt', '(prompt not saved)')
scrub_prompt = _read_or('/tmp/agent_io/scrub-prompt.txt', '(prompt not saved)')

handoffs_summary = f"""ADJUDICATION sub-agents:
  - Dispatched: {n_dispatched} (one per selected theme)
  - Validated: {len(adj_file.get('themes', []) or [])}
  - Discarded: {len(discarded)}
  - Validated themes: {adj_themes_list}
  - Discard reasons: {discard_reasons}

EDIT sub-agent (single dispatch):
  - Prompt size: {len(edit_prompt)} chars (saved to /tmp/agent_io/edit-prompt.txt)
  - Input  (stitched.md):     {_sz(stitched_md)}
  - Output (post-EDIT md):    {_sz(post_edit_md)}

SCRUB sub-agent:
  - Status: {'RAN' if scrub_ran else 'SKIPPED (zero hard lint issues from EDIT output)'}"""

if scrub_ran:
    handoffs_summary += f"""
  - Prompt size: {len(scrub_prompt)} chars (saved to /tmp/agent_io/scrub-prompt.txt)
  - Input  (pre-SCRUB / EDIT output): {_sz(post_edit_md)}
  - Output (post-SCRUB / final):      {_sz(final_md)}
  - Lint issues input:  {len(lint_report)} total (capped at {len(lint_summary)} in this view)"""

# EDIT-introduced numbers (fact-provenance check). Numbers in final.md that
# weren't in stitched.md or in the live-data context. Each entry is a
# candidate hallucination worth verifying.
unverified_numbers, explained_count = _edit_introduced_numbers()
handoffs_summary += f"""

EDIT FACT-PROVENANCE CHECK:
  - Numbers introduced by EDIT/SCRUB after stitched.md: {len(unverified_numbers) + explained_count} total
  - Explained by live-data context (market/news/calendar/corpus): {explained_count}
  - UNVERIFIED (not in stitched.md, not in live data — candidate hallucinations): {len(unverified_numbers)}"""
if unverified_numbers:
    handoffs_summary += "\n  - Unverified tokens: " + ", ".join(unverified_numbers[:20])
    if len(unverified_numbers) > 20:
        handoffs_summary += f", ... +{len(unverified_numbers) - 20} more"

# Use the SAME timestamp the pulse was committed under so the QC review
# filename pairs cleanly with the pulse markdown filename.
ts = open('/tmp/pulse_ts.txt').read().strip() if os.path.exists('/tmp/pulse_ts.txt') \
     else datetime.datetime.utcnow().strftime('%Y-%m-%dT%H-%M-%SZ')

# --- Day-over-day comparison inputs ---------------------------------------
# Fetch the PREVIOUS scheduled pulse's final markdown + its QC review so the
# QC sub-agent can assess whether the recurring issues got fixed and whether
# the writing is trending better. "Previous scheduled pulse" = the most
# recent pulse-output/archive/<ts>.md that (a) isn't today's pulse, (b) isn't
# a test fire (no `target_channels:` in its frontmatter). Best-effort: if
# anything fails, prev_pulse_md / prev_qc_review default to a "(none)"
# placeholder and the QC review just skips the comparison section.
#
# Read through git, the way the routine writes (scripts/pulse_push.py).
# Until 2026-12-02 this block called a _read_token() that no step defined
# and GitHub's web API for the listing, so the step as written stopped here with a
# NameError and the QC review was missing on 18 of 60 pulses.
from scripts import pulse_push as _pp

prev_pulse_md = '(none — no prior scheduled pulse found)'
prev_qc_review = '(none — no prior QC review found)'
prev_ts = None
try:
    head = _pp.fetch_head()
    archive_files = sorted(
        (n for n in _pp.list_dir(head, 'pulse-output/archive') if n.endswith('.md')),
        reverse=True,
    )
    for fname in archive_files:
        base = fname[:-3]
        if base == ts:
            continue  # that's today's pulse (if the bridge already archived it)
        raw = _pp.read_file(head, f'pulse-output/archive/{fname}')
        if raw is None:
            continue
        content = raw.decode('utf-8', errors='replace')
        # crude frontmatter scan: target_channels line means it's a test fire
        head_text = content[:600]
        if 'target_channels:' in head_text:
            continue  # skip test fires
        prev_pulse_md = content
        prev_ts = base
        break
    if prev_ts:
        raw = _pp.read_file(head, f'pulse-output/qc-reviews/{prev_ts}.md')
        prev_qc_review = (raw.decode('utf-8', errors='replace') if raw is not None
                          else '(prior pulse found but its QC review is missing)')
except Exception as e:
    print(f'WARNING: day-over-day fetch failed: {e}')

# Cap the prior-pulse inputs so the QC prompt stays manageable.
if len(prev_pulse_md) > 12000:
    prev_pulse_md = prev_pulse_md[:12000] + '\n\n[... truncated for prompt size ...]'
if len(prev_qc_review) > 9000:
    prev_qc_review = prev_qc_review[:9000] + '\n\n[... truncated for prompt size ...]'
# -------------------------------------------------------------------------

qc_inputs = {
    'timestamp': ts,
    'theme_coverage': ctx.get('theme_coverage', '(missing)'),
    'discovery_audit_json': json.dumps(discovery_audit, indent=1),
    'n_validated': len(adj_file.get('themes', []) or []),
    'n_discarded': len(discarded),
    'discard_reasons': discard_reasons,
    'lint_summary_json': json.dumps(lint_summary, indent=1),
    'draft_md': draft_md,
    'stitched_md': stitched_md,
    'final_md': final_md,
    'pre_scrub_md': pre_scrub_md,
    'handoffs_summary': handoffs_summary,
    # Open directional reads at DRAFT time — QC grades the settlement
    # rule against this list (2026-08-12 overhaul).
    'open_reads_block': ctx.get('open_reads_block', '(unavailable)'),
    'prev_pulse_ts': prev_ts or '(none)',
    'prev_pulse_md': prev_pulse_md,
    'prev_qc_review': prev_qc_review,
}
with open('/tmp/qc_inputs.json', 'w') as f:
    json.dump(qc_inputs, f, indent=1)

print(f"QC inputs prepared:")
print(f"  promoted discoveries: {len(discovery_audit.get('promoted', []) or [])}")
print(f"  near-miss clusters:   {len(discovery_audit.get('near_miss', []) or [])}")
print(f"  lint issues in scope: {len(lint_summary)} (of {len(lint_report)} total)")
print(f"  adjudication: {qc_inputs['n_validated']} validated, {qc_inputs['n_discarded']} discarded")
print(f"  SCRUB ran: {scrub_ran}")
print(f"  EDIT prompt saved: {os.path.exists('/tmp/agent_io/edit-prompt.txt')}")
print(f"  SCRUB prompt saved: {os.path.exists('/tmp/agent_io/scrub-prompt.txt')}")
print(f"  prev scheduled pulse for comparison: {prev_ts or '(none found)'}")
