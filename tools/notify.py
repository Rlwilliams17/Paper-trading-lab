"""Slack notifications for the owner (incoming webhook, stdlib only).

Reads the ledger lines this scan added (everything after --since-line) and posts a short
message for paper entries, paper exits, broker problems and daily halts. With --briefing it
also posts the morning digest (itl/digest.py): market tone, top 3 picks, the rest in one line. No webhook set = prints and exits.

Secret: SLACK_WEBHOOK_URL. It is never printed.
"""
import argparse
import json
import os
import sys
import urllib.request
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from itl import digest  # noqa: E402
from itl.bars import ET  # noqa: E402
from itl.paper import scorecard  # noqa: E402

MIRROR_PROFILE = 'paper_research'  # The owner's paper research environment (2026-12-15); was paper_2500


def _t(ts):
    return datetime.fromtimestamp(ts, ET).strftime('%H:%M ET') if ts else ''


def window(ts):
    if not ts:
        return ''
    t = datetime.fromtimestamp(ts, ET)
    return 'morning' if (t.hour, t.minute) < (11, 0) else 'afternoon'


def lines_for(events, prior_fills=None):
    """One short line per event worth a ping. Everything else stays quiet.
    prior_fills: entries from earlier runs, so an exit can show its P&L."""
    fills = dict(prior_fills or {})
    out = []
    for e in events:
        typ = e.get('type')
        if e.get('profile') not in (None, MIRROR_PROFILE) and typ in ('paper_fill', 'paper_exit', 'halt'):
            continue
        if typ == 'paper_fill':
            fills[e['position_id']] = e
            cost = e.get('premium_total', 0) + e.get('fees', 0)
            out.append(f"PAPER ENTRY {e.get('ticker')} {e.get('direction') or ''} {e.get('symbol')} x{e.get('qty')} "
                       f"@ {e.get('price')} (${cost:,.2f}) {e.get('strategy') or ''}, {_t(e.get('ts'))} [{window(e.get('ts'))}]")
        elif typ == 'paper_exit':
            f = fills.get(e['position_id'])
            pnl = ''
            if f:
                cost = (f['premium_total'] + f['fees']) * e['qty'] / f['qty']
                pnl = f", P&L ${(e['proceeds_total'] - e['fees']) - cost:+,.2f}"
            out.append(f"PAPER EXIT {e['position_id'].split(':')[-1]} @ {e.get('price')} ({e.get('reason')}){pnl}, {_t(e.get('ts'))}")
        elif typ == 'broker_order' and e.get('status') in ('error', 'blocked'):
            why = '; '.join(e.get('reasons') or [])[:160]
            out.append(f"ALPACA {e.get('intent')} {e.get('status').upper()}: {why}")
        elif typ == 'halt':
            out.append(f"DAILY STOP hit ({e.get('reason')}). No more paper entries today.")
    return out


def post(url, text):
    req = urllib.request.Request(url, data=json.dumps({'text': text}).encode(), method='POST',
                                 headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=15) as r:
        r.read()


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--ledger', default='state/ledger.jsonl')
    ap.add_argument('--since-line', type=int, default=0)
    ap.add_argument('--briefing', action='store_true')
    ap.add_argument('--scorecard', action='store_true', help='after-close paper scorecard')
    ap.add_argument('--opportunities', default='state/opportunities.json')
    a = ap.parse_args(argv)
    all_events = []
    if os.path.exists(a.ledger):
        with open(a.ledger) as f:
            all_events = [json.loads(x) for x in f if x.strip()]
    new = all_events[a.since_line:]
    prior = {e['position_id']: e for e in all_events[:a.since_line] if e.get('type') == 'paper_fill'}
    msgs = lines_for(new, prior)
    parts = []
    if a.briefing:
        opps = None
        if os.path.exists(a.opportunities):
            with open(a.opportunities) as f:
                opps = json.load(f)
        parts.append(digest.build(opps, digest.spy_brief(all_events, (opps or {}).get('session'))))
    if msgs:
        parts.append('\n'.join(msgs))
    if a.scorecard:
        parts.append(scorecard.card(all_events, datetime.now(ET).strftime('%Y-%m-%d')))
    if not parts:
        print('nothing to send')
        return 0
    text = '\n\n'.join(parts)
    url = os.environ.get('SLACK_WEBHOOK_URL', '').strip()
    if not url:
        print('SLACK_WEBHOOK_URL not set; would have sent:\n' + text)
        return 0
    try:
        post(url, text)
        print(f'sent {len(text)} characters to Slack')
    except Exception as e:  # a failed ping must never fail the scan
        print(f'Slack post failed: {type(e).__name__}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
