import json, os, re, datetime, glob

ctx = json.load(open('/tmp/ctx.json'))
inputs_per_theme = json.load(open('/tmp/adjudication_inputs.json'))

def slug(theme: str) -> str:
    return re.sub(r'[^a-z0-9]+', '_', theme.lower()).strip('_')

validated = []
discarded = []

for theme, inputs in inputs_per_theme.items():
    raw_path = f'/tmp/adj_raw_{slug(theme)}.json'
    if not os.path.exists(raw_path):
        discarded.append({'theme': theme, 'reason': 'sub_agent_no_output'})
        continue

    raw = open(raw_path).read().strip()
    # Sub-agents sometimes emit fenced JSON; strip a leading/trailing fence.
    if raw.startswith('```'):
        raw = re.sub(r'^```[a-zA-Z]*\n', '', raw)
        raw = re.sub(r'\n```\s*$', '', raw)
    try:
        adj = json.loads(raw)
    except json.JSONDecodeError as e:
        discarded.append({'theme': theme, 'reason': f'json_decode: {e}'})
        continue

    # Lint -------------------------------------------------------------------
    valid_evidence = {ts['evidence'] for ts in inputs['theme_stances']
                       if ts.get('evidence')}
    valid_sources = {ts.get('source') for ts in inputs['theme_stances']
                     if ts.get('source')}
    valid_what_invalidates = ' || '.join(
        (tp.get('what_invalidates') or '') for tp in inputs['tension_points']
    )
    valid_data_strings = ' || '.join(
        f"{kdp.get('figure','')} | {kdp.get('metric','')} | {kdp.get('context','')}"
        for kdp in inputs['key_data_points']
    )

    fail_reason = None

    # Rule 0: a theme with empty inputs cannot legitimately produce non-empty
    # output. Defense in depth — the early-exit guard at the end of 3.5.1
    # should prevent this from reaching the sub-agent at all, but if a
    # theme somehow slipped through with empty inputs AND the agent emitted
    # any facts/predictions, the only honest reading is fabrication.
    inputs_empty = (
        not inputs['theme_stances']
        and not inputs['tension_points']
        and not inputs['key_data_points']
    )
    output_nonempty = (
        bool(adj.get('facts_agreed'))
        or bool(adj.get('facts_contested'))
        or bool(adj.get('falsifiable_predictions'))
    )
    if inputs_empty and output_nonempty:
        fail_reason = 'inputs empty but adjudication has non-empty output arrays — fabrication suspected'

    # Rule 1: evidence_quotes must exact-match a theme_stances.evidence
    if not fail_reason:
        pass  # fall through to existing checks below
    for fa in adj.get('facts_agreed', []) or []:
        for q in fa.get('evidence_quotes', []) or []:
            if q not in valid_evidence:
                fail_reason = f'facts_agreed evidence_quote not in inputs: {q!r}'
                break
        if fail_reason: break
    if not fail_reason:
        for fc in adj.get('facts_contested', []) or []:
            for k in ('for_evidence', 'against_evidence'):
                v = fc.get(k)
                if v and v not in valid_evidence:
                    fail_reason = f'facts_contested {k} not in inputs: {v!r}'
                    break
            if fail_reason: break

    # Agency / wire-service / Tier-2 bank whitelist. Two distinct
    # categories pooled here as a fallback for when the adjudicator
    # correctly cites a source that isn't in this theme's
    # theme_stances:
    #
    # (a) Non-bank entities that produce market-moving data (oil
    #     supply, monetary policy, trade flows). The 2026-06-01 QC
    #     found two 4-bank discovered themes (`middle east conflict
    #     impacts`, `US Strategic Petroleum Reserve drawdown`)
    #     discarded for the identical error
    #     `falsifiable_prediction bank not in inputs: 'IEA'` —
    #     adjudicator correctly identified IEA as the oil-supply
    #     source, but IEA isn't a bank.
    #
    # (b) Known Tier-2 European bank desks that frequently appear in
    #     the corpus but may not land in theme_stances for every
    #     theme (Phase B contextual-mention promotion is capped at
    #     MAX_TOTAL_STANCE_ENTRIES headroom; if Phase A real stances
    #     already use the budget, the Tier-2 desk's mention doesn't
    #     make it into theme_stances even though it's in the corpus).
    #     The 2026-06-04 QC and 2026-06-08 QC both flagged the same
    #     false-positive class: Berenberg (4 PDFs in 06-08 corpus)
    #     discarded from `fed policy outlook` on `bank not in inputs:
    #     'Berenberg'` because the synthetic-stance budget had been
    #     consumed by other banks first. Same pattern hit Scotiabank
    #     on 06-04. Adding the known European Tier-2 desks to this
    #     fallback whitelist is conceptually a "known-source allowlist"
    #     rather than a strict agency list — the comment/name now
    #     reflects that.
    AGENCY_WHITELIST = frozenset({
        # (a) Agencies / wire services
        'IEA', 'International Energy Agency',
        'EIA', 'US EIA', 'Energy Information Administration',
        'OPEC', 'OPEC+',
        'Bloomberg', 'Reuters',
        'BIS', 'Bank for International Settlements',
        'IMF', 'International Monetary Fund',
        'World Bank',
        'BLS', 'Bureau of Labor Statistics',
        'BEA', 'Bureau of Economic Analysis',
        'Federal Reserve', 'FOMC', 'Fed',
        'ECB', 'BOJ', 'BoE', 'PBOC',
        'OECD', 'WTO',
        # (b) Known Tier-2 European + APAC bank desks that frequently
        # appear in the corpus via contextual mentions (Phase B) and
        # may not land in theme_stances on every theme due to the
        # synthetic-stance budget cap. These are real banks already
        # validated as input PDF sources on past pulses; allowlisting
        # prevents the "bank not in inputs" false-positive observed
        # on Berenberg (2026-06-08) and Scotiabank (2026-06-04).
        'Berenberg',
        'UniCredit',
        'Mizuho International', 'Mizuho',
        'Crédit Agricole CIB', 'Credit Agricole CIB', 'CA-CIB',
        'ANZ Research', 'ANZ',
        'SEB',
        'Lloyds', 'Lloyds Banking Group',
        'Scotiabank',
        'Nordea',
        'Danske Bank', 'Danske',
        'Rabobank',
        'ING',
        'BNP Paribas', 'BNP',
        'Société Générale', 'SocGen',
        'Natixis',
        'Commerzbank',
        'Standard Chartered', 'StanChart',
        'TS Lombard',
        'BCA Research', 'BCA',
        'The Market Ear', 'TME',
    })

    def _is_valid_source(name: str) -> bool:
        # COMPOSITE SOURCES (fixed 2026-09-01). The adjudicator writes
        # a joint attribution as one string when two banks assert the
        # same fact -- "Deutsche Bank + Goldman Sachs". Exact matching
        # rejected those, so a theme whose only multi-bank fact was
        # jointly sourced was DISCARDED for a bug, not a judgment: on
        # 2026-09-01 the `jackson hole symposium` theme dropped this
        # way, and the published MAIN EVENT was built on Jackson Hole
        # without ever naming it.
        #
        # Split on the separators the adjudicator actually uses and
        # require EVERY part to be valid: a composite is only as
        # trustworthy as its weakest attribution, so "Goldman Sachs +
        # SomeMadeUpDesk" must still fail.
        if not name:
            return True
        if name in valid_sources or name in AGENCY_WHITELIST:
            return True
        parts = [p.strip() for p in re.split(r'\s*(?:\+|&|/|,| and )\s*', name) if p.strip()]
        if len(parts) < 2:
            return False
        return all(p in valid_sources or p in AGENCY_WHITELIST
                   for p in parts)

    # Rule 2: banks must appear in input sources (or agency whitelist)
    if not fail_reason:
        for fa in adj.get('facts_agreed', []) or []:
            for bank in fa.get('banks_for', []) or []:
                if not _is_valid_source(bank):
                    fail_reason = f'facts_agreed banks_for not in input sources or agency whitelist: {bank!r}'
                    break
            if fail_reason: break
    if not fail_reason:
        for fc in adj.get('facts_contested', []) or []:
            for k in ('banks_for', 'banks_against'):
                for bank in fc.get(k, []) or []:
                    if not _is_valid_source(bank):
                        fail_reason = f'facts_contested {k} not in input sources or agency whitelist: {bank!r}'
                        break
                if fail_reason: break
            if fail_reason: break

    # Rule 3: falsifiable_predictions must trace (banks or agency whitelist)
    if not fail_reason:
        for pred in adj.get('falsifiable_predictions', []) or []:
            claim = pred.get('claim') or ''
            if claim and (claim not in valid_what_invalidates and
                          claim not in valid_data_strings):
                fail_reason = f'falsifiable_prediction claim not in inputs: {claim!r}'
                break
            bank = pred.get('bank')
            if bank and not _is_valid_source(bank):
                fail_reason = f'falsifiable_prediction bank not in inputs or agency whitelist: {bank!r}'
                break

    # Rule 4: stance_counts must match
    if not fail_reason:
        if adj.get('stance_counts') != inputs['stance_counts']:
            fail_reason = (f"stance_counts mismatch: "
                           f"{adj.get('stance_counts')} vs {inputs['stance_counts']}")

    # Rule 5 (LOOSENED twice): facts_agreed entries are kept if ANY of
    #   (a) the fact itself has ≥2 banks_for, OR
    #   (b) the THEME has ≥2 banks supportive, OR
    #   (c) the THEME has ≥2 banks neutral (DISCOVERY branch — see below).
    #
    # First loosen (b) — the original rule (drop facts cited by only one
    # bank) silently nuked the most-covered theme on the 2026-05-08T23-33-34Z
    # run. The 8-bank `ai hyperscaler capex` theme had Goldman's $755B
    # number, UniCredit's $710-725B number, BofA's AI Big 10 stat — each
    # cited by only one bank but ALL backing a theme with 6 supportive
    # stances. Original Rule 5 dropped them all → theme had no remaining
    # content → discarded.
    #
    # Second loosen (c) — discovered themes (Phase B promoted) have
    # supportive=0 / neutral=N because no bank took a primary stance.
    # Branch (b) silently nukes them too. The 2026-05-13 Trump-Xi theme
    # (12 banks neutral, 0 supportive) lost every adjudicated fact under
    # the post-first-loosen rule and was dropped from the pulse. Branch (c)
    # treats high neutral count as equivalent consensus signal — banks
    # engaged with the topic at the mention level even without a stance.
    theme_supportive_count = (inputs.get('stance_counts') or {}).get('supportive', 0)
    theme_neutral_count = (inputs.get('stance_counts') or {}).get('neutral', 0)
    theme_consensus_floor = max(theme_supportive_count, theme_neutral_count)
    if not fail_reason and adj.get('facts_agreed'):
        before = len(adj['facts_agreed'])
        adj['facts_agreed'] = [
            fa for fa in adj['facts_agreed']
            if (
                len(fa.get('banks_for') or []) >= 2
                or theme_consensus_floor >= 2
            )
        ]
        dropped = before - len(adj['facts_agreed'])
        if dropped:
            print(f"  facts_agreed: dropped {dropped} single-bank entr{'y' if dropped == 1 else 'ies'} from {theme!r} (theme consensus floor: {theme_consensus_floor} = max(supportive={theme_supportive_count}, neutral={theme_neutral_count}))")

    # Rule 6: falsifiable_predictions[*].deadline must be either an ISO
    # date prefix OR a short conditional substring. Catches the failure
    # mode where the sub-agent puts a description ("Anthropic backlog
    # account for GOOGL") in the deadline field. Filter bad entries in
    # place rather than failing the theme.
    if not fail_reason and adj.get('falsifiable_predictions'):
        before = len(adj['falsifiable_predictions'])
        def _deadline_ok(pred):
            dl = (pred.get('deadline') or '').strip()
            if not dl:
                return False
            # ISO date at the start (with optional rest like time)
            if re.match(r'^\d{4}-\d{2}-\d{2}', dl):
                return True
            # Short conditional/relative — must be <= 30 chars and look
            # like a deadline cue, not a noun phrase description. The
            # description-shape heuristic: contains an article + verb-ish
            # word combination ("the X of Y", "for Y", "account for Y").
            if len(dl) > 40:
                return False
            description_smell = (
                ' for ' in dl.lower()
                or 'account' in dl.lower()
                or 'estimate' in dl.lower()
                or dl.lower().startswith('the ')
            )
            if description_smell:
                return False
            return True
        adj['falsifiable_predictions'] = [
            p for p in adj['falsifiable_predictions'] if _deadline_ok(p)
        ]
        dropped = before - len(adj['falsifiable_predictions'])
        if dropped:
            print(f"  falsifiable_predictions: dropped {dropped} entr{'y' if dropped == 1 else 'ies'} with bad deadline format from {theme!r}")

    # Final emptiness check after Rule 5 / 6 filtering — if the entire
    # adjudication block is now empty (no agreed, no contested, no
    # predictions), the theme adjudication has no remaining signal value.
    # Discard it so DRAFT doesn't waste prompt budget on an empty block.
    if not fail_reason:
        post_filter_empty = (
            not adj.get('facts_agreed')
            and not adj.get('facts_contested')
            and not adj.get('falsifiable_predictions')
        )
        if post_filter_empty:
            fail_reason = 'after Rule 5/6 filtering, theme has no remaining content (single-bank facts dropped, bad deadlines dropped)'

    # Self-discard: the model marked `selected: false` itself (the
    # ADJUDICATION_SYSTEM prompt now instructs it to do so when evidence
    # is too thin for honest commitment). Trust that signal.
    if not fail_reason and adj.get('selected') is False:
        fail_reason = 'self-discarded by adjudicator (insufficient evidence to commit)'

    # Ungrounded-claims check: facts_agreed has entries but NONE of them
    # carry a single verbatim evidence quote. That means the adjudicator
    # composed claims it couldn't ground in the corpus — exactly the
    # rubber-stamp failure mode we want to catch. Even one quote across
    # all entries is fine; zero across all entries is the signal.
    if not fail_reason:
        fa = adj.get('facts_agreed') or []
        if fa:
            total_quotes = sum(
                len(entry.get('evidence_quotes') or []) for entry in fa
            )
            if total_quotes == 0:
                fail_reason = 'ungrounded: facts_agreed has entries but no evidence_quotes across any of them'

    if fail_reason:
        discarded.append({'theme': theme, 'reason': fail_reason})
    else:
        validated.append(adj)

adj_file = {
    'pulse_date': ctx.get('today'),
    'window_label': ctx.get('window_label', ''),
    'themes': validated,
    'discarded_themes': discarded,
}
with open('/tmp/adjudication.json', 'w') as f:
    json.dump(adj_file, f, indent=2)

print(f"Adjudication: {len(validated)} validated, {len(discarded)} discarded")
for d in discarded:
    print(f"  DISCARDED {d['theme']}: {d['reason']}")
