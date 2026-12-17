import os
import tempfile
import unittest
from unittest import mock

from itl.broker import guard, mirror
from itl.crypto import engine, trend
from itl.paper import journal_sync
from itl.paper.ledger import Ledger

DAY = 86400
T0 = 1_780_000_000 - (1_780_000_000 % DAY)  # a UTC midnight
CFG = dict(trade=['BTC/USD', 'ETH/USD', 'SOL/USD', 'XRP/USD', 'LINK/USD'], watch=['LTC/USD'],
           limits=dict(bucket_usd=1000.0, max_order_usd=100.0, max_open_positions=3, max_buys_per_day=2,
                       max_week_loss_usd=100.0, stop_pct=8.0),
           trend=dict(fast_days=20, slow_days=50, breakout_days=20, momentum_days=30),
           fills=dict(fee_pct=0.25, limit_buffer_pct=0.2))


def series(closes, start=T0):
    return [dict(t=start + i * DAY, o=c, h=c, l=c, c=c, v=1) for i, c in enumerate(closes)]


UP = [100 + i for i in range(60)]                 # steady uptrend, last close is a new high
FADE = UP[:-1] + [UP[-2] - 15]                     # last close drops under the 20-day average
DOWN = [200 - i for i in range(60)]


def now_after(bars):
    return bars[-1]['t'] + DAY + 3600              # last bar complete, next one forming


class Trend(unittest.TestCase):
    def test_states(self):
        b = series(UP)
        self.assertEqual(trend.read(trend.complete(b, now_after(b)), CFG['trend'])['state'], 'breakout')
        self.assertEqual(trend.read(series(DOWN), CFG['trend'])['state'], 'downtrend')
        r = trend.read(series(FADE), CFG['trend'])
        self.assertTrue(r['exit_signal'])
        self.assertIsNone(trend.read(series(UP[:30]), CFG['trend']))  # not enough history

    def test_incomplete_bar_is_ignored(self):
        b = series(UP)
        self.assertEqual(len(trend.complete(b, b[-1]['t'] + 3600)), len(b) - 1)

    def test_board_orders_strongest_first(self):
        rows = trend.board({'A': trend.read(series(DOWN), CFG['trend']), 'B': trend.read(series(UP), CFG['trend']), 'C': None})
        self.assertEqual([r['pair'] for r in rows], ['B', 'A'])
        self.assertIn('BREAKOUT', trend.board_text(rows))


class CryptoGuard(unittest.TestCase):
    DAY0 = dict(buys_today=0, open_positions=0, week_realized_usd=0.0, held_pairs=set())
    BUY = dict(intent='buy', pair='BTC/USD', qty=0.001, limit_price=90000.0)  # $90

    def test_inside_limits(self):
        self.assertTrue(guard.check_crypto(self.BUY, 'paper', self.DAY0)[0])

    def test_rejections(self):
        chk = lambda o=self.BUY, d=self.DAY0, mode='paper', **kw: guard.check_crypto(o, mode, d, **kw)[0]
        self.assertFalse(chk(mode='live'))
        self.assertFalse(chk(dict(self.BUY, qty=0.0012)))                 # $108 > $100
        self.assertFalse(chk(dict(self.BUY, pair='DOGE/USD')))            # not approved
        self.assertFalse(chk(dict(self.BUY, pair='LTC/USD')))             # watch only
        self.assertFalse(chk(dict(self.BUY, limit_price=None)))           # no market orders
        self.assertFalse(chk(d=dict(self.DAY0, buys_today=2)))
        self.assertFalse(chk(d=dict(self.DAY0, open_positions=3)))
        self.assertFalse(chk(d=dict(self.DAY0, week_realized_usd=-100.0)))
        self.assertFalse(chk(d=dict(self.DAY0, held_pairs={'BTC/USD'})))
        self.assertFalse(chk(dict(intent='sell', pair='BTC/USD', qty=2, limit_price=1, held_qty=1)))
        self.assertFalse(chk(allowed=['ETH/USD']))                        # config can narrow the list

    def test_config_cannot_loosen(self):
        self.assertEqual(guard.crypto_limits(dict(max_order_usd=5000, stop_pct=5))['max_order_usd'], 100.0)
        self.assertEqual(guard.crypto_limits(dict(stop_pct=5))['stop_pct'], 5)


