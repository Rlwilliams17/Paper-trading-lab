"""Causal indicators. Each returns a list aligned to the input, None during warmup.
Value at index i uses only inputs[0..i]. Source settings live in config, not here.
"""
import math


def sma(xs, n):
    out, s = [], 0.0
    for i, x in enumerate(xs):
        s += x
        if i >= n:
            s -= xs[i - n]
        out.append(s / n if i >= n - 1 else None)
    return out


def ema(xs, n):
    """Standard EMA seeded with the SMA of the first n values."""
    out, k, prev = [], 2 / (n + 1), None
    for i, x in enumerate(xs):
        if i < n - 1:
            out.append(None)
            continue
        prev = sum(xs[:n]) / n if i == n - 1 else x * k + prev * (1 - k)
        out.append(prev)
    return out


def rsi(xs, n=14):
    """Wilder RSI."""
    out = [None] * len(xs)
    if len(xs) <= n:
        return out
    gains = [max(xs[i] - xs[i - 1], 0) for i in range(1, len(xs))]
    losses = [max(xs[i - 1] - xs[i], 0) for i in range(1, len(xs))]
    ag, al = sum(gains[:n]) / n, sum(losses[:n]) / n
    for i in range(n, len(xs)):
        if i > n:
            ag = (ag * (n - 1) + gains[i - 1]) / n
            al = (al * (n - 1) + losses[i - 1]) / n
        out[i] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    return out


def macd(xs, fast=12, slow=26, signal=9):
    f, s = ema(xs, fast), ema(xs, slow)
    line = [a - b if a is not None and b is not None else None for a, b in zip(f, s)]
    start = next((i for i, v in enumerate(line) if v is not None), None)
    sig = [None] * len(xs)
    if start is not None:
        tail = ema(line[start:], signal)
        sig[start:] = tail
    hist = [a - b if a is not None and b is not None else None for a, b in zip(line, sig)]
    return line, sig, hist


def bollinger(xs, n=20, k=2.0):
    mid = sma(xs, n)
    up, lo, bw = [], [], []
    for i, m in enumerate(mid):
        if m is None:
            up.append(None); lo.append(None); bw.append(None)
            continue
        w = xs[i - n + 1:i + 1]
        sd = math.sqrt(sum((x - m) ** 2 for x in w) / n)
        up.append(m + k * sd); lo.append(m - k * sd)
        bw.append((2 * k * sd) / m if m else None)
    return mid, up, lo, bw


def obv(closes, volumes):
    out, tot = [], 0.0
    for i, (c, v) in enumerate(zip(closes, volumes)):
        if i:
            tot += v if c > closes[i - 1] else -v if c < closes[i - 1] else 0
        out.append(tot)
    return out


def atr(bars, n=14):
    trs = []
    for i, b in enumerate(bars):
        pc = bars[i - 1].c if i else b.c
        trs.append(max(b.h - b.l, abs(b.h - pc), abs(b.l - pc)))
    out = [None] * len(bars)
    if len(bars) < n:
        return out
    a = sum(trs[:n]) / n
    out[n - 1] = a
    for i in range(n, len(bars)):
        a = (a * (n - 1) + trs[i]) / n
        out[i] = a
    return out


def session_vwap(bars):
    """VWAP reset each ET session, typical price weighting."""
    out, day, pv, vv = [], None, 0.0, 0.0
    for b in bars:
        d = b.et.date()
        if d != day:
            day, pv, vv = d, 0.0, 0.0
        tp = (b.h + b.l + b.c) / 3
        pv += tp * b.v
        vv += b.v
        out.append(pv / vv if vv else None)
    return out
