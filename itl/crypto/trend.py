"""Trend rules for the crypto paper experiment. Pure functions, no I/O.

Daily bars only, and only COMPLETE bars (Alpaca crypto days start 00:00 UTC; the bar for the
current UTC day is still forming and is dropped by complete()). Long only.

State per coin, from the last complete daily close:
  breakout   uptrend AND close above the highest close of the prior N days  -> buy signal
  uptrend    close above the slow average and fast average above slow
  weakening  above the slow average, but the fast average is below it, or close under the fast
  downtrend  close below the slow average
Exit signal: last complete close below the fast average. The % stop is checked on live quotes.
"""
DAY = 86400


def complete(bars, now_ts):
    """bars: list of dicts with t (epoch start), o, h, l, c, v. Keep only finished days."""
    return [b for b in sorted(bars, key=lambda b: b['t']) if b['t'] + DAY <= now_ts]


def sma(xs, n):
    return sum(xs[-n:]) / n if len(xs) >= n else None


def read(bars, cfg):
    """Trend reading from complete daily bars. Returns None when there is not enough history."""
    fast, slow = cfg.get('fast_days', 20), cfg.get('slow_days', 50)
    brk, mom = cfg.get('breakout_days', 20), cfg.get('momentum_days', 30)
    closes = [b['c'] for b in bars]
    if len(closes) < max(slow, brk + 1, mom + 1):
        return None
    c = closes[-1]
    f, s = sma(closes, fast), sma(closes, slow)
    prior_high = max(closes[-brk - 1:-1])
    up = c > s and f > s
    if up and c > prior_high:
        state = 'breakout'
    elif up and c >= f:
        state = 'uptrend'
    elif c >= s:
        state = 'weakening'
    else:
        state = 'downtrend'
    return dict(state=state, close=c, fast=round(f, 6), slow=round(s, 6), prior_high=prior_high,
                above_slow_pct=round((c / s - 1) * 100, 2), momentum_pct=round((c / closes[-mom - 1] - 1) * 100, 2),
                bar_t=bars[-1]['t'], exit_signal=c < f)


ORDER = {'breakout': 0, 'uptrend': 1, 'weakening': 2, 'downtrend': 3}


def board(readings):
    """readings: {pair: reading or None}. Strongest trend first."""
    rows = [dict(pair=p, **r) for p, r in readings.items() if r]
    return sorted(rows, key=lambda r: (ORDER[r['state']], -r['momentum_pct']))


def board_text(rows, held=(), missing=()):
    if not rows:
        return 'Crypto trend board: no data this run.'
    names = {'breakout': 'BREAKOUT', 'uptrend': 'uptrend', 'weakening': 'weakening', 'downtrend': 'downtrend'}
    out = ['Crypto trend board (paper experiment, daily closes)']
    for r in rows:
        tag = ' [held]' if r['pair'] in held else ''
        out.append(f"{r['pair'].split('/')[0]}: {names[r['state']]}, {r['momentum_pct']:+.1f}% over 30 days, "
                   f"{r['above_slow_pct']:+.1f}% vs 50-day{tag}")
    if missing:
        out.append('No data: ' + ', '.join(p.split('/')[0] for p in missing))
    return '\n'.join(out)
