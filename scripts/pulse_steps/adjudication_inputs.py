import json
import re

ctx = json.load(open('/tmp/ctx.json'))
analyses = json.loads(ctx['analyses_json'])
# Defensive: theme_map was added to the context payload alongside this
# routine. If a fire happens before the next dump-context cycle includes
# it, fall through with no themes — adjudication writes an empty file
# and DRAFT runs as before.
theme_map = ctx.get('theme_map') or {}
if not theme_map:
    print('WARNING: theme_map missing from context payload — skipping adjudication this fire')
    import sys; sys.exit(0)

# Rank themes for selection: bank count first, then PDF count, with a small
# nudge for net-directional themes (supportive - skeptical). Keep the floor
# permissive (banks >= 2) so cross-bank theme tail isn't lost; the lint pass
# will discard themes that can't be adjudicated cleanly anyway.
def weight(info):
    return (
        info.get('banks', 0)
        + 0.1 * (info.get('supportive', 0) - info.get('skeptical', 0))
        + 0.05 * info.get('pdfs', 0)
    )

ranked = sorted(
    [(t, info) for t, info in theme_map.items() if info.get('banks', 0) >= 2],
    key=lambda kv: -weight(kv[1]),
)

# Top 8 themes is the upper bound — real selection often comes back smaller
# after lint. INSIGHTS in the final pulse target 4-6 themes; we adjudicate a
# few more so the prose layer has headroom.
selected = ranked[:8]
print(f"Selected {len(selected)} themes for adjudication:")
for theme, info in selected:
    print(f"  - {theme}: {info.get('banks',0)} banks / {info.get('pdfs',0)} PDFs / "
          f"stance {info.get('supportive',0)}-{info.get('skeptical',0)}-{info.get('neutral',0)}")

# For each selected theme, collect ONLY that theme's evidence:
#   - theme_stances entries whose theme matches (case-insensitive, stripped)
#   - tension_points whose theme matches
#   - key_data_points from PDFs that contributed a stance to this theme
#     (data points carry no theme label themselves; sourcing PDFs are the
#     proxy for relevance)
def norm(s: str) -> str:
    """Mirror report.synthesizer._normalize_theme_tag exactly so per-theme
    matching against theme_map keys works.

    theme_map keys are produced by _normalize_theme_tag in synthesizer.py:
    lowercase, drop leading articles, replace hyphens/slashes/underscores
    with spaces, strip non-word punctuation, collapse whitespace. The raw
    theme_stances[*].theme labels in analyses_json keep hyphens and casing
    ('AI hyperscaler capex super-cycle'). Without mirroring the full
    normalization, the per-theme filter silently matches zero stances for
    every multi-word hyphenated theme (e.g. 'super-cycle', 'rate-cut',
    're-accelerating') and adjudication runs vacuously.
    """
    if not s:
        return ''
    t = s.lower().strip()
    for art in ('the ', 'a ', 'an '):
        if t.startswith(art):
            t = t[len(art):]
    t = re.sub(r'[/\-_]', ' ', t)
    t = re.sub(r'[^\w\s]', '', t)
    t = re.sub(r'\s+', ' ', t).strip()
    return t

# Phase A's embedding clustering produces canonical labels (`theme_map`
# keys) that may merge MULTIPLE raw stance labels into one cluster.
# Without the normalization map, this loop would only match stances
# whose normalized tag exactly equals a cluster key — losing every
# stance whose raw label was a cluster member but not the canonical
# itself. The 2026-05-08T22-50-50Z run hit this: the 8-bank "AI
# hyperscaler capex" cluster matched only 1 stance because 7 banks'
# raw labels (e.g. "AI capex", "hyperscaler buyback collapse",
# "AI infrastructure spending") all merged into one canonical key.
#
# Fix: build a reverse lookup `norm(stance.theme) → canonical_cluster_label`
# from the theme_normalization map the synthesizer surfaced. Match by
# resolving stance.theme through this map FIRST, then comparing to the
# theme_name we're collecting inputs for.
norm_to_canonical = (ctx.get('theme_normalization') or {}).get('norm_to_canonical') or {}

