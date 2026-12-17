"""Forward paper loop (runs during the session on a schedule).

For each newly qualified setup: fetch the option chain once, check eligibility for every
profile, then open a simulated position at the ask if all gates pass. Every check is
logged, including rejections. Open positions exit at the bid when the underlying hits the
stop reference, the target, or the session ends. Quotes are CBOE delayed (~15 min), which
is recorded on every fill: these are research fills, not real-time executions.

The live_manual profile only gets eligibility checks ("would this fit $100?"). It never
gets fills, because nothing in this system places or simulates live orders for it.
Paper fills can be mirrored to the Alpaca PAPER account through on_open/on_close
(see itl/broker/mirror.py); that path is guarded and can never reach a live account.
"""
from itl.options.chain import parse_cboe, eligible
from itl.paper import engine, risk, scorecard, priority

MAX_SETUP_AGE_S = 60 * 60  # midday scans run hourly (backup scheduled tasks), so a setup may be up to an hour old


def _budget(profile, state):
    """Fixed position size when the profile sets one (paper research: same dollars every trade, so
    strategies stay comparable); otherwise the per-trade % of equity."""
    if profile.get('position_usd'):
        return min(state['cash'], profile['position_usd'])
    eq = state['equity_basis'] or profile['starting_cash']
    return min(state['cash'], eq * profile['max_premium_per_trade_pct'] / 100)


def trigger_candle_pct(setup):
    """Size of the trigger candle as a % of price, proxied by entry-to-stop distance."""
    e, st = setup.get('entry_ref'), setup.get('stop_ref')
    return abs(e - st) / e * 100 if e and st else None


def _is_index(ticker, opt_cfg):
    return ticker in opt_cfg.get('index_tickers', ('SPY', 'QQQ', 'IWM'))


def _select(chain, setup, opt_cfg, budget, fee, now):
    """Contract pick.

    Index ETFs (SPY/QQQ/IWM) keep 0-1 DTE, with the class teaching 'after a long trigger candle,
    prefer 1DTE over 0DTE' (2026-11-30 notes). Single stocks rarely list 0-1 DTE contracts, so
    they use the nearest expiry within stock_dte_max days (owner decision, 2026-12-15)."""
    applied = []
    if not _is_index(setup.get('ticker'), opt_cfg) and opt_cfg.get('stock_dte_max'):
        cfg = dict(opt_cfg, dte_min=0, dte_max=opt_cfg['stock_dte_max'])
        pick, ok, rej = eligible(chain, setup['direction'], cfg, budget, fee, now)
        if ok:
            near = min(c['dte'] for c in ok)
            ok = [c for c in ok if c['dte'] == near]
            pick = ok[0]
            applied.append(f'single stock: nearest expiry within {cfg["dte_max"]} days ({near} DTE)')
        return pick, ok, rej, applied
    big = opt_cfg.get('long_candle_pct')
    pct = trigger_candle_pct(setup)
    if big and pct is not None and pct >= big and opt_cfg.get('dte_max', 0) >= 1:
        pick, ok, rej = eligible(chain, setup['direction'], dict(opt_cfg, dte_min=max(1, opt_cfg['dte_min'])), budget, fee, now)
        if pick:
            return pick, ok, rej, [f'long trigger candle ({pct:.2f}% >= {big}%): chose 1DTE']
        applied.append(f'long trigger candle ({pct:.2f}%) but no 1DTE contract qualified; used 0-1 DTE')
    pick, ok, rej = eligible(chain, setup['direction'], opt_cfg, budget, fee, now)
    return pick, ok, rej, applied


def _holding(ledger, profile, ticker, direction):
    fills = {f['position_id']: f for f in ledger.of('paper_fill', profile=profile)}
    for x in ledger.of('paper_exit', profile=profile):
        fills.pop(x['position_id'], None)
    return any(f.get('ticker') == ticker and f.get('direction') == direction for f in fills.values())


