from datetime import date
from itl.bars import Bar, et_ts

D = date(2026, 11, 24)   # a normal Tuesday session
PD = date(2026, 11, 23)  # prior session


def session(d, rows, start=(9, 30), interval=300):
    """rows: list of (o,h,l,c,v) 5m bars starting at start time ET."""
    t0 = et_ts(d, *start)
    return [Bar(t0 + i * interval, *r, interval=interval) for i, r in enumerate(rows)]


def flat(d, n, price=100.0, vol=1000, start=(9, 30)):
    return session(d, [(price, price + 0.2, price - 0.2, price, vol)] * n, start)
