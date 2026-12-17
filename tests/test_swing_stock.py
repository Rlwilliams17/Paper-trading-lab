"""Swing signals as Alpaca paper stock positions (owner decision, 2026-12-15)."""
import os
import tempfile
import unittest
from datetime import date, datetime
from unittest import mock

from itl import perf
from itl.bars import ET
from itl.broker import guard, mirror, swing_stock
from itl.paper.ledger import Ledger

TODAY = date(2026, 12, 16)  # Wednesday; signals come from Tuesday 12-15
NOW = datetime(2026, 12, 16, 10, 5, tzinfo=ET).timestamp()


def sig(i, strategy='daily_bos', ticker='AAPL', direction='long', entry=200.0, stop=195.0, target=210.0, session='2026-12-15', mode='forward'):
    return dict(type='swing_setup', id=f'swing:{strategy}:{ticker}:{direction}:{session}:{i}', strategy=strategy, ticker=ticker,
                direction=direction, session=session, mode=mode, entry_ref=entry, stop_ref=stop, target=target, kind='directional')


class Client:
    mode = 'paper'
    available = True

    def __init__(self):
        self.sent, self.orders, self.cancelled, self.closed = [], {}, [], []

    def submit_bracket(self, *a):
        self.sent.append(a)
        oid = f'o{len(self.sent)}'
        self.orders[oid] = dict(id=oid, status='new', legs=[])
        return self.orders[oid]

    def order(self, oid, nested=False):
        return self.orders[oid]

    def cancel(self, oid):
        self.cancelled.append(oid)

    def close_position(self, sym):
        self.closed.append(sym)
        return dict(id='close1')


class SwingStock(unittest.TestCase):
    def setUp(self):
        self.L = Ledger(os.path.join(tempfile.mkdtemp(), 'l.jsonl'))

    def test_enters_forward_directional_signals_once_with_fixed_size(self):
        for e in [sig(1), sig(2, 'hedge_watch', 'SPY', 'short', 600, 610, 580), sig(3, mode='replay', ticker='MSFT'),
                  sig(4, 'vol_squeeze', 'NVDA'), sig(5, ticker='AMD', session='2026-12-10')]:
            self.L.append(e)
        c = Client()
        px = {'AAPL': 201.0, 'SPY': 598.0}
        swing_stock.enter(self.L, c, TODAY, NOW, px.get)
        self.assertEqual([a[0] for a in c.sent], ['AAPL', 'SPY'])
        aapl = c.sent[0]
        self.assertEqual((aapl[1], aapl[2], aapl[4], aapl[5]), (4, 'buy', 210.0, 195.0))  # $1,000 / $201 = 4 shares, bracket
        self.assertEqual(c.sent[1][2], 'sell')  # hedge is a paper short sale
        swing_stock.enter(self.L, c, TODAY, NOW + 600, px.get)
        self.assertEqual(len(c.sent), 2)  # never twice

    def test_missed_when_price_already_past_stop_or_target(self):
        self.L.append(sig(1))
        c = Client()
        swing_stock.enter(self.L, c, TODAY, NOW, lambda t: 211.0)
        self.assertEqual(c.sent, [])
        o = self.L.of('swing_order')[0]
        self.assertEqual(o['status'], 'missed')
        self.assertIn('missed', next(iter(perf.blockers(self.L.read())['swing stock daily_bos'])))

    def test_dry_run_without_enable_flag(self):
        self.L.append(sig(1))
        c = Client()
        swing_stock.enter(self.L, c, TODAY, NOW, lambda t: 201.0, dry_run=True)
        self.assertEqual(c.sent, [])
        self.assertEqual(self.L.of('swing_order')[0]['status'], 'dry_run')

    def test_fills_exits_and_pnl(self):
        self.L.append(sig(1))
        c = Client()
        swing_stock.enter(self.L, c, TODAY, NOW, lambda t: 201.0)
        c.orders['o1'] = dict(id='o1', status='filled', filled_qty='4', filled_avg_price='201.20', filled_at='2026-12-16T15:06:00Z',
                              legs=[dict(id='tp', type='limit', status='filled', filled_qty='4', filled_avg_price='210.00'),
                                    dict(id='sl', type='stop', status='canceled')])
        swing_stock.manage(self.L, c, TODAY, NOW + 3600)
        r = swing_stock.rows(self.L.read())
        self.assertEqual(r[0]['pnl'], 35.2)
        self.assertIn('1W-0L $+35.20', swing_stock.line(self.L.read()))
        self.assertEqual(perf.report(self.L.read())['swing_stock']['closed']['daily_bos']['pnl'], 35.2)

    def test_unfilled_entry_cancelled_next_day_and_time_exit(self):
        self.L.append(sig(1))
        c = Client()
        swing_stock.enter(self.L, c, TODAY, NOW, lambda t: 201.0)
        swing_stock.manage(self.L, c, date(2026, 12, 17), NOW + 86400)
        self.assertEqual(c.cancelled, ['o1'])
        c2 = Client()
        L2 = Ledger(os.path.join(tempfile.mkdtemp(), 'l.jsonl'))
        L2.append(sig(1))
        swing_stock.enter(L2, c2, TODAY, NOW, lambda t: 201.0)
        c2.orders['o1'] = dict(id='o1', status='filled', filled_qty='4', filled_avg_price='201', filled_at='2026-12-16T15:06:00Z',
                               legs=[dict(id='tp', type='limit', status='new'), dict(id='sl', type='stop', status='held')])
        swing_stock.manage(L2, c2, date(2026, 12, 31), NOW + 15 * 86400)
        self.assertEqual(c2.closed, ['AAPL'])
        self.assertEqual(set(c2.cancelled), {'tp', 'sl'})

    def test_guard(self):
        o = dict(intent='open', symbol='AAPL', qty=4, limit_price=201.6, side='buy', stop=195, target=210)
        self.assertTrue(guard.check_stock(o, 'paper', NOW)[0])
        self.assertFalse(guard.check_stock(o, 'live', NOW)[0])
        self.assertFalse(guard.check_stock(dict(o, qty=20), 'paper', NOW)[0])  # $4,032 > $2,000
        self.assertFalse(guard.check_stock(dict(o, stop=205), 'paper', NOW)[0])
        late = datetime(2026, 12, 16, 15, 30, tzinfo=ET).timestamp()
        self.assertFalse(guard.check_stock(o, 'paper', late)[0])

    def test_flatten_leaves_stock_and_crypto(self):
        c = mock.Mock()
        c.available = True
        c.open_orders.return_value = [dict(id='a', asset_class='us_option'), dict(id='b', asset_class='us_equity'),
                                      dict(id='c', asset_class='crypto')]
        c.positions.return_value = [dict(symbol='SPY261216C00600000', asset_class='us_option'), dict(symbol='AAPL', asset_class='us_equity')]
        c.close_position.return_value = {}
        with mock.patch.object(mirror, 'enabled', return_value=True):
            mirror.flatten(self.L, c, '2026-12-16', datetime(2026, 12, 16, 15, 41, tzinfo=ET).timestamp())
        c.cancel.assert_called_once_with('a')
        c.close_position.assert_called_once_with('SPY261216C00600000')


if __name__ == '__main__':
    unittest.main()
