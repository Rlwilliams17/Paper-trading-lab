"""Plain-English daily summaries and the friends-and-family home page.

Two summaries a day, written for someone who doesn't trade:
  stocks  after the close (~4:20 PM ET, weekdays): the options paper day plus swing stock trades
  crypto  after the overnight crypto session (~3:10 AM ET): the last 24 hours of crypto paper trading

Everything here is template text built from the ledgers (no AI API). All money is PAPER
(pretend money in an Alpaca practice account); every page and message says so.
Summaries are kept in state/summaries.jsonl (one row per kind and session, last write wins),
and the home page (site/index.html) shows the latest ones. The detailed sections are their own pages (today.html, picks.html, ...).
"""
import html
import json
import os
from datetime import datetime, timedelta

from itl.bars import ET
from itl.paper import scorecard

SUMMARIES = 'state/summaries.jsonl'
PAPER_ACCOUNT = 100_000  # Alpaca paper balance used for paper research (owner decision, 2026-12-15)

# What each setup means, in one sentence a non-trader can follow.
PLAIN = {
    'orb': 'Opening range breakout: waits for the first stretch of the day to set a range, then bets the price keeps going once it breaks out of it.',
    'x2': 'Double breakout (X2): the price tries to break yesterday\'s high or low, pauses just past it, then breaks out a second time; the second push is the entry.',
    'sweep': 'Price sweep: the price runs through a key level, fails to keep going, and snaps back; the bet is on the snap-back.',
    'retest': 'Breakout retest: after a breakout, the price comes back to test the level it broke; the bet is that the level holds.',
    'choch': 'Change of character: the short-term trend flips direction (higher highs turn into lower lows, or the reverse).',
    'daily_bos': 'Daily break of structure: a multi-day trend signal; trades shares and can hold for up to two weeks.',
    'divergence': 'Divergence: price makes a new high or low but momentum doesn\'t agree, hinting at a turn; trades shares for days.',
    'hedge': 'Hedge: a short position that protects against the market falling.',
    'crypto_hourly': 'Crypto hourly breakout (evenings only): buys a coin when it pops above its high of the last 24 hours on heavy trading, while it is already rising. Sells at +4%, at -2%, or at 3 AM, whichever comes first.',
    'trend': 'Crypto trend: buys a coin when it hits a 20-day high while already in an uptrend, sells when the trend breaks or it drops 8%.',
}
GLOSSARY = [
    ('Paper trade', 'A practice trade with pretend money in a real broker\'s test account (Alpaca). Real prices, no real money.'),
    ('Call / put', 'Options contracts. A call makes money if the stock goes up; a put makes money if it goes down.'),
    ('Long / short', 'Long means betting the price goes up. Short means betting it goes down.'),
    ('Stop', 'A pre-set exit that cuts a losing trade before it gets worse.'),
    ('Win rate', 'The share of finished trades that made money.'),
    ('Shadow trade', 'A "what if" trade the system tracks on paper but does not place, used to test new ideas safely.'),
]


def esc(x):
    return html.escape(str(x))


def money(x):
    return f"{'+' if x >= 0 else '-'}${abs(x):,.2f}"


def _day_name(session):
    return datetime.strptime(session, '%Y-%m-%d').strftime('%A, %b %-d')


def _ticker_words(t):
    if t.get('direction') == 'short':
        return f"a bet that {t['ticker']} would fall"
    return f"a bet that {t['ticker']} would rise"


def _option_trades(events, session):
    """Closed options paper trades for the session, with direction and ticker for the story."""
    fills = {e['position_id']: e for e in events if e.get('type') == 'paper_fill' and e.get('profile') == 'paper_research'}
    out = []
    for x in events:
        if x.get('type') != 'paper_exit' or x.get('profile') != 'paper_research' or x['position_id'] not in fills:
            continue
        f = fills[x['position_id']]
        if f.get('session') != session:
            continue
        cost = (f['premium_total'] + f['fees']) * x['qty'] / f['qty']
        out.append(dict(ticker=f.get('ticker'), direction=f.get('direction'), strategy=f.get('strategy') or 'unknown',
                        window=scorecard.window(f['ts']), cost=round(cost, 2),
                        pnl=round((x['proceeds_total'] - x['fees']) - cost, 2), reason=x.get('reason')))
    return out


