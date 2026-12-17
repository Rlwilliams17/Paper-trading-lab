"""Break and retest scanner (Playbook: Break and retest; L001/L005). V1 M3, 2026-12-15.

The dedicated lesson was never collected, so this is OUR rule, labeled a hypothesis:
L005's bullish example (enter on a 5m close above the strong breakout candle after the
retest) is the anchor. Long: a 5m close breaks above a known resistance by more than the
tolerance; within retest_bars a bar comes back to within the tolerance of the level and closes
above it (the level holds); then a close above the breakout candle's high with volume >
previous bar. Stop = retest low. A close back below the level invalidates. Short mirrors it.
"""
from itl.scanners.base import setup_event, targets_for, cutoff_ok
from itl.ta import levels as lv

RESIST = ('prior_day_high', 'premarket_high', 'swing_high', 'multi_day_high', 'daily_swing_high')
SUPPORT = ('prior_day_low', 'premarket_low', 'swing_low', 'multi_day_low', 'daily_swing_low')


def scan_session(ticker, d, day_bars, levels, cfg, orng=None, daily_tags=None):
    p = cfg['params']
    rth = sorted(day_bars, key=lambda b: b.ts)
    events = []
    for direction in ('long', 'short'):
        kinds = RESIST if direction == 'long' else SUPPORT
        found = None
        for i, b in enumerate(rth):
            if found:
                break
            for L in [x for x in lv.known(levels, b.ts) if x['kind'] in kinds]:
                r = L['price']
                tol = r * p['tolerance_pct'] / 100
                broke = b.c > r + tol and (i == 0 or rth[i - 1].c <= r + tol) if direction == 'long' else \
                    b.c < r - tol and (i == 0 or rth[i - 1].c >= r - tol)
                if not broke:
                    continue
                retest_j = None
                for j in range(i + 1, min(len(rth), i + 1 + p['retest_bars'])):
                    x = rth[j]
                    if (x.c < r - tol) if direction == 'long' else (x.c > r + tol):
                        break  # failed: closed back through
                    touched = x.l <= r + tol if direction == 'long' else x.h >= r - tol
                    if touched:
                        retest_j = j
                        break
                if retest_j is None:
                    continue
                for k in range(retest_j + 1, min(len(rth), retest_j + 1 + p['trigger_bars'])):
                    t = rth[k]
                    if (t.c < r - tol) if direction == 'long' else (t.c > r + tol):
                        break
                    if ((t.c > b.h) if direction == 'long' else (t.c < b.l)) and (not p.get('require_volume_gt_prev') or t.v > rth[k - 1].v):
                        rt = rth[retest_j]
                        stop = min(x.l for x in rth[retest_j:k + 1]) if direction == 'long' else max(x.h for x in rth[retest_j:k + 1])
                        tags = list((daily_tags or {}).get(direction, []))
                        if orng and ((direction == 'long' and t.c > orng['high']) or (direction == 'short' and t.c < orng['low'])):
                            tags.append('orb_aligned')
                        reasons = [f"5m close broke {L['kind']} {r:.2f}",
                                   f"retest within {retest_j - i} bars held the level ({'low' if direction == 'long' else 'high'} {rt.l if direction == 'long' else rt.h:.2f})",
                                   f"close {t.c:.2f} beyond the breakout candle {'high' if direction == 'long' else 'low'} {b.h if direction == 'long' else b.l:.2f}",
                                   'our rule: dedicated lesson not collected (hypothesis)']
                        found = setup_event('retest', 'base', ticker, direction, t, t.c, stop, targets_for(levels, t.c, direction, t.end),
                                            p, reasons, tags=tags, min_r=p.get('min_r'), cutoff_ok=cutoff_ok(t, p.get('entry_cutoff_et')),
                                            extra=dict(session=str(d), reference=L))
                        break
                if found:
                    break
        if found:
            events.append(found)
    if not events:
        events.append(dict(type='no_setup', strategy='retest', ticker=ticker, session=str(d), reason='no completed break and retest'))
    return events
