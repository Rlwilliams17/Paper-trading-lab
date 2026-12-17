"""V1 M3 scanners: price sweep, break and retest, intraday CHoCH. Shadow-only execution."""
import json
import os
import tempfile
import unittest

from itl.bars import et_ts
from itl.scanners import sweep, retest, choch
from itl.ta import levels as lv
from itl.paper import forward, shadow
from itl.paper.ledger import Ledger
from tests.helpers import D, session

CFG = json.load(open('config/strategies.json'))['strategies']
K = et_ts(D, 4, 0)


def lvls(*pairs):
    return [lv.level(p, k, K) for k, p in pairs]


def setups(evs):
    return [e for e in evs if e.get('type') == 'setup']


class Sweep(unittest.TestCase):
    rows = [(100.5, 100.8, 100.3, 100.6, 1000), (100.6, 100.7, 100.2, 100.3, 1000),
            (100.3, 100.4, 99.7, 99.9, 1500),   # pierces 100.0 support
            (99.9, 100.3, 99.8, 100.2, 1200),   # reclaims
            (100.2, 100.35, 100.1, 100.25, 900), (100.25, 100.4, 100.15, 100.3, 800),
            (100.3, 100.9, 100.25, 100.85, 2000)]  # close above local high 100.4 on volume

    def test_long_sweep_fires_after_reclaim_base_and_breakout(self):
        evs = sweep.scan_session('SPY', D, session(D, self.rows), lvls(('prior_day_low', 100.0), ('prior_day_high', 102.0)), CFG['sweep'])
        s = setups(evs)
        self.assertEqual(len(s), 1)
        self.assertEqual(s[0]['direction'], 'long')
        self.assertEqual(s[0]['status'], 'qualified')
        self.assertEqual(s[0]['sweep_extreme'], 99.7)

    def test_no_sweep_when_level_is_lost_again(self):
        rows = self.rows[:4] + [(100.2, 100.3, 99.8, 99.9, 900)] + self.rows[5:]
        evs = sweep.scan_session('SPY', D, session(D, rows), lvls(('prior_day_low', 100.0), ('prior_day_high', 102.0)), CFG['sweep'])
        self.assertFalse([e for e in setups(evs) if e['direction'] == 'long'])

    def test_level_not_known_yet_is_ignored(self):
        late = [lv.level(100.0, 'swing_low', et_ts(D, 15, 0))]
        evs = sweep.scan_session('SPY', D, session(D, self.rows), late + lvls(('prior_day_high', 102.0)), CFG['sweep'])
        self.assertFalse(setups(evs))


class Retest(unittest.TestCase):
    def test_break_retest_then_close_above_breakout_candle(self):
        rows = [(99.6, 99.9, 99.5, 99.8, 1000), (99.8, 100.3, 99.7, 100.25, 2000),  # breaks 100.0
                (100.25, 100.3, 100.02, 100.1, 900),   # retest holds
                (100.1, 100.6, 100.05, 100.5, 1500)]   # close above breakout high 100.3
        evs = retest.scan_session('SPY', D, session(D, rows), lvls(('prior_day_high', 100.0), ('multi_day_high', 102.0)), CFG['retest'])
        s = setups(evs)
        self.assertEqual(len(s), 1)
        self.assertEqual(s[0]['stop_ref'], 100.02)
        self.assertIn('hypothesis', s[0]['reasons'][-1])

    def test_close_back_below_invalidates(self):
        rows = [(99.6, 99.9, 99.5, 99.8, 1000), (99.8, 100.3, 99.7, 100.25, 2000),
                (100.25, 100.3, 99.8, 99.85, 900), (99.85, 100.6, 99.8, 100.5, 1500)]
        evs = retest.scan_session('SPY', D, session(D, rows), lvls(('prior_day_high', 100.0), ('multi_day_high', 102.0)), CFG['retest'])
        self.assertFalse([e for e in setups(evs) if e['reference']['price'] == 100.0 and e['direction'] == 'long'])


class Choch(unittest.TestCase):
    def test_bullish_choch_after_downtrend_and_higher_low(self):
        # zig-zag down (LH/LL), then a higher low, then a close above the last swing high
        path = [105, 104, 103, 104, 104.5, 103.5, 102, 101, 102, 103, 102.2, 100.5, 100, 101, 101.8, 101.2, 100.8,
                101.3, 102.0, 102.5, 103.5]
        rows = [(c, c + 0.2, c - 0.2, c, 1000) for c in path]
        evs = choch.scan_session('SPY', D, session(D, rows), lvls(('prior_day_high', 110.0)), CFG['choch'])
        s = [e for e in setups(evs) if e['direction'] == 'long']
        self.assertEqual(len(s), 1)
        self.assertIn('failed lower low', s[0]['reasons'][1])


class ShadowOnly(unittest.TestCase):
    def test_shadow_strategies_never_order_but_get_shadow_records(self):
        L = Ledger(os.path.join(tempfile.mkdtemp(), 'l.jsonl'))
        prof = json.load(open('tests/fixture_profiles.json'))['profiles']
        s = dict(id='sw', type='setup', status='qualified', strategy='sweep', variant='base', ticker='SPY', direction='long',
                 session='2026-11-24', decided_at=1000, execution='shadow', entry_ref=600, stop_ref=599)
        forward.process(L, [s], lambda t: (_ for _ in ()).throw(AssertionError('no chain for shadow-only')), prof, {}, 1100)
        self.assertEqual(L.read(), [])
        shadow.record(L, [s], None, 'paper_1000', prof['paper_1000'], {}, 1100)
        o = L.of('shadow_open')[0]
        self.assertIn('shadow-only', o['not_executed'][0])
        self.assertFalse(o['executed'])


if __name__ == '__main__':
    unittest.main()