def stocks(events, session, opp=None):
    """The after-close summary of the options and stock paper day. Returns a summary dict."""
    from itl.broker import swing_stock
    today = _option_trades(events, session)
    allt = scorecard.trades(events, 'paper_research')
    n = len(today)
    pnl = round(sum(t['pnl'] for t in today), 2)
    wins = sum(t['pnl'] > 0 for t in today)
    paras = []
    if not today:
        headline = 'No practice trades today'
        paras.append('The system scanned the market all day but nothing met its rules, so it sat out. '
                     'Sitting out is a normal, good outcome when nothing lines up.')
    else:
        headline = f"{'Up' if pnl >= 0 else 'Down'} {money(abs(pnl))[1:]} on {n} practice trade{'s' if n != 1 else ''}"
        pct = pnl / PAPER_ACCOUNT * 100
        paras.append(f"The system made {n} options trade{'s' if n != 1 else ''} with pretend money today. "
                     f"{wins} made money and {n - wins} lost, for a total of {money(pnl)} "
                     f"({pct:+.2f}% of the $100,000 practice account).")
        best = max(today, key=lambda t: t['pnl'])
        worst = min(today, key=lambda t: t['pnl'])
        paras.append(f"Best trade: {_ticker_words(best)}, which made {money(best['pnl'])}.")
        if n > 1 and worst['pnl'] < 0:
            paras.append(f"Worst trade: {_ticker_words(worst)}, which lost {money(worst['pnl'])[1:]}.")
        am = [t for t in today if t['window'] == 'morning']
        pm = [t for t in today if t['window'] == 'afternoon']
        if am and pm:
            paras.append(f"Morning (before 11 AM): {money(sum(t['pnl'] for t in am))} on {len(am)}. "
                         f"Afternoon: {money(sum(t['pnl'] for t in pm))} on {len(pm)}.")
        used = sorted({t['strategy'] for t in today if t['strategy'] in PLAIN})
        if used:
            paras.append('Setups used today:\n' + '\n'.join(f"- {PLAIN[s]}" for s in used))
    sw = swing_stock.rows(events)
    opened = len(swing_stock.open_positions(events))
    if sw or opened:
        sw_pnl = round(sum(r['pnl'] for r in sw), 2)
        paras.append(f"Longer-term stock trades (held for days): {opened} open right now"
                     + (f", {len(sw)} finished so far for {money(sw_pnl)} in total." if sw else '.'))
    if allt:
        tot = round(sum(t['pnl'] for t in allt), 2)
        w = sum(t['pnl'] > 0 for t in allt)
        paras.append(f"Running total since paper trading started: {len(allt)} options trades, {w} winners "
                     f"({w / len(allt) * 100:.0f}%), {money(tot)}.")
    picks = [r.get('ticker') for r in ((opp or {}).get('active') or [])][:3]
    if picks:
        paras.append('On the radar for the next session: ' + ', '.join(picks) + '.')
    nums = dict(trades=n, wins=wins, pnl=pnl, all_trades=len(allt), all_pnl=round(sum(t['pnl'] for t in allt), 2))
    return dict(kind='stocks', session=session, title=f'Stocks & options, {_day_name(session)}', headline=headline,
                paras=paras, nums=nums, trades=today)


def _crypto_pnl(f, x):
    from itl.crypto import engine
    return engine.pnl(f, x)


