"""Hourly crypto breakout, evenings only (The owner chose it 2026-12-16; Alpaca PAPER only, no live path).

Our rules (hypotheses, not channel teaching), on COMPLETE 1-hour bars:
  buy   the last hourly close is above the highest high of the prior 24 hours,
        its volume is above 1.5x the prior 24-hour average (volume_mult),
        and the close is above the 48-hour average (only buy coins already rising)
  sell  2% stop below the entry, 4% target above it (checked on the live bid each run),
        and everything still held is sold on the first run from 3 AM ET (the evening session ends)
Entries only from 4 PM to before 3 AM ET. Coins: the core list plus the watch list in config/crypto.json
(liquid, ETF-backed coins; thin discovery coins are skipped because hourly fills on them aren't realistic).
Own bucket and caps (guard.CRYPTO_HOURLY_CEILINGS): $1,000, $100 a trade, 3 held, 6 buys a night,
pause for the week at -$100. Own ledger: state/crypto_hourly_ledger.jsonl, so the daily trend
engine never manages these positions. Fills: buy at the ask, sell at the bid, plus the fee.
"""
import math
from datetime import datetime, timedelta

from itl.bars import ET
from itl.broker import guard
from itl.crypto import engine

PROFILE = 'crypto_hourly'
STRATEGY = 'crypto_hourly'
HOUR = 3600
DEFAULTS = dict(lookback_hours=24, trend_hours=48, volume_mult=1.5, stop_pct=2.0, target_pct=4.0,
                start_hour_et=16, end_hour_et=3)
TEACH = 'hourly crypto breakout: close above the prior 24h high on 1.5x volume, above the 48h average (ours)'


def params(cfg):
    return dict(DEFAULTS, **(cfg.get('hourly') or {}))


def complete(bars, now):
    return [b for b in sorted(bars or [], key=lambda b: b['t']) if b['t'] + HOUR <= now]


def signal(bars, p):
    """Reading from complete hourly bars, or None without enough history."""
    n, m = p['lookback_hours'], p['trend_hours']
    if len(bars) < max(n, m) + 1:
        return None
    last, prior = bars[-1], bars[-n - 1:-1]
    hi = max(b['h'] for b in prior)
    avg_v = sum(b['v'] for b in prior) / n
    avg_c = sum(b['c'] for b in bars[-m:]) / m
    ok = last['c'] > hi and avg_v > 0 and last['v'] > p['volume_mult'] * avg_v and last['c'] > avg_c
    return dict(bar_t=last['t'], close=last['c'], prior_high=hi, vol_ratio=round(last['v'] / avg_v, 2) if avg_v else None,
                avg_close=round(avg_c, 6), breakout=ok)


def in_session(now, p):
    """Evening session: entries from start_hour_et up to (not including) end_hour_et the next morning."""
    h = datetime.fromtimestamp(now, ET).hour
    return h >= p['start_hour_et'] or h < p['end_hour_et']


def session_of(now, p):
    """The evening a run belongs to (runs after midnight count toward the previous evening)."""
    d = datetime.fromtimestamp(now, ET)
    return str((d - timedelta(days=1)).date() if d.hour < 12 else d.date())


def stats(events, now, p):
    sess = session_of(now, p)
    fills = {e['position_id']: e for e in events if e.get('type') == 'crypto_fill'}
    held = engine.positions(events)
    wk = engine.week_start(now)
    week = sum(engine.pnl(fills[x['position_id']], x) for x in events
               if x.get('type') == 'crypto_exit' and x['position_id'] in fills and x.get('session', '') >= wk)
    return dict(buys_today=sum(1 for f in fills.values() if f.get('session') == sess), open_positions=len(held),
                week_realized_usd=round(week, 2), held_pairs={f['pair'] for f in held.values()})


