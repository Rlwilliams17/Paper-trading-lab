"""V1 M5: swing layer on daily bars. SHADOW ONLY: never sent to Alpaca, never a paper position.

Multi-day option holds would break the no-overnight-options rule, so these are measured on the
underlying (R multiples, or % moves for non-directional ideas) until the owner decides otherwise.
Every rule below is our own measurable reading of a class idea; thresholds live in config/swing.json.

Signals (decision at a completed daily close, using only bars up to that close):
  daily_bos         close through the last confirmed daily swing high after a higher low (mirror for shorts);
                    stop = last confirmed swing low; target = 2R; time exit after max_hold days
  bull_div_support  lower low in price with a higher RSI low, at a prior support level, triggered by a
                    close above the prior day's high; stop = the divergence low
  hedge_watch       index ETFs only: daily trend turns down (close < 20 < 50 SMA). Hypothetical bearish
                    hedge (put) measured as an underlying short; stop = 10-day high
  vol_squeeze       Bollinger bandwidth at its lowest in 120 days: strangle/straddle candidate.
                    No direction; outcome = largest close-to-extreme move over the next 5 days in ATRs and %.
                    Without historical implied volatility this cannot say whether a straddle would have paid.
  leaps_watch       uptrend (close > 200 SMA, 50 > 200) pulling back to the 50 SMA and closing above it.
                    Watch list only; outcome = % return after 20 and 60 trading days.
Replay: signals older than the first run are labelled mode='replay' (research); only mode='forward'
signals count toward validation.
Conservative fills: a gap through the stop exits at the open; stop wins a bar that also hits target.
"""
from itl.ta import indicators as ind

DEFAULTS = dict(pivot=2, rr=2.0, max_hold=10, div_window=40, rsi=14, support_atr=1.0, div_trigger_bars=5,
                hedge_tickers=['SPY', 'QQQ', 'IWM'], squeeze_lookback=120, squeeze_days=5, leaps_touch_pct=1.0,
                replay_days=120, forward_from='2026-12-15')


def _pivots(bars, k):
    """Confirmed pivots: (index, price, confirmed_index)."""
    hi, lo = [], []
    for i in range(k, len(bars) - k):
        w = bars[i - k:i + k + 1]
        if all(x.h < bars[i].h for j, x in enumerate(w) if j != k):
            hi.append((i, bars[i].h, i + k))
        if all(x.l > bars[i].l for j, x in enumerate(w) if j != k):
            lo.append((i, bars[i].l, i + k))
    return hi, lo


def _known(piv, i):
    return [p for p in piv if p[2] <= i]


def _directional(bars, i, direction, stop, c):
    e = bars[i].c
    risk = (e - stop) if direction == 'long' else (stop - e)
    if risk <= 0:
        return None
    t = e + c['rr'] * risk if direction == 'long' else e - c['rr'] * risk
    return dict(entry_ref=round(e, 4), stop_ref=round(stop, 4), target=round(t, 4), risk_pct=round(risk / e * 100, 2))


def outcome(sig, bars, i, c):
    """Final outcome or None while still running."""
    if sig['kind'] == 'directional':
        e, s, t, long_ = sig['entry_ref'], sig['stop_ref'], sig['target'], sig['direction'] == 'long'
        risk = abs(e - s)
        for j in range(i + 1, min(len(bars), i + 1 + c['max_hold'])):
            b = bars[j]
            if (b.l <= s) if long_ else (b.h >= s):
                px = min(b.o, s) if long_ else max(b.o, s)
                return dict(result='stop', r=round(((px - e) if long_ else (e - px)) / risk, 2), days=j - i)
            if (b.h >= t) if long_ else (b.l <= t):
                px = max(b.o, t) if long_ else min(b.o, t)
                return dict(result='target', r=round(((px - e) if long_ else (e - px)) / risk, 2), days=j - i)
        if len(bars) > i + c['max_hold']:
            x = bars[i + c['max_hold']].c
            return dict(result='time', r=round(((x - e) if long_ else (e - x)) / risk, 2), days=c['max_hold'])
        return None
    if sig['kind'] == 'move':
        n = c['squeeze_days']
        if len(bars) <= i + n:
            return None
        e, a = bars[i].c, sig['atr']
        w = bars[i + 1:i + 1 + n]
        up, dn = max(b.h for b in w) - e, e - min(b.l for b in w)
        mv = max(up, dn)
        return dict(result='measured', move_pct=round(mv / e * 100, 2), move_atr=round(mv / a, 2) if a else None,
                    side='up' if up >= dn else 'down', days=n)
    if sig['kind'] == 'watch':
        if len(bars) <= i + 60:
            return None
        e = bars[i].c
        return dict(result='measured', ret_20d_pct=round((bars[i + 20].c / e - 1) * 100, 2),
                    ret_60d_pct=round((bars[i + 60].c / e - 1) * 100, 2), days=60)