def crypto(events, now, hours=24):
    """The overnight crypto summary: what happened in the last `hours`. Returns a summary dict."""
    since = now - hours * 3600
    fills = {e['position_id']: e for e in events if e.get('type') == 'crypto_fill'}
    exits = {e['position_id']: e for e in events if e.get('type') == 'crypto_exit'}
    buys = [f for f in fills.values() if f.get('ts', 0) >= since]
    sells = [x for x in exits.values() if x.get('ts', 0) >= since and x['position_id'] in fills]
    held = [f for pid, f in fills.items() if pid not in exits]
    closed_all = [(fills[p], x) for p, x in exits.items() if p in fills]
    session = datetime.fromtimestamp(now, ET).strftime('%Y-%m-%d')
    paras = []
    if not buys and not sells:
        headline = 'Quiet night: no crypto trades'
        paras.append('The system checked the coins it follows every hour and none gave a buy or sell signal, so it made no trades. '
                     'Both crypto rules only buy coins that are already climbing and just broke out.')
    else:
        pnl = round(sum(_crypto_pnl(fills[x['position_id']], x) for x in sells), 2)
        headline = f"{len(buys)} buy{'s' if len(buys) != 1 else ''}, {len(sells)} sell{'s' if len(sells) != 1 else ''}"
        if sells:
            headline += f", {money(pnl)} on what it sold"
        for f in buys:
            if f.get('strategy') == 'crypto_hourly':
                paras.append(f"Bought {f['pair'].split('/')[0]} (about ${f['cost_usd']:,.0f} of pretend money) because it jumped above "
                             f"its 24-hour high on heavy trading. Planned exits: +4% or -2%.")
            else:
                paras.append(f"Bought {f['pair'].split('/')[0]} (about ${f['cost_usd']:,.0f} of pretend money) because it broke out to a "
                             f"new 20-day high while trending up. Safety exit set about 8% lower.")
        for x in sells:
            f = fills[x['position_id']]
            r = x.get('reason') or ''
            why = ('it fell to its safety exit' if r.startswith('stop') else
                   'it hit its profit target' if r.startswith('target') else
                   'the evening session ended' if r.startswith('session end') else
                   'its uptrend broke' if r.startswith('trend') else r or 'its exit rule fired')
            paras.append(f"Sold {f['pair'].split('/')[0]} because {why}: {money(_crypto_pnl(f, x))}.")
    if held:
        paras.append('Still holding: ' + ', '.join(f['pair'].split('/')[0] for f in held) + '.')
    if closed_all:
        tot = round(sum(_crypto_pnl(f, x) for f, x in closed_all), 2)
        w = sum(_crypto_pnl(f, x) > 0 for f, x in closed_all)
        paras.append(f"Crypto running total: {len(closed_all)} finished trades, {w} winners, {money(tot)} "
                     f"(each rule has its own $1,000 practice budget).")
    else:
        paras.append('No crypto trades have finished yet, so there is no running total.')
    scans = [e for e in events if e.get('type') == 'crypto_discovery' and e.get('ts', 0) >= since]
    if scans:
        paras.append(f"It also scanned {scans[-1].get('scanned', 0)} other coins for breakouts (meme coins and stablecoins are always skipped).")
    paras.append(PLAIN['trend'] + '\n' + PLAIN['crypto_hourly'])
    nums = dict(buys=len(buys), sells=len(sells), held=len(held))
    return dict(kind='crypto', session=session, title=f"Crypto overnight, {_day_name(session)}", headline=headline,
                paras=paras, nums=nums)


def slack_text(s):
    return f"*{s['title']}* (paper money, not real)\n{s['headline']}.\n\n" + '\n\n'.join(s['paras'])


def load(path=SUMMARIES):
    if not os.path.exists(path):
        return []
    rows = {}
    for ln in open(path):
        ln = ln.strip()
        if ln:
            r = json.loads(ln)
            rows[(r['kind'], r['session'])] = r
    return sorted(rows.values(), key=lambda r: r.get('built_at', 0), reverse=True)


def save(s, now, path=SUMMARIES):
    os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
    s = dict(s, built_at=now)
    with open(path, 'a') as f:
        f.write(json.dumps(s, default=str) + '\n')
    return s


def _summary_card(s, open_=False):
    body = ''.join(f'<p>{esc(p)}</p>' for p in s['paras'])
    tag = 'Stocks' if s['kind'] == 'stocks' else 'Crypto'
    return (f'<details class="card sum"{" open" if open_ else ""}><summary><span class="chip">{tag}</span> '
            f'<b>{esc(s["title"])}</b><br><span class="hl">{esc(s["headline"])}</span></summary>{body}</details>')


