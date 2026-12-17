"""Opportunity screener: Top 7 active names plus 5 on the lookout, once per trading day.

Two halves, both shown with their reasons, in the spirit of the Research Lab's
"quality first, then timing" grading:

  Research quality (0-50): liquidity, trend clarity, volatility fit, relative strength,
                           and (for finalists) whether an affordable, liquid option exists.
  Timing (0-50):           a daily Strat trigger for the next session, distance to the prior
                           day high/low in ATRs, volatility squeeze, pullback to the 21 EMA,
                           volume, and the earnings calendar.

"Active" means there is a concrete trigger for the next session. "Lookout" means quality is
there but timing is still forming, with a plain note on what would make it active.

Built only from completed daily bars. Research candidates, not recommendations: every pick
still has to pass the ORB/X2 scanners, the risk gates and contract eligibility.
"""
from datetime import timedelta

from itl.bars import is_trading_day
from itl.ta import indicators as ind, strat

FEE = 0.65


def trading_days(d, n, forward=True):
    out, x = [], d
    while len(out) < n:
        x = x + timedelta(days=1 if forward else -1)
        if is_trading_day(x):
            out.append(x)
    return out


def _ret(closes, n):
    return closes[-1] / closes[-n - 1] - 1 if len(closes) > n else None


def metrics(ticker, daily, bench_closes, d):
    """Metrics from completed daily bars before session d. Returns (m, None) or (None, reason)."""
    daily = [b for b in daily if b.et.date() < d]
    if len(daily) < 60:
        return None, 'under 60 daily bars'
    c = [b.c for b in daily]
    v = [b.v for b in daily]
    last = daily[-1]
    a = ind.atr(daily, 14)[-1]
    e8, e21 = ind.ema(c, 8)[-1], ind.ema(c, 21)[-1]
    s50 = ind.sma(c, 50)[-1]
    s200 = ind.sma(c, 200)[-1] if len(c) >= 200 else None
    _, _, _, bw = ind.bollinger(c, 20)
    bws = [x for x in bw[-120:] if x is not None]
    squeeze_pct = sum(1 for x in bws if x <= bws[-1]) / len(bws) if bws else None
    adv = sum(b.c * b.v for b in daily[-20:]) / 20
    avgv = sum(v[-21:-1]) / 20 if len(v) > 21 else None
    r21 = _ret(c, 21)
    b21 = _ret(bench_closes, 21) if bench_closes else None
    return dict(ticker=ticker, price=round(last.c, 2), last_bar=str(last.et.date()), atr=a, atr_pct=a / last.c * 100,
                ema8=e8, ema21=e21, sma50=s50, sma200=s200, dollar_volume=adv,
                rvol=(last.v / avgv) if avgv else None, ret21=r21,
                rs21=(r21 - b21) if (r21 is not None and b21 is not None) else None,
                squeeze_pct=squeeze_pct, pdh=last.h, pdl=last.l, high20=max(b.h for b in daily[-20:]),
                low20=min(b.l for b in daily[-20:]), candidates=strat.daily_candidates(daily)), None


def earnings_context(ticker, earn, d):
    """earn: {ticker: [(date_str, when)]} over a window around d (dates as YYYY-MM-DD)."""
    hits = sorted(earn.get(ticker, []))
    if not hits:
        return None
    ahead = trading_days(d, 7)
    behind = trading_days(d, 3, forward=False)
    for ds, when in hits:
        if ds == str(d):
            return dict(kind='today', date=ds, when=when, note=f'earnings today ({when}): event risk, IV crush after the report')
        if ahead and ds == str(ahead[0]):
            return dict(kind='tomorrow', date=ds, when=when, note=f'earnings next session ({when}): event risk, IV crush after the report')
        if ds in {str(x) for x in ahead[1:]}:
            n = [str(x) for x in ahead].index(ds) + 1
            return dict(kind='ahead', date=ds, when=when, days=n, note=f'earnings in {n} sessions ({ds}): catalyst approaching')
        if ds in {str(x) for x in behind}:
            return dict(kind='recent', date=ds, when=when, note=f'reported {ds}: post-earnings drift window')
    return None


