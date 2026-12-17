"""Shared scanner plumbing. Scanners replay a session bar by bar and may only look at
bars that are complete at the decision time. Every candidate is an event, including
rejected ones, so results always have honest denominators.
"""
import hashlib
import json

from itl.ta import levels as lv


def params_id(params):
    return hashlib.sha1(json.dumps(params, sort_keys=True).encode()).hexdigest()[:8]


def setup_event(strategy, variant, ticker, direction, bar, entry, stop, target, params, reasons,
                tags=(), min_r=None, cutoff_ok=True, extra=None):
    """Build a setup event. status is 'qualified' or 'rejected' with explicit reasons."""
    risk = abs(entry - stop)
    reward = abs(target['price'] - entry) if target else None
    r = round(reward / risk, 2) if (reward is not None and risk > 0) else None
    rejects = []
    if risk <= 0:
        rejects.append('zero risk distance')
    if target is None:
        rejects.append('no known target in trade direction')
    elif min_r is not None and (r is None or r < min_r):
        rejects.append(f'target room {r}R below {min_r}R')
    if not cutoff_ok:
        rejects.append('after entry cutoff time')
    ev = dict(type='setup', strategy=strategy, variant=variant, ticker=ticker, direction=direction,
              decided_at=bar.end, bar_ts=bar.ts, entry_ref=round(entry, 4), stop_ref=round(stop, 4),
              target=target, r_multiple=r, status='rejected' if rejects else 'qualified',
              reasons=list(reasons), rejections=rejects, tags=sorted(set(tags)),
              params_id=params_id(params), evidence='research only, not a validated edge')
    if extra:
        ev.update(extra)
    return ev


def targets_for(levels, entry, direction, now_ts):
    return lv.nearest_target(levels, entry, direction, now_ts)


def cutoff_ok(bar, hhmm):
    if not hhmm:
        return True
    h, m = map(int, hhmm.split(':'))
    t = bar.et
    return (t.hour, t.minute) < (h, m)
