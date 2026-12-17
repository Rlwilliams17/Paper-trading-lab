"""Context and confirmation layer (V1 milestone 2, 2026-12-15).

Tags that describe the conditions around a setup at its decision time. They never change
whether a setup qualifies (baseline entry rules stay as they are); they are recorded so results
can later be split by condition (M7), and the confluence count feeds the order priority.
Every threshold here is OUR hypothesis, not an instructor rule, and is in config/context.json.
Causal: only bars completed at the decision time and daily bars before the session are used.
"""
from itl.bars import is_rth
from itl.ta import indicators as ind

DEFAULTS = dict(rvol_high=1.5, rvol_lookback_sessions=10, rsi_len=14, roc_bars=12, fib_tolerance_pct=0.25,
                fib_lookback_days=20, hourly_rvol_min=2.0, vix_elevated=20.0, vix_high=30.0)


def _agg(bars, n):
    """Group consecutive RTH 5m bars into n-bar candles (n=3 -> 15m, n=12 -> 60m), session-aligned; complete groups only."""
    out, by_day = [], {}
    for b in bars:
        by_day.setdefault(b.et.date(), []).append(b)
    for d in sorted(by_day):
        bs = by_day[d]
        for i in range(0, len(bs) - n + 1, n):
            g = bs[i:i + n]
            out.append(dict(ts=g[0].ts, end=g[-1].end, o=g[0].o, h=max(x.h for x in g), l=min(x.l for x in g), c=g[-1].c,
                            v=sum(x.v for x in g)))
    return out


def rvol(rth, bar, lookback=10):
    """Volume of the decision bar vs the average of the same time slot in prior sessions."""
    slot = (bar.et.hour, bar.et.minute)
    prior = [b.v for b in rth if b.et.date() < bar.et.date() and (b.et.hour, b.et.minute) == slot][-lookback:]
    if len(prior) < 2 or not sum(prior):
        return None, len(prior)
    return round(bar.v / (sum(prior) / len(prior)), 2), len(prior)


def _lean(closes, fast=8, slow=21):
    if len(closes) < slow:
        return None
    f, s = ind.ema(closes, fast)[-1], ind.ema(closes, slow)[-1]
    return 'up' if f > s and closes[-1] > s else 'down' if f < s and closes[-1] < s else 'mixed'


def daily_lean(daily_before):
    closes = [b.c for b in daily_before]
    if len(closes) < 50:
        return _lean(closes)
    s20, s50 = ind.sma(closes, 20)[-1], ind.sma(closes, 50)[-1]
    c = closes[-1]
    return 'up' if c > s20 > s50 else 'down' if c < s20 < s50 else 'mixed'


def fib_levels(daily_before, lookback=20):
    """Retracements of the range of the last `lookback` completed daily bars (our hypothesis)."""
    w = daily_before[-lookback:]
    if len(w) < 5:
        return {}
    hi, lo = max(b.h for b in w), min(b.l for b in w)
    if hi <= lo:
        return {}
    up = max(range(len(w)), key=lambda i: w[i].h) > min(range(len(w)), key=lambda i: w[i].l)  # high came after the low
    rng = hi - lo
    return {r: (hi - rng * r if up else lo + rng * r) for r in (0.382, 0.5, 0.618)}


def market(spy_daily, rsp_daily=None, vix_daily=None, d=None, cfg=None):
    """Market regime for session d from daily bars completed before it."""
    c = dict(DEFAULTS, **(cfg or {}))
    before = lambda xs: [b for b in (xs or []) if d is None or b.et.date() < d]
    spy = before(spy_daily)
    out = dict(spy_trend=daily_lean(spy) if spy else None)
    vix = before(vix_daily)
    if vix:
        v = vix[-1].c
        out['vix'] = round(v, 2)
        out['vix_state'] = 'high' if v >= c['vix_high'] else 'elevated' if v >= c['vix_elevated'] else 'calm'
        if len(vix) >= 6:
            out['vix_5d_change'] = round(v - vix[-6].c, 2)
    rsp = before(rsp_daily)
    if rsp and spy and len(rsp) >= 21 and len(spy) >= 21:
        spy_c = {b.et.date(): b.c for b in spy}
        ratio = [r.c / spy_c[r.et.date()] for r in rsp if r.et.date() in spy_c]
        if len(ratio) >= 21:
            out['breadth'] = 'broad' if ratio[-1] > sum(ratio[-21:-1]) / 20 else 'narrow'
    return out


def tags(setup, bars, daily, mkt=None, cfg=None):
    """Context for one setup. bars: 5m bars (all fetched); daily: daily bars. Returns dict incl. confluence."""
    c = dict(DEFAULTS, **(cfg or {}))
    dt = setup['decided_at']
    long_ = setup['direction'] == 'long'
    d = None
    rth = [b for b in bars if is_rth(b) and b.end <= dt]
    out = {}
    if rth:
        bar = rth[-1]
        d = bar.et.date()
        rv, n = rvol([b for b in bars if is_rth(b)], bar, c['rvol_lookback_sessions'])
        out['rvol'] = rv
        out['rvol_sessions'] = n
        closes = [b.c for b in rth]
        r = ind.rsi(closes, c['rsi_len'])[-1]
        out['rsi'] = r and round(r, 1)
        if len(closes) > c['roc_bars']:
            out['roc_pct'] = round((closes[-1] / closes[-1 - c['roc_bars']] - 1) * 100, 2)
        m15, h1 = _agg(rth, 3), _agg(rth, 12)
        out['trend_15m'] = _lean([x['c'] for x in m15])
        out['trend_1h'] = _lean([x['c'] for x in h1])
        if len(h1) >= 3:
            last, prior = h1[-1], h1[:-1][-c['rvol_lookback_sessions'] * 6:]
            hv = last['v'] / (sum(x['v'] for x in prior) / len(prior)) if prior and sum(x['v'] for x in prior) else None
            beyond = last['c'] > h1[-2]['h'] if long_ else last['c'] < h1[-2]['l']
            out['hourly_momentum'] = bool(hv and hv >= c['hourly_rvol_min'] and beyond)
    daily_before = [b for b in (daily or []) if d is None or b.et.date() < d]
    out['trend_daily'] = daily_lean(daily_before) if daily_before else None
    fibs = fib_levels(daily_before, c['fib_lookback_days'])
    e = setup.get('entry_ref')
    near = [f'{int(r * 1000) / 10:g}' for r, p in fibs.items() if e and abs(e - p) / e * 100 <= c['fib_tolerance_pct']]
    out['fib_near'] = near[0] if near else None
    if mkt:
        out.update({k: v for k, v in mkt.items()})
    want = 'up' if long_ else 'down'
    frames = [out.get(k) for k in ('trend_daily', 'trend_1h', 'trend_15m')]
    out['frames_aligned'] = sum(f == want for f in frames)
    checks = dict(
        rvol=(out.get('rvol') or 0) >= c['rvol_high'],
        momentum=out.get('rsi') is not None and (out['rsi'] > 50 if long_ else out['rsi'] < 50),
        trend=out['frames_aligned'] >= 2,
        market=out.get('spy_trend') == want,
        fib=bool(out.get('fib_near')),
        hourly=bool(out.get('hourly_momentum')),
        strat=any(str(t).startswith('strat:') for t in setup.get('tags') or []),
        orb=('orb_aligned' in (setup.get('tags') or [])),
    )
    out['supports'] = sorted(k for k, v in checks.items() if v)
    out['confluence'] = len(out['supports'])
    out['note'] = 'context tags only (our hypotheses); they do not change whether a setup qualifies'
    return out
