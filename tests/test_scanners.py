import json
import unittest

from itl.scanners import orb, x2
from itl.ta import levels as lv
from tests.helpers import D, PD, session, flat

CFG = json.load(open('config/strategies.json'))['strategies']


def lvl(price, kind):
    return lv.level(price, kind, 0)


def orb_day(trigger_vol=2000):
    rows = [(100, 101, 99, 100.5, 1000), (100.5, 101, 99.5, 100, 1000), (100, 100.8, 99.2, 100.2, 1000),  # range 99-101
            (100.2, 100.9, 100, 100.6, 900),        # inside
            (100.6, 101.6, 100.5, 101.5, trigger_vol),  # close above 101 -> trigger if vol > 900
            (101.5, 106, 101.4, 105.8, 1500)]       # runs to target
    return session(D, rows)


class ORB(unittest.TestCase):
    def setUp(self):
        self.levels = [lvl(105, 'prior_day_high'), lvl(95, 'prior_day_low')]

    def test_plain_long_trigger(self):
        ev = orb.scan_session('SPY', D, orb_day(), self.levels, CFG['orb'])
        s = [e for e in ev if e['type'] == 'setup']
        self.assertEqual(len(s), 1)
        e = s[0]
        self.assertEqual((e['variant'], e['direction'], e['entry_ref'], e['stop_ref']), ('plain', 'long', 101.5, 100.5))
        self.assertEqual(e['target']['price'], 105)
        self.assertEqual(e['r_multiple'], 3.5)
        self.assertEqual(e['status'], 'qualified')

    def test_volume_must_be_strictly_greater(self):
        ev = orb.scan_session('SPY', D, orb_day(trigger_vol=900), self.levels, CFG['orb'])
        self.assertFalse([e for e in ev if e['type'] == 'setup' and e['bar_ts'] == orb_day()[4].ts])
        self.assertTrue([e for e in ev if e['type'] == 'near_miss'])

    def test_no_signal_inside_range_window(self):
        bars = orb_day()[:3]
        ev = orb.scan_session('SPY', D, bars, self.levels, CFG['orb'])
        self.assertFalse([e for e in ev if e['type'] == 'setup'])

    def test_bounce_requires_support_touch(self):
        ev = orb.scan_session('SPY', D, orb_day(), self.levels, CFG['orb'])
        self.assertFalse([e for e in ev if e.get('variant') == 'bounce'])
        levels = self.levels + [lvl(99.0, 'premarket_low')]
        ev = orb.scan_session('SPY', D, orb_day(), levels, CFG['orb'])
        b = [e for e in ev if e.get('variant') == 'bounce']
        self.assertEqual(len(b), 1)
        self.assertIn('premarket_low', b[0]['reasons'][-1])

    def test_insufficient_room_is_rejected_not_hidden(self):
        levels = [lvl(102, 'prior_day_high')]
        ev = orb.scan_session('SPY', D, orb_day(), levels, CFG['orb'])
        s = [e for e in ev if e['type'] == 'setup'][0]
        self.assertEqual(s['status'], 'rejected')
        self.assertTrue(any('below 2.0R' in r for r in s['rejections']))

    def test_future_levels_not_used(self):
        future = lv.level(104, 'swing_high', known_at=orb_day()[-1].end + 3600)
        ev = orb.scan_session('SPY', D, orb_day(), self.levels + [future], CFG['orb'])
        s = [e for e in ev if e['type'] == 'setup'][0]
        self.assertEqual(s['target']['price'], 105)

    def test_one_signal_per_direction_variant(self):
        bars = orb_day() + session(D, [(105.8, 106.5, 105.5, 106.4, 3000)], start=(10, 0))
        ev = orb.scan_session('SPY', D, bars, self.levels, CFG['orb'])
        self.assertEqual(len([e for e in ev if e['type'] == 'setup' and e['variant'] == 'plain']), 1)


def x2_day(second_vol=2000, invalidate=False):
    rows = [(99, 99.5, 98.8, 99.4, 1000), (99.4, 100.4, 99.3, 99.9, 1500),  # first wick above 100 (PDH)
            (99.9, 100.3, 99.98, 100.2, 800),   # base above 100 (within tolerance)
            (100.2, 100.35, 100.0, 100.1, 700)]  # base
    if invalidate:
        rows.append((100.1, 100.1, 99.0, 99.2, 900))  # closes back below -> reset
    rows.append((100.1, 100.9, 100.05, 100.8, second_vol))  # close > base high 100.4 with volume
    rows.append((100.8, 102.2, 100.7, 102.1, 1200))
    return session(D, rows)


class X2(unittest.TestCase):
    def setUp(self):
        self.levels = [lvl(100, 'prior_day_high'), lvl(102, 'swing_high'), lvl(97, 'prior_day_low')]

    def test_full_sequence(self):
        ev = x2.scan_session('QQQ', D, x2_day(), self.levels, CFG['x2'])
        s = [e for e in ev if e['type'] == 'setup']
        self.assertEqual(len(s), 1)
        self.assertEqual((s[0]['direction'], s[0]['entry_ref'], s[0]['stop_ref']), ('long', 100.8, 100.05))
        self.assertEqual(s[0]['target']['price'], 102)
        self.assertEqual(s[0]['status'], 'qualified')

    def test_no_rising_volume_no_setup(self):
        ev = x2.scan_session('QQQ', D, x2_day(second_vol=500)[:-1], self.levels, CFG['x2'])
        self.assertFalse([e for e in ev if e['type'] == 'setup'])

    def test_single_break_is_not_x2(self):
        rows = [(99, 99.5, 98.8, 99.4, 1000), (99.4, 100.9, 99.3, 100.8, 3000)]  # one decisive break
        ev = x2.scan_session('QQQ', D, session(D, rows), self.levels, CFG['x2'])
        self.assertFalse([e for e in ev if e['type'] == 'setup'])

    def test_invalidated_base_resets(self):
        ev = x2.scan_session('QQQ', D, x2_day(invalidate=True), self.levels, CFG['x2'])
        self.assertTrue([e for e in ev if e.get('state') == 'base_invalidated'])
        self.assertFalse([e for e in ev if e['type'] == 'setup'])  # sequence must restart from a new first attempt

    def test_no_lookahead_prefix_stability(self):
        full = x2_day()
        a = [e for e in x2.scan_session('QQQ', D, full, self.levels, CFG['x2']) if e['type'] == 'setup']
        b = [e for e in x2.scan_session('QQQ', D, full[:5], self.levels, CFG['x2']) if e['type'] == 'setup']
        self.assertEqual(a[0]['decided_at'], b[0]['decided_at'])
        self.assertEqual(a[0]['entry_ref'], b[0]['entry_ref'])


if __name__ == '__main__':
    unittest.main()
