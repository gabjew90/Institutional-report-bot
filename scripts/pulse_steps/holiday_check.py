import json, datetime
ctx = json.load(open('/tmp/ctx.json'))
flag = ctx.get('us_market_holiday')
ctx_today = str(ctx.get('today') or '')[:10]
utc_today = datetime.datetime.utcnow().strftime('%Y-%m-%d')
# Skip ONLY on a fresh, date-matching, truthy stamp. A None flag means
# the holiday calendar doesn't cover this year (stale list); a date
# mismatch means the context itself is stale — both PROCEED. Firing is
# the default; skipping is the rare, deliberate action.
if flag and ctx_today == utc_today:
    print(f"MARKET HOLIDAY: {flag} — skipping today's pulse")
    open('/tmp/holiday_skip.txt', 'w').write(str(flag))
else:
    print(f"holiday gate: proceed (flag={flag!r}, ctx_today={ctx_today}, utc_today={utc_today})")
