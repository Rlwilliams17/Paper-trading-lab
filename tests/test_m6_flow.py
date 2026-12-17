"""V1 M6: options-activity tags from free chain data (tags only)."""
import os
import tempfile
import unittest
from datetime import date

from itl.options import flow
from itl.options.chain import parse_cboe
from itl.paper.ledger import Ledger

S = '2026-12-15'


def payload(rows, spot=600.0):
    return dict(timestamp='2026-12-15T15:00:00Z', _feed='alpaca_indicative', data=dict(current_price=spot, options=[
        dict(option=o, bid=b, ask=a, open_interest=oi, volume=v, vwap=vw, volume_date=vd) for o, b, a, oi, v, vw, vd in rows]))


ROWS = [
    ('SPY261218C00610000', 1.0, 1.1, 100, 900, 1.05, S),     # unusual call: 9x OI, ~$94k
    ('SPY261218P00590000', 0.9, 1.0, 5000, 300, 0.95, S),    # normal put
    ('SPY261218C00620000', 0.2, 0.3, 10, 5000, 0.25, '2026-12-14'),  # yesterday's volume: ignored
]


def chain(rows=ROWS):
    return parse_cboe(payload(rows), 0, date(2026, 12, 15))


class Flow(unittest.TestCase):
    def test_summary_uses_only_todays_volume(self):
        f = flow.summarize(chain(), S)
        self.assertEqual((f['call_volume'], f['put_volume']), (900, 300))
        self.assertEqual(f['call_premium'], 94500)
        self.assertEqual(f['n_unusual'], 1)
        u = f['unusual'][0]
        self.assertEqual((u['right'], u['vol_oi'], u['otm_pct']), ('C', 9.0, 1.67))
        self.assertIn('side unknown', f['note'])

    def test_tag_alignment_and_repeat(self):
        f1 = dict(flow.summarize(chain(), S), ts=1000)
        f2 = dict(flow.summarize(chain(), S), ts=2000)
        long_ = flow.tag(dict(direction='long', decided_at=900), [f1, f2])
        self.assertEqual((long_['premium_lean'], long_['premium_aligned'], long_['unusual_aligned'], long_['repeat_aligned']),
                         ('calls', True, 1, 1))
        short = flow.tag(dict(direction='short', decided_at=900), [f1])
        self.assertEqual((short['premium_aligned'], short['unusual_against'], short['repeat_aligned']), (False, 1, 0))

    def test_record_and_causal_tags(self):
        L = Ledger(os.path.join(tempfile.mkdtemp(), 'l.jsonl'))
        fn = lambda t: (payload(ROWS), dict(fetched_at=0))
        parse = lambda p, f: parse_cboe(p, f, date(2026, 12, 15))
        flow.record(L, ['SPY'], fn, parse, S, 5000)
        flow.record(L, ['QQQ'], lambda t: (_ for _ in ()).throw(RuntimeError('403')), parse, S, 5000)
        self.assertEqual(len(L.of('flow')), 2)
        self.assertTrue(L.of('flow')[1]['error'])
        early = dict(type='setup', id='a', status='qualified', session=S, ticker='SPY', direction='long', decided_at=4000, recorded_at=4500)
        ontime = dict(early, id='b', recorded_at=5000)
        flow.tag_setups(L, [early, ontime], S, 6000)
        tags = {e['setup_id']: e for e in L.of('flow_tag')}
        self.assertEqual(set(tags), {'b'})  # flow logged after 'a' was acted on is never used for it
        self.assertTrue(tags['b']['premium_aligned'])
        flow.tag_setups(L, [early, ontime], S, 7000)
        self.assertEqual(len(L.of('flow_tag')), 1)


if __name__ == '__main__':
    unittest.main()
