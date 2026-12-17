"""Write paper positions to the Airtable "Paper Trades" table (one row per position,
upserted by Trade ID, so reruns are safe). Needs AIRTABLE_TOKEN; otherwise a no-op."""
import os
from datetime import datetime, timezone

from itl.bars import ET
from itl.signals.airtable import upsert_rows

TABLE = os.environ.get('AIRTABLE_JOURNAL_TABLE', 'Trade Journal')
F = dict(id='Id', date='Date', ticker='Ticker', strategy='Strategy',
         direction='Direction', contract='Contract', qty='Qty', time='Time',
         entry='Entry', exit='Exit', pnl='Pnl', reason='Reason',
         teach='Teach', broker='Broker', status='Status', notes='Notes',
         a_entry_id='A Entry Id', a_exit_id='A Exit Id', a_entry_fill='A Entry Fill',
         a_exit_fill='A Exit Fill', a_pnl='A Pnl', contributing='Contributing', utc='Utc')


def alpaca_trace(events, fill):
    """Alpaca order ids and actual fills for one simulated position (V1 M1).
    Entry/exit ids come from our broker_order events; fills from broker_update (reconcile)."""
    pid = fill['position_id']
    occ = None
    ent = ext = None
    for o in events:
        if o.get('type') == 'broker_order' and o.get('position_id') == pid and o.get('status') == 'submitted':
            occ = o.get('symbol') or occ
            if o.get('intent') == 'open':
                ent = o.get('broker_id')
            elif o.get('intent') == 'close':
                ext = o.get('broker_id')
    if ent and not ext and occ:  # closed by the 3:40 PM flatten instead
        for o in events:
            if o.get('type') == 'broker_order' and o.get('intent') == 'flatten' and o.get('session') == fill.get('session'):
                for c in o.get('closes') or []:
                    if c.get('symbol') == occ and c.get('broker_id'):
                        ext = c['broker_id']
    upd = {}
    for u in events:
        if u.get('type') == 'broker_update' and u.get('broker_id') in (ent, ext):
            upd[u['broker_id']] = u
    def px(i):
        u = upd.get(i) or {}
        v = u.get('filled_avg_price')
        return float(v) if v not in (None, '') and u.get('filled_qty') not in (None, '0', 0) else None
    out = dict(entry_id=ent, exit_id=ext, entry_fill=px(ent), exit_fill=px(ext),
               entry_status=(upd.get(ent) or {}).get('broker_status'), exit_status=(upd.get(ext) or {}).get('broker_status'))
    if out['entry_fill'] is not None and out['exit_fill'] is not None:
        out['pnl'] = round((out['exit_fill'] - out['entry_fill']) * 100 * fill['qty'], 2)
    return out


def rows(events, session, profile='paper_research'):
    fills = [e for e in events if e.get('type') == 'paper_fill' and e.get('profile') == profile and e.get('session') == session]
    exits = {e['position_id']: e for e in events if e.get('type') == 'paper_exit' and e.get('profile') == profile}
    orders = {}
    for o in events:
        if o.get('type') == 'broker_order' and o.get('position_id'):
            orders.setdefault(o['position_id'], []).append(f"{o.get('intent')}: {o.get('status')}")
    out = []
    for f in fills:
        x = exits.get(f['position_id'])
        cost = f['premium_total'] + f['fees']
        r = {F['id']: f['position_id'], F['date']: f['session'], F['ticker']: f.get('ticker') or '',
             F['strategy']: f.get('strategy') or '', F['contract']: f['symbol'], F['qty']: f['qty'],
             F['time']: datetime.fromtimestamp(f['ts'], ET).strftime('%H:%M'), F['entry']: f['price'],
             F['teach']: '\n'.join(f.get('teachings') or []) or 'none beyond the base setup rules',
             F['broker']: '; '.join(orders.get(f['position_id'], [])) or 'simulated only',
             F['status']: 'Closed' if x else 'Open',
             F['notes']: f"quotes: {f.get('feed') or '?'}; fill model: {f.get('fill_model')}; cost ${cost:,.2f} incl. fees"}
        if f.get('direction') in ('long', 'short'):
            r[F['direction']] = f['direction']
        r[F['contributing']] = ', '.join(f.get('contributing') or [])
        r[F['utc']] = datetime.fromtimestamp(f['ts'], timezone.utc).strftime('%Y-%m-%d %H:%M UTC')
        tr = alpaca_trace(events, f)
        for k, fk in (('entry_id', 'a_entry_id'), ('exit_id', 'a_exit_id'), ('entry_fill', 'a_entry_fill'),
                      ('exit_fill', 'a_exit_fill'), ('pnl', 'a_pnl')):
            if tr.get(k) is not None:
                r[F[fk]] = tr[k]
        if tr.get('entry_status'):
            r[F['broker']] = f"entry {tr['entry_status']}" + (f"; exit {tr['exit_status']}" if tr.get('exit_status') else '')
        if x:
            r[F['exit']] = x['price']
            r[F['pnl']] = round((x['proceeds_total'] - x['fees']) - cost * x['qty'] / f['qty'], 2)
            r[F['reason']] = x.get('reason') or ''
        out.append(r)
    return out


def sync(events, session):
    return upsert_rows(TABLE, F['id'], rows(events, session))


def crypto_rows(events, session=None):
    """Crypto trend paper positions, same Paper Trades table. Quantity is fractional, so it goes in
    Notes (the Qty field is whole numbers). session=None syncs every position."""
    from itl.crypto.engine import pnl
    fills = [e for e in events if e.get('type') == 'crypto_fill' and (session is None or e.get('session') == session)]
    exits = {e['position_id']: e for e in events if e.get('type') == 'crypto_exit'}
    orders = {}
    for o in events:
        if o.get('type') == 'broker_order' and o.get('position_id'):
            orders.setdefault(o['position_id'], []).append(f"{o.get('intent')}: {o.get('status')}")
    out = []
    for f in fills:
        x = exits.get(f['position_id'])
        r = {F['id']: f['position_id'], F['date']: f['session'], F['ticker']: f['pair'].split('/')[0],
             F['strategy']: f.get('strategy') or 'crypto_trend', F['contract']: f['pair'], F['direction']: 'long',
             F['time']: datetime.fromtimestamp(f['ts'], ET).strftime('%H:%M'), F['entry']: f['price'],
             F['teach']: f.get('teach') or 'crypto trend experiment: 20-day breakout while above the 50-day average (ours, not channel teaching)',
             F['broker']: '; '.join(orders.get(f['position_id'], [])) or 'simulated only',
             F['status']: 'Closed' if x else 'Open',
             F['notes']: f"crypto paper; qty {f['qty']:g}; cost ${f['cost_usd']:,.2f} + fee ${f['fees']:,.2f}; stop {f['stop_price']:g}"}
        if x:
            r[F['exit']] = x['price']
            r[F['pnl']] = pnl(f, x)
            r[F['reason']] = x.get('reason') or ''
        out.append(r)
    return out


def sync_crypto(events, since_ts=0):
    """Upsert positions opened or closed since since_ts (each run touches only what changed)."""
    touched = {e['position_id'] for e in events if e.get('type') in ('crypto_fill', 'crypto_exit', 'broker_order')
               and e.get('position_id') and e.get('ts', 0) >= since_ts}
    rows = [r for r in crypto_rows(events) if r[F['id']] in touched]
    return upsert_rows(TABLE, F['id'], rows)