def score(m, earn_ctx, earn_known):
    """Return the scored record: quality, timing, bias, trigger, reasons, state."""
    q, t, why_q, why_t = 0, 0, [], []
    a = m['atr']
    # ----- research quality -----
    dv = m['dollar_volume']
    pts = 15 if dv >= 1e9 else 10 if dv >= 3e8 else 5 if dv >= 1e8 else 0
    q += pts
    why_q.append(f"avg ${dv / 1e6:,.0f}M traded per day")
    up = m['ema8'] > m['ema21'] and m['price'] > m['sma50']
    dn = m['ema8'] < m['ema21'] and m['price'] < m['sma50']
    full_up = up and m['price'] > m['ema21'] > m['sma50']
    full_dn = dn and m['price'] < m['ema21'] < m['sma50']
    bias = 'long' if up else 'short' if dn else 'neutral'
    if full_up or full_dn:
        q += 15
        why_q.append(f"clean {'up' if full_up else 'down'}trend (price, 21 EMA and 50 SMA stacked)")
    elif up or dn:
        q += 8
        why_q.append(f"{'up' if up else 'down'}trend, not fully stacked")
    else:
        why_q.append('trend mixed')
    if m['sma200'] and ((bias == 'long' and m['price'] > m['sma200']) or (bias == 'short' and m['price'] < m['sma200'])):
        q += 5
        why_q.append('agrees with the 200-day trend')
    ap = m['atr_pct']
    q += 10 if 1.2 <= ap <= 4.5 else 5 if 0.8 <= ap <= 7 else 0
    why_q.append(f'moves {ap:.1f}% a day on average (ATR)')
    if m['rs21'] is not None and bias != 'neutral' and (m['rs21'] > 0) == (bias == 'long'):
        q += 5
        why_q.append(f"{'stronger' if m['rs21'] > 0 else 'weaker'} than SPY over a month ({m['rs21'] * 100:+.1f} pts)")
    # ----- timing -----
    trig = None
    for cnd in m['candidates']:
        dirn = cnd['direction']
        if dirn == 'both' or dirn == bias or bias == 'neutral':
            aligned = dirn == bias or (dirn == 'both' and bias != 'neutral')
            t += 20 if aligned else 10
            if dirn == 'both':
                side = bias if bias != 'neutral' else 'long'
                level = cnd['trigger_long'] if side == 'long' else cnd['trigger_short']
                inval = cnd['trigger_short'] if side == 'long' else cnd['trigger_long']
            else:
                side, level, inval = dirn, cnd['trigger'], cnd.get('invalidation')
            trig = dict(kind='daily Strat', pattern=cnd['pattern'], direction=side, level=round(level, 2),
                        invalidation=inval and round(inval, 2))
            why_t.append(f"daily {cnd['pattern']}: trigger {level:.2f}")
            break
    dist_h = (m['pdh'] - m['price']) / a
    dist_l = (m['price'] - m['pdl']) / a
    near = dist_h if bias == 'long' else dist_l if bias == 'short' else min(dist_h, dist_l)
    if bias != 'neutral' or trig:
        if near <= 0.5:
            t += 15
            why_t.append(f"close sits {near:.2f} ATR from the prior day {'high' if bias != 'short' else 'low'}")
            if not trig and bias != 'neutral':
                lvl = m['pdh'] if bias == 'long' else m['pdl']
                trig = dict(kind='prior day level', pattern='break of prior day ' + ('high' if bias == 'long' else 'low'),
                            direction=bias, level=round(lvl, 2),
                            invalidation=round(m['pdl'] if bias == 'long' else m['pdh'], 2))
        elif near <= 1.0:
            t += 8
            why_t.append(f'{near:.2f} ATR from the prior day level')
    if m['squeeze_pct'] is not None and m['squeeze_pct'] <= 0.2:
        t += 10
        why_t.append('volatility squeeze (Bollinger width in the lowest 20% of 6 months)')
    pull = abs(m['price'] - m['ema21']) / a
    if bias != 'neutral' and pull <= 0.5:
        t += 8
        why_t.append('pulled back to the 21 EMA inside the trend')
    if m['rvol'] and m['rvol'] >= 1.5:
        t += 5
        why_t.append(f"last session volume {m['rvol']:.1f}x normal")
    event_block = False
    if earn_ctx:
        if earn_ctx['kind'] in ('today', 'tomorrow'):
            t -= 20
            event_block = True
        else:
            t += 5
        why_t.append(earn_ctx['note'])
    elif not earn_known:
        why_t.append('earnings date not verified (calendar unavailable)')
    # target and rough R from the 20-day range
    if trig:
        lvl, inv = trig['level'], trig.get('invalidation')
        tgt = m['high20'] if trig['direction'] == 'long' else m['low20']
        if (trig['direction'] == 'long' and tgt - lvl < 0.5 * a) or (trig['direction'] == 'short' and lvl - tgt < 0.5 * a):
            tgt = None
        trig['target'] = tgt and round(tgt, 2)
        risk = abs(lvl - inv) if inv else None
        trig['r_est'] = round(abs(tgt - lvl) / risk, 2) if (tgt and risk) else None
    state = 'active' if (trig and not event_block and t >= 15) else 'lookout'
    watch = None
    if state == 'lookout':
        if event_block:
            watch = 'wait until after earnings, then look for a fresh daily setup'
        elif bias == 'long':
            watch = f"a daily inside bar or a close within half an ATR of {m['pdh']:.2f}"
        elif bias == 'short':
            watch = f"a daily inside bar or a close within half an ATR of {m['pdl']:.2f}"
        else:
            watch = 'the trend picking a side (8 EMA vs 21 EMA and the 50 SMA)'
    return dict(ticker=m['ticker'], price=m['price'], last_bar=m['last_bar'], bias=bias, quality=q, timing=t,
                total=q + t, state=state, trigger=trig, watch_for=watch, reasons_quality=why_q, reasons_timing=why_t,
                earnings=earn_ctx, atr=round(a, 2), atr_pct=round(ap, 2), pdh=round(m['pdh'], 2), pdl=round(m['pdl'], 2))


