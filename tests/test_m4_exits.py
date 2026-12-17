"""V1 M4: exit-rule variants (shadow only) against the unchanged baseline."""
import os
import tempfile
import unittest

from itl.paper import exits, shadow, scorecard
from itl.paper.ledger import Ledger
from itl.paper.outcomes import evaluate
from tests.helpers import D, session, flat
from tests import test_v1_m1 as m1


def mk(rows, decided_idx=5, target=102.0):
    bars = flat(D, decided_idx, 100.0) + session(D, rows, start=(9, 30 + 5 * decided_idx))
    s = dict(id='s1', strategy='x2', ticker='SPY', direction='long', status='qualified', entry_ref=100.0, stop_ref=99.0,
             decided_at=bars[decided_idx].ts, target=dict(price=target))
    return s, bars


V = exits.VARIANTS


class Variants(unittest.TestCase):
    def test_baseline_matches_the_paper_outcome(self):
        s, bars = mk([(100, 100.5, 99.6, 100.2, 1)] * 3 + [(100.2, 102.1, 100.1, 102, 1)])
        r = exits.simulate(s, bars, V['baseline'])
        o = evaluate(s, [b for b in bars if b.ts >= s['decided_at']])
        self.assertEqual((r['r'], r['reason']), (o['r'], o['result']))

    def test_breakeven_turns_a_round_trip_into_zero(self):
        s, bars = mk([(100, 101.1, 99.8, 101, 1), (101, 101, 100.5, 100.6, 1), (100.6, 100.6, 98.5, 98.8, 1)])
        self.assertEqual(exits.simulate(s, bars, V['baseline'])['r'], -1.0)
        r = exits.simulate(s, bars, V['be_after_1r'])
        self.assertEqual((r['r'], r['reason']), (0.0, 'breakeven stop'))
        h = exits.simulate(s, bars, V['half_1r_be'])
        self.assertEqual(h['r'], 0.5)  # half banked at +1R, rest out at breakeven

    def test_same_bar_stop_beats_partial(self):
        s, bars = mk([(100, 101.2, 98.9, 99, 1)])
        self.assertEqual(exits.simulate(s, bars, V['half_1r_be'])['r'], -1.0)

    def test_half_then_target(self):
        s, bars = mk([(100, 101.1, 99.8, 101, 1), (101, 102.2, 100.9, 102, 1)])
        self.assertEqual(exits.simulate(s, bars, V['half_1r_be'])['r'], 1.5)

    def test_ema_runner_rides_past_the_target(self):
        rows = [(100 + i * 0.5, 100.6 + i * 0.5, 99.9 + i * 0.5, 100.5 + i * 0.5, 1) for i in range(8)] + [(104, 104, 101.5, 101.6, 1)]
        s, bars = mk(rows)
        base = exits.simulate(s, bars, V['baseline'])
        run = exits.simulate(s, bars, V['half_1r_ema8'])
        self.assertEqual(base['reason'], 'target')
        self.assertEqual(run['reason'], '8 EMA trail')
        self.assertGreater(run['r'], 1.0)

    def test_time_exit(self):
        s, bars = mk([(100, 100.4, 99.7, 100.1, 1)] * 8)
        r = exits.simulate(s, bars, V['time_30m'])
        self.assertEqual(r['reason'], 'time 30m')
        self.assertLess(r['exit_ts'] - s['decided_at'], 40 * 60)

    def test_events_compare_and_line(self):
        s, bars = mk([(100, 101.1, 99.8, 101, 1), (101, 101, 100.5, 100.6, 1), (100.6, 100.6, 98.5, 98.8, 1)])
        evs = exits.events_for(s, bars, str(D))
        self.assertEqual({e['variant'] for e in evs}, set(V))
        self.assertTrue(all('HYPOTHETICAL' in e['measure'] for e in evs))
        c = exits.compare(evs)['x2']
        self.assertEqual(c['be_after_1r']['delta_r'], 1.0)
        self.assertIn('too small', exits.line(evs))


class OptionMarks(m1.Base):
    def test_marks_feed_option_exit_variants(self):
        real = shadow._session_of
        shadow._session_of = lambda ts: '2026-11-24'
        try:
            a = m1.setup('a')
            m1.forward.process(self.L, [a], self.chains(), m1.PROFILES, m1.OPT, 1200)
            shadow.record(self.L, [a], self.chains(), m1.P, m1.PROFILES[m1.P], m1.OPT, 1200)
            o = self.L.of('shadow_open')[0]
            self.assertEqual(o['pricing'], 'option quote')
            shadow.manage(self.L, {}, self.chains(0.50, 0.52), m1.PROFILES[m1.P], 1500, False)  # +19% mark, still open
            self.assertEqual(len(self.L.of('shadow_mark')), 1)
            self.assertEqual(self.L.of('shadow_exit'), [])
            shadow.manage(self.L, {'a': dict(result='stop', r=-1.0)}, self.chains(0.30, 0.32), m1.PROFILES[m1.P], 1800, False)
            ex = self.L.of('shadow_exit')[0]
            v = ex['exit_variants']
            self.assertLess(ex['pnl'], 0)
            self.assertGreater(v['l005_staged'], v['all_out_20'])  # +19% mark: staged sold half at +15%, +20% never hit
            line = shadow.variant_line(self.L.read())
            self.assertIn('n=1, too small', line)
            self.assertIn('Option exit variants', scorecard.card(self.L.read(), '2026-11-24', m1.P))
        finally:
            shadow._session_of = real


if __name__ == '__main__':
    unittest.main()
