import unittest
from datetime import date

from itl import briefing as brf
from itl.bars import Bar, et_ts
from tests.helpers import session


def daily_series(closes, start=date(2026, 8, 3)):
    from datetime import timedelta
    from itl.bars import is_trading_day
    out, d = [], start
    for c in closes:
        while not is_trading_day(d):
            d += timedelta(days=1)
        out.append(Bar(et_ts(d, 9, 30), c, c + 1, c - 1, c, 1e6, 86400))
        d += timedelta(days=1)
    return out


class Briefing(unittest.TestCase):
    def test_regime_labels(self):
        self.assertEqual(brf.regime(daily_series([100] * 30 + [85]))['label'], 'correction (>=10% off high)')
        self.assertEqual(brf.regime(daily_series([100] * 30 + [79]))['label'], 'bear (>=20% off high)')
        self.assertEqual(brf.regime(daily_series([100] * 5))['label'], 'unknown')

    def test_event_day_is_flagged(self):
        b = brf.brief_ticker('SPY', [], daily_series([100] * 30), date(2027, 1, 13), 0)
        self.assertEqual(b['events'][0]['kind'], 'cpi')
        self.assertIn('CPI inflation report at 8:30 AM ET today', ' '.join(b['observations']))

    def test_holiday_is_no_trade(self):
        b = brf.brief_ticker('SPY', [], daily_series([100] * 30), date(2026, 11, 26), 0)
        self.assertIn('market closed today', b['no_trade'])

    def test_scenarios_use_prior_day_and_ignore_future_daily(self):
        daily = daily_series([100 + i * 0.1 for i in range(60)])
        d = date(2026, 11, 24)
        prior = session(date(2026, 11, 23), [(105, 106, 104, 105.5, 1000)] * 78)
        pre = session(d, [(105.6, 105.8, 105.4, 105.7, 100)] * 6, start=(9, 0))
        future = [Bar(et_ts(d, 9, 30), 1, 999, 0.5, 500, 1, 86400)]  # today's daily bar must be ignored
        b = brf.brief_ticker('SPY', prior + pre, daily + future, d, et_ts(d, 9, 29))
        self.assertEqual(b['levels']['prior_day_high'], 106)
        self.assertEqual(b['levels']['premarket_high'], 105.8)
        self.assertIn('inside the prior day range', ' '.join(b['observations']))
        self.assertEqual(b['scenarios'][0]['trigger_level'], 106)
        self.assertTrue(any('stale data' in n for n in b['no_trade']))  # daily series ends in October here

    def test_lifecycle(self):
        sc = dict(direction='bullish')
        s_rej = dict(ticker='SPY', direction='long', status='rejected', decided_at=2)
        s_ok = dict(ticker='SPY', direction='long', status='qualified', decided_at=3)
        self.assertEqual(brf.lifecycle(sc, 'SPY', [], False)[0], 'monitoring')
        self.assertEqual(brf.lifecycle(sc, 'SPY', [], True)[0], 'expired, no trigger')
        self.assertEqual(brf.lifecycle(sc, 'SPY', [s_rej], True)[0], 'triggered but rejected')
        self.assertEqual(brf.lifecycle(sc, 'SPY', [s_rej, s_ok], True)[0], 'triggered (qualified setup)')

    def test_text_summary_short(self):
        daily = daily_series([100] * 30)
        b = brf.brief_ticker('QQQ', [], daily, date(2026, 11, 24), 0)
        txt = brf.text_summary([b])
        self.assertTrue(txt.startswith('QQQ 2026-11-24'))
        self.assertLess(len(txt.splitlines()), 12)


if __name__ == '__main__':
    unittest.main()


class BriefingEveningBefore(unittest.TestCase):
    def test_targets_found_when_built_the_night_before(self):
        daily = daily_series([100 + (i % 10) for i in range(60)])
        d = daily[-1].et.date()
        from itl.bars import previous_trading_day
        nd = d
        from datetime import timedelta
        from itl.bars import is_trading_day
        nd = d + timedelta(days=1)
        while not is_trading_day(nd):
            nd += timedelta(days=1)
        prior = session(d, [(104, 105, 103, 104, 1)] * 78)
        b = brf.brief_ticker('SPY', prior, daily, nd, et_ts(d, 20, 0))
        self.assertIsNotNone(b['scenarios'][0]['target'])
        self.assertIsNotNone(b['scenarios'][1]['target'])
