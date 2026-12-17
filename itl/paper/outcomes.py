"""Underlying-price outcome of a setup, in R multiples (stock proxy, NOT option P&L).

Conventions (experimental, all configurable, compared as variants):
  stop_mode 'touch': stop hit if a later bar trades through the stop reference
  stop_mode 'close': stop hit only on a bar close beyond it
  same-bar stop and target: assume the stop came first (conservative)
  session end: exit at the last completed bar close
"""


def evaluate(setup, later_bars, stop_mode='touch'):
    e, s = setup['entry_ref'], setup['stop_ref']
    t = setup['target']['price'] if setup.get('target') else None
    long_ = setup['direction'] == 'long'
    risk = abs(e - s)
    if risk <= 0:
        return dict(result='invalid', r=None)
    mfe = mae = 0.0
    for b in later_bars:
        if b.ts < setup['decided_at']:
            continue
        fav = (b.h - e) if long_ else (e - b.l)
        adv = (e - b.l) if long_ else (b.h - e)
        mfe, mae = max(mfe, fav / risk), max(mae, adv / risk)
        if stop_mode == 'touch':
            stopped = b.l <= s if long_ else b.h >= s
        else:
            stopped = b.c <= s if long_ else b.c >= s
        hit = t is not None and (b.h >= t if long_ else b.l <= t)
        if stopped:
            return dict(result='stop', exit_price=s if stop_mode == 'touch' else b.c,
                        r=-1.0 if stop_mode == 'touch' else round(((b.c - e) if long_ else (e - b.c)) / risk, 2),
                        exit_ts=b.end, mfe_r=round(mfe, 2), mae_r=round(mae, 2), same_bar_target=hit)
        if hit:
            return dict(result='target', exit_price=t, r=round(abs(t - e) / risk, 2), exit_ts=b.end, mfe_r=round(mfe, 2), mae_r=round(mae, 2))
    if not later_bars:
        return dict(result='pending', r=None)
    last = later_bars[-1]
    r = ((last.c - e) if long_ else (e - last.c)) / risk
    return dict(result='session_end', exit_price=last.c, r=round(r, 2), exit_ts=last.end, mfe_r=round(mfe, 2), mae_r=round(mae, 2))


def summarize(outcomes):
    """Honest summary: counts include every evaluated setup; no win rate without a sample."""
    done = [o for o in outcomes if o.get('r') is not None and o.get('result') != 'open']
    n = len(done)
    if not n:
        return dict(n=0, note='no completed outcomes yet')
    wins = [o for o in done if o['r'] > 0]
    total = sum(o['r'] for o in done)
    return dict(n=n, wins=len(wins), win_rate=round(len(wins) / n, 3), expectancy_r=round(total / n, 3),
                total_r=round(total, 2), note='underlying R only; option results need real quotes' +
                ('' if n >= 30 else f'; sample of {n} is too small to judge'))
