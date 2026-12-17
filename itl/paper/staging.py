"""Staged entry (L002/L004) and staged exit (L005) simulators.

Pure functions over a price path, so the same code runs on underlying bars (replay proxy)
or on option bid/ask marks (forward paper). Rules that come from source material are
labeled; anything the source left open is a parameter, never a silent default.

Whole contracts only. A plan that would need a fractional contract is reported as
infeasible for that size, not rounded into a different plan.
"""

# fractions per leg and where each add sits, as a fraction of the way from entry to stop
ENTRY_VARIANTS = {
    'full':      dict(fractions=[1.0], levels=[0.0], source='baseline'),
    '60_40':     dict(fractions=[0.6, 0.4], levels=[0.0, 0.5], source='L002 (second leg location: half the trigger candle, per brief)'),
    '50_50':     dict(fractions=[0.5, 0.5], levels=[0.0, 0.5], source='L004 risk-box midpoint'),
    'thirds':    dict(fractions=[1 / 3, 1 / 3, 1 / 3], levels=[0.0, 0.5, 0.75], source='L004 thirds; third level experimental'),
    '60_20_20':  dict(fractions=[0.6, 0.2, 0.2], levels=[0.0, 0.5, 0.75], source='L005; last 20% location unknown, 0.75 is a placeholder'),
}


def allocate(total, fractions):
    """Largest-remainder integer split. Returns None if any leg would get zero contracts."""
    raw = [total * f for f in fractions]
    base = [int(x) for x in raw]
    left = total - sum(base)
    order = sorted(range(len(raw)), key=lambda i: raw[i] - base[i], reverse=True)
    for i in order[:left]:
        base[i] += 1
    return None if any(q == 0 for q in base) else base


def plan_entries(variant, total_qty, entry, stop):
    v = ENTRY_VARIANTS[variant]
    q = allocate(total_qty, v['fractions'])
    if q is None:
        return dict(variant=variant, feasible=False, reason=f'{total_qty} contract(s) cannot be split {variant} in whole contracts')
    legs = [dict(qty=qi, price=round(entry + (stop - entry) * lv, 4)) for qi, lv in zip(q, v['levels'])]
    return dict(variant=variant, feasible=True, legs=legs, source=v['source'])


def simulate_entries(plan, path, long_, stop):
    """path: iterable of (ts, low, high) after the trigger. First leg fills at the trigger.
    Adds are limit orders that fill only if price trades to them BEFORE the stop is touched.
    A bar that touches both the add and the stop counts as stopped first (conservative)."""
    if not plan['feasible']:
        return dict(plan, filled=[], avg=None)
    filled = [plan['legs'][0]]
    pending = plan['legs'][1:]
    for ts, lo, hi in path:
        stopped = lo <= stop if long_ else hi >= stop
        if stopped:
            break
        for leg in list(pending):
            touched = lo <= leg['price'] if long_ else hi >= leg['price']
            if touched:
                filled.append(leg)
                pending.remove(leg)
        if not pending:
            break
    q = sum(l['qty'] for l in filled)
    avg = sum(l['qty'] * l['price'] for l in filled) / q
    return dict(plan, filled=filled, missed=pending, qty=q, avg=round(avg, 4))


def entry_result_r(sim, entry, stop, exit_price, long_):
    """P&L of the filled legs in units of the ORIGINAL full-size risk (entry->stop x planned qty)."""
    if not sim.get('filled'):
        return None
    planned = sum(l['qty'] for l in sim['legs'])
    unit = abs(entry - stop) * planned
    pnl = sum(l['qty'] * ((exit_price - l['price']) if long_ else (l['price'] - exit_price)) for l in sim['filled'])
    return round(pnl / unit, 3) if unit else None


# ---------- Staged exits on an instrument price path (option bid marks in forward paper) ----------
EXIT_VARIANTS = {
    'l005_staged': dict(steps=[(15, 0.5), (30, 0.25)], runner_target=100, be_after_first=True, trail=None,
                        source='L005: +15-20% close half, +30-40% another quarter, runner to +100%; lower bound of each range used'),
    'l005_trail_peak': dict(steps=[(15, 0.5), (30, 0.25)], runner_target=100, be_after_first=True, trail=('peak', 10),
                            source='L005 with 10% trail read as 10% below peak mark'),
    'l005_trail_lock': dict(steps=[(15, 0.5), (30, 0.25)], runner_target=100, be_after_first=True, trail=('lock', 10),
                            source='L005 with 10% trail read as locking +10% gain'),
    'l001_trim80': dict(steps=[(20, 0.8)], runner_target=100, be_after_first=True, trail=None, source='L001: trim ~80% at +20% target'),
    'l002_trim25': dict(steps=[(25, 0.5)], runner_target=100, be_after_first=True, trail=None, source='L002: trim at +25% (half, experimental)'),
    'all_out_20': dict(steps=[(20, 1.0)], runner_target=None, be_after_first=False, trail=None, source='baseline single exit +20%'),
}


def simulate_exits(variant, qty, entry_price, marks, stop_price=None):
    """marks: list of (ts, bid). Sells at the bid. Integer contracts; with qty too small for a step,
    the step sells what whole contracts it can (at least 1 if any remain) and says so.
    Returns realized dollars per share-unit basis (x100 for options outside this function)."""
    v = EXIT_VARIANTS[variant]
    left, sells, notes = qty, [], []
    floor = stop_price
    peak = entry_price
    steps = list(v['steps'])
    for ts, bid in marks:
        if left <= 0 or bid is None:
            continue
        peak = max(peak, bid)
        gain = (bid - entry_price) / entry_price * 100
        # stop / breakeven / trail floor
        if floor is not None and bid <= floor:
            sells.append(dict(ts=ts, qty=left, price=bid, why='stop/floor'))
            left = 0
            break
        while steps and gain >= steps[0][0]:
            pct, frac = steps.pop(0)
            n = int(round(qty * frac))
            if n == 0:
                n = 1
                notes.append(f'{frac:.0%} of {qty} is under one contract; sold 1')
            n = min(n, left)
            sells.append(dict(ts=ts, qty=n, price=bid, why=f'+{pct}% step'))
            left -= n
            if v['be_after_first']:
                floor = max(floor or 0, entry_price)
        if left and v['runner_target'] is not None and gain >= v['runner_target']:
            sells.append(dict(ts=ts, qty=left, price=bid, why='runner target'))
            left = 0
        if left and v['trail'] and not steps:
            kind, pct = v['trail']
            new = peak * (1 - pct / 100) if kind == 'peak' else entry_price * (1 + pct / 100)
            floor = max(floor or 0, new)
    if left and marks:
        sells.append(dict(ts=marks[-1][0], qty=left, price=marks[-1][1], why='end of path'))
    proceeds = sum(s['qty'] * s['price'] for s in sells)
    cost = qty * entry_price
    return dict(variant=variant, source=v['source'], sells=sells, notes=notes,
                pnl=round(proceeds - cost, 4), ret_pct=round((proceeds - cost) / cost * 100, 2) if cost else None)
