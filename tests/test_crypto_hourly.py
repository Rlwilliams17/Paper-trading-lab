import os
import tempfile
import unittest
from datetime import datetime

from itl.bars import ET
from itl.broker import guard
from itl.crypto import engine, hourly
from itl.paper.ledger import Ledger

H = 3600
CFG = dict(trade=['BTC/USD', 'SOL/USD'], watch=['LTC/USD'], fills=dict(fee_pct=0.25, limit_buffer_pct=0.2))


def et(y, m, d, h, mi=5):
    return int(datetime(y, m, d, h, mi, tzinfo=ET).timestamp())


def bars(now, n=60, base=100.0, pop=True):
    """n complete hourly bars ending at the last full hour before now; flat, then a breakout bar on 3x volume."""
    end = now - now % H  # start of the forming bar
    out = [dict(t=end - (n - i) * H, o=base, h=base + 0.5, l=base - 0.5, c=base, v=10) for i in range(n)]
    if pop:
        out[-1] = dict(out[-1], c=base + 2, h=base + 2.2, v=30)
    return out


class HourlyTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.ledger = Ledger(os.path.join(self.d.name, 'h.jsonl'))

    def tearDown(self):
        self.d.cleanup()

    def test_signal_needs_volume_and_new_high(self):
        now = et(2026, 12, 16, 20)
        p = hourly.params(CFG)
        self.assertTrue(hourly.signal(hourly.complete(bars(now), now), p)['breakout'])
        self.assertFalse(hourly.signal(hourly.complete(bars(now, pop=False), now), p)['breakout'])
        quiet = bars(now)
        quiet[-1] = dict(quiet[-1], v=12)
        self.assertFalse(hourly.signal(hourly.complete(quiet, now), p)['breakout'])
        self.assertIsNone(hourly.signal(hourly.complete(bars(now, n=20), now), p))

    def test_session_window(self):
        p = hourly.params(CFG)
        self.assertTrue(hourly.in_session(et(2026, 12, 16, 16), p))
        self.assertTrue(hourly.in_session(et(2026, 12, 17, 2), p))
        self.assertFalse(hourly.in_session(et(2026, 12, 17, 3), p))
        self.assertFalse(hourly.in_session(et(2026, 12, 16, 14), p))
        self.assertEqual(hourly.session_of(et(2026, 12, 17, 1), p), '2026-12-16')

    def test_buy_then_target_then_no_rebuy_same_bar(self):
        now = et(2026, 12, 16, 20)
        q = {'SOL/USD': {'ap': 102.0, 'bp': 101.9}}
        hourly.run(self.ledger, None, CFG, now, {'SOL/USD': bars(now)}, q)
        fills = [e for e in self.ledger.read() if e['type'] == 'crypto_fill']
        self.assertEqual(len(fills), 1)
        f = fills[0]
        self.assertLessEqual(f['cost_usd'], 100.01)
        self.assertAlmostEqual(f['stop_price'], 102 * 0.98, places=4)
        self.assertTrue(any(e['type'] == 'broker_order' and e['status'] == 'dry_run' for e in self.ledger.read()))
        hourly.run(self.ledger, None, CFG, now + 600, {'SOL/USD': bars(now)}, {'SOL/USD': {'ap': 106.2, 'bp': 106.1}})
        ev = self.ledger.read()
        exits = [e for e in ev if e['type'] == 'crypto_exit']
        self.assertEqual(len(exits), 1)
        self.assertTrue(exits[0]['reason'].startswith('target'))
        self.assertEqual(len([e for e in ev if e['type'] == 'crypto_fill']), 1)  # same signal bar not re-bought
        self.assertTrue(any('HOURLY PAPER SELL' in x for x in hourly.ping_lines(ev, ev)))

    def test_session_end_sells_and_blocks_buys(self):
        now = et(2026, 12, 16, 23)
        q = {'SOL/USD': {'ap': 102.0, 'bp': 101.9}}
        hourly.run(self.ledger, None, CFG, now, {'SOL/USD': bars(now)}, q)
        later = et(2026, 12, 17, 3)
        hourly.run(self.ledger, None, CFG, later, {'SOL/USD': bars(later)}, q)
        ev = self.ledger.read()
        self.assertTrue([e for e in ev if e['type'] == 'crypto_exit'][0]['reason'].startswith('session end'))
        self.assertEqual(len([e for e in ev if e['type'] == 'crypto_fill']), 1)
        self.assertEqual(engine.positions(ev), {})

    def test_own_ceilings(self):
        day = dict(buys_today=5, open_positions=0, week_realized_usd=0.0, held_pairs=set())
        buy = dict(intent='buy', pair='SOL/USD', qty=0.5, limit_price=100.0)
        self.assertTrue(guard.check_crypto(buy, 'paper', day, ceilings=guard.CRYPTO_HOURLY_CEILINGS)[0])
        self.assertFalse(guard.check_crypto(buy, 'paper', day)[0])  # the trend rule's 2 a day still applies to it
        self.assertFalse(guard.check_crypto(dict(buy, qty=2.0), 'paper', day, ceilings=guard.CRYPTO_HOURLY_CEILINGS)[0])
        self.assertFalse(guard.check_crypto(buy, 'live', day, ceilings=guard.CRYPTO_HOURLY_CEILINGS)[0])


if __name__ == '__main__':
    unittest.main()
