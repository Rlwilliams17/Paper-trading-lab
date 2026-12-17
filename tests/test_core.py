import unittest
from datetime import date

from itl.bars import Bar, is_rth, is_trading_day, et_ts, session_close
from itl.ta import indicators as ind, strat
from itl.ta.opening_range import opening_range
from tests.helpers import D, session, flat


def B(o, h, l, c, v=1, ts=0):
    return Bar(ts, o, h, l, c, v)


class Strat(unittest.TestCase):
    def test_types(self):
        p = B(10, 11, 9, 10)
        self.assertEqual(strat.classify(p, B(10, 10.5, 9.5, 10)), '1')
        self.assertEqual(strat.classify(p, B(10, 11.5, 9.5, 9.6)), '2U')  # red candle can be 2U
        self.assertEqual(strat.classify(p, B(10, 10.5, 8.5, 10.4)), '2D')
        self.assertEqual(strat.classify(p, B(10, 12, 8, 10)), '3')

    def test_equality_is_strict_by_default(self):
        p = B(10, 11, 9, 10)
        self.assertEqual(strat.classify(p, B(10, 11, 9, 10)), '1')
        self.assertEqual(strat.classify(p, B(10, 11, 9, 10), strict=False), '3')

    def test_daily_candidates_use_completed_bars_only(self):
        d = [B(10, 11, 9, 10), B(10, 12, 8, 11), B(11, 11.5, 8.5, 9)]  # x, 3, 1  -> 3-1 prefix
        c = strat.daily_candidates(d)
        longs = [x for x in c if x['direction'] == 'long']
        self.assertEqual(longs[0]['pattern'], '3-1-2U potential')
        self.assertEqual(longs[0]['trigger'], 11.5)
        self.assertEqual(longs[0]['target'], 12)


class Indicators(unittest.TestCase):
    def test_sma_ema(self):
        xs = [1, 2, 3, 4, 5]
        self.assertEqual(ind.sma(xs, 3), [None, None, 2, 3, 4])
        e = ind.ema(xs, 3)
        self.assertEqual(e[:2], [None, None])
        self.assertAlmostEqual(e[2], 2)
        self.assertAlmostEqual(e[3], 3)  # 4*0.5 + 2*0.5

    def test_rsi_bounds_and_wilder(self):
        up = list(range(1, 30))
        self.assertEqual(ind.rsi(up)[-1], 100.0)
        r = ind.rsi([44.34, 44.09, 44.15, 43.61, 44.33, 44.83, 45.10, 45.42, 45.84, 46.08, 45.89, 46.03, 45.61, 46.28, 46.28])
        self.assertAlmostEqual(r[14], 70.46, places=1)  # Wilder's classic example

    def test_vwap_resets_each_session(self):
        a = session(D, [(10, 10, 10, 10, 100), (20, 20, 20, 20, 100)])
        b = session(date(2026, 11, 25), [(30, 30, 30, 30, 50)])
        v = ind.session_vwap(a + b)
        self.assertEqual(v, [10, 15, 30])

    def test_no_lookahead_indicators(self):
        xs = [float(i % 7) for i in range(60)]
        full = ind.ema(xs, 8)
        part = ind.ema(xs[:40], 8)
        self.assertEqual(full[:40], part)


class Session(unittest.TestCase):
    def test_holiday_and_early_close(self):
        self.assertFalse(is_trading_day(date(2026, 11, 26)))  # Thanksgiving
        self.assertEqual(session_close(date(2026, 11, 27)).hour, 13)
        late = Bar(et_ts(date(2026, 11, 27), 13, 0), 1, 1, 1, 1, 1)
        self.assertFalse(is_rth(late))
        pre = Bar(et_ts(D, 9, 25), 1, 1, 1, 1, 1)
        self.assertFalse(is_rth(pre))

    def test_opening_range(self):
        bars = session(D, [(100, 101, 99.5, 100.5, 10), (100.5, 102, 100, 101, 10), (101, 101.5, 98, 99, 10), (99, 99, 99, 99, 1)])
        r, why = opening_range(bars, D, bars[-1].end)
        self.assertEqual((r['high'], r['low']), (102, 98))
        r, why = opening_range(bars[:2], D, bars[1].end)
        self.assertIsNone(r)
        r, why = opening_range(bars, D, et_ts(D, 9, 44))
        self.assertEqual(why, 'range not complete yet')
        gap = bars[:1] + bars[2:]
        r, why = opening_range(gap, D, bars[-1].end)
        self.assertIn('missing 1', why)


if __name__ == '__main__':
    unittest.main()
