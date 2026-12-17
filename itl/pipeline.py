"""Scan pipeline: bars -> levels -> scanners -> outcomes -> ledger.

Replay mode processes every completed session in the fetched window. Each session only
sees levels known at decision time (prior day, premarket, causally confirmed pivots).
"""
import importlib
from datetime import datetime

from itl.bars import ET, by_session, is_rth, previous_trading_day, daily_from_intraday, session_close
from itl.ta import levels as lv, strat, context
from itl.ta.opening_range import opening_range
from itl.paper.outcomes import evaluate
from itl.paper.ledger import event_id
from itl.paper import staging, exits

# Fields that identify one setup decision. Yahoo sometimes revises a bar's volume after the fact; hashing the
# whole event (reasons include volumes) logged the same VZ X2 signal twice on 2026-12-14. Status stays in the
# key so a setup first rejected and later qualified on revised data is still visible as its own decision.
SETUP_KEY = ('type', 'strategy', 'variant', 'ticker', 'direction', 'session', 'bar_ts', 'params_id', 'status')


def setup_id(ev):
    return event_id({k: ev.get(k) for k in SETUP_KEY})


def session_done(d, complete, now_ts):
    close = int(datetime.combine(d, session_close(d), ET).timestamp())
    return now_ts >= close and bool(complete) and complete[-1].end >= close


STAGE_QTY = 10  # hypothetical units so every split (60/40, 50/50, thirds, 60/20/20) is exact enough to compare


def daily_tags_for(daily, d):
    """Strat candidates from daily bars completed BEFORE session d, as direction tags."""
    prior = [b for b in daily if b.et.date() < d]
    tags = {'long': [], 'short': []}
    info = strat.daily_candidates(prior[-30:]) if len(prior) >= 3 else []
    for c in info:
        dirs = ('long', 'short') if c['direction'] == 'both' else (c['direction'],)
        for x in dirs:
            tags[x].append('strat:' + c['pattern'])
    return tags, info


def multi_day_levels(daily, d, lookback=20):
    """Highs/lows of completed daily bars before d and causal daily swing pivots (known by d's open)."""
    prior = [b for b in daily if b.et.date() < d][-lookback:]
    k = int(datetime.combine(d, datetime.min.time(), ET).timestamp()) + 4 * 3600
    out = []
    for b in prior[:-1]:  # the last one is already the prior-day level
        out.append(lv.level(b.h, 'multi_day_high', k, note=str(b.et.date())))
        out.append(lv.level(b.l, 'multi_day_low', k, note=str(b.et.date())))
    out += [dict(x, kind='daily_' + x['kind']) for x in lv.swing_pivots(prior, 2, 2) if x['known_at'] <= k]
    return out


def scan_ticker(ticker, bars, daily, cfg, now_ts, stop_modes=('touch', 'close'), market_fn=None, ctx_cfg=None):
    sessions = by_session(bars)
    rth_by_day = {d: [b for b in bs if is_rth(b)] for d, bs in sessions.items()}
    daily = daily or daily_from_intraday(bars)
    out = []
    for d in sorted(rth_by_day):
        rth = rth_by_day[d]
        if not rth:
            continue
        complete = [b for b in rth if b.complete_at(now_ts)]
        if not complete:
            continue
        levels = lv.prior_day_levels(bars, d) + lv.premarket_levels(bars, d)
        pd = previous_trading_day(d)
        levels += lv.swing_pivots(rth_by_day.get(pd, []) + complete, 2, 2)
        levels += multi_day_levels(daily, d)
        tags, cands = daily_tags_for(daily, d)
        if cands:
            out.append(dict(type='watchlist', strategy='strat_daily', ticker=ticker, session=str(d), candidates=cands,
                            decided_at=int(datetime.combine(d, datetime.min.time(), ET).timestamp()) + 4 * 3600))
        orng, _ = opening_range(complete, d, complete[-1].end)
        done = session_done(d, complete, now_ts)
        for name, sc in cfg['strategies'].items():
            if not sc.get('enabled'):
                continue
            mod = importlib.import_module(sc['module'])
            kwargs = dict(daily_tags=tags)
            if name == 'x2':
                kwargs['orng'] = orng
            evs = mod.scan_session(ticker, d, complete, levels, sc, **kwargs)
            for ev in evs:
                ev.setdefault('session', str(d))
                ev['id'] = setup_id(ev) if ev.get('type') == 'setup' else event_id(ev)
                if ev.get('type') == 'setup':
                    ev['execution'] = sc.get('execution', 'paper')  # 'shadow' = never sent to Alpaca (V1 M3)
                    try:  # V1 M2 context tags: recorded only, never change qualification
                        ev['context'] = context.tags(ev, bars, daily, market_fn(d) if market_fn else None, ctx_cfg)
                    except Exception as e:
                        ev['context'] = dict(error=f'{type(e).__name__}: {str(e)[:80]}', confluence=0)
                out.append(ev)
                if ev.get('type') == 'setup' and ev.get('status') == 'qualified' and done:
                    out += exits.events_for(ev, complete, str(d))  # V1 M4: exit variants, shadow only, final sessions
                if ev.get('type') == 'setup':
                    later = [b for b in complete if b.ts >= ev['decided_at']]
                    for mode in stop_modes:
                        o = evaluate(ev, later, stop_mode=mode)
                        if o.get('result') == 'session_end' and not done:
                            o['result'] = 'open'  # still running: a mid-session mark is not a session-end exit
                        o['final'] = o.get('result') in ('stop', 'target', 'session_end', 'invalid')
                        out.append(dict(type='outcome', setup_id=ev['id'], strategy=ev['strategy'], variant=ev['variant'],
                                        ticker=ticker, session=str(d), direction=ev['direction'], status=ev['status'],
                                        stop_mode=mode, measure='underlying R (stock proxy)', **o))
                        if mode == 'touch' and o.get('exit_price') is not None:
                            long_ = ev['direction'] == 'long'
                            path = [(b.ts, b.l, b.h) for b in later if b.ts >= ev['decided_at'] and b.end <= o.get('exit_ts', 10 ** 12)]
                            for variant in staging.ENTRY_VARIANTS:
                                plan = staging.plan_entries(variant, STAGE_QTY, ev['entry_ref'], ev['stop_ref'])
                                sim = staging.simulate_entries(plan, path, long_, ev['stop_ref'])
                                out.append(dict(type='staging', setup_id=ev['id'], strategy=ev['strategy'], ticker=ticker,
                                                session=str(d), status=ev['status'], variant=variant, qty_planned=STAGE_QTY,
                                                qty_filled=sim.get('qty', 0), avg_entry=sim.get('avg'),
                                                r_of_full_risk=staging.entry_result_r(sim, ev['entry_ref'], ev['stop_ref'], o['exit_price'], long_),
                                                measure='underlying proxy, same entries and exits, adds are limit orders'))
    return out
