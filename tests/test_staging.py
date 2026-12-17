import unittest

from itl.paper import staging as st


class Entries(unittest.TestCase):
    def test_integer_allocation(self):
        self.assertEqual(st.allocate(5, [0.6, 0.4]), [3, 2])
        self.assertEqual(st.allocate(3, [1 / 3] * 3), [1, 1, 1])
        self.assertIsNone(st.allocate(1, [0.6, 0.4]))  # cannot split one contract

    def test_one_contract_staging_is_infeasible_not_rounded(self):
        p = st.plan_entries('60_40', 1, 100, 99)
        self.assertFalse(p['feasible'])
        self.assertIn('whole contracts', p['reason'])

    def test_add_levels(self):
        p = st.plan_entries('50_50', 2, 100, 99)
        self.assertEqual([l['price'] for l in p['legs']], [100, 99.5])

    def test_no_add_after_invalidation_and_same_bar_conservative(self):
        p = st.plan_entries('50_50', 2, 100, 99)
        sim = st.simulate_entries(p, [(1, 98.9, 100.2)], True, 99)  # touches add and stop in one bar
        self.assertEqual(sim['qty'], 1)
        self.assertEqual(len(sim['missed']), 1)

    def test_add_fills_on_pullback(self):
        p = st.plan_entries('60_40', 5, 100, 99)
        sim = st.simulate_entries(p, [(1, 99.4, 100.1), (2, 99.8, 101)], True, 99)
        self.assertEqual(sim['qty'], 5)
        self.assertAlmostEqual(sim['avg'], (3 * 100 + 2 * 99.5) / 5)
        self.assertAlmostEqual(st.entry_result_r(sim, 100, 99, 102, True), (3 * 2 + 2 * 2.5) / 5)

    def test_short_mirror(self):
        p = st.plan_entries('50_50', 2, 100, 101)
        sim = st.simulate_entries(p, [(1, 99.9, 100.6)], False, 101)
        self.assertEqual(sim['qty'], 2)


class Exits(unittest.TestCase):
    def test_l005_staged_whole_contracts(self):
        marks = [(1, 1.00), (2, 1.16), (3, 1.31), (4, 2.05)]
        r = st.simulate_exits('l005_staged', 4, 1.00, marks)
        self.assertEqual([s['qty'] for s in r['sells']], [2, 1, 1])
        self.assertEqual(r['sells'][-1]['why'], 'runner target')

    def test_breakeven_after_first_trim(self):
        marks = [(1, 1.20), (2, 0.99)]
        r = st.simulate_exits('l005_staged', 4, 1.00, marks)
        self.assertEqual(r['sells'][1]['why'], 'stop/floor')
        self.assertEqual(r['sells'][1]['qty'], 2)

    def test_trail_interpretations_differ(self):
        marks = [(1, 1.20), (2, 1.40), (3, 1.60), (4, 1.42), (5, 1.70)]
        peak = st.simulate_exits('l005_trail_peak', 4, 1.00, marks)
        lock = st.simulate_exits('l005_trail_lock', 4, 1.00, marks)
        self.assertNotEqual(peak['pnl'], lock['pnl'])  # 10% under peak exits at 1.42; locked +10% keeps the runner

    def test_single_contract_variant_notes_impossibility(self):
        r = st.simulate_exits('l005_staged', 1, 1.00, [(1, 1.20)])
        self.assertEqual(r['sells'][0]['qty'], 1)
        self.assertTrue(r['notes'])

    def test_stop_before_any_gain(self):
        r = st.simulate_exits('l005_staged', 2, 1.00, [(1, 0.70)], stop_price=0.75)
        self.assertEqual(r['sells'][0]['why'], 'stop/floor')
        self.assertLess(r['pnl'], 0)


if __name__ == '__main__':
    unittest.main()
