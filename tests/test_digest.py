import unittest

from itl import digest


def pick(t, d, lvl, inv, tgt=None, total=100, pattern='inside day, watch both extremes', earnings=None, squeeze=False):
    return dict(ticker=t, bias=d, total=total, earnings=earnings,
                reasons_timing=['volatility squeeze (x)'] if squeeze else [],
                trigger=dict(direction=d, level=lvl, invalidation=inv, target=tgt, pattern=pattern))


SPY = dict(type='briefing', ticker='SPY', session='2026-12-14', trend=dict(lean='down'), regime=dict(drawdown_pct=-9.47),
           scenarios=[dict(direction='bullish', trigger_level=711.43), dict(direction='bearish', trigger_level=701.8)])


class DigestTest(unittest.TestCase):
    def test_short_and_ranked(self):
        opps = dict(session='2026-12-14', active=[
            pick('AAA', 'long', 10, 9, 12, total=90),
            pick('BBB', 'long', 48.44, 47.8, 49.56, total=105, squeeze=True),
            pick('CCC', 'short', 34.15, 34.91, total=100, pattern='3-1-2D potential (mirror)',
                 earnings=dict(date='2026-12-17')),
            pick('DDD', 'short', 5, 6, total=80)],
            lookout=[pick('EEE', 'long', 1, 0.5, total=70)])
        text = digest.build(opps, SPY)
        lines = text.splitlines()
        self.assertEqual(lines[0], 'Mon Dec 14 game plan (research picks, not advice)')
        self.assertIn('SPY downtrend, 9.5% off its high. Bulls above 711.43, bears below 701.80.', lines[1])
        self.assertTrue(lines[4].startswith('1. BBB long over 48.44 | stop 47.80 | target 49.56 | inside day, squeeze'))
        self.assertIn('(against market trend)', lines[4])
        self.assertIn('2. CCC short under 34.15', lines[5])
        self.assertIn('earnings Thu', lines[5])
        self.assertNotIn('against', lines[5])
        self.assertIn('Also watching: DDD down 5.00; EEE up 1.00', text)
        self.assertLess(len(lines), 12)

    def test_empty_and_missing_spy(self):
        self.assertIn('No ranked picks', digest.build(None))
        self.assertIn('SPY read unavailable', digest.build(dict(session='2026-12-14', active=[pick('A', 'long', 1, 0.9)])))

    def test_spy_brief_matches_session(self):
        evs = [dict(SPY, session='2026-12-11'), SPY, dict(type='briefing', ticker='QQQ', session='2026-12-14')]
        self.assertIs(digest.spy_brief(evs, '2026-12-14'), SPY)


if __name__ == '__main__':
    unittest.main()