def stance_belongs_to(stance_theme: str, theme_name: str) -> bool:
    """Return True if a raw stance label maps to the same canonical
    cluster as `theme_name`. Falls back to direct normalized equality
    when the normalization map is empty (older context dumps that
    pre-date the theme_normalization field — keeps the routine
    backward-compatible)."""
    sn = norm(stance_theme)
    tn = norm(theme_name)
    if not sn or not tn:
        return False
    if sn == tn:
        return True
    # Resolve through cluster map: stance might be a cluster member
    # whose canonical label equals theme_name.
    canonical_for_stance = norm_to_canonical.get(sn)
    canonical_for_theme = norm_to_canonical.get(tn, tn)
    if canonical_for_stance and canonical_for_stance == canonical_for_theme:
        return True
    return False

inputs_per_theme = {}
for theme_name, info in selected:
    theme_stances = []
    tension_points = []
    key_data_points = []
    contributing_sources = set()

    for a in analyses:
        src = a.get('source') or 'Unknown'
        contributed = False
        for ts in a.get('theme_stances', []) or []:
            if stance_belongs_to(ts.get('theme', ''), theme_name):
                theme_stances.append({
                    'source': src,
                    'theme': ts.get('theme'),
                    'stance': ts.get('stance'),
                    'conviction': ts.get('conviction'),
                    'key_argument': ts.get('key_argument'),
                    'primary_instruments': ts.get('primary_instruments') or [],
                    'vs_consensus': ts.get('vs_consensus'),
                    'evidence': ts.get('evidence'),
                })
                contributed = True
        for tp in a.get('tensions', []) or []:
            if stance_belongs_to(tp.get('theme', ''), theme_name):
                tension_points.append({
                    'source': src,
                    'theme': tp.get('theme'),
                    'bull_case': tp.get('bull_case'),
                    'bear_case': tp.get('bear_case'),
                    'what_invalidates': tp.get('what_invalidates'),
                })
                contributed = True
        if contributed:
            contributing_sources.add(src)

    # Data points from any PDF that contributed evidence to this theme
    for a in analyses:
        if (a.get('source') or 'Unknown') in contributing_sources:
            for kdp in a.get('data_points', []) or []:
                key_data_points.append({
                    'source_bank': kdp.get('source_bank') or a.get('source'),
                    'figure': kdp.get('figure'),
                    'metric': kdp.get('metric'),
                    'context': kdp.get('context'),
                })

    inputs_per_theme[theme_name] = {
        'theme': theme_name,
        'discovered': bool(info.get('discovered')),
        'stance_counts': {
            'supportive': info.get('supportive', 0),
            'skeptical': info.get('skeptical', 0),
            'neutral': info.get('neutral', 0),
        },
        'theme_stances': theme_stances,
        'tension_points': tension_points,
        'key_data_points': key_data_points,
    }

# UNIFIED ADJUDICATION INPUT CONTRACT
#
# For EVERY theme, regardless of whether it's primary-Phase-A or
# discovery-Phase-B, regardless of stance count, the sub-agent's input
# is the union of:
#
#   1. Real Phase A stance entries — collected above via the
#      stance_belongs_to() loop. PDFs that stance-labeled this theme.
#
#   2. Phase B mention evidence — from EVERY Phase B cluster that maps
#      to this theme. Two sources:
#        - The cluster whose canonical IS this theme (discovery-promoted
#          themes; this is how Trump-Xi-class topics get evidence).
#        - Every "covered" near-miss cluster whose nearby_phase_a list
#          contains this theme (this is how heavyweight primary themes
#          with thin Phase A seeds get their 16-bank engagement reflected
#          in adjudication input, not just in theme_map bank counts).
#
# This replaces three earlier code paths (real-stance-only, discovery-
# fallback for empty themes, thin-primary augment for ≤2-stance themes)
# with one always-on rule. The bug it fixes:
#
#   Adjudication kept discarding heavyweight themes (16 banks Hormuz,
#   14 banks Trump-Xi) because their per-theme inputs looked like 1-bank
#   themes — only 1 PDF gave a stance, the other 15 banks just mentioned.
#   Rule 5 correctly applied the thin-theme filter to what was correctly
#   detected as thin INPUT. The bug was never Rule 5; it was the input
#   contract dropping 15 of 16 banks' content before adjudication saw it.
#
#   The fix is upstream: feed adjudication evidence proportional to the
#   actual bank engagement, not just what Phase A's stance-labeled PDFs
#   happened to carry. Once the input is correct, Rule 5 stops being
#   a forcing function for special cases and just works.
#
# Bank attribution: each synthetic stance is attributed to the bank(s)
# that ACTUALLY produced that member string, via the cluster's
# `member_banks` map (ground truth serialized by theme_clusterer since
# 2026-08-04). Never assign a bank a member it didn't say — the old
# cycle-across-the-union behavior was fabricated attribution, and
# adjudication validated quotes against those fabricated pairings.
# Members deduplicated by string identity so the same mention isn't
# surfaced twice from two different clusters covering the same topic.
discovery_promoted = (ctx.get('discovery_audit') or {}).get('promoted') or []
discovery_near_miss = (ctx.get('discovery_audit') or {}).get('near_miss') or []

