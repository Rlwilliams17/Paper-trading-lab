import unittest
from datetime import date
from urllib.error import HTTPError

from itl.bars import Bar
from itl.data import econ, fred, crosscheck
from itl.data.chains import ChainSource
from itl.data.edgar import parse_form4, summarize, Edgar
from itl import digest

CAL = dict(valid_through='2027-12-31', kinds=dict(cpi=dict(name='CPI inflation report', time='8:30 AM', effect='jumpy open'),
                                                 fomc=dict(name='Fed rate decision', time='2:00 PM', effect='afternoon swings')),
           events=dict(cpi=['2027-01-13'], fomc=['2027-01-27']))

FORM4 = """<?xml version="1.0"?><ownershipDocument>
<reportingOwner><reportingOwnerId><rptOwnerName>Doe Jane</rptOwnerName></reportingOwnerId>
<reportingOwnerRelationship><officerTitle>CEO</officerTitle></reportingOwnerRelationship></reportingOwner>
<nonDerivativeTable>
<nonDerivativeTransaction><transactionCoding><transactionCode>P</transactionCode></transactionCoding>
<transactionAmounts><transactionShares><value>1000</value></transactionShares><transactionPricePerShare><value>50.5</value></transactionPricePerShare></transactionAmounts></nonDerivativeTransaction>
<nonDerivativeTransaction><transactionCoding><transactionCode>M</transactionCode></transactionCoding>
<transactionAmounts><transactionShares><value>9999</value></transactionShares><transactionPricePerShare><value>1</value></transactionPricePerShare></transactionAmounts></nonDerivativeTransaction>
</nonDerivativeTable></ownershipDocument>"""


class Econ(unittest.TestCase):
    def test_on_and_upcoming(self):
        self.assertEqual(econ.on('2027-01-13', CAL)[0]['kind'], 'cpi')
        self.assertEqual(econ.on('2027-01-14', CAL), [])
        up = econ.upcoming(date(2027, 1, 22), 7, CAL)
        self.assertEqual(up[0][0], '2027-01-27')
        self.assertTrue(econ.stale('2028-01-03', CAL))

    def test_shipped_calendar_loads(self):
        cal = econ.load('config/econ_calendar.json')
        self.assertIn('2027-03-17', cal['events']['fomc'])
        self.assertFalse(econ.stale('2027-06-01', cal))


class Chains(unittest.TestCase):
    def test_falls_back_and_labels(self):
        class Blocked:
            calls = 0

            def chain(self, t):
                Blocked.calls += 1
                raise HTTPError('u', 403, 'forbidden', None, None)

        class Alp:
            available = True

            def chain(self, t, exp_lte=None):
                return {'t': t}, dict(source='alpaca_indicative', fetched_at=0)
        src = ChainSource(alpaca=Alp(), cboe=Blocked())
        src.fetch('SPY')
        src.fetch('QQQ')
        self.assertEqual(Blocked.calls, 1)  # CBOE skipped after first refusal
        self.assertIn('alpaca_indicative', src.label())

    def test_no_fallback_raises(self):
        class Blocked:
            def chain(self, t):
                raise HTTPError('u', 403, 'forbidden', None, None)
        with self.assertRaises(HTTPError):
            ChainSource(alpaca=None, cboe=Blocked()).fetch('SPY')


class CrossCheck(unittest.TestCase):
    def test_lag(self):
        now = 1_800_000_000
        y = [Bar(now - 20 * 60, 1, 1, 1, 100.0, 1, 300)]  # ended 15 min ago
        iex = dict(t='2027-01-15T00:00:00Z', c=100.05)
        from datetime import datetime, timezone
        iex['t'] = datetime.fromtimestamp(now - 120, timezone.utc).isoformat().replace('+00:00', 'Z')  # ended 1 min ago
        cc = crosscheck.compare(y, iex, now)
        self.assertEqual(cc['status'], 'check')
        self.assertEqual(cc['yahoo_lag_min'], 14.0)
        self.assertEqual(crosscheck.compare([], iex, now)['status'], 'unknown')


class Fred(unittest.TestCase):
    def test_parse_and_mood(self):
        self.assertEqual(fred.parse('observation_date,VIXCLS\n2026-12-15,.\n2026-12-16,18.2\n'), [('2026-12-16', 18.2)])
        data = {'DGS10': [('d', 4.0)] * 5 + [('d', 4.2)], 'T10Y2Y': [('d', 0.5)], 'VIXCLS': [('d', 22.0)], 'DFF': [('d', 3.6)]}
        m = fred.mood(get=lambda sid: data[sid])
        self.assertIn('VIX 22.0 (nervous)', m['notes'])
        self.assertIn('10-year 4.20% (+0.20 in a week)', m['notes'])


class EdgarTest(unittest.TestCase):
    def test_parse_and_summary(self):
        txs = parse_form4(FORM4)
        self.assertEqual(len(txs), 1)  # option exercise (M) ignored
        s = summarize(txs)
        self.assertEqual(s['buys'], 1)
        self.assertIn('insider buying', s['note'])

    def test_skipped_without_contact(self):
        self.assertIn('_skipped', Edgar(user_agent='').insiders(['AAPL'], '2026-12-16'))


class DigestContext(unittest.TestCase):
    def test_calendar_mood_news_lines(self):
        opps = dict(session='2027-01-13', active=[dict(ticker='AAA', bias='long', total=100, news='AAA beats estimates',
                                                       insiders='insider buying: 1 open-market buy(s), $50,500 in 30 days',
                                                       trigger=dict(direction='long', level=10, invalidation=9, pattern='x'))],
                    econ=dict(today=econ.on('2027-01-13', CAL), upcoming=econ.upcoming('2027-01-22', 7, CAL)),
                    macro=dict(notes=['VIX 22.0 (nervous)', 'yield curve positive (+0.50)']))
        text = digest.build(opps)
        self.assertIn('Heads up: CPI inflation report at 8:30 AM ET today', text)
        self.assertIn('Next big release: Fed rate decision Wed Jan 27.', text)
        self.assertIn('Mood: VIX 22.0 (nervous), yield curve positive (+0.50).', text)
        self.assertIn('News: AAA: AAA beats estimates', text)
        self.assertIn('insider buying', text)


class AddContext(unittest.TestCase):
    def test_add_context_with_fakes(self):
        import run_scan

        class Alp:
            available = True

            def news(self, symbols, start):
                return [dict(headline='AAA news', symbols=['AAA'])]

        class Ed:
            def insiders(self, tickers, d):
                return {'AAA': dict(note='insider selling: 2 sale(s), $1,000 in 30 days')}
        new = dict(active=[dict(ticker='AAA')], lookout=[])
        run_scan.add_context(new, date(2027, 1, 13), 1_800_000_000, Alp(), edgar=Ed(), fred_mood=lambda: dict(notes=['x']))
        self.assertEqual(new['active'][0]['news'], 'AAA news')
        self.assertTrue(new['active'][0]['insiders'].startswith('insider selling'))
        self.assertEqual(new['econ']['today'][0]['kind'], 'cpi')


if __name__ == '__main__':
    unittest.main()