def run(ledger, client, cfg, now, bars_by_pair, quotes, send=False):
    """bars_by_pair: {pair: [hourly bar dicts]}; quotes: {pair: {'ap', 'bp'}}. Returns the readings."""
    p = params(cfg)
    lim = guard.crypto_limits(dict(cfg.get('hourly_limits') or {}, stop_pct=p['stop_pct']), guard.CRYPTO_HOURLY_CEILINGS)
    fees = cfg.get('fills', {}).get('fee_pct', 0.25) / 100
    buf = cfg.get('fills', {}).get('limit_buffer_pct', 0.2) / 100
    pairs = list(cfg.get('trade', [])) + list(cfg.get('watch', []))
    sess = session_of(now, p)
    live = in_session(now, p)
    ocfg = dict(cfg, limits=cfg.get('hourly_limits'))

    # 1) manage what we hold: stop, target, or the end of the evening session
    for pid, f in engine.positions(ledger.read()).items():
        bid = (quotes.get(f['pair']) or {}).get('bp')
        if not bid:
            continue
        reason = None
        if bid <= f['stop_price']:
            reason = f"stop: {lim['stop_pct']:g}% below entry"
        elif bid >= f['target_price']:
            reason = f"target: {p['target_pct']:g}% above entry"
        elif not live:
            reason = 'session end: evening session is over (3 AM ET)'
        if not reason:
            continue
        proceeds = f['qty'] * bid
        ledger.append(dict(type='crypto_exit', profile=PROFILE, strategy=STRATEGY, position_id=pid, pair=f['pair'],
                           qty=f['qty'], price=bid, proceeds_usd=round(proceeds, 2), fees=round(proceeds * fees, 2),
                           reason=reason, session=f['session'], ts=now), now)
        engine._order(ledger, client, send, 'sell', f, f['qty'], round(bid * (1 - buf), 6), now,
                      stats(ledger.read(), now, p), ocfg, pairs, guard.CRYPTO_HOURLY_CEILINGS)

    # 2) new breakouts, biggest volume surge first; each signal bar is acted on once per coin
    readings = {pr: signal(complete(bars_by_pair.get(pr), now), p) for pr in pairs}
    if not live:
        return readings
    events = ledger.read()
    used = {(e['pair'], e.get('signal_bar_t')) for e in events if e.get('type') in ('crypto_fill', 'crypto_skip')}
    hits = sorted([(pr, r) for pr, r in readings.items() if r and r['breakout'] and (pr, r['bar_t']) not in used],
                  key=lambda x: -(x[1]['vol_ratio'] or 0))
    for pr, r in hits:
        ask = (quotes.get(pr) or {}).get('ap')
        if not ask:
            continue
        limit = round(ask * (1 + buf), 6)
        qty = math.floor(lim['max_order_usd'] / limit * 1e8) / 1e8
        st = stats(ledger.read(), now, p)
        ok, why = guard.check_crypto(dict(intent='buy', pair=pr, qty=qty, limit_price=limit), 'paper', st,
                                     cfg.get('hourly_limits'), pairs, guard.CRYPTO_HOURLY_CEILINGS)
        if not ok:
            ledger.append(dict(type='crypto_skip', profile=PROFILE, strategy=STRATEGY, pair=pr, signal_bar_t=r['bar_t'],
                               reasons=why, session=sess, ts=now), now)
            continue
        cost = qty * ask
        pid = f"hourly:{pr.split('/')[0]}:{sess}:{r['bar_t']}"
        fill = dict(type='crypto_fill', profile=PROFILE, strategy=STRATEGY, position_id=pid, pair=pr, qty=qty, price=ask,
                    cost_usd=round(cost, 2), fees=round(cost * fees, 2), signal_bar_t=r['bar_t'], reading=r, teach=TEACH,
                    stop_price=round(ask * (1 - lim['stop_pct'] / 100), 6),
                    target_price=round(ask * (1 + p['target_pct'] / 100), 6), session=sess, ts=now)
        ledger.append(fill, now)
        engine._order(ledger, client, send, 'buy', fill, qty, limit, now, st, ocfg, pairs, guard.CRYPTO_HOURLY_CEILINGS)
    return readings


def ping_lines(new_events, all_events):
    fills = {e['position_id']: e for e in all_events if e.get('type') == 'crypto_fill'}
    out = []
    for e in new_events:
        t = e.get('type')
        if t == 'crypto_fill':
            out.append(f"CRYPTO HOURLY PAPER BUY {e['pair']} ${e['cost_usd']:,.2f} @ {e['price']:,.4g} "
                       f"(broke its 24h high on {e['reading'].get('vol_ratio')}x volume); stop {e['stop_price']:,.4g}, target {e['target_price']:,.4g}")
        elif t == 'crypto_exit':
            f = fills.get(e['position_id'])
            out.append(f"CRYPTO HOURLY PAPER SELL {e['pair']} @ {e['price']:,.4g} ({e['reason']})"
                       + (f", P&L ${engine.pnl(f, e):+,.2f}" if f else ''))
        elif t == 'broker_order' and e.get('status') == 'error':
            out.append(f"ALPACA crypto hourly {e['intent']} ERROR: {'; '.join(e.get('reasons') or [])[:160]}")
    return out
