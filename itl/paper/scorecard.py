"""Paper scorecard and the evidence loop ("learning as it goes", no AI API).

trades() pairs each paper entry with its exit. card() is the after-close Slack text: today's
wins, losses and P&L, by setup and by morning vs afternoon, plus the running record.
paused() is the automatic pause: a setup with at least PAUSE_MIN_TRADES closed paper trades
and a negative total P&L takes no new paper entries until its record recovers (it keeps being
scanned and logged, so the evidence keeps coming in).
"""
import json
from datetime import datetime

from itl.bars import ET

PAUSE_MIN_TRADES = 10


def window(ts):
    t = datetime.fromtimestamp(ts, ET)
    return 'morning' if (t.hour, t.minute) < (11, 0) else 'afternoon'


def trades(events, profile='paper_research'):
    fills = {e['position_id']: e for e in events if e.get('type') == 'paper_fill' and e.get('profile') == profile}
    out = []
    for x in events:
        if x.get('type') != 'paper_exit' or x.get('profile') != profile or x['position_id'] not in fills:
            continue
        f = fills[x['position_id']]
        cost = (f['premium_total'] + f['fees']) * x['qty'] / f['qty']
        out.append(dict(session=f.get('session'), strategy=f.get('strategy') or 'unknown', ticker=f.get('ticker'),
                        window=window(f['ts']), pnl=round((x['proceeds_total'] - x['fees']) - cost, 2)))
    return out


def tally(rows, key):
    agg = {}
    for r in rows:
        a = agg.setdefault(r[key], dict(n=0, wins=0, pnl=0.0))
        a['n'] += 1
        a['wins'] += r['pnl'] > 0
        a['pnl'] = round(a['pnl'] + r['pnl'], 2)
    return agg


def paused(events, profile='paper_research'):
    return {k for k, a in tally(trades(events, profile), 'strategy').items()
            if a['n'] >= PAUSE_MIN_TRADES and a['pnl'] < 0}


def _line(label, a):
    return f"{label}: {a['wins']}W-{a['n'] - a['wins']}L, ${a['pnl']:+,.2f}"


def card(events, session, profile='paper_research'):
    allt = trades(events, profile)
    today = [t for t in allt if t['session'] == session]
    open_n = len({e['position_id'] for e in events if e.get('type') == 'paper_fill' and e.get('profile') == profile
                  and e.get('session') == session}) - len(today)
    lines = [f'Paper scorecard {session}']
    if not today:
        lines.append('No paper trades closed today. No qualifying setup is a valid outcome.')
    else:
        lines.append(_line('Today', tally(today, 'session')[session]))
        lines += ['  ' + _line(k, a) for k, a in sorted(tally(today, 'strategy').items())]
        lines += ['  ' + _line(k, a) for k, a in sorted(tally(today, 'window').items())]
    if open_n > 0:
        lines.append(f'{open_n} position(s) not closed in the ledger; check the flatten step.')
    if allt:
        lines.append(_line(f'All time ({len(allt)} trades)', dict(n=len(allt), wins=sum(t['pnl'] > 0 for t in allt),
                                                                    pnl=round(sum(t['pnl'] for t in allt), 2))))
        lines += ['  ' + _line(k, a) for k, a in sorted(tally(allt, 'window').items())]
    p = paused(events, profile)
    if p:
        try:
            auto = json.load(open('config/profiles.json'))['profiles'].get(profile, {}).get('auto_pause', True)
        except Exception:
            auto = True
        if auto:
            lines.append('Paused (10+ trades, losing): ' + ', '.join(sorted(p)) + '. No new paper entries; shadow testing continues'
                         ' so each can be reassessed (unpausing is the owner\'s call).')
        else:
            lines.append('Losing after 10+ trades: ' + ', '.join(sorted(p)) + '. Still trading (research mode has no auto-pause).')
    from itl.paper import shadow
    sh = shadow.lines(events, session)
    if sh:
        lines.append('Shadow today (hypothetical, not Alpaca trades):')
        lines += ['  ' + x for x in sh]
    from itl.paper import exits
    from itl import swing
    from itl import perf
    from itl.broker import swing_stock
    for x in (swing_stock.line(events), exits.line(events), shadow.variant_line(events), swing.line(events), perf.line(perf.report(events, profile))):
        if x:
            lines.append(x)
    return '\n'.join(lines)
