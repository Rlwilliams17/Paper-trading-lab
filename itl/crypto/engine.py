"""Crypto trend paper experiment: one run = read trends, manage held coins, take new breakouts.

The simulated ledger (state/crypto_ledger.jsonl) is the record of truth, like the options engine:
buys fill at the ask and sells at the bid, plus a fee. Each simulated buy or sell is mirrored to
the Alpaca PAPER account as an immediate-or-cancel limit order only when send_orders is True and
paper keys exist; otherwise a broker_order event says dry_run. Every order passes
guard.check_crypto() first. There is no live path.
"""
import math
from datetime import datetime, timedelta

from itl.bars import ET
from itl.broker import guard
from itl.crypto import discover, trend

PROFILE = 'crypto_paper'
STRATEGY = 'crypto_trend'


def session_of(ts):
    return str(datetime.fromtimestamp(ts, ET).date())


def week_start(ts):
    d = datetime.fromtimestamp(ts, ET).date()
    return str(d - timedelta(days=d.weekday()))


def parse_bars(raw):
    out = []
    for b in raw or []:
        t = datetime.fromisoformat(b['t'].replace('Z', '+00:00')).timestamp()
        out.append(dict(t=int(t), o=b['o'], h=b['h'], l=b['l'], c=b['c'], v=b.get('v', 0)))
    return out


def positions(events):
    """Open simulated positions: {position_id: fill}."""
    closed = {e['position_id'] for e in events if e.get('type') == 'crypto_exit'}
    return {e['position_id']: e for e in events if e.get('type') == 'crypto_fill' and e['position_id'] not in closed}


def pnl(fill, ex):
    return round((ex['proceeds_usd'] - ex['fees']) - (fill['cost_usd'] + fill['fees']), 2)


def day_stats(events, now):
    today, wk = session_of(now), week_start(now)
    fills = {e['position_id']: e for e in events if e.get('type') == 'crypto_fill'}
    held = positions(events)
    week = sum(pnl(fills[x['position_id']], x) for x in events
               if x.get('type') == 'crypto_exit' and x['position_id'] in fills and x.get('session', '') >= wk)
    return dict(buys_today=sum(1 for f in fills.values() if f.get('session') == today),
                open_positions=len(held), week_realized_usd=round(week, 2),
                held_pairs={f['pair'] for f in held.values()})


def _order(ledger, client, send, intent, fill_like, qty, limit, now, stats, cfg, tradable=None, ceilings=None):
    order = dict(intent=intent, pair=fill_like['pair'], qty=qty, limit_price=limit, held_qty=fill_like.get('qty'))
    base = dict(type='broker_order', broker='alpaca_paper', asset='crypto', intent=intent, pair=order['pair'],
                position_id=fill_like['position_id'], qty=qty, limit_price=limit, session=session_of(now), ts=now)
    ok, why = guard.check_crypto(order, 'paper', stats, cfg.get('limits'), tradable if tradable is not None else cfg.get('trade'),
                                 ceilings)
    if not ok:
        return ok, ledger.append(dict(base, status='blocked', reasons=why), now)
    if not (send and client and client.available):
        return ok, ledger.append(dict(base, status='dry_run', reasons=['CRYPTO_ENABLED orders off' if not send else 'no Alpaca paper keys']), now)
    try:
        if intent == 'sell':  # Alpaca takes the buy fee in coin, so sell what the broker actually holds
            sym = order['pair'].replace('/', '')
            held = next((float(p['qty']) for p in client.positions() if p.get('symbol') == sym), 0.0)
            if held <= 0:
                return ok, ledger.append(dict(base, status='skipped', reasons=['no broker position to sell']), now)
            qty = min(qty, held)
        r = client.submit_crypto(order['pair'], qty, 'buy' if intent == 'buy' else 'sell', limit,
                                 f"itl-{'h' if fill_like['position_id'].startswith('hourly') else 'c'}-{intent}-{fill_like['position_id']}"[:48])
        return ok, ledger.append(dict(base, status='submitted', broker_id=r.get('id'), broker_status=r.get('status')), now)
    except Exception as e:
        return ok, ledger.append(dict(base, status='error', reasons=[f'{type(e).__name__}: {str(e)[:160]}']), now)


def scan(cfg, now, bars_by_pair):
    """Readings for every pair with bars, the discovery rows (everything off the core list) and the
    set of pairs the engine may buy this run: the core list plus discovered breakouts that pass the
    volume filter and are not a blocked kind (The owner chose auto-trade, 2026-12-14)."""
    tcfg = cfg.get('trend', {})
    readings = {p: trend.read(trend.complete(b or [], now), tcfg) for p, b in bars_by_pair.items()}
    found = discover.scan(bars_by_pair, now, tcfg, known=set(cfg.get('trade', [])),
                          min_dollar_vol=cfg.get('discovery', {}).get('min_dollar_vol'))
    tradable = set(cfg.get('trade', []))
    if cfg.get('discovery', {}).get('auto_trade'):
        tradable |= discover.eligible(found)
    return readings, found, tradable