def home(summaries, perf_rep, now, events=None):
    """The home page friends and family see first: big numbers, latest plain-English summaries, glossary."""
    from itl.report.dashboard import CSS
    allt = scorecard.trades(events or [], 'paper_research')
    tot = round(sum(t['pnl'] for t in allt), 2)
    wins = sum(t['pnl'] > 0 for t in allt)
    latest = summaries[:14]
    stats = [
        ('Options practice trades', f'{len(allt)}'),
        ('Options total (pretend $)', money(tot) if allt else '$0.00'),
        ('Win rate', f'{wins / len(allt) * 100:.0f}%' if allt else 'n/a'),
    ]
    tiles = ''.join(f'<div class="card"><div class="k">{esc(k)}</div><div class="v">{esc(v)}</div></div>' for k, v in stats)
    cards = ''.join(_summary_card(s, i < 2) for i, s in enumerate(latest)) or \
        '<div class="note">The first daily summary arrives after today\'s close (about 4:20 PM ET).</div>'
    gl = ''.join(f'<li><b>{esc(k)}</b>: {esc(v)}</li>' for k, v in GLOSSARY)
    setups = ''.join(f'<li><b>{esc(k)}</b>: {esc(v)}</li>' for k, v in PLAIN.items())
    updated = datetime.fromtimestamp(now, ET).strftime('%a %b %-d, %-I:%M %p ET')
    extra = """
.sum summary{cursor:pointer;list-style:none}.sum summary::-webkit-details-marker{display:none}
.sum p{margin:10px 0 0;font-size:15px;white-space:pre-line}.hl{font-size:17px;font-family:"Space Grotesk",Inter,sans-serif;font-weight:600}
.stack>*{margin-bottom:12px}.big{font-size:15px;color:var(--mute);max-width:720px}
"""
    from itl.report.dashboard import page_html
    body = f"""<p class="big">This is an experiment: a computer program follows trading rules learned from a trading class and places
practice trades in a broker's test account. Nothing here is real money, and nothing here is advice.
A new summary appears after the stock market closes each weekday and after the overnight crypto session.</p>
<div class="grid">{tiles}</div>
<h2>Latest summaries</h2><div class="stack">{cards}</div>
<h2>The setups, in plain English</h2><div class="card"><ul>{setups}</ul></div>
<h2>Words you'll see</h2><div class="card"><ul>{gl}</ul></div>"""
    return page_html('home', 'What the trading robot did', f'Practice trading with pretend money. Updated {esc(updated)}.', body, extra)


def write_home(events, perf_rep, now, out='site/index.html', path=SUMMARIES):
    page = home(load(path), perf_rep, now, events)
    try:
        write_crypto(now, os.path.join(os.path.dirname(out) or '.', 'crypto.html'))
    except Exception as e:
        print(f'crypto page skipped: {type(e).__name__}: {str(e)[:120]}')
    os.makedirs(os.path.dirname(out) or '.', exist_ok=True)
    with open(out, 'w') as f:
        f.write(page)
    return out


def last_session(events, now):
    """The trading session to summarize: today's ET date (the job runs after the close)."""
    d = datetime.fromtimestamp(now, ET)
    return d.strftime('%Y-%m-%d') if d.hour >= 12 else (d - timedelta(days=1)).strftime('%Y-%m-%d')


def highlights(rep):
    """Plain-English lessons from the performance report (state/performance.json shape)."""
    out = []
    pf = (rep.get('portfolio') or {}).get('paper') or {}
    crit = rep.get('criteria') or {}
    if pf.get('n'):
        out.append(f"{pf['n']} options practice trades so far: {pf['wins']} winners ({pf['win_rate'] * 100:.0f}%), "
                   f"{money(pf['total'])} in total. Each setup needs {crit.get('paper_min', 30)} trades before we judge it.")
    rows = [(k, v.get('paper') or {}) for k, v in (rep.get('strategies') or {}).items()]
    rows = [(k, v) for k, v in rows if v.get('n')]
    if rows:
        best = max(rows, key=lambda r: r[1]['total'])
        worst = min(rows, key=lambda r: r[1]['total'])
        out.append(f"Best setup so far: {best[0].upper()}, {money(best[1]['total'])} over {best[1]['n']} trade{'s' if best[1]['n'] != 1 else ''}.")
        if worst[0] != best[0] and worst[1]['total'] < 0:
            out.append(f"Weakest so far: {worst[0].upper()}, {money(worst[1]['total'])} over {worst[1]['n']}.")
    win = ((rep.get('paper_by') or {}).get('window') or {})
    if win.get('morning', {}).get('n') and win.get('afternoon', {}).get('n'):
        m, a = win['morning'], win['afternoon']
        better = 'mornings' if m['total'] > a['total'] else 'afternoons'
        out.append(f"Morning trades (before 11 AM): {money(m['total'])} on {m['n']}. Afternoon: {money(a['total'])} on {a['n']}. "
                   f"So far {better} have been better.")
    missed = sum(v.get('n', 0) for k, v in (rep.get('missed') or {}).items() if k == 'missed')
    if missed:
        out.append(f"{missed} setup{'s were' if missed != 1 else ' was'} spotted too late to trade (already at the stop or target).")
    sh = (rep.get('portfolio') or {}).get('shadow') or {}
    if sh.get('n'):
        out.append(f"\"What if\" (shadow) trades tracked alongside: {sh['n']}, {money(sh['total'])}. They test ideas without placing orders.")
    return out


