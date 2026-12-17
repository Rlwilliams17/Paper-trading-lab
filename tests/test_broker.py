import os
import tempfile
import unittest
from datetime import datetime
from unittest import mock

from itl.bars import ET
from itl.broker import guard, mirror
from itl.broker.alpaca import AlpacaPaper, BrokerError, PAPER_URL
from itl.paper.ledger import Ledger


def ts(h, m, d=(2026, 12, 1)):  # Tuesday
    return datetime(*d, h, m, tzinfo=ET).timestamp()


CLEAN = dict(opens_today=0, losses_today=0, realized_today_usd=0.0, open_positions=0)
OPEN = dict(intent='open', symbol='SPY261201C00600000', qty=1, limit_price=0.80)


class Guard(unittest.TestCase):
    def test_paper_order_inside_limits_passes(self):
        ok, why = guard.check(OPEN, 'paper', CLEAN, ts(10, 0))
        self.assertTrue(ok, why)

    def test_live_is_always_off(self):
        ok, why = guard.check(OPEN, 'live', CLEAN, ts(10, 0))
        self.assertFalse(ok)
        self.assertIn('live trading is off', why[0])

    def test_window_cap_and_daily_stops(self):
        self.assertFalse(guard.check(OPEN, 'paper', CLEAN, ts(9, 40))[0])
        self.assertTrue(guard.check(OPEN, 'paper', CLEAN, ts(13, 30))[0])   # paper trades all day
        self.assertFalse(guard.check(OPEN, 'paper', CLEAN, ts(15, 5))[0])   # nothing new after 15:00
        # paper research (owner decision, 2026-12-15): no count, open-position or loss caps; fat-finger cap $2,000 / 100 contracts
        self.assertTrue(guard.check(dict(OPEN, qty=10, limit_price=1.90), 'paper', CLEAN, ts(10, 0))[0])  # $1,900
        self.assertFalse(guard.check(dict(OPEN, qty=10, limit_price=2.10), 'paper', CLEAN, ts(10, 0))[0])  # $2,100 > $2,000
        self.assertFalse(guard.check(dict(OPEN, qty=101, limit_price=0.10), 'paper', CLEAN, ts(10, 0))[0])  # > 100 contracts
        busy = dict(CLEAN, opens_today=50, open_positions=20, losses_today=12, realized_today_usd=-30000)
        self.assertTrue(guard.check(OPEN, 'paper', busy, ts(10, 0))[0])
        # live keeps every cap
        self.assertFalse(guard.check(OPEN, 'live', CLEAN, ts(10, 0))[0])  # live is off entirely
        self.assertEqual(guard.limits('live')['max_order_usd'], 37.50)  # live untouched
        self.assertEqual(guard.limits('live')['max_trades_per_day'], 1)
        self.assertFalse(guard.check(OPEN, 'paper', CLEAN, ts(10, 0, (2026, 12, 5)))[0])  # Saturday

    def test_no_market_orders_no_fractions_no_shorts(self):
        self.assertFalse(guard.check(dict(OPEN, limit_price=None), 'paper', CLEAN, ts(10, 0))[0])
        self.assertFalse(guard.check(dict(OPEN, qty=0), 'paper', CLEAN, ts(10, 0))[0])
        close = dict(OPEN, intent='close', qty=2, held_qty=1)
        self.assertFalse(guard.check(close, 'paper', CLEAN, ts(14, 0))[0])
        self.assertTrue(guard.check(dict(close, qty=1), 'paper', CLEAN, ts(14, 0))[0])  # closes allowed after the window

    def test_live_window_stays_morning_only(self):
        self.assertEqual(guard.entry_window(None, 'live')[1].hour, 11)
        self.assertEqual(guard.entry_window({'time': {'trading_windows_et': [{'start': '09:45', 'end': '10:30'}]}}, 'paper')[1].hour, 15)

    def test_config_can_only_tighten(self):
        self.assertEqual(guard.limits('paper', {'paper': {'max_order_usd': 5000}})['max_order_usd'], 2000.0)
        self.assertEqual(guard.limits('paper', {'paper': {'max_trades_per_day': 3}})['max_trades_per_day'], 3)  # config can still add a cap
        self.assertEqual(guard.limits('paper', {'paper': {'max_order_usd': 60}})['max_order_usd'], 60)

    def test_me_tab_window_can_only_narrow(self):
        wide = {'time': {'trading_windows_et': [{'start': '09:30', 'end': '15:00'}]}}
        s, e = guard.entry_window(wide)
        self.assertEqual((s.hour, s.minute, e.hour), (9, 45, 11))


