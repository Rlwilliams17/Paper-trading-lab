"""Channel watchlist checker. Source observations only: never a setup, never paper-traded.

break  (long):  first completed RTH 5m bar that CLOSES above the level on volume above the prior bar
               (the class's confirmation rule). A close above on lower volume is noted as unconfirmed.
reject (short): a bar trades up to the level (high within tolerance) and closes back below it.
               A confirmed close above the level first marks the rejection idea as failed.
"""
import json

from itl.bars import is_rth

TOL_PCT = 0.05


def load(session, path='config/source_levels.json'):
    try:
        blk = json.load(open(path))['sessions'].get(session) or {}
    except (OSError, ValueError, KeyError):
        return [], None
    return blk.get('watch') or [], blk.get('watch_source')


def check(item, bars, d):
    rth = [b for b in bars if b.et.date() == d and is_rth(b)]
    lvl, tol = item['level'], item['level'] * TOL_PCT / 100
    unconfirmed = None
    for i, b in enumerate(rth):
        t = b.et.strftime('%-I:%M %p')
        prev_v = rth[i - 1].v if i else None
        vol_up = prev_v is not None and b.v > prev_v
        if item['kind'] == 'break':
            if b.c > lvl and vol_up:
                return dict(state='confirmed', at=t, price=round(b.c, 2),
                            note=f'5m close {b.c:.2f} above {lvl} on rising volume at {t} ET')
            if b.c > lvl and not unconfirmed:
                unconfirmed = f'closed above {lvl} at {t} ET without rising volume (not confirmed)'
        else:
            if b.c > lvl + tol and vol_up:
                return dict(state='failed', at=t, price=round(b.c, 2),
                            note=f'closed above {lvl} on rising volume at {t} ET: rejection idea failed')
            if b.h >= lvl - tol and b.c < lvl:
                return dict(state='rejected', at=t, price=round(b.c, 2),
                            note=f'tagged {lvl} (high {b.h:.2f}) and closed back below at {t} ET')
    last = rth[-1].c if rth else None
    if not rth:
        pre = [b for b in bars if b.et.date() == d]
        if pre:
            x = pre[-1].c
            return dict(state='waiting', at=None, price=round(x, 2),
                        note=f'premarket last {x:.2f} ({abs(lvl - x) / x * 100:.2f}% {"below" if lvl > x else "above"} {lvl}); waiting for the open')
        return dict(state='waiting', at=None, price=None, note='no bars for today yet')
    dist = (lvl - last) / last * 100
    return dict(state='waiting', at=None, price=round(last, 2),
                note=(unconfirmed + '; ' if unconfirmed else '') + f'last {last:.2f}, {abs(dist):.2f}% {"below" if dist > 0 else "above"} {lvl}')
