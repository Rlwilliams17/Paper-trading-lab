"""V1 M2 context layer: causal tags, confluence, market regime, priority use."""
import unittest
from datetime import date, timedelta

from itl.bars import Bar, et_ts
from itl.ta import context
from itl.paper import priority
from tests.helpers import session

D0 = date(2026, 11, 20)  # Fri
DAYS = [date(2026, 11, 20), date(2026, 11, 23), date(2026, 11, 24)]


def rising(d, n=40, start=100.0, step=0.05, vol=1000):
    return session(d, [(start + i * step, start + i * step + 0.1, start + i * step - 0.1, start + i * step + 0.04, vol)
                       for i in range(n)])


def daily(n=60, start=50.0, step=0.5, end=date(2026, 11, 23)):
    out, d = [], end - timedelta(days=n * 2)
    while len(out) < n:
        d += timedelta(days=1)
        if d.weekday() < 5:
            p = start + len(out) * step
            out.append(Bar(et_ts(d, 9, 30), p, p + 1, p - 1, p + 0.5, 1e6, interval=86400))
    return out


class Context(unittest.TestCase):
    def setUp(self):
        self.bars = rising(DAYS[0]) + rising(DAYS[1]) + rising(DAYS[2], vol=1000)
        # decision bar on the last day has 3x volume
        last = [b for b in self.bars if b.et.date() == DAYS[2]]
        i = self.bars.index(last[29])
        b = self.bars[i]
        self.bars[i] = Bar(b.ts, b.o, b.h, b.l, b.c, 3000, interval=300)
        self.setup = dict(direction='long', decided_at=last[29].end, entry_ref=last[29].c, tags=['orb_aligned'])

    def test_tags_are_causal_and_count_confluence(self):
        t = context.tags(self.setup, self.bars, daily(), dict(spy_trend='up'))
        self.assertEqual(t['rvol'], 3.0)
        self.assertEqual(t['rvol_sessions'], 2)
        self.assertEqual(t['trend_daily'], 'up')
        self.assertEqual(t['trend_15m'], 'up')
        self.assertIn('rvol', t['supports'])
        self.assertIn('market', t['supports'])
        self.assertIn('orb', t['supports'])
        self.assertEqual(t['confluence'], len(t['supports']))
        # adding future bars must not change anything
        future = self.bars + rising(DAYS[2] + timedelta(days=1), vol=99999)
        self.assertEqual(context.tags(self.setup, future, daily(), dict(spy_trend='up')), t)

    def test_short_counts_the_other_way(self):
        t = context.tags(dict(self.setup, direction='short'), self.bars, daily(), dict(spy_trend='up'))
        self.assertNotIn('market', t['supports'])
        self.assertNotIn('trend', t['supports'])

    def test_market_regime(self):
        spy, rsp = daily(), daily(step=0.6)
        vix = [Bar(b.ts, 22, 23, 21, 22.5, 0, interval=86400) for b in daily()]
        m = context.market(spy, rsp, vix, date(2026, 11, 24))
        self.assertEqual(m['spy_trend'], 'up')
        self.assertEqual(m['vix_state'], 'elevated')
        self.assertEqual(m['breadth'], 'broad')

    def test_fib_levels_follow_the_swing(self):
        f = context.fib_levels(daily(n=20))
        self.assertTrue(f[0.382] > f[0.5] > f[0.618])  # up-swing: retracements measured down from the high

    def test_priority_prefers_more_context(self):
        a = dict(id='a', ticker='AAA', direction='long', strategy='x2', variant='base', decided_at=1, r_multiple=3, context=dict(confluence=1))
        b = dict(id='b', ticker='BBB', direction='long', strategy='x2', variant='base', decided_at=2, r_multiple=2, context=dict(confluence=4))
        self.assertEqual(priority.clusters([a, b])[0]['leader']['id'], 'b')


if __name__ == '__main__':
    unittest.main()
