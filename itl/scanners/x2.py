"""X2 (double) breakout research scanner (playbook: X2 breakout; backlog L001/L003).

Source rules (paraphrased): known reference (usually prior-day high/low) -> first attempt
(wick or break beyond it) -> base on the broken side -> second local breakout on a
COMPLETED 5m bar with rising volume. Stop = confirmation candle extreme. ORB not required.
Experimental parameters (ours): base length, tolerance, volume baseline, reference kinds.

State per direction: WAIT_FIRST -> BASING -> (trigger) DONE. A close back through the
reference beyond tolerance invalidates the base and resets to WAIT_FIRST (logged).
"""
from itl.scanners.base import setup_event, targets_for, cutoff_ok
from itl.ta import levels as lv


def _refs(levels, kinds, now_ts):
    return [L for L in lv.known(levels, now_ts) if L['kind'] in kinds]


def scan_session(ticker, d, day_bars, levels, cfg, orng=None, daily_tags=None):
    p = cfg['params']
    rth = sorted(day_bars, key=lambda b: b.ts)
    events, log = [], []
    for direction in ('long', 'short'):
        kinds = p['reference_kinds_long'] if direction == 'long' else p['reference_kinds_short']
        refs = _refs(levels, kinds, rth[0].ts) if rth else []
        for ref in refs:
            state, first_i, base, missed = 'WAIT_FIRST', None, [], False
            r, tol = ref['price'], ref['price'] * p['base_tolerance_pct'] / 100
            for i, b in enumerate(rth):
                beyond_wick = b.h > r if direction == 'long' else b.l < r
                closed_back = b.c < r - tol if direction == 'long' else b.c > r + tol
                if state == 'WAIT_FIRST':
                    if beyond_wick:
                        state, first_i, base = 'FIRST', i, [b]
                        log.append(dict(type='state', strategy='x2', ticker=ticker, direction=direction, ref=ref['kind'],
                                        state='first_attempt', decided_at=b.end))
                    continue
                if state in ('FIRST', 'BASING'):
                    if closed_back:
                        log.append(dict(type='state', strategy='x2', ticker=ticker, direction=direction, ref=ref['kind'],
                                        state='base_invalidated', decided_at=b.end, reason='closed back through reference'))
                        state, base = 'WAIT_FIRST', []
                        continue
                    local = max(x.h for x in base) if direction == 'long' else min(x.l for x in base)
                    n_base = len(base) - 1  # bars after the first attempt
                    second = b.c > local if direction == 'long' else b.c < local
                    if n_base >= p['min_base_bars'] and second:
                        prev = rth[i - 1]
                        if p['volume_baseline'] == 'base_avg':
                            vb = sum(x.v for x in base) / len(base)
                        else:
                            vb = prev.v
                        if b.v > vb:
                            stop = b.l if direction == 'long' else b.h
                            tgt = targets_for(levels, b.c, direction, b.end)
                            tags = list((daily_tags or {}).get(direction, []))
                            if orng:
                                if (direction == 'long' and b.c > orng['high']) or (direction == 'short' and b.c < orng['low']):
                                    tags.append('orb_aligned')
                            reasons = [f"first attempt beyond {ref['kind']} {r:.2f}",
                                       f'base of {n_base} bars held on the broken side',
                                       f"5m close {b.c:.2f} beyond local {'high' if direction == 'long' else 'low'} {local:.2f}",
                                       f"volume {b.v:,.0f} > {p['volume_baseline']} {vb:,.0f}"]
                            events.append(setup_event('x2', p.get('variant_name', 'base'), ticker, direction, b, b.c, stop, tgt,
                                                      p, reasons, tags=tags, min_r=p.get('min_r'),
                                                      cutoff_ok=cutoff_ok(b, p.get('entry_cutoff_et')),
                                                      extra=dict(session=str(d), reference=ref)))
                            state = 'DONE'
                            break
                        if not missed:
                            missed = True
                            log.append(dict(type='near_miss', strategy='x2', ticker=ticker, direction=direction, decided_at=b.end,
                                            reason='second break without rising volume'))
                    base.append(b)
                    state = 'BASING'
    # One X2 per direction per session: when several references complete on the same move,
    # keep the earliest and list the others, so one move is never counted twice.
    keep = []
    for direction in ('long', 'short'):
        ds = sorted([e for e in events if e['direction'] == direction], key=lambda e: e['decided_at'])
        if ds:
            first = ds[0]
            first['also_references'] = [e['reference']['kind'] for e in ds[1:]]
            keep.append(first)
    events = keep
    if not events:
        events.append(dict(type='no_setup', strategy='x2', ticker=ticker, session=str(d),
                           reason='no completed X2 sequence'))
    return events + log
