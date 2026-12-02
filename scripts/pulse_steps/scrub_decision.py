import json
dec = json.load(open('/tmp/lint_report.json.decision'))
issues = json.load(open('/tmp/lint_report.json'))
soft_kinds = set(dec.get('soft_kinds') or [])
hard = [i for i in issues if i.get('kind') not in soft_kinds]
# SCRUB's input: hard issues ONLY. Feeding the full report inflated
# {issue_count} and defeated SCRUB's own zero-issue no-op gate.
with open('/tmp/lint_hard.json', 'w') as f:
    json.dump(hard, f, indent=1)
print(f"hard_lint_issues: {dec['hard_issue_count']}")
print(f"soft_lint_issues: {dec['soft_issue_count']}")
decision = 'dispatch' if dec['scrub_recommended'] else 'skip'
with open('/tmp/scrub_decision.txt', 'w') as f:
    f.write(decision)
print(f'SCRUB_DECISION: {decision}')
