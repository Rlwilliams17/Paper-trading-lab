"""Paper research environment (owner decision, 2026-12-15): no count/open/loss caps, fixed size, liquidity cap."""
import json
import unittest

from itl import perf
from itl.paper import forward, risk
from tests import test_v1_m1 as m1

CFG = json.load(open('config/profiles.json'))['profiles']
R = CFG['paper_research']


def payload(bid, ask, oi=5000, tickers=('SPY',)):
    return dict(timestamp='2026-11-24 10:05:00', data=dict(current_price=600.0, options=[
        dict(option='SPY261124C00600000', bid=bid, ask=ask, open_interest=oi, volume=100, iv=0.12),
        dict(option='SPY261124P00600000', bid=bid, ask=ask, open_interest=oi, volume=100, iv=0.12)]))


class Research(m1.Base):
    def run_setups(self, setups, oi=5000, profiles=None):
        fn = lambda t: (payload(0.40, 0.42, oi), dict(fetched_at=1000, delay='fixture'))
        forward.process(self.L, setups, fn, profiles or {'paper_research': R, 'paper_2500': CFG['paper_2500']}, m1.OPT, 1200)
        return self.L.of('paper_fill')

    def test_every_distinct_opportunity_fills_with_the_same_size(self):
        tickers = ['SPY', 'QQQ', 'IWM', 'AAPL', 'MSFT', 'NVDA', 'AMD']
        setups = [m1.setup(f's{i}', ticker=t, t=1000 + i) for i, t in enumerate(tickers)]
        fills = self.run_setups(setups)
        self.assertEqual(len(fills), 7)  # more than the old 5 a day and 2 open
        self.assertEqual({f['profile'] for f in fills}, {'paper_research'})  # retired profile gets nothing
        self.assertEqual({f['qty'] for f in fills}, {23})  # $1,000 / ($42 + $0.65) = 23 contracts each

    def test_duplicates_still_merge(self):
        fills = self.run_setups([m1.setup('a'), m1.setup('b', 'orb', 'plain', t=1100)])
        self.assertEqual(len(fills), 1)
        self.assertEqual(len(self.L.of('merged')), 1)

    def test_liquidity_cap_from_open_interest(self):
        fills = self.run_setups([m1.setup('a')], oi=100, profiles={'paper_research': R})
        self.assertEqual(fills[0]['qty'], 10)  # 10% of 100 open interest

    def test_setup_already_resolved_is_logged_as_missed(self):
        fn = lambda t: (payload(0.40, 0.42), dict(fetched_at=1000, delay='fixture'))
        outs = {'a': dict(result='target', exit_ts=1100)}
        forward.process(self.L, [m1.setup('a')], fn, {'paper_research': R}, m1.OPT, 1200, outcomes=outs)
        self.assertEqual(self.L.of('paper_fill'), [])
        e = self.L.of('eligibility')[0]
        self.assertTrue(e['missed_by_timing'])
        self.assertIn('already hit target', e['reasons'][0])

    def test_no_loss_or_count_gates(self):
        st = dict(cash=50000, equity_basis=50000, equity_sod=100000, open_premium=40000, realized_today=-50000,
                  trades_today=40, loss_streak=12, halted=False)
        self.assertEqual(risk.check(R, st, 1000), (True, []))
        self.assertFalse(risk.should_halt(R, st))
        self.assertFalse(risk.check(R, dict(st, cash=500), 1000)[0])  # cash still real
        self.assertFalse(risk.check(CFG['live_manual_150'], dict(st, cash=150, equity_basis=150, equity_sod=150, realized_today=0,
                                                                 trades_today=1, loss_streak=0, open_premium=0), 30)[0])

    def test_blockers_explain_why_not_trading(self):
        evs = [dict(type='setup', id='x', strategy='x2'),
               dict(type='eligibility', setup_id='x', ok=False, reasons=['no contract passed the filters', 'spread 30% > 15%'])]
        b = perf.blockers(evs, {'strategies': {'orb': {'enabled': False}, 'sweep': {'enabled': True, 'execution': 'shadow'}}})
        self.assertEqual(b['x2'], {'no contract passed the filters': 1})
        self.assertIn('strategy switched off in config', b['orb'])
        self.assertIn('shadow-only in config', b['sweep'])


if __name__ == '__main__':
    unittest.main()