def signals_at(ticker, bars, i, c, closes, rsi, s20, s50, s200, atr, bw, piv_hi, piv_lo):
    out = []
    b, prev = bars[i], bars[i - 1]
    hi, lo = _known(piv_hi, i - 1), _known(piv_lo, i - 1)
    # daily break of structure
    if len(hi) >= 2 and len(lo) >= 2:
        H, L = hi[-1][1], lo[-1][1]
        if b.c > H >= prev.c and lo[-1][1] > lo[-2][1]:
            d = _directional(bars, i, 'long', L, c)
            if d:
                out.append(dict(strategy='daily_bos', direction='long', kind='directional', reasons=[
                    f'close {b.c:.2f} through confirmed swing high {H:.2f}', f'higher low {L:.2f} > {lo[-2][1]:.2f}'], **d))
        if b.c < L <= prev.c and hi[-1][1] < hi[-2][1]:
            d = _directional(bars, i, 'short', H, c)
            if d:
                out.append(dict(strategy='daily_bos', direction='short', kind='directional', reasons=[
                    f'close {b.c:.2f} through confirmed swing low {L:.2f}', f'lower high {H:.2f} < {hi[-2][1]:.2f}'], **d))
    # bullish divergence at support, triggered by a close above the prior day's high
    lo_all = _known(piv_lo, i)
    if len(lo_all) >= 2 and atr[i]:
        p1, p2 = lo_all[-2], lo_all[-1]
        if 0 < p2[0] - p1[0] <= c['div_window'] and p2[1] < p1[1] and rsi[p2[0]] and rsi[p1[0]] and rsi[p2[0]] > rsi[p1[0]] \
                and 0 <= i - p2[2] < c['div_trigger_bars'] and b.c > prev.h \
                and not any(bars[j].c > bars[j - 1].h for j in range(p2[2] + 1, i)):
            older = [p for p in lo_all if p[0] < p1[0]]
            sup = [p[1] for p in older if abs(p[1] - p2[1]) <= c['support_atr'] * atr[i]]
            if sup or abs(p1[1] - p2[1]) <= c['support_atr'] * atr[i]:
                d = _directional(bars, i, 'long', p2[1], c)
                if d:
                    out.append(dict(strategy='bull_div_support', direction='long', kind='directional', reasons=[
                        f'lower low {p2[1]:.2f} < {p1[1]:.2f} with higher RSI {rsi[p2[0]]:.0f} > {rsi[p1[0]]:.0f}',
                        f'support within {c["support_atr"]} ATR', f'close {b.c:.2f} > prior high {prev.h:.2f}'], **d))
    # bearish hedge watch (index ETFs)
    if ticker in c['hedge_tickers'] and s50[i] and s50[i - 1]:
        now_down = b.c < s20[i] < s50[i]
        was_down = prev.c < s20[i - 1] < s50[i - 1]
        if now_down and not was_down:
            d = _directional(bars, i, 'short', max(x.h for x in bars[i - 9:i + 1]), c)
            if d:
                out.append(dict(strategy='hedge_watch', direction='short', kind='directional', reasons=[
                    f'daily trend turned down: close {b.c:.2f} < 20 SMA {s20[i]:.2f} < 50 SMA {s50[i]:.2f}',
                    'hypothetical protective put, measured as an underlying short'], **d))
    # volatility squeeze: strangle / straddle candidate
    n = c['squeeze_lookback']
    if i > n + 20 and bw[i] <= min(bw[i - n + 1:i]) and not bw[i - 1] <= min(bw[i - n:i - 1]):  # first day of a new squeeze
        out.append(dict(strategy='vol_squeeze', direction='neutral', kind='move', atr=round(atr[i], 4) if atr[i] else None,
                        entry_ref=round(b.c, 4), reasons=[f'Bollinger bandwidth {bw[i]:.4f} lowest in {n} days']))
    # LEAPS watch: pullback to the 50 SMA in an uptrend
    if s200[i] and b.c > s200[i] and s50[i] > s200[i] and b.l <= s50[i] * (1 + c['leaps_touch_pct'] / 100) and b.c > s50[i] \
            and not (prev.l <= s50[i - 1] * (1 + c['leaps_touch_pct'] / 100) and prev.c > s50[i - 1]):
        out.append(dict(strategy='leaps_watch', direction='long', kind='watch', entry_ref=round(b.c, 4), reasons=[
            f'uptrend: close > 200 SMA {s200[i]:.2f}, 50 SMA {s50[i]:.2f} > 200', f'low {b.l:.2f} tagged the 50 SMA, closed above']))
    return out


