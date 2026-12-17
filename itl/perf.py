"""V1 M7: performance and validation. Reads the ledger only; changes nothing.

Three record sets are kept apart and never summed together:
  paper   actual simulated paper trades (paper_fill + paper_exit), the same trades mirrored to Alpaca
  shadow  option-priced shadow trades (HYPOTHETICAL: ask in, bid out, fees)
  (underlying-only results, swing signals and exit variants are reported by their own modules and
   never count toward validation)
Crypto lives in its own ledger and is never mixed in.

Validation criteria (approved by the owner 2026-12-15). A strategy MEETS the criteria only when:
  - at least 30 closed paper trades, or 50 option-priced shadow trades (judged separately)
  - covering at least 21 calendar days and 2 market regimes (SPY daily trend at the setup)
  - positive expectancy after spread and fees
  - profit factor >= 1.2
  - maximum drawdown <= the paper daily loss limit (20% of $2,500 = $500)
  - beats its unchanged baseline: applies to variants; a base rule is its own baseline ('n/a')
Meeting the criteria never promotes anything: it flags the strategy for the owner's review.
Paused strategies: back on the table for the owner after 20 option-priced shadow trades since the pause
with positive expectancy.
"""
import re
from datetime import datetime

from itl.bars import ET

CRITERIA = dict(paper_min=30, shadow_min=50, min_days=21, min_regimes=2, min_pf=1.2, max_dd=500.0, unpause_min=20)


def _window(ts):
    t = datetime.fromtimestamp(ts, ET)
    return 'morning' if (t.hour, t.minute) < (11, 0) else 'afternoon'


def _setups(events):
    return {e['id']: e for e in events if e.get('type') == 'setup'}


def _regime(setup):
    ctx = (setup or {}).get('context') or {}
    return ctx.get('spy_trend') or 'unknown'


def _vix(setup):
    return ((setup or {}).get('context') or {}).get('vix_state') or 'unknown'


def paper_rows(events, profile='paper_research'):
    st = _setups(events)
    fills = {e['position_id']: e for e in events if e.get('type') == 'paper_fill' and e.get('profile') == profile}
    out = []
    for x in events:
        if x.get('type') != 'paper_exit' or x.get('profile') != profile or x.get('position_id') not in fills:
            continue
        f = fills[x['position_id']]
        s = st.get(f.get('setup_id'))
        cost = (f['premium_total'] + f['fees']) * x['qty'] / f['qty']
        out.append(dict(set='paper', strategy=f.get('strategy') or 'unknown', ticker=f.get('ticker'), session=f.get('session'),
                        window=_window(f['ts']), regime=_regime(s), vix=_vix(s), entry_ts=f['ts'], exit_ts=x['ts'],
                        hold_min=round((x['ts'] - f['ts']) / 60, 1),
                        age_min=round((f['ts'] - s['decided_at']) / 60, 1) if s and s.get('decided_at') else None,
                        cost=round(cost, 2), pnl=round((x['proceeds_total'] - x['fees']) - cost, 2), reason=x.get('reason')))
    return out


def shadow_rows(events):
    st = _setups(events)
    opens = {e['setup_id']: e for e in events if e.get('type') == 'shadow_open'}
    out = []
    for x in events:
        if x.get('type') != 'shadow_exit' or x.get('pnl') is None or x['setup_id'] not in opens:
            continue
        o = opens[x['setup_id']]
        s = st.get(x['setup_id'])
        out.append(dict(set='shadow', strategy=o.get('strategy') or 'unknown', ticker=o.get('ticker'), session=o.get('session'),
                        window=_window(o.get('decided_at') or o['ts']), regime=_regime(s), vix=_vix(s), entry_ts=o['ts'],
                        exit_ts=x['ts'], hold_min=round((x['ts'] - o['ts']) / 60, 1),
                        age_min=round((o.get('quote_lag_s') or 0) / 60, 1), cost=o.get('cost'), pnl=x['pnl'],
                        executed=bool(o.get('executed')), not_executed=o.get('not_executed') or []))
    return out


