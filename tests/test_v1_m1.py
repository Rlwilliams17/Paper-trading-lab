"""V1 milestone 1: stable setup ids, one order per opportunity, start-of-day loss basis,
shadow records, Alpaca order reconciliation and tracing."""
import datetime as dt
import json
import os
import tempfile
import unittest

import itl.options.chain as ch
from itl.broker import guard, mirror
from itl.paper import forward, priority, risk, shadow, journal_sync
from itl.paper.ledger import Ledger
from itl.pipeline import setup_id

PROFILES = json.load(open('tests/fixture_profiles.json'))['profiles']
OPT = json.load(open('config/strategies.json'))['options']
P = 'paper_1000'


def chain_payload(bid, ask):
    return dict(timestamp='2026-11-24 10:05:00', data=dict(current_price=600.0, options=[
        dict(option='SPY261124C00600000', bid=bid, ask=ask, open_interest=5000, volume=100, iv=0.12),
        dict(option='SPY261124P00600000', bid=bid, ask=ask, open_interest=5000, volume=100, iv=0.12)]))


def setup(i, strategy='x2', variant='base', ticker='SPY', direction='long', t=1000, r=2.0):
    return dict(id=i, type='setup', status='qualified', strategy=strategy, variant=variant, ticker=ticker,
                direction=direction, session='2026-11-24', decided_at=t, r_multiple=r, entry_ref=600.0, stop_ref=599.0)


class Base(unittest.TestCase):
    def setUp(self):
        self.L = Ledger(os.path.join(tempfile.mkdtemp(), 'l.jsonl'))
        self.real = ch.parse_cboe
        fixed = lambda p, f, today=None: self.real(p, f, dt.date(2026, 11, 24))
        forward.parse_cboe = fixed
        shadow.parse_cboe = fixed

    def tearDown(self):
        forward.parse_cboe = self.real
        shadow.parse_cboe = self.real

    def chains(self, bid=0.40, ask=0.42):
        return lambda t: (chain_payload(bid, ask), dict(fetched_at=1000, delay='fixture'))


class SetupIds(unittest.TestCase):
    def test_volume_revision_keeps_the_same_id(self):
        a = dict(type='setup', strategy='x2', variant='base', ticker='VZ', direction='long', session='2026-12-14',
                 bar_ts=1797261900, params_id='e743c431', status='qualified', reasons=['volume 221,632 > prev_bar 122,474'])
        b = dict(a, reasons=['volume 220,910 > prev_bar 151,148'])
        self.assertEqual(setup_id(a), setup_id(b))
        self.assertNotEqual(setup_id(a), setup_id(dict(a, status='rejected')))


class Priority(unittest.TestCase):
    def test_clusters_by_ticker_direction_and_window(self):
        cs = priority.clusters([setup('a', t=1000, r=2), setup('b', 'orb', 'plain', t=1300, r=3),
                                setup('c', t=1000 + 20 * 60), setup('d', ticker='QQQ', t=900, r=5)])
        spy = [c for c in cs if c['leader']['ticker'] == 'SPY']
        self.assertEqual(len(spy), 2)  # a+b together, c 20 minutes later is its own opportunity
        first = next(c for c in spy if len(c['members']) == 2)
        self.assertEqual(first['leader']['id'], 'b')  # higher reward-to-risk leads
        self.assertEqual(first['strategies'], ['orb:plain', 'x2:base'])
        self.assertIs(cs[0], first)  # two agreeing strategies outrank a single one with better R


