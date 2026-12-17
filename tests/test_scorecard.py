import unittest
from datetime import datetime

from itl.bars import ET
from itl.paper import scorecard


def ts(h, m, d=14):
    return int(datetime(2026, 12, d, h, m, tzinfo=ET).timestamp())


def pair(i, strategy, pnl_dir, t, session='2026-12-14'):
    f = dict(type='paper_fill', profile='paper_research', position_id=f'p{i}', session=session, ts=t, strategy=strategy,
             ticker='SPY', qty=1, premium_total=100.0, fees=0.65)
    proceeds = 150.0 if pnl_dir > 0 else 50.0
    x = dict(type='paper_exit', profile='paper_research', position_id=f'p{i}', session=session, ts=t + 600, qty=1,
             proceeds_total=proceeds, fees=0.65)
    return [f, x]


class Scorecard(unittest.TestCase):
    def test_today_by_setup_and_window(self):
        evs = pair(1, 'orb', 1, ts(10, 0)) + pair(2, 'x2', -1, ts(13, 0)) + pair(3, 'orb', 1, ts(10, 0, 11), '2026-12-11')
        text = scorecard.card(evs, '2026-12-14')
        self.assertIn('Today: 1W-1L, $-2.60', text)
        self.assertIn('orb: 1W-0L, $+48.70', text)
        self.assertIn('afternoon: 0W-1L, $-51.30', text)
        self.assertIn('All time (3 trades): 2W-1L', text)
        self.assertNotIn('Paused', text)

    def test_no_trades_is_fine(self):
        self.assertIn('No paper trades closed today', scorecard.card([], '2026-12-14'))

    def test_pause_after_ten_losing_trades(self):
        evs = []
        for i in range(10):
            evs += pair(i, 'x2', 1 if i < 3 else -1, ts(10, 0, 1 + i))
        evs += pair(99, 'orb', -1, ts(10, 0))
        self.assertEqual(scorecard.paused(evs), {'x2'})
        # research profile has no auto-pause: the card says so instead of pausing
        self.assertIn('Losing after 10+ trades: x2. Still trading', scorecard.card(evs, '2026-12-14'))
        self.assertEqual(scorecard.paused(evs[:18]), set())  # 9 trades: not enough evidence yet


if __name__ == '__main__':
    unittest.main()