def metrics(rows):
    if not rows:
        return dict(n=0)
    rows = sorted(rows, key=lambda r: r['exit_ts'])
    pnl = [r['pnl'] for r in rows]
    wins = [p for p in pnl if p > 0]
    losses = [p for p in pnl if p < 0]
    eq = peak = dd = 0.0
    for p in pnl:
        eq += p
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    days = sorted({r['session'] for r in rows if r.get('session')})
    span = (datetime.strptime(days[-1], '%Y-%m-%d') - datetime.strptime(days[0], '%Y-%m-%d')).days + 1 if days else 0
    ages = [r['age_min'] for r in rows if r.get('age_min') is not None]
    return dict(n=len(rows), wins=len(wins), win_rate=round(len(wins) / len(rows), 3), total=round(sum(pnl), 2),
                expectancy=round(sum(pnl) / len(rows), 2), avg_win=round(sum(wins) / len(wins), 2) if wins else None,
                avg_loss=round(sum(losses) / len(losses), 2) if losses else None,
                losses=len(losses), profit_factor=round(sum(wins) / -sum(losses), 2) if losses else None,
                max_drawdown=round(dd, 2), span_days=span, sessions=len(days),
                regimes=sorted({r['regime'] for r in rows if r.get('regime') not in (None, 'unknown')}),
                avg_hold_min=round(sum(r['hold_min'] for r in rows) / len(rows), 1),
                avg_age_min=round(sum(ages) / len(ages), 1) if ages else None)


def breakdown(rows, key):
    groups = {}
    for r in rows:
        groups.setdefault(r.get(key) or 'unknown', []).append(r)
    return {k: metrics(v) for k, v in sorted(groups.items())}


def validation(m, minimum, c=CRITERIA, baseline='n/a'):
    pf = m.get('profit_factor')
    checks = dict(sample=m.get('n', 0) >= minimum, span=m.get('span_days', 0) >= c['min_days'],
                  regimes=len(m.get('regimes') or []) >= c['min_regimes'], expectancy=(m.get('expectancy') or 0) > 0,
                  profit_factor=(pf >= c['min_pf']) if pf is not None else (m.get('n', 0) > 0 and m.get('losses') == 0 and m.get('wins', 0) > 0), drawdown=m.get('n', 0) > 0 and m['max_drawdown'] <= c['max_dd'],
                  baseline=baseline)
    ok = all(v is True for k, v in checks.items() if k != 'baseline') and baseline in ('n/a', True)
    return dict(checks=checks, meets=ok, progress=f"{m.get('n', 0)}/{minimum}",
                status='meets criteria: for the owner to review' if ok else 'not yet')


def funnel(events):
    """Per strategy: qualified setups, merged, failed eligibility, risk-gated, filled, shadow-only."""
    st = {e['id']: e for e in events if e.get('type') == 'setup' and e.get('status') == 'qualified'}
    out = {}
    for s in st.values():
        f = out.setdefault(s.get('strategy') or 'unknown', dict(qualified=0, merged=0, not_eligible=0, risk_gate=0, filled=0, shadow_only=0))
        f['qualified'] += 1
        f['shadow_only'] += s.get('execution') == 'shadow'
    seen = set()
    for e in events:
        s = st.get(e.get('setup_id'))
        if not s:
            continue
        k = (e.get('type'), e['setup_id'])
        if k in seen:
            continue
        f = out[s.get('strategy') or 'unknown']
        if e['type'] == 'merged':
            f['merged'] += 1
        elif e['type'] == 'eligibility' and not e.get('ok'):
            f['not_eligible'] += 1
        elif e['type'] == 'no_trade':
            f['risk_gate'] += 1
        elif e['type'] == 'paper_fill':
            f['filled'] += 1
        else:
            continue
        seen.add(k)
    return out


def blockers(events, strategies_cfg=None):
    """Why each strategy is not trading: first reason of every rejection, risk gate, guard block,
    broker error or rejection, plus strategies that are shadow-only or switched off."""
    st = {e['id']: e for e in events if e.get('type') == 'setup'}
    fills = {f['position_id']: f for f in events if f.get('type') == 'paper_fill'}
    out = {}

    def add(strategy, why):
        c = out.setdefault(strategy or 'unknown', {})
        why = re.sub(r'\d+(\.\d+)?', 'N', why or 'unknown')[:80]  # group '31 min old' with '45 min old'
        c[why] = c.get(why, 0) + 1
    for e in events:
        t = e.get('type')
        if t == 'eligibility' and not e.get('ok'):
            add((st.get(e.get('setup_id')) or {}).get('strategy'), (e.get('reasons') or ['not eligible'])[0])
        elif t == 'no_trade':
            add((st.get(e.get('setup_id')) or {}).get('strategy'), 'risk gate: ' + (e.get('reasons') or ['?'])[0])
        elif t == 'broker_order' and e.get('status') in ('blocked', 'error'):
            add((fills.get(e.get('position_id')) or {}).get('strategy'), f"broker {e['status']}: " + (e.get('reasons') or ['?'])[0])
        elif t == 'broker_update' and e.get('broker_status') in ('rejected', 'canceled', 'expired'):
            add((fills.get(e.get('position_id')) or {}).get('strategy'), f"Alpaca {e['broker_status']}")
    for name, sc in ((strategies_cfg or {}).get('strategies') or {}).items():
        if not sc.get('enabled'):
            add(name, 'strategy switched off in config')
        elif sc.get('execution') == 'shadow':
            add(name, 'shadow-only in config')
    for x in events:
        if x.get('type') == 'swing_order' and x.get('status') in ('missed', 'skipped', 'blocked', 'error'):
            add(f"swing stock {x.get('strategy')}", f"{x['status']}: " + (x.get('reasons') or ['?'])[0])
    for k in ('vol_squeeze', 'leaps_watch'):
        if any(e.get('type') == 'swing_setup' and e.get('strategy') == k for e in events):
            add(k, 'not traded: no direction' if k == 'vol_squeeze' else 'not traded: watch list without a stop rule')
    return out


