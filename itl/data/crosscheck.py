"""Cross-check the Yahoo 5m feed against Alpaca's free IEX feed (official, real time, but only
the IEX slice of volume). Yahoo's delay is unknown, so this measures it: how far behind
Yahoo's newest bar is, and whether prices agree. Recorded as research data only; nothing is
blocked on it."""
from datetime import datetime


def _ts(iso):
    return int(datetime.fromisoformat(iso.replace('Z', '+00:00')).timestamp())


def compare(yahoo_bars, iex_bar, now, max_lag_min=10, max_diff_pct=0.15):
    if not yahoo_bars or not iex_bar or not iex_bar.get('t'):
        return dict(status='unknown', note='one of the feeds returned nothing')
    y = yahoo_bars[-1]
    iex_t = _ts(iex_bar['t'])
    yahoo_age = round((now - y.end) / 60, 1)
    iex_age = round((now - (iex_t + 60)) / 60, 1)
    lag = round(max(0.0, yahoo_age - iex_age), 1)
    diff = round((y.c - iex_bar['c']) / iex_bar['c'] * 100, 3) if iex_bar.get('c') else None
    status = 'ok' if lag <= max_lag_min and (diff is None or abs(diff) <= max_diff_pct) else 'check'
    notes = []
    if lag > max_lag_min:
        notes.append(f'Yahoo is about {lag:.0f} min behind IEX')
    if diff is not None and abs(diff) > max_diff_pct:
        notes.append(f'last prices differ by {diff:+.2f}% (bars may cover different minutes)')
    return dict(status=status, yahoo_lag_min=lag, yahoo_age_min=yahoo_age, iex_age_min=iex_age,
                price_diff_pct=diff, yahoo_close=y.c, iex_close=iex_bar.get('c'), notes=notes)