class Client(unittest.TestCase):
    def test_no_keys_means_unavailable_and_no_request(self):
        c = AlpacaPaper(key='', secret='')
        self.assertFalse(c.available)
        with self.assertRaises(BrokerError):
            c.account()

    def test_only_paper_and_data_hosts(self):
        c = AlpacaPaper(key='k', secret='s')
        with self.assertRaises(BrokerError):
            c._req('GET', 'https://api.alpaca.markets', '/v2/account')
        self.assertIn('paper-api', PAPER_URL)


class FakeClient:
    mode = 'paper'
    available = True

    def __init__(self, filled_qty='1', status='filled'):
        self.sent, self.cancelled = [], []
        self.filled_qty, self.status = filled_qty, status

    def submit(self, *a):
        self.sent.append(a)
        return dict(id=f'o{len(self.sent)}', status='accepted')

    def order(self, oid):
        return dict(id=oid, status=self.status, filled_qty=self.filled_qty)

    def cancel(self, oid):
        self.cancelled.append(oid)

    def close_position(self, symbol):
        self.closed = getattr(self, 'closed', []) + [symbol]
        return dict(id='mkt1', status='accepted')


FILL = dict(type='paper_fill', profile='paper_research', position_id='p1', symbol='SPY261201C00600000', qty=1, price=0.80,
            premium_total=80.0, fees=0.65, session='2026-12-01')