def _swing_stock(events):
    """Swing signals traded as Alpaca paper shares: their own record set, from Alpaca fill prices."""
    from itl.broker import swing_stock
    r = swing_stock.rows(events)
    by = {}
    for x in r:
        a = by.setdefault(x['strategy'], dict(n=0, wins=0, pnl=0.0))
        a['n'] += 1
        a['wins'] += x['pnl'] > 0
        a['pnl'] = round(a['pnl'] + x['pnl'], 2)
    orders = {}
    for o in events:
        if o.get('type') == 'swing_order':
            orders[o.get('status')] = orders.get(o.get('status'), 0) + 1
    return dict(closed=by, open=len(swing_stock.open_positions(events)), orders_by_status=orders)


def missed(shadow):
    """Shadow trades that were not executed, grouped by the first reason."""
    out = {}
    for r in shadow:
        if r['executed']:
            continue
        why = (r['not_executed'] or ['unknown'])[0]
        why = why.split(':')[0][:60]
        a = out.setdefault(why, dict(n=0, wins=0, pnl=0.0))
        a['n'] += 1
        a['wins'] += r['pnl'] > 0
        a['pnl'] = round(a['pnl'] + r['pnl'], 2)
    return out


def unpause_ready(events, paper, shadow, paused, c=CRITERIA):
    out = {}
    for strat in paused:
        last = max((r['exit_ts'] for r in paper if r['strategy'] == strat), default=0)
        since = [r for r in shadow if r['strategy'] == strat and r['entry_ts'] > last]
        m = metrics(since)
        out[strat] = dict(shadow_since_pause=m.get('n', 0), expectancy=m.get('expectancy'),
                          ready_for_review=m.get('n', 0) >= c['unpause_min'] and (m.get('expectancy') or 0) > 0)
    return out


def report(events, profile='paper_research', strategies_cfg=None):
    from itl.paper import scorecard
    if strategies_cfg is None:
        try:
            import json
            strategies_cfg = json.load(open('config/strategies.json'))
        except Exception:
            strategies_cfg = {}
    paper, shadow = paper_rows(events, profile), shadow_rows(events)
    strategies = sorted({r['strategy'] for r in paper + shadow} | set(funnel(events)))
    by = {}
    for s in strategies:
        pm = metrics([r for r in paper if r['strategy'] == s])
        sm = metrics([r for r in shadow if r['strategy'] == s])
        by[s] = dict(paper=pm, shadow=sm, paper_validation=validation(pm, CRITERIA['paper_min']),
                     shadow_validation=validation(sm, CRITERIA['shadow_min']))
    return dict(
        note='paper = actual simulated paper trades mirrored to Alpaca; shadow = HYPOTHETICAL option-priced; never summed. '
             'Meeting criteria flags a strategy for the owner\'s review; it never promotes anything.',
        criteria=CRITERIA,
        portfolio=dict(paper=metrics(paper), shadow=metrics(shadow)),
        strategies=by,
        paper_by=dict(ticker=breakdown(paper, 'ticker'), window=breakdown(paper, 'window'), regime=breakdown(paper, 'regime'),
                      vix=breakdown(paper, 'vix')),
        shadow_by=dict(window=breakdown(shadow, 'window'), regime=breakdown(shadow, 'regime'), vix=breakdown(shadow, 'vix')),
        swing_stock=_swing_stock(events),
        funnel=funnel(events), missed=missed(shadow), blockers=blockers(events, strategies_cfg),
        unpause=unpause_ready(events, paper, shadow, scorecard.paused(events, profile)))


