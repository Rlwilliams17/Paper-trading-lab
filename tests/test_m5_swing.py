"""V1 M5: swing layer (daily bars, shadow only)."""
import math
import unittest
from datetime import date, timedelta

from itl import swing
from itl.bars import Bar, et_ts


def daily(closes, start=date(2026, 1, 2), spread=0.5, opens=None):
    out, d = [], start
    for i, c in enumerate(closes):
        while d.weekday() >= 5:
            d += timedelta(days=1)
        o = opens[i] if opens else c
        out.append(Bar(et_ts(d, 9, 30), o, max(o, c) + spread, min(o, c) - spread, c, 1e6, interval=6.5 * 3600))
        d += timedelta(days=1)
    return out


def wave(n=300, seed=1.0):
    return [100 + 10 * math.sin(i / 7.0 * seed) + 0.05 * i + 3 * math.sin(i / 2.3) for i in range(n)]


CFG = dict(swing.DEFAULTS, forward_from='2099-01-01')


class Swing(unittest.TestCase):
    def test_no_lookahead(self):
        bars = daily(wave())
        full = {e['id']: e for e in swing.scan('AAA', bars, dict(CFG, replay_days=400)) if e['type'] == 'swing_setup'}
        self.assertTrue(full)
        for k in (150, 200, 250):
            part = {e['id']: e for e in swing.scan('AAA', bars[:k], dict(CFG, replay_days=400)) if e['type'] == 'swing_setup'}
            for i, e in part.items():
                self.assertIn(i, full)  # a signal never disappears once later bars arrive
                self.assertEqual(e['entry_ref'], full[i]['entry_ref'])
            later = [e for e in full.values() if e['decided_at'] <= bars[k - 1].end]
            self.assertEqual(len(later), len(part))

    def test_every_signal_is_shadow_and_labelled(self):
        evs = swing.scan('SPY', daily(wave(300, 1.3)), dict(CFG, replay_days=400))
        kinds = {e['strategy'] for e in evs if e['type'] == 'swing_setup'}
        self.assertIn('daily_bos', kinds)
        for e in evs:
            self.assertIn('HYPOTHETICAL', e['measure'])
            self.assertEqual(e['mode'], 'replay')
        self.assertTrue(all(e['execution'] == 'shadow' for e in evs if e['type'] == 'swing_setup'))
        for e in evs:
            if e['type'] == 'swing_setup' and e.get('kind') == 'directional':
                self.assertEqual(round(abs(e['target'] - e['entry_ref']) / abs(e['entry_ref'] - e['stop_ref']), 1), 2.0)

    def test_gap_through_stop_exits_at_open(self):
        bars = daily([100, 101, 95], opens=[100, 101, 94])
        sig = dict(kind='directional', direction='long', entry_ref=100.0, stop_ref=98.0, target=104.0)
        o = swing.outcome(sig, bars, 0, CFG)
        self.assertEqual((o['result'], o['r']), ('stop', -3.0))

    def test_time_exit_and_running(self):
        bars = daily([100] * 5)
        sig = dict(kind='directional', direction='long', entry_ref=100.0, stop_ref=98.0, target=104.0)
        self.assertIsNone(swing.outcome(sig, bars, 0, CFG))
        o = swing.outcome(sig, daily([100] * 12, spread=0.2), 0, CFG)
        self.assertEqual((o['result'], o['r']), ('time', 0.0))

    def test_squeeze_fires_once(self):
        noisy = [100 + (1 if i % 2 else -1) * (2 + 0.02 * i) for i in range(160)]
        bars = daily(noisy + [100.0] * 30 + [100 + 0.1 * i for i in range(10)])
        evs = [e for e in swing.scan('AAA', bars, dict(CFG, replay_days=400)) if e.get('strategy') == 'vol_squeeze' and e['type'] == 'swing_setup']
        self.assertEqual(len(evs), 1)
        self.assertEqual(evs[0]['direction'], 'neutral')

    def test_hedge_only_on_index_etfs(self):
        closes = [100 + i * 0.3 for i in range(80)] + [124 - i * 1.0 for i in range(30)]
        a = [e for e in swing.scan('SPY', daily(closes), dict(CFG, replay_days=400)) if e.get('strategy') == 'hedge_watch']
        b = [e for e in swing.scan('AAPL', daily(closes), dict(CFG, replay_days=400)) if e.get('strategy') == 'hedge_watch']
        self.assertTrue(a)
        self.assertFalse(b)

    def test_completed_bars_and_forward_mode(self):
        bars = daily([100] * 3, start=date(2026, 12, 14))
        self.assertEqual(len(swing.completed(bars, date(2026, 12, 16), False)), 2)
        self.assertEqual(len(swing.completed(bars, date(2026, 12, 16), True)), 3)
        evs = swing.scan('SPY', daily(wave(300, 1.3), start=date(2025, 10, 1)), dict(swing.DEFAULTS, forward_from='2026-09-01'))
        self.assertEqual({e['mode'] for e in evs if e['session'] >= '2026-09-01'}, {'forward'})

    def test_line_keeps_forward_and_replay_apart(self):
        evs = [dict(type='swing_outcome', strategy='daily_bos', mode='replay', r=2.0),
               dict(type='swing_outcome', strategy='daily_bos', mode='forward', r=-1.0)]
        ln = swing.line(evs)
        self.assertIn('daily_bos [forward] 0W-1L -1.00R', ln)
        self.assertIn('daily_bos [replay] 1W-0L +2.00R', ln)


if __name__ == '__main__':
    unittest.main()
