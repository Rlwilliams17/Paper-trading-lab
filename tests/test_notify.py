import json
import os
import tempfile
import unittest
from unittest import mock

from tools import notify

TS_MORNING = 1797262200  # 2026-12-14 10:30 ET
TS_AFTERNOON = 1797274800  # 2026-12-14 14:00 ET


def fill(pid='paper_research:s1:SPY261214C00700000', ts=TS_MORNING, profile='paper_research'):
    return dict(type='paper_fill', profile=profile, position_id=pid, ticker='SPY', direction='long',
                symbol='SPY261214C00700000', qty=1, price=1.20, premium_total=120.0, fees=0.65,
                strategy='orb', ts=ts)


class NotifyTest(unittest.TestCase):
    def test_entry_exit_and_pnl(self):
        f = fill()
        x = dict(type='paper_exit', profile='paper_research', position_id=f['position_id'], qty=1, price=1.50,
                 proceeds_total=150.0, fees=0.65, reason='target', ts=TS_MORNING + 600)
        out = notify.lines_for([f, x])
        self.assertIn('PAPER ENTRY SPY', out[0])
        self.assertIn('[morning]', out[0])
        self.assertIn('P&L $+28.70', out[1])

    def test_exit_uses_prior_entry_and_afternoon_label(self):
        f = fill(ts=TS_AFTERNOON)
        self.assertIn('[afternoon]', notify.lines_for([f])[0])
        x = dict(type='paper_exit', profile='paper_research', position_id=f['position_id'], qty=1, price=0.60,
                 proceeds_total=60.0, fees=0.65, reason='stop', ts=TS_AFTERNOON + 600)
        out = notify.lines_for([x], {f['position_id']: f})
        self.assertEqual(len(out), 1)
        self.assertIn('P&L $-61.30', out[0])

    def test_quiet_for_research_events_and_other_profiles(self):
        evs = [dict(type='setup', status='qualified'), fill(profile='live_150'),
               dict(type='broker_order', status='submitted', intent='open')]
        self.assertEqual(notify.lines_for(evs), [])

    def test_broker_error_and_halt(self):
        evs = [dict(type='broker_order', status='error', intent='open', reasons=['BrokerError: HTTP 401']),
               dict(type='halt', profile='paper_research', reason='daily loss limit')]
        out = notify.lines_for(evs)
        self.assertTrue(out[0].startswith('ALPACA open ERROR'))
        self.assertTrue(out[1].startswith('DAILY STOP'))

    def test_main_only_new_lines_and_no_webhook_is_safe(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'l.jsonl')
            with open(p, 'w') as f:
                f.write(json.dumps(fill()) + '\n')
            with mock.patch.dict(os.environ, {'SLACK_WEBHOOK_URL': ''}), mock.patch.object(notify, 'post') as post:
                self.assertEqual(notify.main(['--ledger', p, '--since-line', '1']), 0)
                self.assertEqual(notify.main(['--ledger', p, '--since-line', '0']), 0)
                post.assert_not_called()
            with mock.patch.dict(os.environ, {'SLACK_WEBHOOK_URL': 'https://hooks.example/x'}), \
                    mock.patch.object(notify, 'post') as post:
                notify.main(['--ledger', p, '--since-line', '0'])
                self.assertIn('PAPER ENTRY', post.call_args[0][1])


if __name__ == '__main__':
    unittest.main()
