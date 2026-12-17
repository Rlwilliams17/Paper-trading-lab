"""Mirror simulated paper fills to the Alpaca PAPER account.

The simulated ledger stays the record of truth for research. Each simulated open or
close is mirrored as a real paper order only when:
  - repository variable PAPER_ORDERS_ENABLED is 'true' (env), and
  - Alpaca paper keys are present, and
  - guard.check() passes the owner's limits.
Otherwise a broker_order event is logged with status dry_run or blocked, so every
decision is visible. Nothing here can reach a live account.
"""
import os

from itl.broker import guard

MIRROR_PROFILE = 'paper_research'  # The owner's paper research environment (2026-12-15); was paper_2500


def enabled():
    return os.environ.get('PAPER_ORDERS_ENABLED', '').strip().lower() == 'true'


def occ(symbol):
    return (symbol or '').replace(' ', '')


def day_stats(ledger, profile, session):
    fills = {f['position_id']: f for f in ledger.of('paper_fill', profile=profile)}
    exits = [x for x in ledger.of('paper_exit', profile=profile) if x.get('session') == session]
    losses, realized = 0, 0.0
    for x in exits:
        f = fills.get(x['position_id'])
        if not f:
            continue
        pnl = (x['proceeds_total'] - x['fees']) - (f['premium_total'] + f['fees']) * x['qty'] / f['qty']
        realized += pnl
        losses += pnl < 0
    sent = [o for o in ledger.of('broker_order') if o.get('session') == session and o.get('intent') == 'open'
            and o.get('status') in ('submitted', 'dry_run')]
    closed = {x['position_id'] for x in ledger.of('paper_exit', profile=profile)}
    open_n = sum(1 for pid in fills if pid not in closed)
    sod = _sod_equity(ledger, profile, session)
    return dict(opens_today=len(sent), losses_today=losses, realized_today_usd=round(realized, 2), open_positions=open_n,
                equity_sod=sod)


def _sod_equity(ledger, profile, session):
    """Start-of-day equity of the simulated paper account (the 20% daily stop basis, the owner 2026-12-15)."""
    try:
        import json
        from itl.paper import risk
        prof = json.load(open('config/profiles.json'))['profiles'][profile]
        st = risk.account_state(prof, ledger.of('cash', 'paper_fill', 'paper_exit', 'halt', 'halt_reset', profile=profile), session)
        return st['equity_sod']
    except Exception:
        return None  # guard falls back to the fixed account size


def _log(ledger, ev, now):
    return ledger.append(dict(type='broker_order', broker='alpaca_paper', **ev), now)


def mirror(ledger, client, intent, fill, price, session, now, cfg=None, profile_json=None, held_qty=None):
    """intent 'open' mirrors a paper_fill (buy to open at its ask);
    'close' mirrors an exit (sell to close at the bid)."""
    if fill.get('profile') != MIRROR_PROFILE:
        return None
    if intent == 'close':
        prior = [o for o in ledger.of('broker_order') if o.get('position_id') == fill['position_id']
                 and o.get('intent') == 'open' and o.get('status') in ('submitted', 'dry_run')]
        if not prior:
            return None  # the open was never sent, so there is nothing to close at the broker
        sent = [o for o in prior if o.get('status') == 'submitted' and o.get('broker_id')]
        if sent and enabled() and client and client.available:
            held_qty = _broker_held(ledger, client, sent[-1], fill, session, now)
            if isinstance(held_qty, dict):  # nothing filled at Alpaca: the open order was cancelled instead
                return held_qty
    qty = int(held_qty) if intent == 'close' and held_qty is not None else int(fill['qty'])
    order = dict(intent=intent, symbol=occ(fill['symbol']), qty=qty, limit_price=round(float(price), 2),
                 held_qty=held_qty if held_qty is not None else fill['qty'])
    base = dict(intent=intent, position_id=fill['position_id'], symbol=order['symbol'], qty=order['qty'],
                limit_price=order['limit_price'], session=session, ts=now)
    stats = day_stats(ledger, MIRROR_PROFILE, session)
    if intent == 'open':  # this fill is already in the simulated ledger; don't count it against itself
        stats['open_positions'] = max(0, stats['open_positions'] - 1)
    ok, why = guard.check(order, client.mode if client else 'paper', stats, now, cfg, profile_json)
    if not ok:
        return _log(ledger, dict(base, status='blocked', reasons=why), now)
    if not (enabled() and client and client.available):
        return _log(ledger, dict(base, status='dry_run',
                                 reasons=['PAPER_ORDERS_ENABLED is not true' if not enabled() else 'no Alpaca paper keys']), now)
    side, pi = ('buy', 'buy_to_open') if intent == 'open' else ('sell', 'sell_to_close')
    cid = f"itl-{intent}-{fill['position_id']}"[:48]
    try:
        r = client.submit(order['symbol'], order['qty'], side, order['limit_price'], pi, cid)
        return _log(ledger, dict(base, status='submitted', broker_id=r.get('id'), broker_status=r.get('status')), now)
    except Exception as e:
        return _log(ledger, dict(base, status='error', reasons=[f'{type(e).__name__}: {str(e)[:160]}']), now)


