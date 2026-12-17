"""Core bar type and US equity session helpers. Standard library only.

Timestamps are epoch seconds (UTC) for the bar START. A bar is complete only when
start + interval <= the evaluation time. Nothing downstream may read an incomplete bar
as if it were closed.
"""
from dataclasses import dataclass, asdict
from datetime import datetime, date, time, timedelta, timezone
from zoneinfo import ZoneInfo

ET = ZoneInfo('America/New_York')
RTH_OPEN = time(9, 30)
RTH_CLOSE = time(16, 0)

# NYSE full-day holidays and early closes. Extend each year; unknown dates are treated as
# normal sessions and flagged by the freshness gate if no bars arrive.
HOLIDAYS = {
    date(2025, 1, 1), date(2025, 1, 9), date(2025, 1, 20), date(2025, 2, 17), date(2025, 4, 18),
    date(2025, 5, 26), date(2025, 6, 19), date(2025, 7, 4), date(2025, 9, 1), date(2025, 11, 27),
    date(2025, 12, 25),
    date(2026, 1, 1), date(2026, 1, 19), date(2026, 2, 16), date(2026, 4, 3), date(2026, 5, 25),
    date(2026, 6, 19), date(2026, 7, 3), date(2026, 9, 7), date(2026, 11, 26), date(2026, 12, 25),
    date(2027, 1, 1), date(2027, 1, 18), date(2027, 2, 15), date(2027, 3, 26), date(2027, 5, 31),
    date(2027, 6, 18), date(2027, 7, 5), date(2027, 9, 6), date(2027, 11, 25), date(2027, 12, 24),
}
EARLY_CLOSE = {  # 1:00 PM ET
    date(2025, 7, 3), date(2025, 11, 28), date(2025, 12, 24),
    date(2026, 11, 27), date(2026, 12, 24),
    date(2027, 11, 26),
}


@dataclass(frozen=True)
class Bar:
    ts: int          # bar start, epoch seconds UTC
    o: float
    h: float
    l: float
    c: float
    v: float
    interval: int = 300  # seconds

    @property
    def end(self):
        return self.ts + self.interval

    @property
    def et(self):
        return datetime.fromtimestamp(self.ts, ET)

    def complete_at(self, now_ts):
        return self.end <= now_ts

    def to_dict(self):
        return asdict(self)


def is_trading_day(d):
    return d.weekday() < 5 and d not in HOLIDAYS


def session_close(d):
    return time(13, 0) if d in EARLY_CLOSE else RTH_CLOSE


def is_rth(bar):
    t = bar.et
    d = t.date()
    if not is_trading_day(d):
        return False
    return RTH_OPEN <= t.time() and (t + timedelta(seconds=bar.interval)).time() <= session_close(d) \
        and (t + timedelta(seconds=bar.interval)).date() == d


def by_session(bars):
    """Group bars by ET calendar date, preserving order."""
    out = {}
    for b in bars:
        out.setdefault(b.et.date(), []).append(b)
    return out


def previous_trading_day(d):
    d -= timedelta(days=1)
    while not is_trading_day(d):
        d -= timedelta(days=1)
    return d


def et_ts(d, hh, mm):
    """Epoch seconds for an ET wall-clock time on date d."""
    return int(datetime.combine(d, time(hh, mm), ET).timestamp())


def daily_from_intraday(bars):
    """Build daily RTH bars from intraday bars (used when only intraday is cached)."""
    out = []
    for d, bs in by_session([b for b in bars if is_rth(b)]).items():
        out.append(Bar(et_ts(d, 9, 30), bs[0].o, max(b.h for b in bs), min(b.l for b in bs), bs[-1].c,
                       sum(b.v for b in bs), 86400))
    return out
