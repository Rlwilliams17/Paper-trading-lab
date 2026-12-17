import unittest
from datetime import date, timedelta

from itl import opportunities as opp
from itl.bars import Bar, et_ts, is_trading_day


def series(n=220, start=date(2026, 1, 5), drift=0.3, vol=5e6, last=None):
    """Steady uptrend; optional replacement for the final bars as (o, h, l, c) tuples."""
    out, d, px = [], start, 100.0
    rows = [(px + i * drift, px + i * drift + 1.5, px + i * drift - 1.5, px + i * drift + 0.2) for i in range(n)]
    if last:
        rows = rows[:-len(last)] + list(last)
    for o, h, l, c in rows:
        while not is_trading_day(d):
            d += timedelta(days=1)
        out.append(Bar(et_ts(d, 9, 30), o, h, l, c, vol, 86400))
        d += timedelta(days=1)
    return out, d


def next_session(d):
    while not is_trading_day(d):
        d += timedelta(days=1)
    return d


def inside_day_series():
    base, _ = series()
    p = base[-2].c
    # wide outside-ish bar then an inside day near the highs
    tail = [(p, p + 3.0, p - 3.0, p + 2.5), (p + 2.4, p + 2.9, p - 1.0, p + 2.7)]
    return series(last=tail)


class Metrics(unittest.TestCase):
    def test_ignores_bars_on_or_after_session(self):
        bars, nxt = series()
        d = bars[-1].et.date()
        m, _ = opp.metrics('X', bars, None, d)
        self.assertEqual(m['last_bar'], str(bars[-2].et.date()))

    def test_short_history_excluded(self):
        bars, nxt = series(n=30)
        m, why = opp.metrics('X', bars, None, next_session(nxt))
        self.assertIsNone(m)
        self.assertIn('60', why)


class Scoring(unittest.TestCase):
    def test_uptrend_inside_day_is_active_long(self):
        bars, nxt = inside_day_series()
        d = next_session(nxt)
        m, _ = opp.metrics('X', bars, None, d)
        r = opp.score(m, None, True)
        self.assertEqual(r['bias'], 'long')
        self.assertEqual(r['state'], 'active')
        self.assertEqual(r['trigger']['level'], round(bars[-1].h, 2))
        self.assertTrue(any(x.startswith('daily 3-1') for x in r['reasons_timing']))

    def test_earnings_next_session_blocks_active(self):
        bars, nxt = inside_day_series()
        d = next_session(nxt)
        m, _ = opp.metrics('X', bars, None, d)
        ec = opp.earnings_context('X', {'X': [(str(d), 'after close')]}, d)
        r = opp.score(m, ec, True)
        self.assertEqual(r['state'], 'lookout')
        self.assertIn('after earnings', r['watch_for'])

    def test_earnings_ahead_is_catalyst(self):
        bars, nxt = inside_day_series()
        d = next_session(nxt)
        ahead = opp.trading_days(d, 7)
        ec = opp.earnings_context('X', {'X': [(str(ahead[3]), 'before open')]}, d)
        self.assertEqual(ec['kind'], 'ahead')
        self.assertEqual(ec['days'], 4)

    def test_unverified_calendar_is_said_plainly(self):
        bars, nxt = inside_day_series()
        d = next_session(nxt)
        m, _ = opp.metrics('X', bars, None, d)
        r = opp.score(m, None, False)
        self.assertTrue(any('not verified' in x for x in r['reasons_timing']))


def chain(spot, rows):
    return dict(spot=spot, contracts=[dict(symbol=f'X{i}', right=rt, strike=k, expiry='2026-12-11', dte=dte, bid=b, ask=a,
                                           open_interest=oi) for i, (rt, k, dte, b, a, oi) in enumerate(rows)])


class Options(unittest.TestCase):
    def test_cheapest_liquid_near_money(self):
        c = chain(100, [('C', 100, 7, 1.9, 2.0, 500), ('C', 102, 7, 0.80, 0.85, 500),
                        ('C', 102, 7, 0.10, 0.50, 500),   # spread too wide
                        ('C', 110, 7, 0.05, 0.06, 500),   # too far OTM
                        ('C', 101, 7, 0.60, 0.62, 10)])   # open interest too low
        f = opp.option_fit(c, 'long', {'paper_1000': 100, 'live_manual_100': 50})
        self.assertEqual(f['cheapest']['strike'], 102)
        self.assertEqual(f['fits'], {'paper_1000': True, 'live_manual_100': False})

    def test_none_fit(self):
        f = opp.option_fit(chain(100, [('P', 100, 30, 1, 2, 500)]), 'short', {'p': 100})
        self.assertFalse(f['ok'])


class Ranking(unittest.TestCase):
    def test_caps_and_overflow(self):
        recs = [dict(ticker=f'A{i}', state='active', total=100 - i, quality=40, timing=60 - i, watch_for=None) for i in range(9)]
        recs += [dict(ticker=f'L{i}', state='lookout', total=30, quality=45 - i, timing=0, watch_for='x') for i in range(6)]
        top, look = opp.rank(recs, 7, 5)
        self.assertEqual([r['ticker'] for r in top], [f'A{i}' for i in range(7)])
        self.assertEqual(len(look), 5)
        self.assertNotIn('A0', [r['ticker'] for r in look])


class Screen(unittest.TestCase):
    def test_end_to_end_with_calendar_down(self):
        bars, nxt = inside_day_series()
        d = next_session(nxt)

        class Down:
            def window(self, dates):
                return {}, [str(x) for x in dates]
        u = dict(sectors={'Tech': ['AAA', 'BBB']}, benchmark='SPY', top_active=7, lookout=5, option_check_top_n=2,
                 min_price=10, min_dollar_volume=5e7)
        profiles = {'paper_1000': dict(starting_cash=1000, max_premium_per_trade_pct=10)}

        def daily_fn(t):
            if t == 'BBB':
                raise IOError('boom')
            return bars, dict(fetched_at=1)
        snap = opp.screen(u, d, 100, daily_fn, lambda t: chain(bars[-1].c, []), Down(), profiles)
        self.assertEqual(snap['screened'], 1)
        self.assertFalse(snap['earnings_calendar']['verified'])
        self.assertEqual(snap['active'][0]['ticker'], 'AAA')
        self.assertIn('BBB: OSError', snap['errors'])
        self.assertFalse(snap['active'][0]['options']['ok'])


if __name__ == '__main__':
    unittest.main()
