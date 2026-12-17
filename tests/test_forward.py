import json
import os
import tempfile
import unittest

from itl.paper.ledger import Ledger
from itl.paper import forward

# Engine tests use a frozen copy so the owner can edit config/profiles.json freely.
PROFILES = json.load(open('tests/fixture_profiles.json'))['profiles']
OPT = json.load(open('config/strategies.json'))['options']


def chain_payload(bid, ask):
    return dict(timestamp='2026-11-24 10:05:00', data=dict(current_price=600.0, options=[
        dict(option='SPY261124C00600000', bid=bid, ask=ask, open_interest=5000, volume=100, iv=0.12),
        dict(option='SPY261124P00600000', bid=bid, ask=ask, open_interest=5000, volume=100, iv=0.12)]))


class Forward(unittest.TestCase):
    def test_open_then_close_and_live_profile_never_fills(self):
        L = Ledger(os.path.join(tempfile.mkdtemp(), 'l.jsonl'))
        s = dict(id='s1', type='setup', status='qualified', ticker='SPY', direction='long', session='2026-11-24', decided_at=1000)
        import itl.options.chain as ch
        real = ch.parse_cboe
        forward.parse_cboe = lambda p, f, today=None: real(p, f, today=__import__('datetime').date(2026, 11, 24))
        try:
            forward.process(L, [s], lambda t: (chain_payload(0.40, 0.42), dict(fetched_at=1000, delay='fixture')), PROFILES, OPT, 1100)
            fills = L.of('paper_fill')
            self.assertEqual(len(fills), 1)
            self.assertEqual(fills[0]['profile'], 'paper_1000')
            self.assertEqual(fills[0]['price'], 0.42)  # bought at the ask
            live = [e for e in L.of('eligibility') if e['profile'] == 'live_manual_100']
            self.assertTrue(live and live[0]['ok'])  # $42.65 fits $50, but no fill is created
            forward.manage(L, {'s1': dict(result='target')}, lambda t: (chain_payload(0.70, 0.72), dict(fetched_at=1200)), PROFILES, 1300, False)
            ex = L.of('paper_exit')
            self.assertEqual(ex[0]['price'], 0.70)  # sold at the bid
            # rerun is idempotent
            forward.process(L, [s], lambda t: (chain_payload(0.40, 0.42), dict(fetched_at=1000)), PROFILES, OPT, 1100)
            self.assertEqual(len(L.of('paper_fill')), 1)
        finally:
            forward.parse_cboe = real

    def test_stale_setup_ignored_and_missing_chain_logged(self):
        L = Ledger(os.path.join(tempfile.mkdtemp(), 'l.jsonl'))
        old = dict(id='o', status='qualified', ticker='SPY', direction='long', session='d', decided_at=0)
        forward.process(L, [old], None, PROFILES, OPT, 10 ** 6)
        self.assertFalse(L.read())
        new = dict(old, id='n', decided_at=10 ** 6)

        def boom(t):
            raise TimeoutError()
        forward.process(L, [new], boom, PROFILES, OPT, 10 ** 6)
        self.assertIn('unavailable', L.of('eligibility')[0]['reasons'][0])


if __name__ == '__main__':
    unittest.main()


class LongCandle(unittest.TestCase):
    def test_long_trigger_candle_prefers_1dte_and_falls_back(self):
        from datetime import date
        from itl.options.chain import parse_cboe
        payload = dict(timestamp='t', data=dict(current_price=600.0, options=[
            dict(option='SPY261124C00600000', bid=0.40, ask=0.42, open_interest=5000),
            dict(option='SPY261125C00600000', bid=0.90, ask=0.95, open_interest=5000)]))
        chain = parse_cboe(payload, 1000, today=date(2026, 11, 24))
        opt = dict(OPT, long_candle_pct=0.25)
        big = dict(ticker='SPY', direction='long', entry_ref=600.0, stop_ref=598.0)    # 0.33% candle
        small = dict(ticker='SPY', direction='long', entry_ref=600.0, stop_ref=599.5)  # 0.08% candle
        pick, _, _, applied = forward._select(chain, big, opt, 125, 0.65, 1100)
        self.assertEqual(pick['dte'], 1)
        self.assertIn('chose 1DTE', applied[0])
        pick, _, _, applied = forward._select(chain, small, opt, 125, 0.65, 1100)
        self.assertEqual(pick['dte'], 0)
        self.assertEqual(applied, [])
        pick, _, _, applied = forward._select(chain, big, opt, 60, 0.65, 1100)  # 1DTE too expensive
        self.assertEqual(pick['dte'], 0)
        self.assertIn('no 1DTE', applied[0])


class StockExpiry(unittest.TestCase):
    def setUp(self):
        from datetime import date
        from itl.options.chain import parse_cboe
        # Monday 2026-12-14: VZ lists Friday weeklies (4 DTE) and next week (11 DTE), no 0-1 DTE
        payload = dict(timestamp='t', data=dict(current_price=40.0, options=[
            dict(option='VZ261218C00040000', bid=0.50, ask=0.53, open_interest=2000),
            dict(option='VZ261225C00040000', bid=0.80, ask=0.84, open_interest=2000),
            dict(option='VZ261218C00040500', bid=0.30, ask=0.32, open_interest=2000)]))
        self.chain = parse_cboe(payload, 1000, today=date(2026, 12, 14))
        self.opt = dict(OPT, index_tickers=['SPY', 'QQQ', 'IWM'], stock_dte_max=7)

    def test_single_stock_uses_nearest_weekly(self):
        s = dict(ticker='VZ', direction='long', entry_ref=40.0, stop_ref=39.8)
        pick, ok, _, applied = forward._select(self.chain, s, self.opt, 250, 0.65, 1100)
        self.assertEqual(pick['dte'], 4)
        self.assertEqual(pick['strike'], 40.0)
        self.assertTrue(all(c['dte'] == 4 for c in ok))
        self.assertIn('nearest expiry', applied[0])

    def test_index_keeps_0_1_dte(self):
        s = dict(ticker='SPY', direction='long', entry_ref=40.0, stop_ref=39.8)
        pick, ok, _, _ = forward._select(self.chain, s, self.opt, 250, 0.65, 1100)
        self.assertIsNone(pick)
        self.assertEqual(ok, [])
