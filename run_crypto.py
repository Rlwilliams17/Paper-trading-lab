"""Crypto trend paper experiment (Alpaca PAPER only). Run by the 'Crypto trend (paper)' workflow.

  python run_crypto.py            scan every USD coin Alpaca trades, manage paper positions, ping Slack
  python run_crypto.py --board    also post the daily trend board and crypto scorecard

Orders are mirrored to the Alpaca paper account only when CRYPTO_ENABLED is 'true' and the
ALPACA_* secrets exist; otherwise every decision is logged as dry_run. No live path exists.
"""
import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone

from itl.broker.alpaca import AlpacaPaper
from itl.crypto import discover, engine, hourly, trend
from itl.paper import journal_sync
from itl.paper.ledger import Ledger
from tools.notify import post

LEDGER = os.environ.get('ITL_CRYPTO_LEDGER', 'state/crypto_ledger.jsonl')
HOURLY_LEDGER = os.environ.get('ITL_CRYPTO_HOURLY_LEDGER', 'state/crypto_hourly_ledger.jsonl')


def run_hourly(client, cfg, now, send):
    """Hourly breakout (evenings, own ledger). Returns Slack lines."""
    hl = Ledger(HOURLY_LEDGER)
    n0 = len(hl.read())
    pairs = list(cfg['trade']) + list(cfg['watch'])
    try:
        start = datetime.fromtimestamp(now - 4 * 86400, timezone.utc).strftime('%Y-%m-%dT%H:00:00Z')
        raw = client.crypto_daily_bars(pairs, start, timeframe='1Hour')
        bars = {p: engine.parse_bars(raw.get(p)) for p in pairs}
        held = {f['pair'] for f in engine.positions(hl.read()).values()}
        quotes = client.crypto_quotes(sorted(set(pairs) | held))
        hourly.run(hl, client, cfg, now, bars, quotes, send=send)
    except Exception as e:
        return [f'CRYPTO hourly run failed: {type(e).__name__}: {str(e)[:160]}']
    events = hl.read()
    try:
        journal_sync.sync_crypto(events, since_ts=now)
    except Exception as e:
        print(f'Airtable sync (hourly) skipped: {type(e).__name__}: {str(e)[:120]}')
    return hourly.ping_lines(events[n0:], events)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--board', action='store_true')
    ap.add_argument('--config', default='config/crypto.json')
    a = ap.parse_args(argv)
    cfg = json.load(open(a.config))
    send = os.environ.get('CRYPTO_ENABLED', '').strip().lower() == 'true'
    client = AlpacaPaper()
    now = int(time.time())
    ledger = Ledger(LEDGER)
    start_n = len(ledger.read())
    pairs = list(cfg['trade']) + list(cfg['watch'])
    msgs = []
    start = datetime.fromtimestamp(now - 120 * 86400, timezone.utc).strftime('%Y-%m-%dT00:00:00Z')
    if not client.available:
        print('No Alpaca keys: crypto data needs them. Nothing to do.')
        return 0
    found = []
    try:
        universe = sorted(set(pairs) | set(discover.universe(client.crypto_assets())))
        raw = client.crypto_daily_bars(universe, start)
        bars = {p: engine.parse_bars(raw.get(p)) for p in universe}
        readings, found, tradable = engine.scan(cfg, now, bars)
        held = {f['pair'] for f in engine.positions(ledger.read()).values()}
        quotes = client.crypto_quotes(sorted(set(pairs) | tradable | held))
        rows, found = engine.run(ledger, client, cfg, now, bars, quotes, send=send)
    except Exception as e:
        rows, quotes = [], {}
        msgs.append(f'CRYPTO run failed: {type(e).__name__}: {str(e)[:160]}')
    events = ledger.read()
    new = events[start_n:]
    msgs += engine.ping_lines(new, events)
    if cfg.get('hourly', {}).get('enabled', True):
        msgs += run_hourly(client, cfg, now, send)
    for ln in msgs:
        print(ln)
    try:
        n = journal_sync.sync_crypto(events, since_ts=now)
        if n:
            print(f'Airtable Paper Trades: {n} crypto row(s) upserted')
    except Exception as e:
        print(f'Airtable sync skipped: {type(e).__name__}: {str(e)[:120]}')
    parts = []
    if a.board:
        held = {f['pair'] for f in engine.positions(events).values()}
        missing = [p for p in pairs if p not in {r['pair'] for r in rows}]
        parts.append(trend.board_text(rows, held, missing if rows else ()))
        parts.append(engine.scorecard(events, quotes, cfg['limits']['bucket_usd']))
        others = [r for r in found if r['pair'] not in pairs]
        ledger.append(dict(type='crypto_discovery', session=engine.session_of(now), ts=now, scanned=len(found),
                           top=[{k: r[k] for k in ('pair', 'state', 'momentum_pct', 'dollar_vol_30d', 'vol_surge', 'meme')}
                                for r in discover.standouts(others, 5)]), now)
        parts.append(discover.text(others))
        if not send:
            parts.append('(Dry run: CRYPTO_ENABLED is off, so no Alpaca paper orders were sent.)')
    if msgs:
        parts.append('\n'.join(msgs))
    try:  # refresh the Crypto page of the site
        from itl.report import plain
        plain.write_crypto(now)
    except Exception as e:
        print(f'crypto page skipped: {type(e).__name__}: {str(e)[:120]}')
    text = '\n\n'.join(p for p in parts if p)
    url = os.environ.get('SLACK_WEBHOOK_URL', '').strip()
    if text and url:
        try:
            post(url, text)
        except Exception as e:  # a failed ping never fails the run
            print(f'Slack post failed: {type(e).__name__}')
    elif text:
        print('SLACK_WEBHOOK_URL not set; would have sent:\n' + text)
    return 0


if __name__ == '__main__':
    sys.exit(main())
