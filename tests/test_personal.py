import unittest
from datetime import date

from itl import personal
from itl.bars import Bar, et_ts

D = date(2026, 11, 30)


def pick(kind='daily Strat', pattern='3-1-2U potential', level=101.0, inv=99.0, direction='long'):
    return dict(ticker='X', total=80, trigger=dict(kind=kind, pattern=pattern, level=level, invalidation=inv, direction=direction))


class Playbook(unittest.TestCase):
    def test_instructor_strat_at_prior_high_matches_strat_and_x2(self):
        m, pts = personal.playbook(pick(), pdh=101.0, pdl=99.0)
        self.assertEqual([x['key'] for x in m], ['strat', 'x2', 'orb'])
        self.assertEqual(pts, 20)

    def test_inside_day_is_research_variant(self):
        m, pts = personal.playbook(pick(pattern='inside day, watch both extremes', level=105.0), pdh=101.0)
        self.assertEqual(pts, 5)
        self.assertIn('research variant', m[0]['detail'])

    def test_no_trigger_no_match(self):
        self.assertEqual(personal.playbook(dict(trigger=None)), ([], 0))


class Fit(unittest.TestCase):
    def prof(self, wins='TBD'):
        return dict(time=dict(trading_windows_et=wins), limits=dict(max_loss_per_trade_usd='TBD'))

    def test_placeholders_never_filter(self):
        r = pick()
        r['playbook'], _ = personal.playbook(r, pdh=101.0)
        f = personal.fit(r, self.prof())
        self.assertEqual(f['level'], 'unknown')
        self.assertTrue(any('set your trading windows' in n for n in f['notes']))

    def test_window_outside_session_is_poor(self):
        r = pick()
        r['playbook'], _ = personal.playbook(r, pdh=101.0)
        r['options'] = dict(fits={'paper_1000': True})
        f = personal.fit(r, self.prof([{'start': '17:00', 'end': '18:00'}]))
        self.assertEqual(f['level'], 'poor')

    def test_morning_window_fits(self):
        r = pick()
        r['playbook'], _ = personal.playbook(r, pdh=101.0)
        r['options'] = dict(fits={'paper_1000': True})
        f = personal.fit(r, dict(time=dict(trading_windows_et=[{'start': '09:30', 'end': '10:30'}]), limits={}))
        self.assertEqual(f['level'], 'good')


class Rotation(unittest.TestCase):
    def test_changes(self):
        prev = dict(active=[dict(ticker='A'), dict(ticker='B')], lookout=[dict(ticker='C')])
        new = dict(active=[dict(ticker='A', total=1), dict(ticker='C', total=2, trigger=dict(pattern='p'))],
                   lookout=[dict(ticker='B', watch_for='w'), dict(ticker='D', watch_for='z')])
        ch = {c['ticker']: c['change'] for c in personal.rotation(prev, new)}
        self.assertEqual(ch, {'A': 'held', 'C': 'promoted', 'B': 'moved to lookout', 'D': 'new on lookout'})
        self.assertEqual(personal.rotation(None, new), [])


def bar(hh, mm, h, l):
    return Bar(et_ts(D, hh, mm), (h + l) / 2, h, l, (h + l) / 2, 1000, 300)


class Live(unittest.TestCase):
    def test_triggered(self):
        st = personal.live_status(pick(), [bar(9, 30, 100.5, 99.5), bar(9, 35, 101.2, 100.4)], D)
        self.assertEqual(st['state'], 'triggered')

    def test_invalidated_first(self):
        st = personal.live_status(pick(), [bar(9, 30, 100.5, 98.8), bar(9, 35, 101.2, 100.4)], D)
        self.assertEqual(st['state'], 'invalidated')

    def test_premarket_ignored(self):
        st = personal.live_status(pick(), [bar(8, 0, 102, 98)], D)
        self.assertEqual(st['state'], 'waiting')


if __name__ == '__main__':
    unittest.main()


class LiveConfig(unittest.TestCase):
    def test_current_limits_match_chosen_defaults(self):
        import json
        p = json.load(open('config/profiles.json'))['profiles']
        paper, live = p['paper_2500'], p['live_manual_150']
        self.assertEqual(paper['starting_cash'] * paper['max_premium_per_trade_pct'] / 100, 250)
        self.assertEqual(live['starting_cash'] * live['max_premium_per_trade_pct'] / 100, 37.5)
        self.assertEqual(live['max_trades_per_day'], 1)
        t = json.load(open('config/trader_profile.json'))
        self.assertFalse(t['limits']['hold_overnight'])
        self.assertEqual(t['time']['trading_windows_et'][0]['start'], '09:45')


class SourceLevels(unittest.TestCase):
    def test_levels_render_labeled_as_source(self):
        from itl.report import dashboard as dash
        src = dash.source_levels_for('2026-01-05', 'SPY')
        self.assertTrue(src and src['levels'])
        html = dash.source_levels_html(src)
        self.assertIn('source observation', html)
        self.assertIn('600', html)
        self.assertIsNone(dash.source_levels_for('2026-01-05', 'IWM'))


class ChannelWatch(unittest.TestCase):
    def bars(self, rows):
        return [Bar(et_ts(D, 9, 30 + 5 * i), o, h, l, c, v, 300) for i, (o, h, l, c, v) in enumerate(rows)]

    def test_break_needs_close_and_rising_volume(self):
        from itl import channel_watch as cw
        item = dict(level=100.0, kind='break')
        st = cw.check(item, self.bars([(99, 100.5, 98.9, 100.2, 1000), (100, 100.8, 99.9, 100.6, 1200)]), D)
        # first bar closes above but has no prior bar to compare volume; second confirms
        self.assertEqual(st['state'], 'confirmed')
        self.assertIn('9:35', st['at'])
        st = cw.check(item, self.bars([(99, 99.5, 98, 99, 1000), (99, 100.5, 98.9, 100.2, 800)]), D)
        self.assertEqual(st['state'], 'waiting')
        self.assertIn('not confirmed', st['note'])

    def test_reject_and_failed_reject(self):
        from itl import channel_watch as cw
        item = dict(level=100.0, kind='reject')
        st = cw.check(item, self.bars([(99, 99.98, 98.5, 99.2, 1000)]), D)
        self.assertEqual(st['state'], 'rejected')
        st = cw.check(item, self.bars([(99, 99.5, 98, 99, 1000), (99.5, 100.6, 99.4, 100.4, 1500)]), D)
        self.assertEqual(st['state'], 'failed')


class OneDayOnly(unittest.TestCase):
    def test_watch_hidden_next_day_and_not_loaded(self):
        from itl.report import dashboard as dash
        from itl import channel_watch as cw
        ev = [dict(type='channel_watch', session='2026-11-30', ticker='TSLA', level=418.5, text='t', state='waiting', note='n', ts=1)]
        self.assertIn('TSLA', dash.watch_section(ev, et_ts(D, 10, 0)))
        self.assertEqual(dash.watch_section(ev, et_ts(date(2026, 12, 1), 10, 0)), '')
        self.assertEqual(cw.load('2026-12-01')[0], [])
