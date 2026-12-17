import json
import os
import tempfile
import unittest

from itl.paper.ledger import Ledger
from itl.paper import risk, engine
from itl.paper.outcomes import evaluate, summarize
from itl.options.chain import eligible
from itl.journal import source_events as se
from tests.helpers import D, session

# Engine tests use a frozen copy so the owner can edit config/profiles.json freely.
PROFILES = json.load(open('tests/fixture_profiles.json'))['profiles']
OPT_CFG = dict(dte_min=0, dte_max=7, max_spread_pct=15, max_otm_pct=3, min_open_interest=100, max_quote_age_s=1800)


def contract(sym, right, strike, bid, ask, dte=5, oi=500):
    return dict(symbol=sym, right=right, strike=strike, bid=bid, ask=ask, dte=dte, open_interest=oi, multiplier=100,
                expiry='2026-12-04', fetched_at=None, feed='fixture', quote_asof='fixture')


class Ledgers(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), 'l.jsonl')
        self.L = Ledger(self.path)

    def test_dedupe_and_source_guard(self):
        ev = dict(type='setup', x=1)
        self.assertIsNotNone(self.L.append(ev))
        self.assertIsNone(self.L.append(ev))
        with self.assertRaises(ValueError):
            self.L.append(dict(type='source_observation', counts_as_validated=True))

    def test_paper_fill_at_ask_exit_at_bid_with_fees(self):
        prof = PROFILES['paper_1000']
        c = contract('SPY261204C00700000', 'C', 700, 0.80, 0.85)
        f = engine.open_position(self.L, 'paper_1000', prof, dict(id='s1'), c, 1, str(D), 1)
        self.assertEqual(f['type'], 'paper_fill')
        self.assertEqual(f['premium_total'], 85.0)
        big = engine.open_position(self.L, 'paper_1000', prof, dict(id='s2'), contract('B', 'C', 1, 0.95, 1.00), 1, str(D), 1)
        self.assertEqual(big['type'], 'no_trade')  # $100.65 > 10% per-trade cap
        engine.close_position(self.L, 'paper_1000', prof, f, 1.20, str(D), 2, 'target')
        st = risk.account_state(prof, self.L.of('paper_fill', 'paper_exit', 'cash', profile='paper_1000'), str(D))
        self.assertEqual(st['cash'], round(1000 - 85 - 0.65 + 120 - 0.65, 2))
        self.assertEqual(st['open_premium'], 0)

    def test_deposits_are_not_pnl(self):
        prof = PROFILES['paper_1000']
        self.L.append(dict(type='cash', profile='paper_1000', amount=500, session=str(D), ts=0))
        st = risk.account_state(prof, self.L.of('cash', 'paper_fill', 'paper_exit', profile='paper_1000'), str(D))
        self.assertEqual((st['cash'], st['realized_today']), (1500, 0))

    def test_daily_loss_halts_and_blocks(self):
        prof = PROFILES['paper_1000']
        c = contract('X', 'C', 1, 0.80, 0.85)
        f = engine.open_position(self.L, 'paper_1000', prof, dict(id='a'), c, 1, str(D), 1)
        engine.close_position(self.L, 'paper_1000', prof, f, 0.30, str(D), 2, 'stop')
        f2 = engine.open_position(self.L, 'paper_1000', prof, dict(id='b'), c, 1, str(D), 3)
        self.assertEqual(f2['type'], 'paper_fill')  # one loss of about $56 < 6% cap
        engine.close_position(self.L, 'paper_1000', prof, f2, 0.0, str(D), 4, 'stop')
        self.assertTrue(self.L.of('halt', profile='paper_1000'))
        f3 = engine.open_position(self.L, 'paper_1000', prof, dict(id='c'), c, 1, str(D), 5)
        self.assertEqual(f3['type'], 'no_trade')
        self.assertTrue(any('halted' in r for r in f3['reasons']))


