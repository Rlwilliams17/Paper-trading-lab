"""Glanceable morning digest for Slack: market tone, top 3 picks with levels, the rest in one line.

Built from state/opportunities.json (the ranked Top 7 + lookout) and the SPY premarket brief.
Research candidates, not advice. No emojis, no hype.
"""
from datetime import date

SHORT_PATTERN = {
    'inside day, watch both extremes': 'inside day',
    'break of prior day high': 'prior-day high break',
    'break of prior day low': 'prior-day low break',
}


def _px(v):
    return f'{v:,.2f}' if isinstance(v, (int, float)) else '?'


def _why(pick):
    t = pick.get('trigger') or {}
    pat = t.get('pattern') or ''
    bits = [SHORT_PATTERN.get(pat, pat.replace(' (mirror)', '').replace('potential', 'setup').strip())]
    timing = ' '.join(pick.get('reasons_timing') or [])
    if 'squeeze' in timing:
        bits.append('squeeze')
    if pick.get('insiders'):
        bits.append(pick['insiders'].split(':')[0])
    e = pick.get('earnings') or {}
    if e.get('date'):
        bits.append(f"earnings {date.fromisoformat(e['date']):%a}")
    return ', '.join(b for b in bits if b)


def _tone(spy):
    if not spy:
        return None, 'Market: SPY read unavailable.'
    lean = (spy.get('trend') or {}).get('lean')
    reg = spy.get('regime') or {}
    dd = reg.get('drawdown_pct')
    word = {'up': 'uptrend', 'down': 'downtrend'}.get(lean, 'mixed trend')
    parts = [f'SPY {word}']
    if isinstance(dd, (int, float)) and dd <= -2:
        parts.append(f'{abs(dd):.1f}% off its high')
    lv = {s['direction']: s.get('trigger_level') for s in spy.get('scenarios') or []}
    line = 'Market: ' + ', '.join(parts) + '.'
    if lv.get('bullish') and lv.get('bearish'):
        line += f" Bulls above {_px(lv['bullish'])}, bears below {_px(lv['bearish'])}."
    return lean, line


def _calendar(opps):
    ec = opps.get('econ') or {}
    out = []
    for e in ec.get('today') or []:
        out.append(f"Heads up: {e['name']} at {e['time']} ET today, {e['effect']}.")
    nxt = ec.get('upcoming') or []
    if nxt:
        d, e = nxt[0]
        out.append(f"Next big release: {e['name']} {date.fromisoformat(d):%a %b %-d}.")
    return out


def build(opps, spy=None, top_n=3):
    if not opps or not opps.get('active'):
        return 'No ranked picks today. The paper engine still scans ORB and X2 from 9:45.'
    lean, tone = _tone(spy)
    try:
        day = f"{date.fromisoformat(opps['session']):%a %b %-d}"
    except (KeyError, ValueError):
        day = 'Today'
    picks = sorted(opps['active'], key=lambda r: -(r.get('total') or 0))
    lines = [f'{day} game plan (research picks, not advice)', tone]
    lines += _calendar(opps)
    mood = (opps.get('macro') or {}).get('notes')
    if mood:
        lines.append('Mood: ' + ', '.join(mood[:2]) + '.')
    lines += ['', f'Top {min(top_n, len(picks))}']
    for i, p in enumerate(picks[:top_n], 1):
        t = p.get('trigger') or {}
        d = t.get('direction') or p.get('bias')
        word = 'over' if d == 'long' else 'under'
        tgt = f" | target {_px(t['target'])}" if t.get('target') else ''
        against = ' (against market trend)' if (lean == 'down' and d == 'long') or (lean == 'up' and d == 'short') else ''
        lines.append(f"{i}. {p['ticker']} {d} {word} {_px(t.get('level'))} | stop {_px(t.get('invalidation'))}{tgt} | {_why(p)}{against}")
    heads = [f"{p['ticker']}: {p['news'][:90]}" for p in picks[:top_n] if p.get('news')]
    if heads:
        lines.append('News: ' + ' | '.join(heads[:2]))
    rest = picks[top_n:] + list(opps.get('lookout') or [])
    tags = []
    for p in rest:
        t = p.get('trigger') or {}
        if not t.get('level'):
            continue
        arrow = 'up' if (t.get('direction') or p.get('bias')) == 'long' else 'down'
        e = ' earnings soon' if (p.get('earnings') or {}).get('date') else ''
        tags.append(f"{p['ticker']} {arrow} {_px(t['level'])}{e}")
    if tags:
        lines.append('Also watching: ' + '; '.join(tags[:6]))
    lines.append('Paper engine trades qualifying setups 9:45 AM-3 PM ET; you get a ping on each entry and exit.')
    return '\n'.join(lines)


def spy_brief(events, session):
    b = [e for e in events if e.get('type') == 'briefing' and e.get('ticker') == 'SPY' and e.get('session') == session]
    return b[-1] if b else None