def process(ledger, setups, chains_fn, profiles, opt_cfg, now, on_open=None, stage_rank=None, outcomes=None):
    """setups: today's setup events. chains_fn(ticker) -> (payload, meta).

    V1 M1 (2026-12-15): setups on the same ticker and direction within 15 minutes are one
    opportunity (itl/paper/priority.py). Only the leader is checked and can fill; the others are
    logged as 'merged' into it, and the fill records every contributing strategy. Clusters are
    handled in priority order, so when slots are short the best-ranked opportunity goes first."""
    done = {e['setup_id'] for e in ledger.of('eligibility')} | {e['setup_id'] for e in ledger.of('merged')}
    # shadow-only strategies (V1 M3) are tested in Layer 2 and never compete for paper orders
    qualified = [s for s in setups if s.get('status') == 'qualified' and s.get('execution', 'paper') != 'shadow']
    live = [s for s in qualified if s['id'] in done or now - s['decided_at'] <= MAX_SETUP_AGE_S]
    profiles = {k: v for k, v in profiles.items() if v.get('enabled', True)}
    paused = {name: scorecard.paused(ledger.read(), name) for name, prof in profiles.items()
              if prof['kind'] == 'paper' and prof.get('auto_pause', True)}
    for c in priority.clusters(live, stage_rank):
        handled = [m for m in c['members'] if m['id'] in done]
        new = [m for m in c['members'] if m['id'] not in done]
        if not new:
            continue
        if handled:  # the opportunity was already decided by an earlier member: record, don't re-order
            for m in new:
                ledger.append(dict(type='merged', setup_id=m['id'], into=handled[0]['id'], session=m.get('session'), ts=now,
                                   strategy=m.get('strategy'), variant=m.get('variant'),
                                   reasons=[f"same {m['ticker']} {m['direction']} opportunity as {handled[0].get('strategy')} already decided"]))
            continue
        s = dict(c['leader'], contributing=c['strategies'])
        done_o = (outcomes or {}).get(s['id']) or {}
        if done_o.get('result') in ('stop', 'target') and (done_o.get('exit_ts') or 0) <= now:
            # the underlying already hit its stop or target before any scan saw the setup: entering now would
            # be a different trade. Logged as missed because of scan timing (evidence for scan frequency).
            for m in new:
                ledger.append(dict(type='eligibility', setup_id=m['id'], profile=None, ok=False, ts=now, contributing=c['strategies'],
                                   missed_by_timing=True, age_s=now - m['decided_at'],
                                   reasons=[f"missed: already hit {done_o['result']} before a scan saw it ({(now - m['decided_at']) // 60} min old)"]))
            continue
        for m in new:
            if m['id'] != s['id']:
                ledger.append(dict(type='merged', setup_id=m['id'], into=s['id'], session=m.get('session'), ts=now,
                                   strategy=m.get('strategy'), variant=m.get('variant'),
                                   reasons=[f"same {m['ticker']} {m['direction']} opportunity; {s.get('strategy')}:{s.get('variant')} ranked first"]))
        try:
            payload, meta = chains_fn(s['ticker'])
            chain = parse_cboe(payload, meta['fetched_at'])
        except Exception as e:
            ledger.append(dict(type='eligibility', setup_id=s['id'], profile=None, ok=False, ts=now, contributing=c['strategies'],
                               reasons=[f'option chain unavailable: {type(e).__name__}']))
            continue
        for name, prof in profiles.items():
            if s.get('strategy') in paused.get(name, ()):
                ledger.append(dict(type='eligibility', setup_id=s['id'], profile=name, ok=False, ts=now, contributing=c['strategies'],
                                   reasons=[f"{s['strategy']} paused: {scorecard.PAUSE_MIN_TRADES}+ paper trades with a losing record (shadow testing continues)"]))
                continue
            if prof['kind'] == 'paper' and _holding(ledger, name, s['ticker'], s['direction']):
                ledger.append(dict(type='eligibility', setup_id=s['id'], profile=name, ok=False, ts=now, contributing=c['strategies'],
                                   reasons=[f"already holding {s['ticker']} {s['direction']} (one position per ticker and direction)"]))
                continue
            st = risk.account_state(prof, ledger.of('cash', 'paper_fill', 'paper_exit', 'halt', 'halt_reset', profile=name), s['session'])
            budget = _budget(prof, st)
            pick, ok, rej, applied = _select(chain, s, opt_cfg, budget, prof['fee_per_contract'], now)
            ledger.append(dict(type='eligibility', setup_id=s['id'], profile=name, ok=bool(pick), ts=now, budget=round(budget, 2),
                               pick=pick and {k: pick[k] for k in ('symbol', 'strike', 'expiry', 'bid', 'ask', 'qty', 'est_cost', 'spread_pct', 'breakeven')},
                               candidates=len(ok), rejected=len(rej), feed=meta.get('delay'),
                               teachings=applied, contributing=c['strategies'], priority=list(c['key']),
                               reasons=[] if pick else ['no contract passed the filters'] + sorted({r for v in rej.values() for r in v})[:6]))
            if pick and prof['kind'] == 'paper':
                ev = engine.open_position(ledger, name, prof, s, dict(pick, teachings=applied), pick['qty'], s['session'], now)
                if on_open and ev and ev.get('type') == 'paper_fill':
                    on_open(ev)


def manage(ledger, outcomes_by_setup, chains_fn, profiles, now, session_over, on_close=None):
    """Close open paper positions whose underlying outcome is final, or at session end."""
    fills = {f['position_id']: f for f in ledger.of('paper_fill')}
    for x in ledger.of('paper_exit'):
        fills.pop(x['position_id'], None)
    for pid, f in fills.items():
        o = outcomes_by_setup.get(f['setup_id'])
        final = o and o.get('result') in ('stop', 'target')
        if not (final or session_over):
            continue
        try:
            payload, meta = chains_fn(f['ticker'])
            chain = parse_cboe(payload, meta['fetched_at'])
            q = next((c for c in chain['contracts'] if c['symbol'] == f['symbol']), None)
        except Exception:
            q = None
        if not q or not q.get('bid'):
            ledger.append(dict(type='mark', profile=f['profile'], position_id=pid, ts=now, status='no bid available, still open'))
            continue
        ev = engine.close_position(ledger, f['profile'], profiles[f['profile']], f, q['bid'], f['session'], now,
                                   (o or {}).get('result') or 'session end', quote_asof=chain.get('asof'))
        if on_close and ev:
            on_close(f, ev)