class OneOrderPerOpportunity(Base):
    def test_two_strategies_one_fill_and_the_other_merged(self):
        forward.process(self.L, [setup('a'), setup('b', 'orb', 'plain', t=1100)], self.chains(), PROFILES, OPT, 1200)
        fills = self.L.of('paper_fill')
        self.assertEqual(len(fills), 1)
        self.assertEqual(sorted(fills[0]['contributing']), ['orb:plain', 'x2:base'])
        merged = self.L.of('merged')
        self.assertEqual(len(merged), 1)
        # a late member of an already-decided opportunity is merged, never re-ordered
        forward.process(self.L, [setup('a'), setup('b', 'orb', 'plain', t=1100), setup('e', 'orb', 'bounce', t=1500)],
                        self.chains(), PROFILES, OPT, 1600)
        self.assertEqual(len(self.L.of('paper_fill')), 1)
        self.assertEqual(self.L.of('merged')[-1]['setup_id'], 'e')

    def test_no_second_position_on_the_same_ticker_and_direction(self):
        forward.process(self.L, [setup('a')], self.chains(), PROFILES, OPT, 1100)
        forward.process(self.L, [setup('a'), setup('z', t=3000)], self.chains(), PROFILES, OPT, 3100)
        self.assertEqual(len(self.L.of('paper_fill')), 1)
        e = [x for x in self.L.of('eligibility') if x['setup_id'] == 'z' and x['profile'] == P][0]
        self.assertIn('already holding', e['reasons'][0])


class StartOfDayBasis(unittest.TestCase):
    def test_daily_stop_uses_start_of_day_equity(self):
        prof = dict(PROFILES[P], max_daily_loss_pct=20.0)
        ev = [dict(type='paper_fill', position_id='p1', session='2026-11-23', ts=1, premium_total=100.0, fees=0.0),
              dict(type='paper_exit', position_id='p1', session='2026-11-23', ts=2, proceeds_total=300.0, fees=0.0),
              dict(type='paper_fill', position_id='p2', session='2026-11-24', ts=3, premium_total=230.0, fees=0.0),
              dict(type='paper_exit', position_id='p2', session='2026-11-24', ts=4, proceeds_total=0.0, fees=0.0)]
        st = risk.account_state(prof, ev, '2026-11-24')
        self.assertEqual(st['equity_sod'], 1200.0)  # 1000 + 200 won yesterday
        self.assertFalse(risk.should_halt(prof, st))  # -230 < 20% of 1200 (240)
        st2 = risk.account_state(prof, ev + [dict(type='paper_fill', position_id='p3', session='2026-11-24', ts=5, premium_total=20.0, fees=0.0),
                                             dict(type='paper_exit', position_id='p3', session='2026-11-24', ts=6, proceeds_total=0.0, fees=0.0)], '2026-11-24')
        self.assertTrue(risk.should_halt(prof, st2))  # -250 >= 240

    def test_guard_uses_equity_sod_when_given(self):
        now = dt.datetime(2026, 12, 1, 10, 0, tzinfo=__import__('itl.bars', fromlist=['ET']).ET).timestamp()
        o = dict(intent='open', symbol='SPY261201C00600000', qty=1, limit_price=0.80)
        day = dict(opens_today=1, losses_today=1, realized_today_usd=-450.0, open_positions=0)
        cfg = {'paper': {'max_daily_loss_pct': 20}}  # the research profile has no daily stop; a config cap still uses the SOD basis
        self.assertTrue(guard.check(o, 'paper', day, now)[0])
        self.assertTrue(guard.check(o, 'paper', dict(day, equity_sod=2500.0), now, cfg)[0])  # 450 < 500
        self.assertFalse(guard.check(o, 'paper', dict(day, equity_sod=2000.0), now, cfg)[0])  # 450 >= 400


