"""Known-level engine (L004/L009). Every level carries provenance and the time it became known.

Rules: a level may only be used at or after its `known_at`. Swing pivots are confirmed
`right` bars after the pivot bar, so they become known at the close of the confirming bar.
"""
from itl.bars import by_session, is_rth, previous_trading_day, et_ts


def level(price, kind, known_at, source='algorithmic', note=''):
    return dict(price=round(price, 4), kind=kind, known_at=int(known_at), source=source, note=note)


def prior_day_levels(bars, d):
    """Prior regular-session high/low/close for session date d, known at d's 9:30 ET."""
    sessions = by_session([b for b in bars if is_rth(b)])
    pd = previous_trading_day(d)
    bs = sessions.get(pd)
    if not bs:
        return []
    k = et_ts(d, 4, 0)
    return [level(max(b.h for b in bs), 'prior_day_high', k), level(min(b.l for b in bs), 'prior_day_low', k),
            level(bs[-1].c, 'prior_day_close', k)]


def premarket_levels(bars, d):
    """Premarket high/low (4:00-9:30 ET). Empty if the provider gave no extended-hours bars."""
    pm = [b for b in bars if b.et.date() == d and b.et.hour >= 4 and (b.et.hour, b.et.minute) < (9, 30)]
    if not pm:
        return []
    k = et_ts(d, 9, 30)
    return [level(max(b.h for b in pm), 'premarket_high', k), level(min(b.l for b in pm), 'premarket_low', k)]


def swing_pivots(bars, left=2, right=2):
    """Causal swing highs/lows. known_at = close of the bar that confirms the pivot."""
    out = []
    for i in range(left, len(bars) - right):
        b = bars[i]
        win = bars[i - left:i + right + 1]
        if b.h == max(x.h for x in win) and all(x.h < b.h for j, x in enumerate(win) if j != left):
            out.append(level(b.h, 'swing_high', bars[i + right].end, note=f'pivot bar {b.ts}'))
        if b.l == min(x.l for x in win) and all(x.l > b.l for j, x in enumerate(win) if j != left):
            out.append(level(b.l, 'swing_low', bars[i + right].end, note=f'pivot bar {b.ts}'))
    return out


def known(levels, now_ts):
    return [lv for lv in levels if lv['known_at'] <= now_ts]


def nearest_target(levels, price, direction, now_ts, min_dist=0.0):
    """Nearest known level beyond price in the trade direction, or None (no room)."""
    ks = known(levels, now_ts)
    if direction == 'long':
        c = [lv for lv in ks if lv['price'] > price + min_dist]
        return min(c, key=lambda lv: lv['price']) if c else None
    c = [lv for lv in ks if lv['price'] < price - min_dist]
    return max(c, key=lambda lv: lv['price']) if c else None


def fixed_pivots(h, l, c):
    """Arithmetic floor pivot P=(H+L+C)/3. S/R formulas are proposed, not source-defined."""
    p = (h + l + c) / 3
    return dict(P=p, R1=2 * p - l, S1=2 * p - h, R2=p + (h - l), S2=p - (h - l))
