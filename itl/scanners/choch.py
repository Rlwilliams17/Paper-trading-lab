"""Intraday change of character (CHoCH) scanner (Playbook: CHoCH; L001/L005). V1 M3, 2026-12-15.

Source (paraphrased): established downtrend, price fails to make a new lower low, then breaks
the previous swing high (bullish); mirror for bearish. Close-based confirmation; volume preferred.
Ours (hypotheses): 5m pivots with left/right = 2 confirmed causally, 'downtrend' = the last two
confirmed swing highs AND lows are each lower, 'failed lower low' = a newer confirmed swing low
above the previous one, trigger = 5m close above the most recent confirmed swing high.
Stop = confirmation candle extreme. Tag 'near_htf_level' when the higher low sits within
htf_tolerance_pct of a known daily/prior-day level.
"""
from itl.scanners.base import setup_event, targets_for, cutoff_ok
from itl.ta import levels as lv

HTF = ('prior_day_high', 'prior_day_low', 'multi_day_high', 'multi_day_low', 'daily_swing_high', 'daily_swing_low')


def _pivots(bars, left, right):
    return sorted(lv.swing_pivots(bars, left, right), key=lambda x: x['known_at'])


def scan_session(ticker, d, day_bars, levels, cfg, orng=None, daily_tags=None):
    p = cfg['params']
    rth = sorted(day_bars, key=lambda b: b.ts)
    piv = _pivots(rth, p['pivot_left'], p['pivot_right'])
    events = []
    for direction in ('long', 'short'):
        found = None
        for k in range(1, len(rth)):
            t = rth[k]
            known = [x for x in piv if x['known_at'] <= t.ts]
            highs = [x for x in known if x['kind'] == 'swing_high']
            lows = [x for x in known if x['kind'] == 'swing_low']
            if len(highs) < 2 or len(lows) < 3:
                continue
            if direction == 'long':
                trend = highs[-1]['price'] < highs[-2]['price'] and lows[-2]['price'] < lows[-3]['price']
                failed = lows[-1]['price'] > lows[-2]['price']
                key, trig = lows[-1], highs[-1]['price']
                fire = t.c > trig and rth[k - 1].c <= trig
            else:
                if len(highs) < 3 or len(lows) < 2:
                    continue
                trend = lows[-1]['price'] > lows[-2]['price'] and highs[-2]['price'] > highs[-3]['price']
                failed = highs[-1]['price'] < highs[-2]['price']
                key, trig = highs[-1], lows[-1]['price']
                fire = t.c < trig and rth[k - 1].c >= trig
            if not (trend and failed and fire):
                continue
            if p.get('require_volume_gt_prev') and not t.v > rth[k - 1].v:
                continue
            tags = list((daily_tags or {}).get(direction, []))
            if any(abs(x['price'] - key['price']) <= key['price'] * p['htf_tolerance_pct'] / 100
                   for x in lv.known(levels, t.ts) if x['kind'] in HTF):
                tags.append('near_htf_level')
            if orng and ((direction == 'long' and t.c > orng['high']) or (direction == 'short' and t.c < orng['low'])):
                tags.append('orb_aligned')
            stop = t.l if direction == 'long' else t.h
            reasons = [f"{'down' if direction == 'long' else 'up'}trend: last swings {'lower' if direction == 'long' else 'higher'}",
                       f"failed {'lower low' if direction == 'long' else 'higher high'} at {key['price']:.2f}",
                       f"5m close {t.c:.2f} through last swing {'high' if direction == 'long' else 'low'} {trig:.2f}"]
            found = setup_event('choch', 'intraday', ticker, direction, t, t.c, stop, targets_for(levels, t.c, direction, t.end),
                                p, reasons, tags=tags, min_r=p.get('min_r'), cutoff_ok=cutoff_ok(t, p.get('entry_cutoff_et')),
                                extra=dict(session=str(d), reference=key))
            break
        if found:
            events.append(found)
    if not events:
        events.append(dict(type='no_setup', strategy='choch', ticker=ticker, session=str(d), reason='no completed CHoCH'))
    return events