class Shadow(Base):
    def test_every_qualified_setup_gets_one_shadow_record(self):
        s1, s2, old = setup('a'), setup('b', 'orb', 'plain', t=1100), setup('old', ticker='IWM', t=-10 ** 5)
        forward.process(self.L, [s1, s2, old], self.chains(), PROFILES, OPT, 1200)
        shadow.record(self.L, [s1, s2, old], self.chains(), P, PROFILES[P], OPT, 1200)
        sh = {e['setup_id']: e for e in self.L.of('shadow_open')}
        self.assertEqual(set(sh), {'a', 'b', 'old'})
        lead = 'b' if sh['b']['executed'] else 'a'
        other = 'a' if lead == 'b' else 'b'
        self.assertTrue(sh[lead]['executed'])
        self.assertFalse(sh[other]['executed'])
        self.assertIn('same SPY long opportunity', sh[other]['not_executed'][0])
        self.assertEqual(sh[other]['pricing'], 'option quote')  # priced from its own chain lookup
        self.assertEqual(sh['old']['pricing'], 'underlying only')
        self.assertIn('60-minute', sh['old']['not_executed'][0])
        # idempotent
        shadow.record(self.L, [s1, s2, old], self.chains(), P, PROFILES[P], OPT, 1300)
        self.assertEqual(len(self.L.of('shadow_open')), 3)
        outs = {'a': dict(result='target', r=2.0), 'b': dict(result='stop', r=-1.0), 'old': dict(result='target', r=1.5)}
        shadow.manage(self.L, outs, self.chains(0.60, 0.62), PROFILES[P], 1400, False)
        ex = {e['setup_id']: e for e in self.L.of('shadow_exit')}
        self.assertEqual(ex['old']['underlying_r'], 1.5)
        self.assertNotIn('pnl', ex['old'])  # underlying-only never pretends to be an option return
        self.assertGreater(ex['a']['pnl'], 0)
        t = shadow.tally(self.L.read())
        self.assertEqual(t['x2']['n_option'] + t['x2']['n_underlying'], 2)
        self.assertFalse(self.L.of('paper_fill')[0].get('measure'))  # actual fills stay untouched

    def test_waits_until_the_forward_loop_decided(self):
        shadow.record(self.L, [setup('a')], self.chains(), P, PROFILES[P], OPT, 1100)
        self.assertEqual(self.L.of('shadow_open'), [])


class FakeClient:
    available = True

    def __init__(self, orders):
        self.orders = orders

    def order(self, i):
        return self.orders[i]


class Reconcile(unittest.TestCase):
    def test_trace_ids_fills_and_pnl(self):
        L = Ledger(os.path.join(tempfile.mkdtemp(), 'l.jsonl'))
        fill = dict(type='paper_fill', profile='paper_research', position_id='pp', session='2026-12-15', ts=1797350000, qty=2,
                    symbol='SPY261215C00600000', price=0.42, premium_total=84.0, fees=1.3, ticker='SPY', direction='long',
                    strategy='x2', contributing=['orb:plain', 'x2:base'])
        L.append(fill)
        L.append(dict(type='broker_order', position_id='pp', intent='open', status='submitted', broker_id='o1',
                      symbol='SPY251215C00600000', session='2026-12-15', ts=1))
        L.append(dict(type='broker_order', intent='flatten', status='submitted', session='2026-12-15', ts=2,
                      closes=[dict(symbol='SPY251215C00600000', broker_id='o2')]))
        c = FakeClient({'o1': dict(status='filled', filled_qty='2', filled_avg_price='0.43', filled_at='x'),
                        'o2': dict(status='filled', filled_qty='2', filled_avg_price='0.55', filled_at='y')})
        self.assertEqual(mirror.reconcile(L, c, '2026-12-15', 10), 2)
        self.assertEqual(mirror.reconcile(L, c, '2026-12-15', 11), 0)  # terminal orders are not looked up again
        tr = journal_sync.alpaca_trace(L.read(), fill)
        self.assertEqual((tr['entry_id'], tr['exit_id']), ('o1', 'o2'))
        self.assertEqual(tr['pnl'], 24.0)
        row = journal_sync.rows(L.read(), '2026-12-15')[0]
        F = journal_sync.F
        self.assertEqual(row[F['a_entry_id']], 'o1')
        self.assertEqual(row[F['contributing']], 'orb:plain, x2:base')
        self.assertTrue(row[F['utc']].endswith('UTC'))


if __name__ == '__main__':
    unittest.main()
