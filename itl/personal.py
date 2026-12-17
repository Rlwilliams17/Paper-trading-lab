"""Personal fit, channel-teaching match and rotation for the opportunity list.

- playbook(r): which Strategy Playbook setups (the channel's teachings) a pick lines up with.
  Teachings are labeled hypotheses; matching them is not evidence they work.
- fit(r, profile): does the pick fit the owner's time, budget and limits. "TBD" values never filter.
- rotation(prev, new): what changed versus the previous list, and why.
- live_status(pick, bars, d): intraday trigger / invalidation from completed 5m bars.
"""
import json
from datetime import time as dtime

from itl.bars import is_rth

PLAYBOOK = {
    'orb': dict(name='15-minute ORB', record=None, window=('09:45', '15:00'),
                needs='be watching around 9:45 to 10:30 ET when the opening range completes'),
    'x2': dict(name='X2 breakout', record=None, window=('09:45', '15:00'),
               needs='a first attempt at the prior-day level, a base, then a break; can happen any time before 3 PM'),
    'strat': dict(name='The Strat', record=None, window=('09:30', '16:00'),
                  needs='a price alert at the daily trigger; can be set before work'),
}


def load_profile(path='config/trader_profile.json'):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def tbd(x):
    return x is None or (isinstance(x, str) and x.strip().upper().startswith('TBD'))


def playbook(r, pdh=None, pdl=None):
    """Return (matches, points). Points reward lining up with the channel's setups."""
    out, pts = [], 0
    tr = r.get('trigger') or {}
    if tr.get('kind') == 'daily Strat':
        pat = tr.get('pattern', '')
        prov = 'instructor example' if ('3-1-2U' in pat or '3-2-2U' in pat) and 'mirror' not in pat else \
            'inferred mirror' if 'mirror' in pat else 'research variant'
        out.append(dict(key='strat', name=PLAYBOOK['strat']['name'], record=PLAYBOOK['strat']['record'],
                        detail=f'{pat} ({prov})'))
        pts += 10 if prov == 'instructor example' else 5
    lvl = tr.get('level')
    at_pd = lvl is not None and any(x is not None and abs(lvl - round(x, 2)) < 0.011 for x in (pdh, pdl))
    if tr.get('kind') == 'prior day level' or at_pd:
        side = 'high' if tr.get('direction') == 'long' else 'low'
        out.append(dict(key='x2', name=PLAYBOOK['x2']['name'], record=PLAYBOOK['x2']['record'],
                        detail=f'prior-day {side} {lvl} is the X2 reference level'))
        pts += 10
    if tr:
        out.append(dict(key='orb', name=PLAYBOOK['orb']['name'], record=PLAYBOOK['orb']['record'],
                        detail='scanned at the open once the 15-minute range is set'))
    return out, pts


def _mins(s):
    h, m = s.split(':')
    return int(h) * 60 + int(m)


def fit(r, profile):
    """Return dict(level, notes). level: good, partial, poor or unknown."""
    if not profile:
        return dict(level='unknown', notes=['no personal profile file'])
    notes, bad, unknown = [], 0, 0
    wins = (profile.get('time') or {}).get('trading_windows_et')
    keys = [m['key'] for m in r.get('playbook', [])]
    if tbd(wins) or not wins:
        unknown += 1
        notes.append('time fit not checked: set your trading windows')
    else:
        ok = []
        for k in keys:
            a, b = (_mins(x) for x in PLAYBOOK[k]['window'])
            if any(_mins(w['start']) < b and _mins(w['end']) > a for w in wins):
                ok.append(PLAYBOOK[k]['name'])
        if ok:
            notes.append('fits your time: ' + ', '.join(ok))
        else:
            bad += 1
            notes.append('no matching setup fits your trading windows')
    e = r.get('earnings')
    if e and e.get('kind') in ('today', 'tomorrow', 'ahead'):
        notes.append('earnings inside a short hold: you said avoid holding options through earnings')
        if e.get('kind') != 'ahead':
            bad += 1
    o = r.get('options') or {}
    if o.get('fits'):
        if not any(o['fits'].values()):
            bad += 1
            notes.append('cheapest liquid contract is over your per-trade cap')
        else:
            notes.append('a contract fits: ' + ', '.join(k for k, v in o['fits'].items() if v))
    else:
        unknown += 1
        notes.append('budget fit unknown: option prices unavailable')
    lim = profile.get('limits') or {}
    if tbd(lim.get('max_loss_per_trade_usd')):
        notes.append('set a max loss per trade to size stops')
    level = 'poor' if bad else 'unknown' if unknown >= 2 else 'partial' if unknown else 'good'
    return dict(level=level, notes=notes)


def rotation(prev, new):
    if not prev:
        return []
    pa = [r['ticker'] for r in prev.get('active', [])]
    pl = [r['ticker'] for r in prev.get('lookout', [])]
    na = {r['ticker']: r for r in new['active']}
    nl = {r['ticker']: r for r in new['lookout']}
    out = []
    for t, r in na.items():
        if t in pa:
            out.append(dict(ticker=t, change='held', why='still has a live trigger'))
        elif t in pl:
            out.append(dict(ticker=t, change='promoted', why='timing arrived: ' + ((r.get('trigger') or {}).get('pattern') or 'trigger')))
        else:
            out.append(dict(ticker=t, change='new', why='entered on score ' + str(r['total'])))
    for t in pa:
        if t not in na:
            why = nl[t]['watch_for'] if t in nl else 'setup or timing expired; no longer ranks'
            out.append(dict(ticker=t, change='dropped' if t not in nl else 'moved to lookout', why=why))
    for t in nl:
        if t not in pa and t not in pl:
            out.append(dict(ticker=t, change='new on lookout', why=nl[t].get('watch_for') or ''))
    return out


def live_status(pick, bars, d):
    """Walk completed RTH 5m bars of session d: triggered, invalidated, or waiting."""
    tr = pick.get('trigger') or {}
    lvl, inv, side = tr.get('level'), tr.get('invalidation'), tr.get('direction')
    if lvl is None or side not in ('long', 'short'):
        return None
    for b in bars:
        if b.et.date() != d or not is_rth(b):
            continue
        hit = b.h > lvl if side == 'long' else b.l < lvl
        broke = inv is not None and (b.l < inv if side == 'long' else b.h > inv)
        t = b.et.strftime('%-I:%M %p')
        if hit and broke:
            return dict(state='unclear', at=t, note=f'trigger and invalidation in the same 5m bar at {t}')
        if hit:
            return dict(state='triggered', at=t, note=f'traded through {lvl} at {t} ET')
        if broke:
            return dict(state='invalidated', at=t, note=f'broke {inv} before triggering ({t} ET); setup expired for today')
    return dict(state='waiting', at=None, note='not triggered yet')
