import json, datetime, re
ctx = json.load(open('/tmp/ctx.json'))
now = datetime.datetime.utcnow()
dumped = datetime.datetime.fromisoformat(
    (ctx.get('dumped_at_utc') or '').replace('Z', '')[:19]
)
age_min = (now - dumped).total_seconds() / 60
notes = []
if age_min > 75:
    from zoneinfo import ZoneInfo
    et = dumped.replace(tzinfo=datetime.timezone.utc).astimezone(
        ZoneInfo('America/New_York'))
    notes.append(
        f"STALE SNAPSHOT: this context was captured {age_min:.0f} minutes "
        f"ago (~{et.strftime('%-I:%M %p')} ET). Live prices, news, and "
        f"'this morning' framings in the context are AS OF THAT TIME. "
        f"Timestamp any live level you cite ('as of ~{et.strftime('%-I:%M %p')} "
        f"ET') and do not present them as the current tape."
    )
# Events whose scheduled ET time falls between the dump and NOW have
# already printed even though the snapshot's calendar says upcoming.
cal = ctx.get('economic_calendar') or ''
for line in cal.splitlines():
    m = re.match(r"\s*(\d{2})-(\d{2}) (\d{2}):(\d{2}) ET \| \[US\] ([^|]+)\|?", line)
    if not m:
        continue
    mo, dy, hh, mm, name = m.groups()
    try:
        # zoneinfo, NOT a fixed +4h: EDT hardcoding is off by one hour
        # November through March, which misplaces every 8:30 ET print in
        # exactly the straddle window this check exists for.
        from zoneinfo import ZoneInfo
        sched_et = datetime.datetime(
            now.year, int(mo), int(dy), int(hh), int(mm),
            tzinfo=ZoneInfo('America/New_York'))
        sched_utc = sched_et.astimezone(
            datetime.timezone.utc).replace(tzinfo=None)
    except ValueError:
        continue
    if dumped < sched_utc <= now and 'ACTUAL=' not in line:
        notes.append(
            f"PRESS-TIME EVENT: '{name.strip()}' printed at {hh}:{mm} ET — "
            f"BEFORE this pulse posts but AFTER this calendar snapshot. "
            f"The calendar row has no actual, but the CORPUS often does: "
            f"morning notes analyzed after the print carry it as "
            f"macro rows with status='released' or data_points with "
            f"figure_status='released' (on 2026-08-04 the ISM actual sat "
            f"in a Deutsche Bank note for 7 hours while the pulse claimed "
            f"no feed had it). SEARCH analyses_json for this event's "
            f"released figure FIRST and report the ACTUAL with its bank "
            f"attribution. Only if no analysis carries it: say it was "
            f"scheduled for that time and the figure isn't available "
            f"here yet. NEVER as upcoming, NEVER invent or guess the "
            f"actual, never describe a reaction to it, and NEVER "
            f"narrate pipeline internals to readers (no 'reached our "
            f"feed', 'propagating', 'ingested', 'snapshot'). It does "
            f"not go in WHAT TO WATCH."
        )
if notes:
    open('/tmp/press_time_note.txt', 'w').write(
        "[PRESS-TIME NOTE — binding, overrides the calendar's "
        "upcoming/released split]\n" + "\n".join(f"- {n}" for n in notes)
    )
    print("press-time note written:", len(notes), "item(s)")
else:
    print("press-time check clean — snapshot fresh, no straddled events")