# Build the lookup: theme_name -> list of Phase B clusters that map to it.
# Promoted clusters: their canonical IS the theme name.
# Covered near-miss clusters: their nearby_phase_a list contains the
# Phase A theme(s) they cover (one cluster can map to multiple themes
# when it bridges fragmented Phase A labels).
phase_b_clusters_by_theme: dict[str, list[dict]] = {}

def _add_phase_b_cluster(theme: str, cluster: dict) -> None:
    phase_b_clusters_by_theme.setdefault(theme, []).append(cluster)

for cluster in discovery_promoted:
    canonical = cluster.get('canonical')
    if canonical:
        _add_phase_b_cluster(canonical, cluster)

for cluster in discovery_near_miss:
    if cluster.get('reason') != 'covered':
        continue
    # Phase B's own promotion bar is 3 banks; below that the cluster is
    # too thin to be considered a real cross-bank signal. Reusing that
    # bar here for consistency — single- and two-bank "coverage" isn't
    # evidence worth augmenting from.
    if cluster.get('n_banks', 0) < 3:
        continue
    nearby = cluster.get('nearby_phase_a') or []
    for entry in nearby:
        # nearby_phase_a items are [label, sim] pairs in the audit JSON.
        label = entry[0] if isinstance(entry, (list, tuple)) else entry
        if label:
            _add_phase_b_cluster(label, cluster)

# Total real+synthetic cap per theme. Keeps the sub-agent prompt
# bounded; if real stances already fill the cap, synthetic augment
# is a no-op (no dilution). Headroom = MAX_TOTAL_STANCE_ENTRIES -
# real_count, computed per theme at augment time.
MAX_TOTAL_STANCE_ENTRIES = 25


def _synthesize_stances_from_clusters(
    target_inputs: dict,
    clusters: list[dict],
    theme_name: str,
    cap: int,
) -> int:
    """Append synthetic neutral-stance entries to theme_stances from one
    or more Phase B clusters that map to this theme. Members are
    deduplicated by string identity across clusters. Bank attribution
    cycles across the union of all contributing banks. Also folds in
    key_data_points from any PDF whose source bank is in the union.
    Returns the number of synthetic stance entries appended.
    """
    if cap <= 0 or not clusters:
        return 0
    seen_members: set[str] = set()
    pooled_members: list[str] = []
    member_bank_map: dict[str, list[str]] = {}
    all_banks: set[str] = set()
    for cluster in clusters:
        for b in (cluster.get('banks') or []):
            if b:
                all_banks.add(b)
        cluster_mb = cluster.get('member_banks') or {}
        for m in (cluster.get('members') or []):
            if not m or m in seen_members:
                continue
            seen_members.add(m)
            pooled_members.append(m)
            mb = [b for b in (cluster_mb.get(m) or []) if b]
            if mb:
                member_bank_map[m] = mb
            if len(pooled_members) >= cap:
                break
        if len(pooled_members) >= cap:
            break

    if not pooled_members or not all_banks:
        return 0

    # Bank attribution comes from the cluster's member_banks pairing —
    # the bank(s) that ACTUALLY said each member string (theme_clusterer
    # serializes string_to_banks per member since 2026-08-04). The old
    # round-robin over the bank union fabricated attribution and let
    # DRAFT print "Bank X argues Y" where X never said Y. A member with
    # no pairing (legacy payload) is attributed to the cluster
    # collectively, never to an arbitrary single bank.
    for member in pooled_members:
        mb = member_bank_map.get(member)
        if mb:
            bank = mb[0] if len(mb) == 1 else " + ".join(mb[:3])
        else:
            bank = "multiple desks (unattributed)"
        target_inputs['theme_stances'].append({
            'source': bank,
            'theme': theme_name,
            'stance': 'neutral',
            'conviction': None,
            'key_argument': member,
            'primary_instruments': [],
            'vs_consensus': None,
            'evidence': member,
        })

    # Fold in key_data_points from any PDF whose source bank is in the
    # union of contributing banks (same proxy as before — analyses_json
    # doesn't carry pdf_file_id, so bank-match is our best PDF filter).
    for a in analyses:
        if (a.get('source') or 'Unknown') in all_banks:
            for kdp in a.get('data_points', []) or []:
                target_inputs['key_data_points'].append({
                    'source_bank': kdp.get('source_bank') or a.get('source'),
                    'figure': kdp.get('figure'),
                    'metric': kdp.get('metric'),
                    'context': kdp.get('context'),
                })
    return len(pooled_members)