def _broker_held(ledger, client, open_order, fill, session, now):
    """How many contracts the Alpaca open order really filled. Our simulated fill happens at the quoted ask, but
    the real limit order can sit unfilled (2026-12-15: COP put never filled, so the sell-to-close got HTTP 422).
    Unfilled remainder is cancelled. Returns the filled qty, or a logged event when nothing filled."""
    base = dict(intent='close', position_id=fill['position_id'], symbol=occ(fill['symbol']), session=session, ts=now,
                broker_id=open_order['broker_id'])
    try:
        r = client.order(open_order['broker_id'])
        filled = int(float(r.get('filled_qty') or 0))
        if r.get('status') not in TERMINAL:
            client.cancel(open_order['broker_id'])  # stop the rest of the buy from filling after we've exited
    except Exception as e:
        return _log(ledger, dict(base, status='error', reasons=[f'checking open order: {type(e).__name__}: {str(e)[:120]}']), now)
    if filled <= 0:
        return _log(ledger, dict(base, status='canceled_unfilled_open', qty=0,
                                 reasons=['open order never filled at Alpaca; cancelled it instead of selling']), now)
    return min(filled, int(fill['qty']))


def flatten(ledger, client, session, now):
    """No overnight OPTIONS: after FLATTEN_AT, cancel open option orders and close every option position."""
    if not guard.must_flatten(now) or not (enabled() and client and client.available):
        return None
    try:
        # options only: crypto (owner decision, 2026-12-13) and swing stock positions (2026-12-15) hold for days on purpose,
        # so their orders, bracket legs and positions are left alone here.
        for o in client.open_orders():
            if o.get('asset_class') == 'us_option':
                client.cancel(o['id'])
        pos = [p for p in client.positions() if p.get('asset_class') == 'us_option']
        closes = []
        for p in pos:
            r = client.close_position(p['symbol']) or {}
            closes.append(dict(symbol=p['symbol'], broker_id=r.get('id'), qty=p.get('qty')))
        return _log(ledger, dict(intent='flatten', status='submitted', session=session, ts=now,
                                 symbols=[p['symbol'] for p in pos], closes=closes), now)
    except Exception as e:
        return _log(ledger, dict(intent='flatten', status='error', session=session, ts=now,
                                 reasons=[f'{type(e).__name__}: {str(e)[:160]}']), now)


TERMINAL = ('filled', 'canceled', 'expired', 'rejected', 'done_for_day', 'replaced')

# Execution hygiene (owner decision, 2026-12-15 review of the first paper day). Exit and entry RULES are unchanged; this only
# makes the real Alpaca orders match what the simulated ledger already decided.
#  - QQQ 634P: target hit at 10:16 ET, sell limit sat at the quoted bid ($4.55) and never filled; the real position
#    rode down to $2.35 while the ledger booked the target. A close that is still open a few minutes later is now
#    cancelled and replaced by a market close.
#  - PM 185P: buy limit filled 36 minutes after the signal and stopped out 5 minutes later; COP 130P sat unfilled
#    for 72 minutes. An open that has not filled within STALE_OPEN_S is cancelled, so we never enter a stale setup.
CHASE_CLOSE_AFTER_S = 5 * 60
STALE_OPEN_S = 10 * 60