class Affordability(unittest.TestCase):
    """L016 fixtures: MU strangles are $388 and $402; neither fits $100 live, $402 breaks the paper cap."""

    def test_100_live_rejects_mu_legs(self):
        prof = PROFILES['live_manual_100']
        budget = prof['starting_cash'] * prof['max_premium_per_trade_pct'] / 100
        chain = dict(spot=640.0, contracts=[contract('MU780C', 'C', 780, 1.90, 1.94), contract('MU500P', 'P', 500, 2.04, 2.08)])
        pick, ok, rej = eligible(chain, 'long', dict(OPT_CFG, max_otm_pct=50), budget, prof['fee_per_contract'])
        self.assertIsNone(pick)
        self.assertTrue(any('budget' in r for r in rej['MU780C']))

    def test_strangle_debits_vs_profiles(self):
        mu23 = [se.leg('C', 870, '2026-11-30', 1, 1.76), se.leg('P', 540, '2026-11-30', 1, 2.12)]
        mu27 = [se.leg('C', 780, '2026-12-04', 1, 1.94), se.leg('P', 500, '2026-12-04', 1, 2.08)]
        self.assertEqual(se.debit(mu23), 388.0)
        self.assertEqual(se.debit(mu27), 402.0)
        self.assertEqual(se.strangle_breakevens(780, 500, 4.02), (495.98, 784.02))
        paper = PROFILES['paper_1000']
        st = dict(cash=1000, open_premium=0, realized_today=0, trades_today=0, loss_streak=0, halted=False, equity_basis=1000)
        ok, why = risk.check(paper, st, 402 + 2 * paper['fee_per_contract'])
        self.assertFalse(ok)
        live = PROFILES['live_manual_100']
        st100 = dict(st, cash=100, equity_basis=100)
        self.assertFalse(risk.check(live, st100, 388)[0])

    def test_whole_contracts_only(self):
        chain = dict(spot=100.0, contracts=[contract('C1', 'C', 100, 0.60, 0.65)])
        pick, ok, rej = eligible(chain, 'long', OPT_CFG, 100, 0.65)
        self.assertEqual(pick['qty'], 1)  # 1 x $65.65 fits, 2 do not; never 1.5
        self.assertIsInstance(pick['qty'], int)

    def test_wide_or_missing_quotes_fail(self):
        chain = dict(spot=100.0, contracts=[contract('W', 'C', 100, 0.30, 0.60), contract('N', 'C', 100.5, 0, 0.50)])
        pick, ok, rej = eligible(chain, 'long', OPT_CFG, 500, 0.65)
        self.assertIsNone(pick)
        self.assertTrue(any('spread' in r for r in rej['W']))
        self.assertTrue(any('no bid' in r for r in rej['N']))


class SourceJournal(unittest.TestCase):
    def test_unknown_leg_premium_blocks_combined_return(self):
        legs = [se.leg('C', 735, '2026-12-04', 1, None, reported_pct=247.09), se.leg('P', 390, '2026-12-04', 1, None, reported_pct=-76.97)]
        self.assertIsNone(se.combined_return(legs))

    def test_recaps_excluded(self):
        e = se.source_event('aristotle', 'SPY', 'recap', '2026-11-28', claim='9 of 11 positive')
        self.assertTrue(e['excluded_from_metrics'])
        self.assertFalse(e['counts_as_validated'])


class Outcomes(unittest.TestCase):
    def test_same_bar_stop_and_target_is_stop(self):
        bars = session(D, [(100, 103, 98, 101, 1)])
        s = dict(entry_ref=100, stop_ref=99, target=dict(price=102), direction='long', decided_at=bars[0].ts)
        self.assertEqual(evaluate(s, bars)['result'], 'stop')

    def test_close_mode_and_small_sample_note(self):
        bars = session(D, [(100, 100.5, 98.9, 99.5, 1), (99.5, 102.5, 99.4, 102.2, 1)])
        s = dict(entry_ref=100, stop_ref=99, target=dict(price=102), direction='long', decided_at=bars[0].ts)
        self.assertEqual(evaluate(s, bars, 'touch')['result'], 'stop')
        self.assertEqual(evaluate(s, bars, 'close')['result'], 'target')
        self.assertIn('too small', summarize([dict(r=2.0)])['note'])


if __name__ == '__main__':
    unittest.main()


class JournalSync(unittest.TestCase):
    def test_rows_open_and_closed(self):
        from itl.paper import journal_sync as js
        F = js.F
        fill = dict(type='paper_fill', profile='paper_research', position_id='p1', session='2026-12-01', ts=1796137200,
                    ticker='SPY', symbol='SPY261202C00600000', qty=2, price=0.5, premium_total=100.0, fees=1.3,
                    strategy='orb', direction='long', teachings=['long trigger candle: chose 1DTE'])
        rows = js.rows([fill], '2026-12-01')
        self.assertEqual(rows[0][F['status']], 'Open')
        self.assertEqual(rows[0][F['broker']], 'simulated only')
        ex = dict(type='paper_exit', profile='paper_research', position_id='p1', qty=2, price=0.8, proceeds_total=160.0, fees=1.3, reason='target')
        order = dict(type='broker_order', position_id='p1', intent='open', status='dry_run')
        r = js.rows([fill, ex, order], '2026-12-01')[0]
        self.assertEqual((r[F['status']], r[F['pnl']], r[F['reason']]), ('Closed', 57.4, 'target'))
        self.assertIn('open: dry_run', r[F['broker']])
        self.assertEqual(js.rows([dict(fill, profile='live_manual_150')], '2026-12-01'), [])