def option_fit(chain, direction, budgets, dte_max=21, max_spread_pct=15, min_oi=100):
    """Cheapest near-the-money contract (within 3% OTM) per budget. chain from parse_cboe."""
    right = 'P' if direction == 'short' else 'C'
    spot = chain.get('spot')
    if not spot:
        return dict(ok=False, note='no spot price in chain')
    best = None
    for c in chain['contracts']:
        if c['right'] != right or not (1 <= c['dte'] <= dte_max):
            continue
        bid, ask = c.get('bid') or 0, c.get('ask') or 0
        if bid <= 0 or ask <= 0:
            continue
        mid = (bid + ask) / 2
        if (ask - bid) / mid * 100 > max_spread_pct or (c.get('open_interest') or 0) < min_oi:
            continue
        otm = ((c['strike'] - spot) if right == 'C' else (spot - c['strike'])) / spot * 100
        if otm < -3 or otm > 3:
            continue
        cost = ask * 100 + FEE
        if best is None or cost < best['cost']:
            best = dict(symbol=c['symbol'], strike=c['strike'], expiry=c['expiry'], dte=c['dte'], ask=ask,
                        cost=round(cost, 2), spread_pct=round((ask - bid) / mid * 100, 1), otm_pct=round(otm, 1))
    if not best:
        return dict(ok=False, note='no liquid near-the-money contract within 21 days')
    fits = {name: best['cost'] <= cap for name, cap in budgets.items()}
    return dict(ok=any(fits.values()), cheapest=best, fits=fits,
                note=f"cheapest liquid {'call' if right == 'C' else 'put'} {best['strike']:g} {best['expiry']} about ${best['cost']:.0f}")


def rank(records, n_active=7, n_lookout=5):
    act = sorted([r for r in records if r['state'] == 'active'], key=lambda r: -r['total'])
    look = sorted([r for r in records if r['state'] == 'lookout' or r in act[n_active:]], key=lambda r: (-r['quality'], -r['timing']))
    top = act[:n_active]
    for r in act[n_active:]:
        r['state'] = 'lookout'
        r['watch_for'] = r['watch_for'] or 'ranked below the Top 7 today; stays on watch'
    look = [r for r in look if r not in top][:n_lookout]
    return top, look