def crypto_page(daily, hourly_events, cfg, now):
    """The Crypto page: both crypto rules, what they hold, and recent trades (paper)."""
    from itl.crypto import engine
    from itl.report.dashboard import page_html
    updated = datetime.fromtimestamp(now, ET).strftime('%a %b %-d, %-I:%M %p ET')
    cards, rows = [], []
    for label, evs, rule in (('Daily trend rule', daily, PLAIN['trend']), ('Hourly breakout (evenings)', hourly_events, PLAIN['crypto_hourly'])):
        fills = {e['position_id']: e for e in evs if e.get('type') == 'crypto_fill'}
        exits = [x for x in evs if x.get('type') == 'crypto_exit' and x['position_id'] in fills]
        held = engine.positions(evs)
        tot = round(sum(engine.pnl(fills[x['position_id']], x) for x in exits), 2)
        w = sum(engine.pnl(fills[x['position_id']], x) > 0 for x in exits)
        hold = ''.join(f"<li>{esc(f['pair'].split('/')[0])}: bought ${f['cost_usd']:,.0f} at {f['price']:,.4g}, safety exit {f['stop_price']:,.4g}</li>"
                       for f in held.values()) or '<li>Not holding anything right now.</li>'
        rec = f"{len(exits)} finished, {w} winners, {money(tot)}" if exits else 'No finished trades yet'
        cards.append(f"<div class='card'><div class='k'>{esc(label)} · $1,000 practice budget</div><div class='v'>{esc(rec)}</div>"
                     f"<p class='sub'>{esc(rule)}</p><ul>{hold}</ul></div>")
        for f in fills.values():
            rows.append((f['ts'], label, f"Bought {f['pair'].split('/')[0]}", f"${f['cost_usd']:,.2f}"))
        for x in exits:
            rows.append((x['ts'], label, f"Sold {x['pair'].split('/')[0]} ({x.get('reason') or ''})",
                         money(engine.pnl(fills[x['position_id']], x))))
    rows.sort(reverse=True)
    table = ''.join(f"<tr><td>{esc(datetime.fromtimestamp(t, ET).strftime('%b %-d %-I:%M %p'))}</td><td>{esc(r)}</td><td>{esc(a)}</td><td>{esc(v)}</td></tr>"
                    for t, r, a, v in rows[:30])
    scans = [e for e in daily if e.get('type') == 'crypto_discovery']
    disc = (f"<div class='note' style='margin-top:12px'>Last discovery scan checked {scans[-1].get('scanned', 0)} other coins for breakouts. "
            "Meme coins, stablecoins and gold tokens are always skipped.</div>") if scans else ''
    body = (f"<p class='sub' style='margin-top:12px'>Two practice rules trade crypto with pretend money in Alpaca's test account. "
            f"Crypto trades around the clock, so the system checks every hour from 4 PM to 3 AM ET and a few times during the day.</p>"
            f"<div class='grid'>{''.join(cards)}</div>{disc}<h2>Recent crypto trades</h2>"
            + (f"<div class='card scroll'><table><tr><th>When</th><th>Rule</th><th>What</th><th>$</th></tr>{table}</table></div>" if rows else
               "<div class='card'><div class='sub'>No crypto trades yet. Both rules only buy coins that are already climbing and just broke out.</div></div>"))
    return page_html('crypto', 'Crypto (paper)', f'Practice trading with pretend money. Updated {esc(updated)}.', body)


def write_crypto(now, out='site/crypto.html', daily_path='state/crypto_ledger.jsonl', hourly_path='state/crypto_hourly_ledger.jsonl'):
    from itl.paper.ledger import Ledger
    page = crypto_page(Ledger(daily_path).read(), Ledger(hourly_path).read(), None, now)
    os.makedirs(os.path.dirname(out) or '.', exist_ok=True)
    with open(out, 'w') as f:
        f.write(page)
    return out
