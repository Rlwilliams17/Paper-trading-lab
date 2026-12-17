"""The Strat bar classifier (L003/L010).

1  inside: neither extreme broken
2U directional up: only the high broken
2D directional down: only the low broken
3  outside: both broken
Wicks count. Equality convention is a PROPOSED implementation choice (source does not
define it): strict by default, so an equal high is not a break. Parameterized.
Direction is independent of candle colour.
"""


def classify(prev, cur, strict=True):
    if strict:
        up, dn = cur.h > prev.h, cur.l < prev.l
    else:
        up, dn = cur.h >= prev.h, cur.l <= prev.l
    if up and dn:
        return '3'
    if up:
        return '2U'
    if dn:
        return '2D'
    return '1'


def label_series(bars, strict=True):
    return [None] + [classify(bars[i - 1], bars[i], strict) for i in range(1, len(bars))]


def daily_candidates(daily, strict=True):
    """Pre-session reversal candidates from COMPLETED daily bars only (L010).

    daily: completed daily bars up to and including the prior session.
    Returns candidates with trigger and target; the current day's label is never used.
    """
    labels = label_series(daily, strict)
    out = []
    if len(daily) < 3:
        return out
    last, prev = daily[-1], daily[-2]
    l1, l2 = labels[-1], labels[-2]
    if l2 == '3' and l1 == '2D':
        out.append(dict(pattern='3-2-2U potential', direction='long', source='instructor example',
                        trigger=last.h, target=prev.h, invalidation=last.l))
        out.append(dict(pattern='3-2-2D potential (mirror)', direction='short', source='inferred mirror, experimental',
                        trigger=last.l, target=None, invalidation=last.h))
    if l2 == '3' and l1 == '1':
        out.append(dict(pattern='3-1-2U potential', direction='long', source='instructor example',
                        trigger=last.h, target=prev.h, invalidation=last.l))
        out.append(dict(pattern='3-1-2D potential (mirror)', direction='short', source='inferred mirror, experimental',
                        trigger=last.l, target=prev.l, invalidation=last.h))
    elif l1 == '1':
        out.append(dict(pattern='inside day, watch both extremes', direction='both', source='research variant',
                        trigger_long=last.h, trigger_short=last.l, target=None))
    return out