def screen(universe_cfg, d, now, daily_fn, chain_fn, earnings, profiles, log=print, trader=None):
    """Run the whole screen. daily_fn(ticker) -> (bars, meta); chain_fn(ticker) -> parsed chain.
    earnings: object with window(dates) -> (found, failed). Returns the snapshot dict."""
    names = [t for ts in universe_cfg['sectors'].values() for t in ts]
    sector = {t: s for s, ts in universe_cfg['sectors'].items() for t in ts}
    bench = universe_cfg.get('benchmark', 'SPY')
    errors, excluded, recs = [], [], []
    try:
        bb, _ = daily_fn(bench)
        bench_closes = [b.c for b in bb if b.et.date() < d]
    except Exception as e:
        bench_closes = None
        errors.append(f'{bench}: {type(e).__name__}')
    dates = trading_days(d, 3, forward=False)[::-1] + [d] + trading_days(d, 7)
    earn, failed = earnings.window(dates) if earnings else ({}, [str(x) for x in dates])
    earn_known = len(failed) < len(dates)
    fetched = []
    for t in names:
        try:
            bars, meta = daily_fn(t)
            fetched.append(meta.get('fetched_at') or now)
        except Exception as e:
            errors.append(f'{t}: {type(e).__name__}')
            continue
        m, why = metrics(t, bars, bench_closes, d)
        if not m:
            excluded.append((t, why))
            continue
        if m['price'] < universe_cfg.get('min_price', 10) or m['dollar_volume'] < universe_cfg.get('min_dollar_volume', 5e7):
            excluded.append((t, 'below price or liquidity floor'))
            continue
        r = score(m, earnings_context(t, earn, d), earn_known)
        r['sector'] = sector.get(t)
        recs.append(r)
    budgets = {name: round(p.get('position_usd') or p['starting_cash'] * p['max_premium_per_trade_pct'] / 100, 2) for name, p in profiles.items()
               if p.get('enabled', True)}
    finalists = sorted(recs, key=lambda r: -r['total'])[:universe_cfg.get('option_check_top_n', 18)]
    for r in finalists:
        try:
            chain = chain_fn(r['ticker'])
            fit = option_fit(chain, r['trigger']['direction'] if r['trigger'] else ('short' if r['bias'] == 'short' else 'long'), budgets)
        except Exception as e:
            fit = dict(ok=False, note=f"option chain unavailable ({type(e).__name__} {getattr(e, 'code', '')})".replace(' )', ')'))
        r['options'] = fit
        if fit.get('ok'):
            r['quality'] += 10
            r['total'] += 10
            r['reasons_quality'].append('affordable, liquid option: ' + fit['note'])
    from itl import personal
    for r in recs:
        r['playbook'], pts = personal.playbook(r, r.get('pdh'), r.get('pdl'))
        if pts:
            r['timing'] += pts
            r['total'] += pts
            r['reasons_timing'].insert(0, 'matches channel teaching: ' + '; '.join(
                f"{x['name']} ({x['detail']})" for x in r['playbook'] if x['key'] != 'orb') + ' [hypothesis, not validated]')
        r['fit'] = personal.fit(r, trader)
        if r['fit']['level'] == 'poor' and r['state'] == 'active':
            r['state'] = 'lookout'
            r['watch_for'] = "doesn't fit you today: " + '; '.join(n for n in r['fit']['notes'] if 'fit' in n or 'cap' in n or 'earnings' in n)
    top, look = rank(recs, universe_cfg.get('top_active', 7), universe_cfg.get('lookout', 5))
    return dict(type='opportunities', session=str(d), built_at=now, active=top, lookout=look,
                screened=len(recs), universe=len(names), excluded=excluded[:20], errors=errors[:20],
                budgets=budgets, earnings_calendar=dict(source='nasdaq_earnings_calendar', dates=[str(x) for x in dates],
                                                        failed=failed, verified=earn_known),
                data=dict(daily_source='yahoo_chart (unofficial, completed daily bars)', options_source='set by the caller from the feed actually used',
                          oldest_fetch=min(fetched) if fetched else None),
                note='Research candidates, not recommendations. Each still has to pass the scanners, risk gates and contract checks.')
