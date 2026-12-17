"""Price sweep scanner (Playbook: Price sweep method; Drip top 3, L001). V1 M3, 2026-12-15.

A PRICE sweep (a run through a level that fails), not an options-flow sweep.
Source (paraphrased): price trades through a known level, fails to continue, bases, then a
confirmed 5m close beyond local resistance/support, rising volume preferred; stop at the
confirmation candle extreme; target the next significant level.
Ours (hypotheses, in config): pierce tolerance, reclaim window, base length, volume rule,
multi-touch tag when several known levels sit within the tolerance.

Long: low pierces a known support, a bar closes back above it within reclaim_bars, at least
min_base_bars hold above it, then a close above the highest high since the pierce with
volume > previous bar. Short mirrors it at resistance. Causal: levels used only once known.
"""
from itl.scanners.base import setup_event, targets_for, cutoff_ok
from itl.ta import levels as lv

SUPPORT = ('prior_day_low', 'premarket_low', 'swing_low', 'multi_day_low', 'daily_swing_low')
RESIST = ('prior_day_high', 'premarket_high', 'swing_high', 'multi_day_high', 'daily_swing_high')


def scan_session(ticker, d, day_bars, levels, cfg, orng=None, daily_tags=None):
    p = cfg['params']
    rth = sorted(day_bars, key=lambda b: b.ts)
    events = []
    for direction in ('long', 'short'):
        kinds = SUPPORT if direction == 'long' else RESIST
        found = None
        for i, b in enumerate(rth):
            if found:
                break
            # candidate levels known before this bar opened
            for L in [x for x in lv.known(levels, b.ts) if x['kind'] in kinds]:
                r = L['price']
                tol = r * p['pierce_tolerance_pct'] / 100
                pierced = b.l < r - tol if direction == 'long' else b.h > r + tol
                if not pierced:
                    continue
                # walk forward from the pierce: reclaim -> base -> trigger
                reclaim_i = None
                for j in range(i, min(len(rth), i + p['reclaim_bars'] + 1)):
                    x = rth[j]
                    if (x.c > r) if direction == 'long' else (x.c < r):
                        reclaim_i = j
                        break
                if reclaim_i is None:
                    continue
                for k in range(reclaim_i + p['min_base_bars'] + 1, len(rth)):
                    held = rth[reclaim_i:k]
                    if any((x.c < r) if direction == 'long' else (x.c > r) for x in held):
                        break  # lost the level again: sweep failed
                    t = rth[k]
                    local = max(x.h for x in rth[i:k]) if direction == 'long' else min(x.l for x in rth[i:k])
                    if (t.c > local) if direction == 'long' else (t.c < local):
                        if not p.get('require_volume_gt_prev') or t.v > rth[k - 1].v:
                            near = [x for x in lv.known(levels, t.ts) if x['kind'] in kinds and abs(x['price'] - r) <= r * p['cluster_tolerance_pct'] / 100]
                            tags = list((daily_tags or {}).get(direction, []))
                            if len(near) >= 2:
                                tags.append('multi_touch_level')
                            if orng and ((direction == 'long' and t.c > orng['high']) or (direction == 'short' and t.c < orng['low'])):
                                tags.append('orb_aligned')
                            stop = t.l if direction == 'long' else t.h
                            ext = min(x.l for x in rth[i:k + 1]) if direction == 'long' else max(x.h for x in rth[i:k + 1])
                            reasons = [f"swept {L['kind']} {r:.2f} (extreme {ext:.2f})",
                                       f"reclaimed on bar {reclaim_i - i + 1} and held {k - reclaim_i} bars",
                                       f"5m close {t.c:.2f} beyond local {'high' if direction == 'long' else 'low'} {local:.2f}",
                                       f"volume {t.v:,.0f} > prev {rth[k - 1].v:,.0f}" if p.get('require_volume_gt_prev') else 'volume rule off']
                            found = setup_event('sweep', 'base', ticker, direction, t, t.c, stop, targets_for(levels, t.c, direction, t.end),
                                                p, reasons, tags=tags, min_r=p.get('min_r'), cutoff_ok=cutoff_ok(t, p.get('entry_cutoff_et')),
                                                extra=dict(session=str(d), reference=L, sweep_extreme=ext))
                        break
                if found:
                    break
        if found:
            events.append(found)
    if not events:
        events.append(dict(type='no_setup', strategy='sweep', ticker=ticker, session=str(d), reason='no completed price sweep'))
    return events