class FakeClient:
    available = True
    mode = 'paper'

    def __init__(self):
        self.sent, self.held = [], []

    def submit_crypto(self, pair, qty, side, limit, cid):
        self.sent.append((pair, qty, side, limit))
        return dict(id='x', status='accepted')

    def positions(self):
        return self.held


class Engine(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.ledger = Ledger(os.path.join(self.tmp, 'c.jsonl'))

    def test_buy_breakouts_within_limits_then_dedupe(self):
        b = series(UP)
        bars = {p: b for p in CFG['trade'] + CFG['watch']}
        q = {p: dict(ap=160.0, bp=159.8) for p in bars}
        now = now_after(b)
        c = FakeClient()
        engine.run(self.ledger, c, CFG, now, bars, q, send=True)
        fills = self.ledger.of('crypto_fill')
        self.assertEqual(len(fills), 2)                               # 2 buys a day
        self.assertTrue(all(f['cost_usd'] <= 100 for f in fills))
        self.assertNotIn('LTC/USD', {f['pair'] for f in fills})      # watch only
        self.assertEqual(len(c.sent), 2)
        self.assertEqual(len(self.ledger.of('crypto_skip')), 3)
        engine.run(self.ledger, c, CFG, now + 3600, bars, q, send=True)   # same signal bar: nothing new
        self.assertEqual(len(self.ledger.of('crypto_fill')), 2)

    def test_dry_run_without_switch(self):
        b = series(UP)
        c = FakeClient()
        engine.run(self.ledger, c, CFG, now_after(b), {'BTC/USD': b}, {'BTC/USD': dict(ap=160.0, bp=159.8)}, send=False)
        self.assertEqual(c.sent, [])
        self.assertEqual(self.ledger.of('broker_order')[0]['status'], 'dry_run')

    def test_stop_and_trend_exit(self):
        b = series(UP)
        now = now_after(b)
        engine.run(self.ledger, None, CFG, now, {'BTC/USD': b, 'ETH/USD': b},
                   {'BTC/USD': dict(ap=160.0, bp=159.8), 'ETH/USD': dict(ap=160.0, bp=159.8)})
        # BTC falls 9% intraday (stop); ETH's next daily close is below its 20-day average (trend exit)
        fb = series(FADE + [140])
        engine.run(self.ledger, None, CFG, now_after(fb), {'BTC/USD': b, 'ETH/USD': fb},
                   {'BTC/USD': dict(ap=146.0, bp=145.5), 'ETH/USD': dict(ap=150.0, bp=149.9)})
        ex = {e['pair']: e for e in self.ledger.of('crypto_exit')}
        self.assertIn('stop', ex['BTC/USD']['reason'])
        self.assertIn('trend exit', ex['ETH/USD']['reason'])
        card = engine.scorecard(self.ledger.read())
        self.assertIn('0W-2L', card)
        self.assertTrue(any('CRYPTO PAPER SELL' in l for l in engine.ping_lines(self.ledger.read(), self.ledger.read())))

    def test_sell_uses_broker_quantity(self):
        b = series(UP)
        c = FakeClient()
        now = now_after(b)
        engine.run(self.ledger, c, CFG, now, {'BTC/USD': b}, {'BTC/USD': dict(ap=160.0, bp=159.8)}, send=True)
        qty = self.ledger.of('crypto_fill')[0]['qty']
        c.held = [dict(symbol='BTCUSD', qty=str(qty * 0.9975), asset_class='crypto')]   # fee taken in coin
        engine.run(self.ledger, c, CFG, now + 3600, {'BTC/USD': b}, {'BTC/USD': dict(ap=140.0, bp=139.0)}, send=True)
        self.assertAlmostEqual(c.sent[-1][1], qty * 0.9975)
        self.assertEqual(c.sent[-1][2], 'sell')

    def test_weekly_pause(self):
        self.assertFalse(guard.check_crypto(dict(intent='buy', pair='BTC/USD', qty=0.5, limit_price=100.0), 'paper',
                                            dict(engine.day_stats([], 0), week_realized_usd=-120))[0])

    def test_airtable_rows(self):
        b = series(UP)
        engine.run(self.ledger, None, CFG, now_after(b), {'BTC/USD': b}, {'BTC/USD': dict(ap=160.0, bp=159.8)})
        rows = journal_sync.crypto_rows(self.ledger.read())
        self.assertEqual(rows[0][journal_sync.F['contract']], 'BTC/USD')
        self.assertNotIn(journal_sync.F['qty'], rows[0])   # whole-number field; qty goes in notes


class OptionsFlattenLeavesCrypto(unittest.TestCase):
    def test_flatten_skips_crypto(self):
        from datetime import datetime
        from itl.bars import ET
        c = mock.Mock(available=True, mode='paper')
        c.open_orders.return_value = [dict(id='o1', asset_class='us_option'), dict(id='o2', asset_class='crypto')]
        c.positions.return_value = [dict(symbol='SPY261201C00600000', asset_class='us_option'),
                                    dict(symbol='BTCUSD', asset_class='crypto')]
        led = Ledger(os.path.join(tempfile.mkdtemp(), 'l.jsonl'))
        with mock.patch.dict(os.environ, {'PAPER_ORDERS_ENABLED': 'true'}):
            mirror.flatten(led, c, '2026-12-01', datetime(2026, 12, 1, 15, 41, tzinfo=ET).timestamp())
        c.cancel.assert_called_once_with('o1')
        c.close_position.assert_called_once_with('SPY261201C00600000')


if __name__ == '__main__':
    unittest.main()


class Discovery(unittest.TestCase):
    def test_universe_skips_stables_and_non_usd(self):
        from itl.crypto import discover
        assets = [dict(symbol=s, tradable=True, status='active') for s in
                  ('BTC/USD', 'USDT/USD', 'PAXG/USD', 'ETH/BTC', 'UNI/USDC', 'AAVE/USD')]
        assets.append(dict(symbol='OLD/USD', tradable=False, status='active'))
        self.assertEqual(discover.universe(assets), ['AAVE/USD', 'BTC/USD'])

    def test_scan_ranks_and_filters(self):
        from itl.crypto import discover
        up, thin = [dict(b, v=100) for b in series(UP)], series(UP)
        rows = discover.scan({'AAVE/USD': up, 'PEPE/USD': up, 'GRT/USD': thin, 'DOT/USD': series(DOWN), 'BTC/USD': up},
                             now_after(up), CFG['trend'], known={'BTC/USD'})
        self.assertNotIn('BTC/USD', [r['pair'] for r in rows])          # already on our list
        top = [r['pair'] for r in discover.standouts(rows)]
        self.assertEqual(set(top), {'AAVE/USD', 'PEPE/USD'})               # thin and downtrend left out
        txt = discover.text(rows)
        self.assertIn('[buy signal]', txt)
        self.assertIn('[meme, not traded]', txt)
        self.assertEqual(discover.eligible(rows), {'AAVE/USD'})           # meme coins never

    def test_guard_blocks_kinds_whatever_is_allowed(self):
        buy = lambda p: guard.check_crypto(dict(intent='buy', pair=p, qty=0.1, limit_price=100.0), 'paper',
                                           engine.day_stats([], 0), allowed={p})[0]
        self.assertTrue(buy('AAVE/USD'))
        for p in ('PEPE/USD', 'USDT/USD', 'PAXG/USD', 'ETH/BTC'):
            self.assertFalse(buy(p), p)
        self.assertFalse(guard.check_crypto(dict(intent='buy', pair='AAVE/USD', qty=0.1, limit_price=100.0), 'paper',
                                            engine.day_stats([], 0))[0])   # default: core list only

    def test_engine_auto_trades_discovered_breakout(self):
        led = Ledger(os.path.join(tempfile.mkdtemp(), 'c.jsonl'))
        up, flat = [dict(b, v=100) for b in series(UP)], [dict(b, v=100) for b in series(DOWN)]
        bars = {'BTC/USD': flat, 'AAVE/USD': up, 'PEPE/USD': up, 'GRT/USD': series(UP)}
        q = {p: dict(ap=160.0, bp=159.8) for p in bars}
        cfg = dict(CFG, discovery=dict(auto_trade=True, min_dollar_vol=2000))
        rows, found = engine.run(led, None, cfg, now_after(up), bars, q)
        self.assertEqual([f['pair'] for f in led.of('crypto_fill')], ['AAVE/USD'])
        self.assertEqual(led.of('crypto_fill')[0]['source'], 'discovery')
        self.assertIn('found by discovery', engine.ping_lines(led.read(), led.read())[0])
        led2 = Ledger(os.path.join(tempfile.mkdtemp(), 'c.jsonl'))
        engine.run(led2, None, dict(cfg, discovery=dict(auto_trade=False)), now_after(up), bars, q)
        self.assertEqual(led2.of('crypto_fill'), [])
