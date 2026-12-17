"""Swing signals as Alpaca PAPER stock positions (owner decision, 2026-12-15), in addition to their shadow record.

Options can't be held overnight under our rules, so directional swing signals (daily_bos,
bull_div_support, hedge_watch) are traded as shares instead. Everything else stays as it was:
vol_squeeze has no direction and leaps_watch has no stop, so neither is traded (both stay shadow).

Rules:
  - only 'forward' signals from the previous completed session (not the replayed history)
  - fixed size: $1,000 of shares per signal (whole shares; one share if a share costs $1,000-$2,000)
  - one position per ticker at a time (Alpaca nets long and short on one symbol)
  - entry: marketable LIMIT order during 9:45 AM-3 PM ET, as a bracket with the signal's own stop and
    2R target held at Alpaca (good-till-cancelled), so exits fire even between scans; shorts are paper
    short sales
  - not entered if the price already passed the stop or target ('missed')
  - an entry not filled the same day is cancelled; positions still open after max_hold trading days
    are closed (time exit)
  - paper only, PAPER_ORDERS_ENABLED gate, guard.check_stock fat-finger checks
Stock results are their own record set: never added to option or crypto results.
"""
import math
from datetime import date, datetime

from itl.bars import ET, is_trading_day, previous_trading_day
from itl.broker import guard

TRADED = ('daily_bos', 'bull_div_support', 'hedge_watch')
SIZE_USD = 1000.0
MAX_HOLD_DAYS = 10
BUFFER = 0.003  # marketable limit: 0.3% through the last price


def trading_days_between(a, b):
    n, d = 0, a
    while d < b:
        d = date.fromordinal(d.toordinal() + 1)
        n += is_trading_day(d)
    return n


def _orders(events):
    return [e for e in events if e.get('type') == 'swing_order']


def open_positions(events):
    """Swing stock positions entered (per our ledger) and not yet closed."""
    filled = {}
    for u in events:
        if u.get('type') == 'swing_update' and u.get('leg') == 'entry' and u.get('broker_status') == 'filled':
            filled[u['setup_id']] = u
        if u.get('type') == 'swing_update' and u.get('leg') in ('stop', 'target', 'time_exit') and u.get('broker_status') == 'filled':
            filled.pop(u['setup_id'], None)
    return filled


def enter(ledger, client, today, now, price_fn, dry_run=False):
    events = ledger.read()
    prev = str(previous_trading_day(today))
    ordered = {o['setup_id'] for o in _orders(events)}
    busy = {o['ticker'] for o in _orders(events) if o.get('status') in ('submitted', 'dry_run')
            and o['setup_id'] in open_positions(events)}
    busy |= {o['ticker'] for o in _orders(events) if o.get('session') == str(today) and o.get('status') in ('submitted', 'dry_run')}
    n = 0
    for s in [e for e in events if e.get('type') == 'swing_setup' and e.get('mode') == 'forward'
              and e.get('strategy') in TRADED and e.get('session') == prev and e['id'] not in ordered]:
        base = dict(type='swing_order', id=f"swo:{s['id']}", setup_id=s['id'], strategy=s['strategy'], ticker=s['ticker'],
                    direction=s['direction'], session=str(today), ts=now, stop=s['stop_ref'], target=s['target'],
                    measure='Alpaca PAPER stock order (swing alternative to options)')
        if s['ticker'] in busy:
            ledger.append(dict(base, status='skipped', reasons=[f"already have a {s['ticker']} swing position or order"]), now)
            continue
        try:
            px = price_fn(s['ticker'])
        except Exception as e:
            ledger.append(dict(base, id=f"swo:{s['id']}:noquote:{now // 600}", status='error', reasons=[f'no price: {type(e).__name__}']), now)
            continue
        long_ = s['direction'] == 'long'
        if (long_ and (px <= s['stop_ref'] or px >= s['target'])) or (not long_ and (px >= s['stop_ref'] or px <= s['target'])):
            ledger.append(dict(base, status='missed', price=px, reasons=[f'price {px:.2f} already past the stop or target before entry']), now)
            continue
        qty = math.floor(SIZE_USD / px) or 1
        limit = round(px * (1 + BUFFER) if long_ else px * (1 - BUFFER), 2)
        order = dict(intent='open', symbol=s['ticker'], qty=qty, limit_price=limit, side='buy' if long_ else 'sell',
                     stop=s['stop_ref'], target=s['target'])
        ok, why = guard.check_stock(order, client.mode if client else 'paper', now)
        if not ok:
            ledger.append(dict(base, id=f"swo:{s['id']}:blocked:{now // 600}", status='blocked', reasons=why, qty=qty, limit=limit), now)
            continue
        if dry_run or not (client and client.available):
            ledger.append(dict(base, status='dry_run', qty=qty, limit=limit, price=px,
                               reasons=['PAPER_ORDERS_ENABLED is not true or no Alpaca keys']), now)
            busy.add(s['ticker'])
            continue
        try:
            r = client.submit_bracket(s['ticker'], qty, order['side'], limit, round(s['target'], 2), round(s['stop_ref'], 2),
                                      f"itl-swing-{s['id']}"[:48])
            ledger.append(dict(base, status='submitted', qty=qty, limit=limit, price=px, broker_id=r.get('id'),
                               broker_status=r.get('status')), now)
            busy.add(s['ticker'])
            n += 1
        except Exception as e:
            ledger.append(dict(base, id=f"swo:{s['id']}:err:{now // 600}", status='error', qty=qty, limit=limit,
                               reasons=[f'{type(e).__name__}: {str(e)[:160]}']), now)
    return n