def line(rep):
    """One scorecard line: who is closest to the validation bar."""
    best = []
    for s, v in rep['strategies'].items():
        for kind in ('paper', 'shadow'):
            val = v[f'{kind}_validation']
            if val['meets']:
                return f"Validation: {s} ({kind}) meets the criteria. For your review; nothing changes until you decide."
            n = v[kind].get('n', 0)
            if n:
                best.append((n / (CRITERIA[f'{kind}_min']), f"{s} {kind} {val['progress']}"))
    if not best:
        return 'Validation: no closed paper or option-priced shadow trades yet.'
    best.sort(reverse=True)
    return 'Validation: none meet the criteria yet. Closest: ' + ', '.join(b for _, b in best[:3]) + '.'


def markdown(rep):
    def row(name, m):
        if not m.get('n'):
            return f'| {name} | 0 | | | | | |'
        pf = m['profit_factor'] if m['profit_factor'] is not None else ('no losses' if m['wins'] else '-')
        return (f"| {name} | {m['n']} | {m['win_rate']:.0%} | ${m['total']:+,.2f} | ${m['expectancy']:+,.2f} | {pf} | "
                f"${m['max_drawdown']:,.2f} |")
    hdr = '| | Trades | Win rate | P&L | Expectancy | Profit factor | Max drawdown |\n|---|---|---|---|---|---|---|'
    out = ['# Performance and validation', '', rep['note'], '', '## Portfolio', hdr,
           row('Paper (actual)', rep['portfolio']['paper']), row('Shadow (hypothetical)', rep['portfolio']['shadow']),
           '', '## By strategy', hdr]
    for s, v in rep['strategies'].items():
        out.append(row(f'{s} paper', v['paper']))
        out.append(row(f'{s} shadow', v['shadow']))
    out += ['', '## Validation status', '| Strategy | Paper | Shadow |', '|---|---|---|']
    for s, v in rep['strategies'].items():
        out.append(f"| {s} | {v['paper_validation']['progress']} {v['paper_validation']['status']} | "
                   f"{v['shadow_validation']['progress']} {v['shadow_validation']['status']} |")
    out += ['', '## Morning vs afternoon (paper)', hdr] + [row(k, m) for k, m in rep['paper_by']['window'].items()]
    out += ['', '## By market regime (paper, SPY daily trend)', hdr] + [row(k, m) for k, m in rep['paper_by']['regime'].items()]
    out += ['', '## Setup funnel', '| Strategy | Qualified | Merged | Not eligible | Risk gate | Filled | Shadow-only |',
            '|---|---|---|---|---|---|---|']
    out += [f"| {s} | {f['qualified']} | {f['merged']} | {f['not_eligible']} | {f['risk_gate']} | {f['filled']} | {f['shadow_only']} |"
            for s, f in sorted(rep['funnel'].items())]
    ss = rep.get('swing_stock') or {}
    if ss.get('closed') or ss.get('orders_by_status'):
        out += ['', '## Swing signals as paper stock positions (Alpaca fills)', '| Strategy | Closed | Wins | P&L |', '|---|---|---|---|']
        out += [f"| {k} | {a['n']} | {a['wins']} | ${a['pnl']:+,.2f} |" for k, a in sorted(ss['closed'].items())]
        out += [f"Open: {ss['open']}. Orders by status: " + ', '.join(f'{k} {v}' for k, v in sorted(ss['orders_by_status'].items()))]
    if rep.get('blockers'):
        out += ['', '## Why strategies are not trading (count of each first reason)', '| Strategy | Reason | Count |', '|---|---|---|']
        for k, c in sorted(rep['blockers'].items()):
            out += [f'| {k} | {w} | {n} |' for w, n in sorted(c.items(), key=lambda kv: -kv[1])[:6]]
    if rep['missed']:
        out += ['', '## Missed opportunities (shadow, not executed)', '| First reason | Trades | Wins | P&L |', '|---|---|---|---|']
        out += [f"| {k} | {a['n']} | {a['wins']} | ${a['pnl']:+,.2f} |" for k, a in sorted(rep['missed'].items())]
    if rep['unpause']:
        out += ['', '## Paused strategies', '| Strategy | Shadow trades since pause | Expectancy | Ready for review |', '|---|---|---|---|']
        out += [f"| {k} | {u['shadow_since_pause']} | {u['expectancy']} | {u['ready_for_review']} |" for k, u in rep['unpause'].items()]
    return '\n'.join(out) + '\n'
