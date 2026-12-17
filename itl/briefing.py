"""Premarket briefing (L013) and weekly regime context (L014).

Deterministic and built only from data known before the open: completed daily bars,
the prior session, and premarket 5m bars when the feed has them. Every line is labeled as
an observation, a conditional scenario, or a no-trade condition. Nothing here is a
recommendation, and no level is a prediction.
"""
from datetime import datetime

from itl.bars import ET, is_trading_day, session_close, EARLY_CLOSE, previous_trading_day, et_ts
from itl.ta import indicators as ind, levels as lv, strat
from itl.data import econ


def regime(daily):
    """Drawdown from the highest completed daily close (closing basis, unadjusted feed)."""
    closes = [b.c for b in daily]
    if len(closes) < 20:
        return dict(label='unknown', note='not enough daily history')
    peak = max(closes)
    dd = (closes[-1] - peak) / peak * 100
    label = 'bear (>=20% off high)' if dd <= -20 else 'correction (>=10% off high)' if dd <= -10 else \
        'pullback (5-10% off high)' if dd <= -5 else 'near highs'
    return dict(label=label, drawdown_pct=round(dd, 2), peak_close=round(peak, 2), lookback_days=len(closes),
                note='closing basis over the fetched window; not a buy or sell signal')


def trend(daily):
    closes = [b.c for b in daily]
    e8, e21, s50 = ind.ema(closes, 8)[-1], ind.ema(closes, 21)[-1], ind.sma(closes, 50)[-1]
    c = closes[-1]
    parts = []
    if e8 and e21:
        parts.append('8 EMA above 21 EMA' if e8 > e21 else '8 EMA below 21 EMA')
    if s50:
        parts.append('close above 50 SMA' if c > s50 else 'close below 50 SMA')
    lean = 'up' if (e8 and e21 and e8 > e21 and (not s50 or c > s50)) else \
        'down' if (e8 and e21 and e8 < e21 and (not s50 or c < s50)) else 'mixed'
    return dict(lean=lean, notes=parts, ema8=e8 and round(e8, 2), ema21=e21 and round(e21, 2), sma50=s50 and round(s50, 2))


