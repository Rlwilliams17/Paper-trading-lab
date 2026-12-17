"""Rebuild every site page from saved state, without scanning (no market data, no orders).

  python -m tools.pages

Writes site/index.html, site/crypto.html and the section pages (today, picks, me, paper, learn,
review, settings). The crypto and summary runs call it, so the menu never points at a missing page.
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from itl import personal  # noqa: E402
from itl.paper.ledger import Ledger  # noqa: E402
from itl.report import dashboard, plain  # noqa: E402


def _load(path, default):
    try:
        return json.load(open(path))
    except Exception:
        return default


def main(site='site'):
    now = int(time.time())
    events = Ledger(os.environ.get('ITL_LEDGER', 'state/ledger.jsonl')).read()
    pages = dashboard.build(events, _load('config/profiles.json', {}).get('profiles', {}), _load('config/strategies.json', {}),
                            _load('state/last_health.json', []), now, _load('state/opportunities.json', None),
                            personal.load_profile())
    os.makedirs(site, exist_ok=True)
    for name, html in pages.items():
        with open(os.path.join(site, name), 'w') as f:
            f.write(html)
    plain.write_home(events, None, now, os.path.join(site, 'index.html'))
    print('rebuilt', ', '.join(sorted(pages) + ['index.html', 'crypto.html']))
    return 0


if __name__ == '__main__':
    sys.exit(main())
