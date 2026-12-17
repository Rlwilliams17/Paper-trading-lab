"""Market data providers. Free sources only in v1, standard library HTTP.

Each fetch returns data plus provenance: source, fetched_at, delay label and any
warnings. Responses are cached to disk so re-runs cost nothing (economical usage).
Adding a provider = one class with the same methods; Webull/OpenBB adapters can slot in
later once the owner approves access.
"""
import json
import os
import time
import urllib.parse
import urllib.request

from itl.bars import Bar

UA = 'IndependentTradingLab/0.1 (personal research)'
CACHE_DIR = os.environ.get('ITL_CACHE', 'state/cache')


def _get(url, timeout=20):
    req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept': 'application/json'})
    last = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            last = e
            if e.code in (429, 500, 502, 503):
                time.sleep(2 * (attempt + 1))
                continue
            raise
        except urllib.error.URLError as e:
            last = e
            time.sleep(2 * (attempt + 1))
    raise last


def cached(key, ttl, fetch):
    """Disk cache keyed by name. ttl seconds; ttl=None means keep forever (closed sessions)."""
    path = os.path.join(CACHE_DIR, key.replace('/', '_') + '.json')
    if os.path.exists(path):
        with open(path) as f:
            blob = json.load(f)
        if ttl is None or time.time() - blob['fetched_at'] < ttl:
            return blob['payload'], blob['fetched_at'], True
    payload = fetch()
    os.makedirs(CACHE_DIR, exist_ok=True)
    now = int(time.time())
    with open(path, 'w') as f:
        json.dump(dict(fetched_at=now, payload=payload), f)
    return payload, now, False


class Yahoo:
    """Yahoo chart API. Unofficial, no key, no SLA; delay not guaranteed. Fine for research
    replay of completed bars, not for real-time confirmation."""
    name = 'yahoo_chart'
    delay = 'unofficial feed, delay unknown; treat as delayed'

    def bars(self, ticker, interval='5m', rng='5d', prepost=True, ttl=600):
        url = (f'https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(ticker)}'
               f'?range={rng}&interval={interval}&includePrePost={"true" if prepost else "false"}')
        payload, fetched_at, hit = cached(f'yahoo_{ticker}_{interval}_{rng}_{prepost}', ttl, lambda: _get(url))
        return self.parse(payload, interval), dict(source=self.name, fetched_at=fetched_at, cache_hit=hit, delay=self.delay)

    @staticmethod
    def parse(payload, interval='5m'):
        sec = {'1m': 60, '5m': 300, '15m': 900, '1h': 3600, '1d': 86400}[interval]
        res = payload['chart']['result'][0]
        q = res['indicators']['quote'][0]
        out = []
        for i, t in enumerate(res.get('timestamp') or []):
            o, h, l, c, v = (q[k][i] for k in ('open', 'high', 'low', 'close', 'volume'))
            if None in (o, h, l, c):
                continue
            out.append(Bar(int(t), float(o), float(h), float(l), float(c), float(v or 0), sec))
        return out


class Cboe:
    name = 'cboe_delayed'
    delay = 'about 15 min delayed'

    def chain(self, ticker, ttl=900):
        url = f'https://cdn.cboe.com/api/global/delayed_quotes/options/{ticker.replace("-", ".")}.json'
        payload, fetched_at, hit = cached(f'cboe_{ticker}', ttl, lambda: _get(url))
        return payload, dict(source=self.name, fetched_at=fetched_at, cache_hit=hit, delay=self.delay)


class NasdaqEarnings:
    """Nasdaq public earnings calendar (unofficial JSON behind nasdaq.com, no key).
    One request per calendar date, cached 12 hours. A date that fails to load is reported
    as unknown, never as 'no earnings'."""
    name = 'nasdaq_earnings_calendar'
    delay = 'daily calendar; dates can change, confirm with the company'

    def day(self, d, ttl=12 * 3600):
        url = f'https://api.nasdaq.com/api/calendar/earnings?date={d}'

        def fetch():
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (personal research; IndependentTradingLab/0.1)',
                                                       'Accept': 'application/json, text/plain, */*'})
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.loads(r.read().decode())
        payload, fetched_at, hit = cached(f'nasdaq_earn_{d}', ttl, fetch)
        rows = ((payload or {}).get('data') or {}).get('rows') or []
        out = {}
        for r in rows:
            sym = (r.get('symbol') or '').upper().replace('.', '-')
            if sym:
                t = r.get('time') or ''
                out[sym] = 'before open' if 'pre' in t else 'after close' if 'after' in t else 'time not given'
        return out, dict(source=self.name, fetched_at=fetched_at, cache_hit=hit, delay=self.delay)

    def window(self, dates):
        """{ticker: [(date, when)]} for the given dates, plus the dates that failed."""
        found, failed = {}, []
        for d in dates:
            try:
                day, _ = self.day(str(d))
            except Exception:
                failed.append(str(d))
                continue
            for t, when in day.items():
                found.setdefault(t, []).append((str(d), when))
        return found, failed