def brief_ticker(ticker, bars, daily, d, now_ts, meta=None):
    """Briefing for session date d. daily = completed daily bars (any bar dated >= d is ignored)."""
    daily = [b for b in daily if b.et.date() < d]
    out = dict(type='briefing', ticker=ticker, session=str(d), built_at=now_ts, observations=[], scenarios=[],
               no_trade=[], data=dict(source=(meta or {}).get('source'), delay=(meta or {}).get('delay')))
    if not is_trading_day(d):
        out['no_trade'].append('market closed today')
        return out
    out['events'] = econ.on(d)
    for e in out['events']:  # scheduled Fed/CPI/jobs releases (official calendars); flagged, never blocking
        out['observations'].append(f"{econ.line(e)} today: {e['effect']}")
    if d in EARLY_CLOSE:
        out['observations'].append(f"early close at {session_close(d).strftime('%-I:%M %p')} ET")
    if not daily:
        out['no_trade'].append('no completed daily bars: data missing')
        return out
    pdl = lv.prior_day_levels(bars, d) or []
    pm = lv.premarket_levels(bars, d)
    L = {x['kind']: x['price'] for x in pdl + pm}
    prev = daily[-1]
    if prev.et.date() != previous_trading_day(d):
        out['no_trade'].append(f'latest daily bar is {prev.et.date()}, expected {previous_trading_day(d)}: stale data')
    pdh, pdlow, pdc = L.get('prior_day_high', prev.h), L.get('prior_day_low', prev.l), L.get('prior_day_close', prev.c)
    out['levels'] = dict(prior_day_high=pdh, prior_day_low=pdlow, prior_day_close=pdc,
                         premarket_high=L.get('premarket_high'), premarket_low=L.get('premarket_low'))
    pm_bars = [b for b in bars if b.et.date() == d and b.end <= min(now_ts, et_ts(d, 9, 30))]
    if pm_bars:
        last = pm_bars[-1].c
        gap = (last - pdc) / pdc * 100
        out['gap_pct'] = round(gap, 2)
        out['observations'].append(f'premarket last {last:.2f}, {gap:+.2f}% vs prior close {pdc:.2f}')
        if pdlow <= last <= pdh:
            out['observations'].append('premarket is inside the prior day range')
        else:
            out['observations'].append('premarket is outside the prior day range (gap ' + ('up' if last > pdh else 'down') + ')')
    else:
        out['observations'].append('no premarket bars from this feed')
    t = trend(daily)
    out['trend'] = t
    out['observations'].append(f"daily trend {t['lean']}: " + (', '.join(t['notes']) or 'not enough daily history'))
    out['regime'] = regime(daily)
    out['observations'].append(f"regime: {out['regime']['label']}" +
                               (f" ({out['regime']['drawdown_pct']}% from highest close)" if 'drawdown_pct' in out['regime'] else ''))
    cands = strat.daily_candidates(daily[-30:]) if len(daily) >= 3 else []
    labels = strat.label_series(daily[-3:])
    out['observations'].append('last daily Strat bars: ' + '-'.join(x for x in labels if x))
    out['strat'] = cands
    # Conditional scenarios: plain if/then statements tied to known levels
    # All of these levels come from bars completed before the session, so they are known by its open
    # (a briefing built the evening before uses the same levels).
    asof = max(now_ts, et_ts(d, 9, 30))
    up_tgt = lv.nearest_target(pdl + pm + _multi(daily, d), pdh, 'long', asof)
    dn_tgt = lv.nearest_target(pdl + pm + _multi(daily, d), pdlow, 'short', asof)
    out['scenarios'].append(dict(
        direction='bullish', watch='ORB or X2 above the prior day high',
        trigger=f'5m close above {pdh:.2f} after a first attempt and base (X2), or above the opening range high with volume (ORB)',
        invalidation=f'close back below {pdh:.2f}', target=up_tgt and f"{up_tgt['price']:.2f} ({up_tgt['kind']})",
        trigger_level=pdh))
    out['scenarios'].append(dict(
        direction='bearish', watch='ORB or X2 below the prior day low',
        trigger=f'5m close below {pdlow:.2f} after a first attempt and base (X2), or below the opening range low with volume (ORB)',
        invalidation=f'close back above {pdlow:.2f}', target=dn_tgt and f"{dn_tgt['price']:.2f} ({dn_tgt['kind']})",
        trigger_level=pdlow))
    for c in cands:
        if c['direction'] in ('long', 'short'):
            out['scenarios'].append(dict(direction='bullish' if c['direction'] == 'long' else 'bearish',
                                         watch=f"Strat {c['pattern']} ({c['source']})",
                                         trigger=f"trade through {c['trigger']:.2f}, confirm with ORB/X2/volume",
                                         invalidation=f"{c['invalidation']:.2f}", target=c.get('target') and f"{c['target']:.2f}",
                                         trigger_level=c['trigger']))
    if not up_tgt:
        out['no_trade'].append('no known level above the prior day high: long targets undefined')
    if not dn_tgt:
        out['no_trade'].append('no known level below the prior day low: short targets undefined')
    out['no_trade'].append('no setup before 9:45 ET; any setup still needs the risk gates and an affordable, liquid contract')
    return out


def _multi(daily, d):
    k = et_ts(d, 4, 0)
    return [lv.level(b.h, 'multi_day_high', k) for b in daily[-20:-1]] + [lv.level(b.l, 'multi_day_low', k) for b in daily[-20:-1]]


def lifecycle(scenario, ticker, setups, session_over):
    """Watch item state from that session's setups: identified -> triggered / invalidated? -> expired."""
    want = 'long' if scenario['direction'] == 'bullish' else 'short'
    hits = sorted([s for s in setups if s['ticker'] == ticker and s['direction'] == want], key=lambda s: s['decided_at'])
    q = [s for s in hits if s['status'] == 'qualified']
    if q:
        return 'triggered (qualified setup)', q[0]
    if hits:
        return 'triggered but rejected', hits[0]
    return ('expired, no trigger' if session_over else 'monitoring'), None


def text_summary(briefs):
    """Short, Slack-ready text. No emojis, no hype."""
    lines = []
    for b in briefs:
        lines.append(f"{b['ticker']} {b['session']}")
        for o in b['observations'][:4]:
            lines.append(f'  - {o}')
        for s in b['scenarios'][:2]:
            lines.append(f"  - if {s['direction']}: {s['trigger']}; invalid {s['invalidation']}; target {s['target'] or 'none known'}")
        for n in b['no_trade'][:2]:
            lines.append(f'  - no trade if: {n}')
    return '\n'.join(lines)
