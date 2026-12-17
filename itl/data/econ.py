"""Scheduled market-moving US releases (Fed decisions, CPI, jobs) from config/econ_calendar.json.

The dates are copied from the official Fed and BLS schedules, so no request is made at run
time. Event days are flagged in the briefing, the morning digest and on paper fills so results
can be split later. They never block a trade on their own: that is the owner's call.
"""
import json
import os
from datetime import date, timedelta

PATH = os.environ.get('ITL_ECON', 'config/econ_calendar.json')


def load(path=None):
    try:
        with open(path or PATH) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def on(d, cal=None):
    """Events on date d: [{kind, name, time, effect}] (empty when none or no calendar)."""
    cal = cal if cal is not None else load()
    if not cal:
        return []
    d = str(d)
    out = []
    for kind, days in (cal.get('events') or {}).items():
        if d in days:
            k = (cal.get('kinds') or {}).get(kind) or {}
            out.append(dict(kind=kind, name=k.get('name', kind), time=k.get('time'), effect=k.get('effect')))
    return out


def upcoming(d, days=7, cal=None):
    """Events after d within `days` calendar days: [(date_str, event)]."""
    cal = cal if cal is not None else load()
    if not cal:
        return []
    d0 = d if isinstance(d, date) else date.fromisoformat(str(d))
    out = []
    for i in range(1, days + 1):
        x = d0 + timedelta(days=i)
        out += [(str(x), e) for e in on(x, cal)]
    return out


def stale(d, cal=None):
    """True when the calendar no longer covers date d (time to copy next year's dates)."""
    cal = cal if cal is not None else load()
    return not cal or str(d) > (cal.get('valid_through') or '')


def line(e):
    return f"{e['name']} at {e['time']} ET" if e.get('time') else e['name']