def _sent_orders(ledger, session, intent):
    return [o for o in ledger.of('broker_order') if o.get('session') == session and o.get('intent') == intent
            and o.get('status') == 'submitted' and o.get('broker_id')]


def chase_and_expire(ledger, client, session, now):
    """Run every scan. Closes still open after CHASE_CLOSE_AFTER_S become market closes; opens still unfilled after
    STALE_OPEN_S are cancelled (any part that did fill stays and is closed by the normal exit path)."""
    if not (enabled() and client and client.available):
        return []
    done = {o.get('replaces') for o in ledger.of('broker_order') if o.get('intent') in ('chase', 'expire_open')}
    out = []
    for intent, wait in (('close', CHASE_CLOSE_AFTER_S), ('open', STALE_OPEN_S)):
        for o in _sent_orders(ledger, session, intent):
            if o['broker_id'] in done or now - (o.get('ts') or now) < wait:
                continue
            base = dict(position_id=o.get('position_id'), symbol=o.get('symbol'), session=session, ts=now, replaces=o['broker_id'])
            try:
                r = client.order(o['broker_id'])
                if r.get('status') in TERMINAL:
                    continue
                client.cancel(o['broker_id'])
                if intent == 'close':
                    c = client.close_position(o['symbol']) or {}
                    ev = dict(base, intent='chase', status='submitted', broker_id=c.get('id'), stale_limit=o.get('limit_price'),
                              reasons=[f"close limit ${o.get('limit_price')} unfilled after {(now - o['ts']) // 60} min; replaced with a market close"])
                else:
                    ev = dict(base, intent='expire_open', status='canceled', filled_qty=r.get('filled_qty'),
                              reasons=[f"buy limit ${o.get('limit_price')} unfilled after {(now - o['ts']) // 60} min; cancelled (stale setup)"])
            except Exception as e:
                ev = dict(base, intent='chase' if intent == 'close' else 'expire_open', status='error',
                          reasons=[f'{type(e).__name__}: {str(e)[:160]}'])
            out.append(_log(ledger, ev, now))
    return out


def reconcile(ledger, client, session, now):
    """Look up every Alpaca order we sent this session and log what actually happened
    (status, filled qty, average fill price, fill time). This is the evidence that a paper
    trade really executed at Alpaca, as opposed to our simulated fill at the quoted ask/bid."""
    if not (client and client.available):
        return 0
    sent = []
    for o in ledger.of('broker_order'):
        if o.get('session') != session:
            continue
        if o.get('status') == 'submitted' and o.get('broker_id'):
            sent.append((o['broker_id'], o.get('position_id'), o.get('intent'), o.get('symbol')))
        for c in o.get('closes') or []:
            if c.get('broker_id'):
                sent.append((c['broker_id'], None, 'flatten', c.get('symbol')))
    final = {u['broker_id'] for u in ledger.of('broker_update') if u.get('broker_status') in TERMINAL}
    n = 0
    for bid, pid, intent, sym in sent:
        if bid in final:
            continue
        try:
            r = client.order(bid)
        except Exception as e:
            ledger.append(dict(type='broker_update', broker_id=bid, session=session, ts=now, error=f'{type(e).__name__}: {str(e)[:120]}'), now)
            continue
        ev = dict(type='broker_update', broker='alpaca_paper', broker_id=bid, position_id=pid, intent=intent, symbol=sym,
                  session=session, ts=now, broker_status=r.get('status'), filled_qty=r.get('filled_qty'),
                  filled_avg_price=r.get('filled_avg_price'), filled_at=r.get('filled_at'), submitted_at=r.get('submitted_at'))
        ev['id'] = f"bu:{bid}:{r.get('status')}:{r.get('filled_qty')}"
        if ledger.append(ev, now):
            n += 1
    return n