# Apply uniformly. No source-flag branching, no thin-stance threshold,
# no fully-empty special case.
#   - 5 real stances + no Phase B coverage  -> no-op, real stances stand alone.
#   - 5 real stances + 16-bank Phase B cover -> up to 20 synthetic added.
#   - 1 real stance  + 16-bank Phase B cover -> up to 24 synthetic added.
#   - 0 real stances + promoted Phase B     -> up to 25 synthetic added.
# Pruning below still drops themes with zero inputs after this loop.
for theme_name in list(inputs_per_theme):
    inputs = inputs_per_theme[theme_name]
    clusters = phase_b_clusters_by_theme.get(theme_name) or []
    if not clusters:
        continue
    n_real = len(inputs['theme_stances'])
    headroom = MAX_TOTAL_STANCE_ENTRIES - n_real
    if headroom <= 0:
        continue  # real stances already fill the cap
    appended = _synthesize_stances_from_clusters(
        inputs, clusters, theme_name, cap=headroom,
    )
    if appended:
        total_phase_b_banks = sum(c.get('n_banks', 0) for c in clusters)
        print(
            f"  unified augment for '{theme_name}': "
            f"{n_real} real stances + {appended} mention-derived "
            f"(from {len(clusters)} Phase B cluster(s), {total_phase_b_banks} pooled bank-entries)"
        )

# Per-theme match diagnostics — surfaces silent vacuous-match bugs (e.g.,
# theme_map vs theme_stances normalization mismatches) by reporting the
# actual evidence counts each theme picked up.
print(f"\nAdjudication input diagnostics:")
empty_themes = []
for theme_name, inputs in inputs_per_theme.items():
    n_st = len(inputs['theme_stances'])
    n_tp = len(inputs['tension_points'])
    n_dp = len(inputs['key_data_points'])
    print(f"  {theme_name}: {n_st} stances, {n_tp} tensions, {n_dp} data_points")
    if n_st == 0:
        empty_themes.append(theme_name)
if empty_themes:
    print(f"\nWARNING: {len(empty_themes)} theme(s) matched ZERO stances — likely a normalization mismatch between theme_map keys and theme_stances labels. Themes: {empty_themes}")

# Early-exit guard: prune themes with no usable inputs BEFORE dispatching
# sub-agents. A theme with zero stances/tensions/data_points cannot
# produce a meaningful adjudication — the sub-agent would emit empty
# arrays and the lint would pass vacuously (every rule has nothing to
# validate against). Prune saves ~10s per empty theme of latency and
# turns silent failures into explicit drops.
pruned = {
    t: i for t, i in inputs_per_theme.items()
    if len(i['theme_stances']) > 0
       or len(i['tension_points']) > 0
       or len(i['key_data_points']) > 0
}
dropped_for_emptiness = [t for t in inputs_per_theme if t not in pruned]
if dropped_for_emptiness:
    print(f"\nDropping {len(dropped_for_emptiness)} theme(s) before dispatch — no usable inputs: {dropped_for_emptiness}")
inputs_per_theme = pruned

with open('/tmp/adjudication_inputs.json', 'w') as f:
    json.dump(inputs_per_theme, f, indent=1)
print(f"\nWrote adjudication inputs for {len(inputs_per_theme)} themes -> /tmp/adjudication_inputs.json")