class Mirror(unittest.TestCase):
    def setUp(self):
        self.L = Ledger(os.path.join(tempfile.mkdtemp(), 'l.jsonl'))
        self.L.append(FILL, ts(10, 0))

    def test_dry_run_without_enable_flag(self):
        c = FakeClient()
        with mock.patch.dict(os.environ, {'PAPER_ORDERS_ENABLED': ''}):
            ev = mirror.mirror(self.L, c, 'open', FILL, 0.80, '2026-12-01', ts(10, 0))
        self.assertEqual(ev['status'], 'dry_run')
        self.assertFalse(c.sent)

    def test_submits_when_enabled_and_closes_later(self):
        c = FakeClient()
        with mock.patch.dict(os.environ, {'PAPER_ORDERS_ENABLED': 'true'}):
            ev = mirror.mirror(self.L, c, 'open', FILL, 0.80, '2026-12-01', ts(10, 0))
            self.assertEqual(ev['status'], 'submitted')
            self.assertEqual(c.sent[0][2:5], ('buy', 0.80, 'buy_to_open'))
            ev2 = mirror.mirror(self.L, c, 'close', FILL, 1.00, '2026-12-01', ts(10, 30))
            self.assertEqual(ev2['status'], 'submitted')
            self.assertEqual(c.sent[1][2], 'sell')

    def test_unfilled_open_is_cancelled_not_sold(self):
        # 2026-12-15: COP put buy never filled at Alpaca; selling to close got HTTP 422
        c = FakeClient(filled_qty='0', status='new')
        with mock.patch.dict(os.environ, {'PAPER_ORDERS_ENABLED': 'true'}):
            mirror.mirror(self.L, c, 'open', FILL, 0.80, '2026-12-01', ts(10, 0))
            ev = mirror.mirror(self.L, c, 'close', FILL, 1.00, '2026-12-01', ts(10, 30))
        self.assertEqual(ev['status'], 'canceled_unfilled_open')
        self.assertEqual(c.cancelled, ['o1'])
        self.assertEqual(len(c.sent), 1)  # no sell was sent

    def test_partial_fill_sells_only_what_filled(self):
        c = FakeClient(filled_qty='1', status='partially_filled')
        fill = dict(FILL, position_id='p2', qty=3, premium_total=240.0)
        self.L.append(fill, ts(10, 0))
        with mock.patch.dict(os.environ, {'PAPER_ORDERS_ENABLED': 'true'}):
            mirror.mirror(self.L, c, 'open', fill, 0.80, '2026-12-01', ts(10, 0))
            ev = mirror.mirror(self.L, c, 'close', fill, 1.00, '2026-12-01', ts(10, 30))
        self.assertEqual(ev['status'], 'submitted')
        self.assertEqual(ev['qty'], 1)
        self.assertEqual(c.cancelled, ['o1'])

    def test_blocked_outside_window_and_other_profiles_ignored(self):
        c = FakeClient()
        with mock.patch.dict(os.environ, {'PAPER_ORDERS_ENABLED': 'true'}):
            ev = mirror.mirror(self.L, c, 'open', FILL, 0.80, '2026-12-01', ts(15, 10))
            self.assertEqual(ev['status'], 'blocked')
            self.assertIsNone(mirror.mirror(self.L, c, 'close', FILL, 1.0, '2026-12-01', ts(15, 20)))  # nothing was sent
            self.assertIsNone(mirror.mirror(self.L, c, 'open', dict(FILL, profile='live_manual_150'), 0.3, '2026-12-01', ts(10, 0)))
        self.assertFalse(c.sent)

    def test_unfilled_close_is_chased_with_market_close(self):
        # 2026-12-15: QQQ put sell limit at the quoted bid never filled; position rode down
        c = FakeClient(status='filled')
        with mock.patch.dict(os.environ, {'PAPER_ORDERS_ENABLED': 'true'}):
            mirror.mirror(self.L, c, 'open', FILL, 0.80, '2026-12-01', ts(10, 0))
            mirror.mirror(self.L, c, 'close', FILL, 1.00, '2026-12-01', ts(10, 30))
            c.order = lambda oid: dict(id=oid, status='new' if oid == 'o2' else 'filled', filled_qty='1')  # close resting
            self.assertEqual(mirror.chase_and_expire(self.L, c, '2026-12-01', ts(10, 33)), [])  # too soon
            evs = mirror.chase_and_expire(self.L, c, '2026-12-01', ts(10, 36))
            chase = [e for e in evs if e['intent'] == 'chase']
            self.assertEqual(len(chase), 1)
            self.assertEqual(chase[0]['status'], 'submitted')
            self.assertEqual(c.closed, [FILL['symbol']])
            self.assertEqual(mirror.chase_and_expire(self.L, c, '2026-12-01', ts(10, 56)), [])  # never chased twice

    def test_stale_open_is_cancelled_and_filled_orders_left_alone(self):
        c = FakeClient(filled_qty='0', status='new')
        with mock.patch.dict(os.environ, {'PAPER_ORDERS_ENABLED': 'true'}):
            mirror.mirror(self.L, c, 'open', FILL, 0.80, '2026-12-01', ts(10, 0))
            self.assertEqual(mirror.chase_and_expire(self.L, c, '2026-12-01', ts(10, 5)), [])
            evs = mirror.chase_and_expire(self.L, c, '2026-12-01', ts(10, 11))
            self.assertEqual([e['intent'] for e in evs], ['expire_open'])
            self.assertEqual(c.cancelled, ['o1'])
            c2 = FakeClient(status='filled')
            L2 = Ledger(os.path.join(tempfile.mkdtemp(), 'l.jsonl'))
            L2.append(FILL, ts(10, 0))
            mirror.mirror(L2, c2, 'open', FILL, 0.80, '2026-12-01', ts(10, 0))
            self.assertEqual(mirror.chase_and_expire(L2, c2, '2026-12-01', ts(10, 30)), [])
            self.assertEqual(c2.cancelled, [])

    def test_chase_is_off_without_enable_flag(self):
        with mock.patch.dict(os.environ, {'PAPER_ORDERS_ENABLED': ''}):
            self.assertEqual(mirror.chase_and_expire(self.L, FakeClient(), '2026-12-01', ts(11, 0)), [])


if __name__ == '__main__':
    unittest.main()