def run(ledger, client, cfg, now, bars_by_pair, quotes, send=False):
    """bars_by_pair: {pair: [daily bar dicts]} for the core list and any discovered coins;
    quotes: {pair: {'ap', 'bp'}}. Returns (core board rows, discovery rows)."""
    lim = guard.crypto_limits(cfg.get('limits'))
    fees = cfg.get('fills', {}).get('fee_pct', 0.25) / 100
    buf = cfg.get('fills', {}).get('limit_buffer_pct', 0.2) / 100
    pairs = list(cfg.get('trade', [])) + list(cfg.get('watch', []))
    readings, found, tradable = scan(cfg, now, bars_by_pair)
    session = session_of(now)

    # 1) manage what we hold: % stop on the live bid, trend exit on the last daily close
    for pid, f in positions(ledger.read()).items():
        q, r = quotes.get(f['pair']) or {}, readings.get(f['pair'])
        bid = q.get('bp')
        if not bid:
            continue
        reason = None
        if bid <= f['price'] * (1 - lim['stop_pct'] / 100):
            reason = f"stop: {lim['stop_pct']:g}% below entry"
        elif r and r['exit_signal'] and r['bar_t'] > f['signal_bar_t']:
            reason = 'trend exit: daily close below the 20-day average'
        if not reason:
            continue
        proceeds = f['qty'] * bid
        ledger.append(dict(type='crypto_exit', profile=PROFILE, position_id=pid, pair=f['pair'], qty=f['qty'], price=bid,
                           proceeds_usd=round(proceeds, 2), fees=round(proceeds * fees, 2), reason=reason,
                           session=session, ts=now), now)
        _order(ledger, client, send, 'sell', f, f['qty'], round(bid * (1 - buf), 6), now, day_stats(ledger.read(), now), cfg, tradable)

    # 2) new breakouts, strongest momentum first; each signal bar is acted on once per coin
    events = ledger.read()
    used = {(e['pair'], e.get('signal_bar_t')) for e in events if e.get('type') in ('crypto_fill', 'crypto_skip')}
    for row in trend.board(readings):
        p = row['pair']
        if row['state'] != 'breakout' or p not in tradable or (p, row['bar_t']) in used:
            continue
        ask = (quotes.get(p) or {}).get('ap')
        if not ask:
            continue
        limit = round(ask * (1 + buf), 6)
        qty = math.floor(lim['max_order_usd'] / limit * 1e8) / 1e8
        stats = day_stats(ledger.read(), now)
        pid = f"crypto:{p.split('/')[0]}:{session}:{row['bar_t']}"
        ok, why = guard.check_crypto(dict(intent='buy', pair=p, qty=qty, limit_price=limit), 'paper', stats,
                                     cfg.get('limits'), tradable)
        if not ok:
            ledger.append(dict(type='crypto_skip', profile=PROFILE, pair=p, signal_bar_t=row['bar_t'], reasons=why,
                               session=session, ts=now), now)
            continue
        cost = qty * ask
        fill = dict(type='crypto_fill', profile=PROFILE, strategy=STRATEGY, position_id=pid, pair=p, qty=qty, price=ask,
                    cost_usd=round(cost, 2), fees=round(cost * fees, 2), signal_bar_t=row['bar_t'],
                    reading={k: row[k] for k in ('state', 'close', 'fast', 'slow', 'prior_high', 'momentum_pct')},
                    source='core list' if p in cfg.get('trade', []) else 'discovery',
                    stop_price=round(ask * (1 - lim['stop_pct'] / 100), 6), session=session, ts=now)
        ledger.append(fill, now)
        _order(ledger, client, send, 'buy', fill, qty, limit, now, stats, cfg, tradable)
    return trend.board({p: readings.get(p) for p in pairs}), found


def trades(events):
    fills = {e['position_id']: e for e in events if e.get('type') == 'crypto_fill'}
    return [dict(pair=fills[x['position_id']]['pair'], pnl=pnl(fills[x['position_id']], x), session=x['session'])
            for x in events if x.get('type') == 'crypto_exit' and x['position_id'] in fills]


def scorecard(events, quotes=None, bucket=1000.0):
    t = trades(events)
    lines = []
    if t:
        tot = round(sum(x['pnl'] for x in t), 2)
        w = sum(x['pnl'] > 0 for x in t)
        lines.append(f"Crypto paper record: {w}W-{len(t) - w}L, ${tot:+,.2f} ({tot / bucket * 100:+.1f}% of the ${bucket:,.0f} bucket)")
    else:
        lines.append('Crypto paper record: no closed trades yet.')
    held = positions(events)
    if held:
        parts = []
        for f in held.values():
            bid = ((quotes or {}).get(f['pair']) or {}).get('bp')
            parts.append(f"{f['pair'].split('/')[0]} {((bid / f['price'] - 1) * 100):+.1f}%" if bid else f['pair'].split('/')[0])
        lines.append('Holding: ' + ', '.join(parts))
    return '\n'.join(lines)


def ping_lines(new_events, all_events):
    fills = {e['position_id']: e for e in all_events if e.get('type') == 'crypto_fill'}
    out = []
    for e in new_events:
        t = e.get('type')
        if t == 'crypto_fill':
            out.append(f"CRYPTO PAPER BUY {e['pair']} ${e['cost_usd']:,.2f} @ {e['price']:,.4g} (20-day breakout in an uptrend{', found by discovery' if e.get('source') == 'discovery' else ''}); "
                       f"stop {e['stop_price']:,.4g}")
        elif t == 'crypto_exit':
            f = fills.get(e['position_id'])
            out.append(f"CRYPTO PAPER SELL {e['pair']} @ {e['price']:,.4g} ({e['reason']})"
                       + (f", P&L ${pnl(f, e):+,.2f}" if f else ''))
        elif t == 'broker_order' and e.get('status') == 'error':
            out.append(f"ALPACA crypto {e['intent']} ERROR: {'; '.join(e.get('reasons') or [])[:160]}")
        elif t == 'crypto_skip' and any('paused for the week' in r for r in e.get('reasons') or []):
            out.append(f"CRYPTO weekly stop: skipped a {e['pair']} breakout ({e['reasons'][0]}).")
    return out
