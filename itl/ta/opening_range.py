"""15-minute opening range (L004): exactly three complete regular-session 5m bars 9:30-9:45 ET.

Returns None (with a reason) when bars are missing, so no ORB signal can fire on bad data.
"""
from itl.bars import et_ts


def opening_range(day_bars, d, now_ts, minutes=15, interval=300):
    need = minutes * 60 // interval
    start = et_ts(d, 9, 30)
    want = [start + i * interval for i in range(need)]
    got = {b.ts: b for b in day_bars if b.interval == interval}
    if now_ts < start + minutes * 60:
        return None, 'range not complete yet'
    missing = [t for t in want if t not in got]
    if missing:
        return None, f'missing {len(missing)} of {need} opening bars'
    bs = [got[t] for t in want]
    return dict(high=max(b.h for b in bs), low=min(b.l for b in bs), start=start,
                complete_at=start + minutes * 60, bars=need), None
