"""V1 M4: exit-rule variants, judged in shadow only against the unchanged baseline.

Nothing here changes how paper orders are managed. Each finished setup gets one 'exit_variant'
event per rule below, computed on the same 5-minute underlying bars the baseline outcome uses,
in R multiples of the ORIGINAL full-size risk (entry -> stop). These are underlying proxies,
not option returns. Option-priced variants (+20% all out, staged L005 exits) are measured on the
shadow trade's own bid marks in itl/paper/shadow.py.

Conventions, all conservative:
  - same bar touches the stop (or the moved stop) and a take-profit level: the stop came first
  - a moved stop (breakeven) is active from the bar AFTER the one that earned it
  - EMA trail: exit at the close of the first 5m bar that closes beyond the 8 EMA (causal EMA,
    seeded on bars before entry); it arms once the first partial was taken
  - time exits: at the close of the first bar ending N minutes or more after the decision
  - anything still open at the session end exits at the last bar's close
Variants are hypotheses from class notes (labelled in 'source'), not validated rules.
"""

VARIANTS = {
    'baseline':        dict(source='current paper rule: full size, stop touch or target, else session end'),
    'be_after_1r':     dict(be_at=1.0, source='breakeven stop once price reaches +1R (class teaching, generic)'),
    'half_1r_be':      dict(partial=(1.0, 0.5), be_at=1.0, source='take half at +1R, stop to breakeven, rest to target or session end'),
    'half_1r_ema8':    dict(partial=(1.0, 0.5), be_at=1.0, ema=8, no_target=True,
                            source='take half at +1R, stop to breakeven, runner trails the 5m 8 EMA (no fixed target)'),
    'time_30m':        dict(time_min=30, source='exit after 30 minutes if neither stop nor target hit'),
    'time_60m':        dict(time_min=60, source='exit after 60 minutes if neither stop nor target hit'),
}


def _ema(values, n):
    k, out, e = 2 / (n + 1), [], None
    for v in values:
        e = v if e is None else v * k + e * (1 - k)
        out.append(e)
    return out


def simulate(setup, bars, rule):
    """bars: the session's completed RTH bars (before and after the decision). Returns dict(r, reason, exit_ts)."""
    e, s0 = setup['entry_ref'], setup['stop_ref']
    long_ = setup['direction'] == 'long'
    risk = abs(e - s0)
    if risk <= 0:
        return dict(r=None, reason='invalid')
    sign = 1 if long_ else -1
    t = None if rule.get('no_target') else (setup['target']['price'] if setup.get('target') else None)
    ema = _ema([b.c for b in bars], rule['ema']) if rule.get('ema') else None
    stop, left, banked = s0, 1.0, 0.0
    be_pending = partial_done = False
    later = [(i, b) for i, b in enumerate(bars) if b.ts >= setup['decided_at']]
    if not later:
        return dict(r=None, reason='pending')

    def at(px):
        return sign * (px - e) / risk

    for i, b in later:
        if be_pending:
            stop, be_pending = (max(stop, e) if long_ else min(stop, e)), False
        lo_hit = b.l <= stop if long_ else b.h >= stop
        if lo_hit:
            return dict(r=round(banked + left * at(stop), 3), reason='stop' if stop == s0 else 'breakeven stop', exit_ts=b.end)
        best = at(b.h if long_ else b.l)
        if rule.get('partial') and not partial_done and best >= rule['partial'][0]:
            frac = rule['partial'][1]
            banked += frac * rule['partial'][0]
            left -= frac
            partial_done = True
        if t is not None and (b.h >= t if long_ else b.l <= t):
            return dict(r=round(banked + left * at(t), 3), reason='target', exit_ts=b.end)
        if rule.get('be_at') and best >= rule['be_at']:
            be_pending = True
        if ema and partial_done and (b.c < ema[i] if long_ else b.c > ema[i]):
            return dict(r=round(banked + left * at(b.c), 3), reason='8 EMA trail', exit_ts=b.end)
        if rule.get('time_min') and b.end - setup['decided_at'] >= rule['time_min'] * 60:
            return dict(r=round(banked + left * at(b.c), 3), reason=f"time {rule['time_min']}m", exit_ts=b.end)
    last = later[-1][1]
    return dict(r=round(banked + left * at(last.c), 3), reason='session end', exit_ts=last.end)


def events_for(setup, bars, session):
    """One exit_variant event per rule. Call only for a finished session, so results are final."""
    out = []
    for name, rule in VARIANTS.items():
        res = simulate(setup, bars, rule)
        if res.get('r') is None:
            continue
        out.append(dict(type='exit_variant', id=f"exitv:{setup['id']}:{name}", setup_id=setup['id'], strategy=setup.get('strategy'),
                        ticker=setup.get('ticker'), session=session, status=setup.get('status'), variant=name,
                        measure='HYPOTHETICAL underlying R of full risk; shadow only', **res))
    return out


def compare(events, status='qualified', min_n=30):
    """Per strategy and variant: n, mean R, delta vs baseline on the same setups."""
    by = {}
    for x in events:
        if x.get('type') == 'exit_variant' and x.get('status') == status and x.get('r') is not None:
            by.setdefault(x.get('strategy') or 'unknown', {}).setdefault(x['variant'], {})[x['setup_id']] = x['r']
    out = {}
    for strat, vs in by.items():
        base = vs.get('baseline', {})
        rows = {}
        for v, rs in vs.items():
            common = [k for k in rs if k in base]
            if not common:
                continue
            mean = sum(rs[k] for k in common) / len(common)
            bmean = sum(base[k] for k in common) / len(common)
            rows[v] = dict(n=len(common), mean_r=round(mean, 3), delta_r=round(mean - bmean, 3),
                           wins=sum(rs[k] > 0 for k in common), enough=len(common) >= min_n)
        out[strat] = rows
    return out


def line(events, min_n=30):
    """One short scorecard line: best variant vs baseline per strategy, with the sample size."""
    parts = []
    for strat, rows in sorted(compare(events, min_n=min_n).items()):
        others = {v: r for v, r in rows.items() if v != 'baseline'}
        if not others or 'baseline' not in rows:
            continue
        v, r = max(others.items(), key=lambda kv: kv[1]['mean_r'])
        parts.append(f"{strat} {v} {r['delta_r']:+.2f}R/trade vs baseline (n={r['n']}{'' if r['enough'] else ', too small'})")
    return ('Exit variants, underlying R (hypothetical): ' + '; '.join(parts)) if parts else None
