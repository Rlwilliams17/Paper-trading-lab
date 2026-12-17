"""Minimal Alpaca PAPER client (stdlib only). There is deliberately no live endpoint here.

Keys come from environment variables ALPACA_API_KEY and ALPACA_SECRET_KEY (GitHub repo
secrets). They are never logged. Without keys, the client is unavailable and callers
fall back to dry-run logging.
"""
import json
import os
import urllib.error
import urllib.parse
import urllib.request

PAPER_URL = 'https://paper-api.alpaca.markets'
DATA_URL = 'https://data.alpaca.markets'


class BrokerError(Exception):
    pass


class AlpacaPaper:
    mode = 'paper'
    name = 'alpaca_paper'

    def __init__(self, key=None, secret=None):
        self.key = key if key is not None else os.environ.get('ALPACA_API_KEY', '')
        self.secret = secret if secret is not None else os.environ.get('ALPACA_SECRET_KEY', '')

    @property
    def available(self):
        return bool(self.key and self.secret)

    def _req(self, method, base, path, params=None, body=None):
        if not self.available:
            raise BrokerError('no Alpaca paper keys set')
        if base != PAPER_URL and base != DATA_URL:
            raise BrokerError('only the paper and market-data hosts are allowed')
        url = base + path + ('?' + urllib.parse.urlencode(params) if params else '')
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={
            'APCA-API-KEY-ID': self.key, 'APCA-API-SECRET-KEY': self.secret,
            'Accept': 'application/json', 'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                raw = r.read().decode()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            msg = e.read().decode()[:200]
            raise BrokerError(f'HTTP {e.code}: {msg}') from None

    # account
    def account(self):
        return self._req('GET', PAPER_URL, '/v2/account')

    def positions(self):
        return self._req('GET', PAPER_URL, '/v2/positions')

    # orders: limit, day, options buy_to_open / sell_to_close only
    def submit(self, symbol, qty, side, limit_price, intent, client_id):
        body = dict(symbol=symbol, qty=str(qty), side=side, type='limit', time_in_force='day',
                    limit_price=f'{limit_price:.2f}', position_intent=intent, client_order_id=client_id)
        return self._req('POST', PAPER_URL, '/v2/orders', body=body)

    # crypto (paper): limit orders only, immediate-or-cancel so nothing lingers; fractional quantities
    def submit_crypto(self, pair, qty, side, limit_price, client_id):
        body = dict(symbol=pair, qty=f'{qty:.9f}'.rstrip('0').rstrip('.'), side=side, type='limit', time_in_force='ioc',
                    limit_price=f'{limit_price:.6g}' if limit_price < 1 else f'{limit_price:.2f}', client_order_id=client_id)
        return self._req('POST', PAPER_URL, '/v2/orders', body=body)

    def crypto_daily_bars(self, pairs, start_iso, timeframe='1Day'):
        out, tok = {}, None
        while True:
            p = dict(symbols=','.join(pairs), timeframe=timeframe, start=start_iso, limit=10000)
            if tok:
                p['page_token'] = tok
            r = self._req('GET', DATA_URL, '/v1beta3/crypto/us/bars', params=p)
            for sym, bars in (r.get('bars') or {}).items():
                out.setdefault(sym, []).extend(bars)
            tok = r.get('next_page_token')
            if not tok:
                return out

    def crypto_assets(self):
        return self._req('GET', PAPER_URL, '/v2/assets', params=dict(asset_class='crypto', status='active'))

    def crypto_quotes(self, pairs):
        r = self._req('GET', DATA_URL, '/v1beta3/crypto/us/latest/quotes', params=dict(symbols=','.join(pairs)))
        return r.get('quotes') or {}

    def order(self, order_id, nested=False):
        return self._req('GET', PAPER_URL, f'/v2/orders/{urllib.parse.quote(order_id)}', params=dict(nested='true') if nested else None)

    # stocks (paper): swing signals as shares (owner decision, 2026-12-15). Limit entry with a bracket: take-profit limit and
    # stop held at Alpaca, good-till-cancelled, so exits work between scans and overnight.
    def submit_bracket(self, symbol, qty, side, limit_price, take_profit, stop_price, client_id):
        body = dict(symbol=symbol, qty=str(qty), side=side, type='limit', time_in_force='gtc', limit_price=f'{limit_price:.2f}',
                    order_class='bracket', take_profit=dict(limit_price=f'{take_profit:.2f}'),
                    stop_loss=dict(stop_price=f'{stop_price:.2f}'), client_order_id=client_id)
        return self._req('POST', PAPER_URL, '/v2/orders', body=body)

    def stock_price(self, symbol):
        t = self._req('GET', DATA_URL, f'/v2/stocks/{urllib.parse.quote(symbol)}/trades/latest', params=dict(feed='iex')).get('trade') or {}
        if not t.get('p'):
            raise BrokerError(f'no IEX trade for {symbol}')
        return float(t['p'])

    def latest_bar(self, symbol):
        """Latest 1-minute IEX bar (free feed; IEX is a slice of total volume)."""
        return self._req('GET', DATA_URL, f'/v2/stocks/{urllib.parse.quote(symbol)}/bars/latest', params=dict(feed='iex')).get('bar') or {}

    def news(self, symbols, start_iso, limit=50):
        """Free Alpaca news (Benzinga headlines). Returns [{headline, source, created_at, url, symbols}]."""
        r = self._req('GET', DATA_URL, '/v1beta1/news', params=dict(symbols=','.join(symbols), start=start_iso,
                                                                      limit=limit, sort='desc', include_content='false'))
        return [dict(headline=n.get('headline'), source=n.get('source'), created_at=n.get('created_at'),
                     url=n.get('url'), symbols=n.get('symbols') or []) for n in r.get('news') or []]

    def open_orders(self):
        return self._req('GET', PAPER_URL, '/v2/orders', params=dict(status='open', limit=500))

    def cancel(self, order_id):
        return self._req('DELETE', PAPER_URL, f'/v2/orders/{urllib.parse.quote(order_id)}')

    def cancel_all(self):
        return self._req('DELETE', PAPER_URL, '/v2/orders')

    def close_position(self, symbol):
        return self._req('DELETE', PAPER_URL, f'/v2/positions/{urllib.parse.quote(symbol)}')

    def option_bars(self, symbol, start_iso, timeframe='5Min'):
        r = self._req('GET', DATA_URL, '/v1beta1/options/bars',
                      params=dict(symbols=symbol, timeframe=timeframe, start=start_iso, limit=1000))
        return (r.get('bars') or {}).get(symbol) or []

    # free option data (indicative feed) shaped like the CBOE payload parse_cboe reads
    def chain(self, ticker, exp_lte=None):
        import time
        from datetime import date, timedelta
        exp_lte = exp_lte or str(date.today() + timedelta(days=7))
        contracts, tok = [], None
        while True:
            p = dict(underlying_symbols=ticker, expiration_date_lte=exp_lte, limit=1000, status='active')
            if tok:
                p['page_token'] = tok
            r = self._req('GET', PAPER_URL, '/v2/options/contracts', params=p)
            contracts += r.get('option_contracts') or []
            tok = r.get('next_page_token')
            if not tok:
                break
        snaps, tok = {}, None
        while True:
            p = dict(feed='indicative', limit=1000, expiration_date_lte=exp_lte)
            if tok:
                p['page_token'] = tok
            r = self._req('GET', DATA_URL, f'/v1beta1/options/snapshots/{ticker}', params=p)
            snaps.update(r.get('snapshots') or {})
            tok = r.get('next_page_token')
            if not tok:
                break
        spot = (self._req('GET', DATA_URL, f'/v2/stocks/{ticker}/trades/latest', params=dict(feed='iex')).get('trade') or {}).get('p')
        opts, asof = [], None
        for c in contracts:
            s = snaps.get(c['symbol']) or {}
            q, g, db = s.get('latestQuote') or {}, s.get('greeks') or {}, s.get('dailyBar') or {}
            asof = max(asof or '', q.get('t') or '') or asof
            opts.append(dict(option=c['symbol'], bid=q.get('bp'), ask=q.get('ap'),
                             open_interest=int(c.get('open_interest') or 0), oi_date=c.get('open_interest_date'),
                             volume=db.get('v'), vwap=db.get('vw'), volume_date=(db.get('t') or '')[:10] or None,
                             iv=s.get('impliedVolatility'), delta=g.get('delta'), gamma=g.get('gamma'),
                             theta=g.get('theta'), vega=g.get('vega')))
        payload = dict(timestamp=asof, data=dict(current_price=spot, options=opts),
                       _feed='alpaca_indicative', _delay='Alpaca free indicative feed (delayed, not OPRA)')
        return payload, dict(source='alpaca_indicative', fetched_at=time.time(), cache_hit=False,
                             delay='Alpaca free indicative feed (delayed)')
