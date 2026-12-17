"""V1 M7: performance and validation report."""
import json
import unittest
from datetime import date, timedelta

from itl import perf
from itl.bars import et_ts

D0 = date(2026, 12, 1)


def paper(i, pnl, d, strategy='x2', regime='up', hour=10):
    ts = et_ts(d, hour, 0)
    sid = f's{i}'
    return [dict(type='setup', id=sid, status='qualified', strategy=strategy, decided_at=ts - 300, context=dict(spy_trend=regime)),
            dict(type='paper_fill', profile='paper_research', position_id=f'p{i}', setup_id=sid, strategy=strategy, ticker='SPY',
                 session=str(d), ts=ts, qty=1, premium_total=100.0, fees=0.65),
            dict(type='paper_exit', profile='paper_research', position_id=f'p{i}', ts=ts + 1800, qty=1,
                 proceeds_total=round(100.65 + pnl + 0.65, 2), fees=0.65)]


def shadow(i, pnl, d, strategy='sweep', executed=False, why='shadow-only strategy: not yet eligible'):
    ts = et_ts(d, 13, 0)
    return [dict(type='shadow_open', setup_id=f'h{i}', strategy=strategy, ticker='QQQ', session=str(d), ts=ts, decided_at=ts - 60,
                 cost=100.0, executed=executed, not_executed=[] if executed else [why], quote_lag_s=120, pricing='option quote'),
            dict(type='shadow_exit', setup_id=f'h{i}', ts=ts + 3600, pnl=pnl)]


class Perf(unittest.TestCase):
    def test_metrics_pf_and_drawdown(self):
        evs = []
        for i, p in enumerate([50, -20, -30, 40]):
            evs += paper(i, p, D0 + timedelta(days=i))
        m = perf.metrics(perf.paper_rows(evs))
        self.assertEqual((m['n'], m['wins'], m['total'], m['expectancy']), (4, 2, 40.0, 10.0))
        self.assertEqual(m['profit_factor'], 1.8)
        self.assertEqual(m['max_drawdown'], 50.0)
        self.assertEqual(m['avg_hold_min'], 30.0)
        self.assertEqual(m['avg_age_min'], 5.0)

    def test_validation_needs_every_criterion(self):
        evs = []
        for i in range(30):
            evs += paper(i, 30 if i % 3 else -20, D0 + timedelta(days=i), regime='up' if i < 15 else 'down')
        rep = perf.report(evs)
        v = rep['strategies']['x2']['paper_validation']
        self.assertTrue(v['meets'])
        self.assertIn('the owner to review', v['status'])
        self.assertIn('meets the criteria', perf.line(rep))
        short = []
        for i in range(30):
            short += paper(i, 30 if i % 3 else -20, D0 + timedelta(days=i % 5))
        v2 = perf.report(short)['strategies']['x2']['paper_validation']
        self.assertFalse(v2['meets'])
        self.assertFalse(v2['checks']['span'])
        self.assertFalse(v2['checks']['regimes'])

    def test_paper_and_shadow_never_mix(self):
        evs = paper(1, 40, D0) + shadow(1, -80, D0, strategy='x2', executed=True) + shadow(2, 60, D0)
        rep = perf.report(evs)
        self.assertEqual(rep['portfolio']['paper']['total'], 40.0)
        self.assertEqual(rep['portfolio']['shadow']['total'], -20.0)
        self.assertEqual(rep['missed'], {'shadow-only strategy': dict(n=1, wins=1, pnl=60.0)})
        json.dumps(rep)  # valid JSON (no infinities)
        self.assertIn('| sweep | 0/30 not yet | 1/50 not yet |', perf.markdown(rep))

    def test_unpause_path(self):
        evs = []
        for i in range(10):
            evs += paper(i, -10, D0 + timedelta(days=i))
        for i in range(20):
            evs += shadow(i, 15, D0 + timedelta(days=12 + i), strategy='x2')
        u = perf.report(evs)['unpause']['x2']
        self.assertEqual((u['shadow_since_pause'], u['ready_for_review']), (20, True))

    def test_funnel(self):
        evs = paper(1, 10, D0) + [dict(type='setup', id='m', status='qualified', strategy='x2'),
                                  dict(type='merged', setup_id='m'), dict(type='merged', setup_id='m')]
        f = perf.funnel(evs)['x2']
        self.assertEqual((f['qualified'], f['merged'], f['filled']), (2, 1, 1))


if __name__ == '__main__':
    unittest.main()
