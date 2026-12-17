"""15-minute ORB research scanner (playbook: 15-minute ORB, ORB Bounce, ORB Reject; backlog L004).

Source rules (paraphrased, instructor):
  - range = first three complete 5m RTH bars (9:30-9:45 ET)
  - trigger = a 5m CLOSE beyond the range with volume strictly greater than the prior 5m bar
  - stop reference = confirmation candle extreme; target = next meaningful level; prefers >=2R
Experimental (ours, parameterized): what counts as a support bounce / resistance rejection,
the touch tolerance, the entry cutoff, and whether the volume filter is applied.
Variants run side by side on the same session so they can be compared later.
"""
from itl.scanners.base import setup_event, targets_for, cutoff_ok
from itl.ta.opening_range import opening_range
from itl.ta import levels as lv

SUPPORT = ('prior_day_low', 'premarket_low', 'swing_low', 'multi_day_low', 'daily_swing_low')
RESIST = ('prior_day_high', 'premarket_high', 'swing_high', 'multi_day_high', 'daily_swing_high')


def _touch_reclaim(bars, levels, kinds, side, tol_pct, now_ts):
    """True (with the level) if some completed bar wicked to a known level and closed back on the
    original side. side='support' means wick down to level, close above it."""
    for b in bars:
        if b.end > now_ts:
            break
        for L in lv.known(levels, b.ts):
            if L['kind'] not in kinds:
                continue
            p, tol = L['price'], L['price'] * tol_pct / 100
            if side == 'support' and b.l <= p + tol and b.c > p:
                return L
            if side == 'resist' and b.h >= p - tol and b.c < p:
                return L
    return None


def scan_session(ticker, d, day_bars, levels, cfg, daily_tags=None):
    """day_bars: RTH 5m bars for session d (ascending). Returns list of events."""
    p = cfg['params']
    events = []
    rth = sorted(day_bars, key=lambda b: b.ts)
    if not rth:
        return events
    orng, why = opening_range(rth, d, rth[-1].end)
    if orng is None:
        return [dict(type='no_setup', strategy='orb', ticker=ticker, session=str(d), reason=why)]
    fired = set()
    for i, b in enumerate(rth):
        if b.ts < orng['complete_at'] or i == 0:
            continue
        prev = rth[i - 1]
        vol_ok = b.v > prev.v if p.get('require_volume_gt_prev', True) else True
        for direction in ('long', 'short'):
            broke = b.c > orng['high'] if direction == 'long' else b.c < orng['low']
            if not broke:
                continue
            if not vol_ok:
                key = (direction, 'vol')
                if key not in fired:
                    fired.add(key)
                    events.append(dict(type='near_miss', strategy='orb', ticker=ticker, direction=direction,
                                       decided_at=b.end, reason='closed beyond range but volume not above prior bar'))
                continue
            stop = b.l if direction == 'long' else b.h
            tgt = targets_for(levels, b.c, direction, b.end)
            base_tags = list((daily_tags or {}).get(direction, []))
            reasons = [f"5m close {b.c:.2f} {'above' if direction == 'long' else 'below'} OR "
                       f"{'high' if direction == 'long' else 'low'} {orng['high' if direction == 'long' else 'low']:.2f}",
                       f'volume {b.v:,.0f} > prior bar {prev.v:,.0f}' if p.get('require_volume_gt_prev', True) else 'volume filter off']
            # Plain baseline
            for variant in cfg['variants']:
                if (direction, variant) in fired:
                    continue
                ctx = None
                if variant == 'plain':
                    pass
                elif variant == 'bounce' and direction == 'long':
                    ctx = _touch_reclaim(rth[:i + 1], levels, SUPPORT, 'support', p['touch_tolerance_pct'], b.end)
                    if not ctx:
                        continue
                elif variant == 'reject' and direction == 'short':
                    ctx = _touch_reclaim(rth[:i + 1], levels, RESIST, 'resist', p['touch_tolerance_pct'], b.end)
                    if not ctx:
                        continue
                else:
                    continue
                fired.add((direction, variant))
                rs = reasons + ([f"context: {'bounced off' if variant == 'bounce' else 'rejected at'} {ctx['kind']} {ctx['price']:.2f}"] if ctx else [])
                events.append(setup_event('orb', variant, ticker, direction, b, b.c, stop, tgt, p, rs,
                                          tags=base_tags, min_r=p.get('min_r'), cutoff_ok=cutoff_ok(b, p.get('entry_cutoff_et')),
                                          extra=dict(session=str(d), opening_range=dict(high=orng['high'], low=orng['low']))))
    if not any(e['type'] == 'setup' for e in events):
        events.append(dict(type='no_setup', strategy='orb', ticker=ticker, session=str(d),
                           reason='no qualifying close beyond the opening range'))
    return events