def _log_update(ledger, o, leg, r, now):
    ev = dict(type='swing_update', setup_id=o['setup_id'], strategy=o['strategy'], ticker=o['ticker'], direction=o['direction'],
              leg=leg, broker_id=r.get('id'), broker_status=r.get('status'), filled_qty=r.get('filled_qty'),
              filled_avg_price=r.get('filled_avg_price'), filled_at=r.get('filled_at'), ts=now)
    ev['id'] = f"swu:{r.get('id')}:{r.get('status')}:{r.get('filled_qty')}"
    return ledger.append(ev, now)


def manage(ledger, client, today, now):
    """Reconcile entries and bracket legs, cancel stale entries, time-exit old positions."""
    if not (client and client.available):
        return 0
    events = ledger.read()
    n = 0
    done = open_positions(events)
    closed = {u['setup_id'] for u in events if u.get('type') == 'swing_update' and u.get('leg') in ('stop', 'target', 'time_exit')
              and u.get('broker_status') == 'filled'}
    for o in [o for o in _orders(events) if o.get('status') == 'submitted' and o.get('broker_id')]:
        if o['setup_id'] in closed:
            continue
        try:
            r = client.order(o['broker_id'], nested=True)
        except Exception:
            continue
        n += bool(_log_update(ledger, o, 'entry', r, now))
        if r.get('status') in ('new', 'accepted', 'partially_filled') and o['session'] < str(today):
            try:  # an entry that did not fill on its day is not chased
                client.cancel(o['broker_id'])
            except Exception:
                pass
            continue
        for leg in r.get('legs') or []:
            kind = 'target' if leg.get('type') == 'limit' else 'stop'
            n += bool(_log_update(ledger, o, kind, leg, now))
        if r.get('status') == 'filled' and o['setup_id'] not in {u['setup_id'] for u in ledger.read()
                                                                if u.get('type') == 'swing_update' and u.get('leg') in ('stop', 'target')
                                                                and u.get('broker_status') == 'filled'}:
            fill_d = datetime.fromisoformat((r.get('filled_at') or '')[:19]).date() if r.get('filled_at') else None
            if fill_d and trading_days_between(fill_d, today) >= MAX_HOLD_DAYS:
                try:
                    for leg in r.get('legs') or []:
                        if leg.get('status') in ('new', 'accepted', 'held'):
                            client.cancel(leg['id'])
                    c = client.close_position(o['ticker']) or {}
                    ledger.append(dict(type='swing_order', id=f"swo:{o['setup_id']}:time", setup_id=o['setup_id'], strategy=o['strategy'],
                                       ticker=o['ticker'], direction=o['direction'], session=str(today), ts=now, status='submitted',
                                       intent='time_exit', broker_id=c.get('id'),
                                       reasons=[f'held {MAX_HOLD_DAYS} trading days (time exit)']), now)
                except Exception as e:
                    ledger.append(dict(type='swing_order', id=f"swo:{o['setup_id']}:time:err:{now // 600}", setup_id=o['setup_id'],
                                       strategy=o['strategy'], ticker=o['ticker'], session=str(today), ts=now, status='error',
                                       intent='time_exit', reasons=[f'{type(e).__name__}: {str(e)[:120]}']), now)
    for o in [o for o in _orders(events) if o.get('intent') == 'time_exit' and o.get('status') == 'submitted' and o.get('broker_id')]:
        try:
            r = client.order(o['broker_id'])
            n += bool(_log_update(ledger, o, 'time_exit', r, now))
        except Exception:
            pass
    return n


def rows(events):
    """Closed swing stock trades: dollars P&L from Alpaca's own fill prices."""
    entries, exits = {}, {}
    for u in events:
        if u.get('type') != 'swing_update' or u.get('broker_status') != 'filled' or not u.get('filled_avg_price'):
            continue
        (entries if u['leg'] == 'entry' else exits)[u['setup_id']] = u
    out = []
    for sid, x in exits.items():
        e = entries.get(sid)
        if not e:
            continue
        q = float(e['filled_qty'])
        sign = 1 if e['direction'] == 'long' else -1
        pnl = sign * q * (float(x['filled_avg_price']) - float(e['filled_avg_price']))
        out.append(dict(strategy=e['strategy'], ticker=e['ticker'], direction=e['direction'], exit=x['leg'], qty=q,
                        entry_price=float(e['filled_avg_price']), exit_price=float(x['filled_avg_price']), pnl=round(pnl, 2)))
    return out


def line(events):
    r = rows(events)
    if not r:
        opened = len(open_positions(events))
        return f'Swing stock (paper): {opened} open, none closed yet.' if opened else None
    w = sum(x['pnl'] > 0 for x in r)
    return f"Swing stock (paper, Alpaca fills): {w}W-{len(r) - w}L ${sum(x['pnl'] for x in r):+,.2f}; {len(open_positions(events))} open"
