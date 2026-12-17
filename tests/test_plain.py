import os
import tempfile
import unittest

from itl.report import plain

T0 = 1797346557  # 2026-12-15 10:15 ET


def fill(pid, ticker, direction, strategy, premium, ts=T0):
    return dict(type='paper_fill', profile='paper_research', position_id=pid, ticker=ticker, direction=direction,
                strategy=strategy, premium_total=premium, fees=1.0, qty=1, ts=ts, session='2026-12-15')


def exit_(pid, proceeds):
    return dict(type='paper_exit', profile='paper_research', position_id=pid, proceeds_total=proceeds, fees=1.0, qty=1,
                session='2026-12-15', reason='target')


class PlainTests(unittest.TestCase):
    def test_stocks_day_story(self):
        ev = [fill('a', 'IWM', 'short', 'orb', 500), exit_('a', 800),
              fill('b', 'PM', 'long', 'x2', 500, T0 + 4 * 3600), exit_('b', 400)]
        s = plain.stocks(ev, '2026-12-15', {'active': [{'ticker': 'ASML'}]})
        self.assertEqual(s['nums']['trades'], 2)
        self.assertAlmostEqual(s['nums']['pnl'], 196.0)
        text = plain.slack_text(s)
        self.assertIn('paper money', text)
        self.assertIn('a bet that IWM would fall', text)
        self.assertIn('a bet that PM would rise', text)
        self.assertIn('Morning (before 11 AM)', text)
        self.assertIn('ASML', text)

    def test_quiet_days(self):
        self.assertIn('No practice trades', plain.stocks([], '2026-12-15')['headline'])
        self.assertIn('Quiet night', plain.crypto([], T0)['headline'])

    def test_crypto_buy_and_sell(self):
        f = dict(type='crypto_fill', position_id='c1', pair='SOL/USD', cost_usd=100.0, fees=0.25, ts=T0)
        x = dict(type='crypto_exit', position_id='c1', pair='SOL/USD', proceeds_usd=110.0, fees=0.28,
                 reason='stop: 8% below entry', ts=T0 + 3600, session='2026-12-15')
        s = plain.crypto([f, x], T0 + 7200)
        self.assertEqual(s['nums']['buys'], 1)
        self.assertEqual(s['nums']['sells'], 1)
        self.assertIn('safety exit', plain.slack_text(s))

    def test_save_load_dedupes_and_home(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'summaries.jsonl')
            plain.save(plain.stocks([], '2026-12-15'), T0, path)
            plain.save(plain.stocks([], '2026-12-15'), T0 + 1, path)
            plain.save(plain.crypto([], T0), T0 + 2, path)
            rows = plain.load(path)
            self.assertEqual(len(rows), 2)
            out = plain.write_home([], None, T0, os.path.join(d, 'index.html'), path)
            page = open(out).read()
            self.assertIn('pretend money', page)
            self.assertIn('/today.html', page)


if __name__ == '__main__':
    unittest.main()


class PagesTests(unittest.TestCase):
    def test_each_section_is_its_own_page(self):
        from itl.report import dashboard
        p = ['<div>mock</div>', dashboard.PAGE % 'today', '<h2>T</h2>', dashboard.PAGE % 'review', '<h2>R</h2>']
        out = dashboard.assemble(p, 1, 'built')
        self.assertEqual(set(out), {f'{k}.html' for k, _, _ in dashboard.NAV if k not in ('home', 'crypto')})
        self.assertIn('<h2>T</h2>', out['today.html'])
        self.assertNotIn('<h2>R</h2>', out['today.html'])
        self.assertIn('mock', out['review.html'])
        self.assertIn("href='/review.html' class=on", out['review.html'])
        self.assertIn('Nothing here yet', out['me.html'])


class CryptoPageAndHighlights(unittest.TestCase):
    def test_highlights(self):
        rep = dict(criteria=dict(paper_min=30),
                   portfolio=dict(paper=dict(n=8, wins=3, win_rate=0.375, total=327.2), shadow=dict(n=20, total=-100.0)),
                   strategies=dict(orb=dict(paper=dict(n=2, total=1512.6)), choch=dict(paper=dict(n=1, total=-247.1))),
                   paper_by=dict(window=dict(morning=dict(n=2, total=1512.6), afternoon=dict(n=6, total=-1185.4))),
                   missed=dict(missed=dict(n=4)))
        text = ' '.join(plain.highlights(rep))
        self.assertIn('Best setup so far: ORB', text)
        self.assertIn('Weakest so far: CHOCH', text)
        self.assertIn('mornings have been better', text)
        self.assertIn('4 setups were spotted too late', text)
        self.assertEqual(plain.highlights({}), [])

    def test_crypto_page(self):
        f = dict(type='crypto_fill', position_id='hourly:SOL:x', pair='SOL/USD', cost_usd=100.0, fees=0.25, price=100.0,
                 stop_price=98.0, ts=T0)
        page = plain.crypto_page([], [f], None, T0 + 60)
        self.assertIn("href='/crypto.html' class=on", page)
        self.assertIn('Bought SOL', page)
        self.assertIn('safety exit 98', page)
        self.assertIn('No crypto trades yet', plain.crypto_page([], [], None, T0))
