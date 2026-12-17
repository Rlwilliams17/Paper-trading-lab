"""Plain-English daily summary: save it, rebuild the home page, post it to Slack.

  python -m tools.summary --kind stocks   after the close (weekdays ~4:20 PM ET)
  python -m tools.summary --kind crypto   after the overnight crypto session (~3:10 AM ET)
  python -m tools.summary --home-only     just rebuild site/index.html

Run by the 'Daily summary' workflow. Secret: SLACK_WEBHOOK_URL (optional; prints when unset).
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from itl.paper.ledger import Ledger  # noqa: E402
from itl.report import plain  # noqa: E402
from tools.notify import post  # noqa: E402


def _opp():
    try:
        return json.load(open('state/opportunities.json'))
    except Exception:
        return None


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--kind', choices=('stocks', 'crypto'))
    ap.add_argument('--home-only', action='store_true')
    ap.add_argument('--no-slack', action='store_true')
    a = ap.parse_args(argv)
    now = int(time.time())
    events = Ledger(os.environ.get('ITL_LEDGER', 'state/ledger.jsonl')).read()
    if a.kind and not a.home_only:
        if a.kind == 'stocks':
            s = plain.stocks(events, plain.last_session(events, now), _opp())
        else:
            s = plain.crypto(Ledger(os.environ.get('ITL_CRYPTO_LEDGER', 'state/crypto_ledger.jsonl')).read()
                             + Ledger(os.environ.get('ITL_CRYPTO_HOURLY_LEDGER', 'state/crypto_hourly_ledger.jsonl')).read(), now)
        plain.save(s, now)
        text = plain.slack_text(s)
        print(text)
        url = os.environ.get('SLACK_WEBHOOK_URL', '').strip()
        if url and not a.no_slack:
            try:
                post(url, text)
            except Exception as e:  # a failed ping never fails the run
                print(f'Slack post failed: {type(e).__name__}')
    plain.write_home(events, None, now)
    return 0


if __name__ == '__main__':
    sys.exit(main())