def completed(daily, today, after_close):
    """Only finished daily bars: today's bar is still moving until the close."""
    return [b for b in daily if b.et.date() < today or (b.et.date() == today and after_close)]


def scan(ticker, daily, cfg=None):
    """All swing signals in the last replay_days completed daily bars, plus final outcomes."""
    c = dict(DEFAULTS, **(cfg or {}))
    bars = daily
    if len(bars) < 60:
        return []
    closes = [b.c for b in bars]
    rsi, s20, s50, s200 = ind.rsi(closes, c['rsi']), ind.sma(closes, 20), ind.sma(closes, 50), ind.sma(closes, 200)
    atr = ind.atr(bars, 14)
    bw = ind.bollinger(closes, 20, 2.0)[3]
    piv_hi, piv_lo = _pivots(bars, c['pivot'])
    out = []
    for i in range(max(2, len(bars) - c['replay_days']), len(bars)):
        d = str(bars[i].et.date())
        for s in signals_at(ticker, bars, i, c, closes, rsi, s20, s50, s200, atr, bw, piv_hi, piv_lo):
            sid = f"swing:{s['strategy']}:{ticker}:{s['direction']}:{d}"
            mode = 'forward' if d >= c['forward_from'] else 'replay'
            out.append(dict(type='swing_setup', id=sid, ticker=ticker, session=d, decided_at=bars[i].end, mode=mode,
                            execution='shadow', measure='HYPOTHETICAL swing signal, underlying only; not an Alpaca order', **s))
            o = outcome(s, bars, i, c)
            if o:
                out.append(dict(type='swing_outcome', id=f'{sid}:out', setup_id=sid, strategy=s['strategy'], ticker=ticker,
                                direction=s['direction'], session=d, mode=mode, measure='HYPOTHETICAL underlying outcome', **o))
    return out


def tally(events, mode='forward'):
    agg = {}
    for x in events:
        if x.get('type') != 'swing_outcome' or (mode and x.get('mode') != mode):
            continue
        a = agg.setdefault(x['strategy'], dict(n=0, wins=0, r=0.0, moves=[]))
        a['n'] += 1
        if x.get('r') is not None:
            a['wins'] += x['r'] > 0
            a['r'] = round(a['r'] + x['r'], 2)
        elif x.get('move_atr') is not None:
            a['moves'].append(x['move_atr'])
        elif x.get('ret_60d_pct') is not None:
            a['moves'].append(x['ret_60d_pct'])
    return agg


def line(events):
    parts = []
    for mode in ('forward', 'replay'):
        for k, a in sorted(tally(events, mode).items()):
            if k in ('vol_squeeze', 'leaps_watch'):
                unit = 'ATR move' if k == 'vol_squeeze' else '% after 60d'
                parts.append(f"{k} [{mode}] n={a['n']} avg {sum(a['moves']) / len(a['moves']):+.2f} {unit}" if a['moves'] else '')
            else:
                parts.append(f"{k} [{mode}] {a['wins']}W-{a['n'] - a['wins']}L {a['r']:+.2f}R")
    parts = [p for p in parts if p]
    return ('Swing shadow (underlying, hypothetical): ' + '; '.join(parts)) if parts else None
