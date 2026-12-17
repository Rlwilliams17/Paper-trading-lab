"""FRED (St. Louis Fed) daily series through the keyless fredgraph CSV download.

Used for a one-line market mood in the briefing: 10-year yield, 2s10s curve, VIX and the
Fed funds rate. Context only, never a trade filter."""
import csv
import io
import urllib.request

from itl.data.providers import cached

URL = 'https://fred.stlouisfed.org/graph/fredgraph.csv?id={sid}'
SERIES = {'DGS10': '10-year yield', 'T10Y2Y': '10y minus 2y', 'VIXCLS': 'VIX', 'DFF': 'Fed funds'}


def _fetch(sid):
    req = urllib.request.Request(URL.format(sid=sid), headers={'User-Agent': 'IndependentTradingLab/0.1 (personal research)'})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read().decode()


def parse(text):
    """[(date, float)] skipping blanks and '.' (FRED's missing marker)."""
    out = []
    for row in csv.reader(io.StringIO(text)):
        if len(row) < 2 or not row[0][:1].isdigit():
            continue
        try:
            out.append((row[0], float(row[1])))
        except ValueError:
            continue
    return out


def series(sid, ttl=12 * 3600, fetch=None):
    text, fetched_at, hit = cached(f'fred_{sid}', ttl, lambda: (fetch or _fetch)(sid))
    return parse(text)


def mood(get=series):
    """{sid: {value, date, change_5d}} plus plain-English notes."""
    out, notes = {}, []
    for sid in SERIES:
        try:
            pts = get(sid)
        except Exception as e:
            out[sid] = dict(error=type(e).__name__)
            continue
        if not pts:
            continue
        d, v = pts[-1]
        prev = pts[-6][1] if len(pts) >= 6 else None
        out[sid] = dict(value=v, date=d, change_5d=round(v - prev, 2) if prev is not None else None)
    c = out.get('T10Y2Y', {}).get('value')
    if c is not None:
        notes.append('yield curve inverted (10y below 2y)' if c < 0 else f'yield curve positive ({c:+.2f})')
    vix = out.get('VIXCLS', {}).get('value')
    if vix is not None:
        notes.append(f'VIX {vix:.1f} ' + ('(calm)' if vix < 15 else '(normal)' if vix < 20 else '(nervous)' if vix < 30 else '(fearful)'))
    t10 = out.get('DGS10') or {}
    if t10.get('value') is not None:
        ch = t10.get('change_5d')
        notes.append(f"10-year {t10['value']:.2f}%" + (f' ({ch:+.2f} in a week)' if ch is not None else ''))
    return dict(source='FRED (St. Louis Fed), daily, prior close', series=out, notes=notes)
