"""Run the research scan and rebuild the dashboard.

  python run_scan.py                 fetch free data (GitHub Actions), replay recent sessions
  python run_scan.py --fixture F     run on a saved Yahoo JSON (offline)
  python run_scan.py --no-fetch      rebuild dashboard from the ledger only

No orders are placed. Ever. There is no broker code in this repository.
"""
import argparse
import json
import os
import sys
import time

from itl.data.providers import Yahoo, NasdaqEarnings
from itl import opportunities as opp
from itl import personal
from itl import channel_watch as cw
from itl.options.chain import parse_cboe
from itl.data.freshness import classify
from itl.data.chains import ChainSource
from itl.data import econ, fred, crosscheck
from itl.data.edgar import Edgar
from itl.pipeline import scan_ticker, setup_id
from itl.ta import context as ctx
from itl.paper.ledger import Ledger
from itl.report.dashboard import build
from itl.paper import forward
from itl.broker.alpaca import AlpacaPaper
from itl.broker import mirror, swing_stock
from itl.paper import journal_sync, shadow
from itl import briefing as brf
from itl import swing, perf
from itl.options import flow
from datetime import timedelta
from itl.bars import ET, is_trading_day, session_close, daily_from_intraday
from datetime import datetime

LEDGER = os.environ.get('ITL_LEDGER', 'state/ledger.jsonl')
OPP = os.environ.get('ITL_OPPORTUNITIES', 'state/opportunities.json')


def briefing_date(now):
    """Today if it is a trading day and the session has not closed, else the next trading day."""
    t = datetime.fromtimestamp(now, ET)
    d = t.date()
    if is_trading_day(d) and t.time() < session_close(d):
        return d
    d += timedelta(days=1)
    while not is_trading_day(d):
        d += timedelta(days=1)
    return d


def load_opportunities():
    try:
        with open(OPP) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def refresh_opportunities(snap, y, profiles, now, force=False, ledger=None):
    """Run the screen once per briefing date (about 90 Yahoo daily calls, 18 CBOE chains,
    11 calendar days). Later runs that day reuse the saved snapshot."""
    d = briefing_date(now)
    if snap and snap.get('session') == str(d) and not force:
        return snap
    ucfg = json.load(open('config/universe.json'))
    alp = AlpacaPaper()
    chains = ChainSource(alpaca=alp, exp_lte=str(d + timedelta(days=21)))  # CBOE 403s on runners -> Alpaca free feed

    def daily_fn(t):
        time.sleep(0.15)
        return y.bars(t, '1d', '1y', False, ttl=6 * 3600)

    def chain_fn(t):
        payload, meta = chains.fetch(t)
        return parse_cboe(payload, meta['fetched_at'], d)
    try:
        new = opp.screen(ucfg, d, now, daily_fn, chain_fn, NasdaqEarnings(), profiles, trader=personal.load_profile())
        new.setdefault('data', {})['options_source'] = chains.label()
        add_context(new, d, now, alp)
        new['changes'] = personal.rotation(snap, new)
        new['previous_session'] = (snap or {}).get('session')
    except Exception as e:
        print('opportunity screen failed:', type(e).__name__, str(e)[:160])
        return snap
    os.makedirs(os.path.dirname(OPP) or '.', exist_ok=True)
    with open(OPP, 'w') as f:
        json.dump(new, f, indent=1, default=str)
    if ledger is not None:
        ledger.append(dict(type='opportunities', id=f"opp:{new['session']}:{now // 1800}", session=new['session'],
                           built_at=now, active=[dict(ticker=r['ticker'], total=r['total'], bias=r['bias'], trigger=r['trigger'])
                                                 for r in new['active']],
                           lookout=[dict(ticker=r['ticker'], total=r['total'], bias=r['bias']) for r in new['lookout']]), now)
    print(f"opportunities {new['session']}: active {[r['ticker'] for r in new['active']]} lookout {[r['ticker'] for r in new['lookout']]}"
          f" screened {new['screened']}/{new['universe']} errors {len(new['errors'])} earnings verified {new['earnings_calendar']['verified']}")
    return new


def add_context(new, d, now, alp, edgar=None, fred_mood=None):
    """Free context for the day's picks: economic calendar, Alpaca news, FRED mood, SEC insider
    trades. Each part is optional and fails on its own; none of it filters a pick."""
    new['econ'] = dict(today=econ.on(d), upcoming=econ.upcoming(d, 7), calendar_stale=econ.stale(d))
    tickers = [r['ticker'] for r in (new.get('active') or []) + (new.get('lookout') or [])]
    if alp is not None and alp.available and tickers:
        try:
            start = datetime.fromtimestamp(now - 36 * 3600, ET).isoformat()
            heads = {}
            for n in alp.news(tickers, start):
                for t in n['symbols']:
                    if t in tickers and len(heads.setdefault(t, [])) < 3:
                        heads[t].append(n)
            new['news'] = dict(source='Alpaca news (Benzinga), last 36 hours', by_ticker=heads)
        except Exception as e:
            new['news'] = dict(error=f'{type(e).__name__}: {str(e)[:80]}')
    try:
        new['macro'] = (fred_mood or fred.mood)()
    except Exception as e:
        new['macro'] = dict(error=f'{type(e).__name__}: {str(e)[:80]}')
    try:
        ed = edgar or Edgar()
        new['insiders'] = dict(source='SEC EDGAR Form 4, open-market buys and sales, last 30 days',
                               by_ticker=ed.insiders(tickers, d))
    except Exception as e:
        new['insiders'] = dict(error=f'{type(e).__name__}: {str(e)[:80]}')
    for r in (new.get('active') or []) + (new.get('lookout') or []):
        ins = ((new.get('insiders') or {}).get('by_ticker') or {}).get(r['ticker']) or {}
        if ins.get('note'):
            r['insiders'] = ins['note']
        hl = ((new.get('news') or {}).get('by_ticker') or {}).get(r['ticker'])
        if hl:
            r['news'] = hl[0]['headline']
    return new


def main(argv=None):
    os.makedirs('state', exist_ok=True)
    ap = argparse.ArgumentParser()
    ap.add_argument('--fixture', action='append', default=[], help='TICKER=path to Yahoo 5m JSON')
    ap.add_argument('--no-fetch', action='store_true')
    ap.add_argument('--tickers', default='')
    ap.add_argument('--out', default='site/dashboard.html')
    ap.add_argument('--briefing', action='store_true', help='also build the premarket briefing')
    ap.add_argument('--rank', action='store_true', help='force the opportunity screen even if today\'s exists')
    a = ap.parse_args(argv)
    cfg = json.load(open('config/strategies.json'))
    profiles = json.load(open('config/profiles.json'))['profiles']
    ledger = Ledger(LEDGER)
    now = int(time.time())
    health = []
    briefs = []
    snap = load_opportunities()
    live_changed = False
    watch_items, watch_src, watch_d = [], None, None
    if not a.no_fetch:
        y = Yahoo()
        fixtures = dict(f.split('=', 1) for f in a.fixture)
        if not fixtures:
            snap = refresh_opportunities(snap, y, profiles, now, force=a.rank, ledger=ledger)
        picks = [r['ticker'] for r in (snap or {}).get('active', [])]
        base = cfg['watchlist'] + [t for t in picks if t not in cfg['watchlist']]
        watch_d = briefing_date(now)
        watch_items, watch_src = cw.load(str(watch_d))
        base += [w['ticker'] for w in watch_items if w['ticker'] not in base]
        ctx_cfg = json.load(open('config/context.json')) if os.path.exists('config/context.json') else None
        swing_cfg = json.load(open('config/swing.json')) if os.path.exists('config/swing.json') else None
        market_fn = None
        if not fixtures:
            try:  # V1 M2 market regime: SPY trend, VIX, breadth proxy (RSP vs SPY); free Yahoo daily bars
                mk = {}
                for sym in ('SPY', 'RSP', '^VIX'):
                    try:
                        mk[sym], _ = y.bars(sym, '1d', '1y', False, ttl=6 * 3600)
                    except Exception:
                        mk[sym] = None
                market_fn = lambda d, mk=mk: ctx.market(mk.get('SPY'), mk.get('RSP'), mk.get('^VIX'), d, ctx_cfg)
            except Exception as e:
                print(f'market context skipped: {type(e).__name__}')
        known_setups = {}
        for e in ledger.of('setup'):
            known_setups.setdefault(setup_id(e), e['id'])
        tickers = [t.strip().upper() for t in a.tickers.split(',') if t.strip()] or list(fixtures) or base
        for t in tickers:
            try:
                if t in fixtures:
                    bars = Yahoo.parse(json.load(open(fixtures[t])))
                    meta = dict(source='fixture', fetched_at=now, delay='historical fixture')
                    daily = None
                else:
                    bars, meta = y.bars(t, '5m', '5d', True)
                    try:
                        daily, _ = y.bars(t, '1d', '1y', False, ttl=6 * 3600)
                    except Exception as e:
                        daily = None
                        meta['daily_error'] = str(e)[:120]
                if daily and meta.get('source') != 'fixture':
                    try:  # V1 M5 swing layer: shadow only, completed daily bars only
                        et_n = datetime.fromtimestamp(now, ET)
                        done_d = swing.completed(daily, et_n.date(), (et_n.hour, et_n.minute) >= (16, 15))
                        for ev in swing.scan(t, done_d, swing_cfg):
                            ledger.append(ev, now)
                    except Exception as e:
                        meta['swing_error'] = f'{type(e).__name__}: {str(e)[:80]}'
                fresh = classify(meta, bars[-1].end if bars else None, now, 'replay')
                for w in [w for w in watch_items if w['ticker'] == t] if meta.get('source') != 'fixture' else []:
                    st = cw.check(w, bars, watch_d)
                    ledger.append(dict(type='channel_watch', id=f"cw:{watch_d}:{t}:{w['level']}:{st['state']}", session=str(watch_d),
                                       ticker=t, level=w['level'], kind=w['kind'], text=w['text'], source=watch_src,
                                       counts_as_validated=False, ts=now, **{k: st[k] for k in ('state', 'at', 'price', 'note')}), now)
                if snap and t in [r['ticker'] for r in snap.get('active', [])] and meta.get('source') != 'fixture':
                    pick = next(r for r in snap['active'] if r['ticker'] == t)
                    st = personal.live_status(pick, bars, datetime.strptime(snap['session'], '%Y-%m-%d').date())
                    if st:
                        snap.setdefault('live', {})[t] = dict(st, checked_at=now)
                        live_changed = True
                if a.briefing:
                    bd = briefing_date(now)
                    b = brf.brief_ticker(t, bars, daily or daily_from_intraday(bars), bd, now, meta)
                    b['id'] = f'brief:{t}:{bd}:{now // 1800}'
                    ledger.append(b, now)
                    briefs.append(b)
                n = 0
                aliases = {}
                for ev in scan_ticker(t, bars, daily, cfg, now, market_fn=market_fn, ctx_cfg=ctx_cfg):
                    # setups logged before stable ids (V1 M1) keep their original id, so re-scans don't duplicate them
                    if ev.get('type') == 'setup' and ev['id'] in known_setups and known_setups[ev['id']] != ev['id']:
                        aliases[ev['id']] = ev['id'] = known_setups[ev['id']]
                    elif ev.get('setup_id') in aliases:
                        ev['setup_id'] = aliases[ev['setup_id']]
                    if ledger.append(ev, now):
                        n += 1
                        if ev.get('type') == 'setup':
                            known_setups.setdefault(setup_id(ev), ev['id'])
                health.append(dict(ticker=t, ok=True, bars=len(bars), new_events=n, **{k: meta.get(k) for k in ('source', 'delay', 'cache_hit')}, freshness=fresh))
            except Exception as e:
                health.append(dict(ticker=t, ok=False, error=f'{type(e).__name__}: {str(e)[:160]}'))
    # Forward paper loop: only during a live session and only on real (non-fixture) data.
    et_now = datetime.fromtimestamp(now, ET)
    in_session = is_trading_day(et_now.date()) and (9, 45) <= (et_now.hour, et_now.minute) and et_now.time() <= session_close(et_now.date())
    if in_session and not a.no_fetch and not a.fixture:
        alp = AlpacaPaper()
        chains = ChainSource(alpaca=alp)
        today = str(et_now.date())
        me = personal.load_profile()

        chain_memo = {}

        def chain_fn(t):
            if t in chain_memo:  # one fetch per ticker per run (forward, shadow and flow share it)
                return chain_memo[t]
            chain_memo[t] = chains.fetch(t)  # CBOE first; free Alpaca indicative feed when CBOE is blocked
            return chain_memo[t]

        def on_open(fill):
            mirror.mirror(ledger, alp, 'open', fill, fill['price'], today, now, profile_json=me)

        def on_close(fill, ex):
            mirror.mirror(ledger, alp, 'close', fill, ex['price'], today, now, profile_json=me)
        evs = ledger.read()
        setups = [e for e in evs if e.get('type') == 'setup' and e.get('session') == today]
        outs = {e['setup_id']: e for e in evs if e.get('type') == 'outcome' and e.get('stop_mode') == 'touch' and e.get('session') == today}
        forward.process(ledger, setups, chain_fn, profiles, cfg['options'], now, on_open=on_open,
                        stage_rank=cfg.get('stage_rank'), outcomes=outs)
        over = (et_now.hour, et_now.minute) >= (session_close(et_now.date()).hour, 0) or (et_now.hour, et_now.minute) >= (15, 40)  # close before the 15:45 cutoff
        forward.manage(ledger, outs, chain_fn, profiles, now, over, on_close=on_close)
        mirror.chase_and_expire(ledger, alp, today, now)  # unfilled closes -> market close; stale opens -> cancel
        mirror.flatten(ledger, alp, today, now)
        mirror.reconcile(ledger, alp, today, now)
        try:  # how far behind is Yahoo? compare SPY with Alpaca's free real-time IEX bar (research only)
            if alp.available:
                ybars, _ = y.bars('SPY', '5m', '5d')
                cc = crosscheck.compare(ybars, alp.latest_bar('SPY'), now)
                ledger.append(dict(type='data_check', id=f'dc:SPY:{now // 300}', ticker='SPY', session=today, ts=now, **cc), now)
                health.append(dict(ticker='SPY Yahoo vs IEX', ok=True, bars='', new_events='', source='alpaca_iex cross-check',
                                   delay='IEX real time', crosscheck=cc, freshness=dict(status=cc['status'], notes=cc.get('notes') or [
                                       f"Yahoo about {cc.get('yahoo_lag_min')} min behind IEX, price diff {cc.get('price_diff_pct')}%"])))
        except Exception as e:
            print(f'data cross-check skipped: {type(e).__name__}: {str(e)[:120]}')
        # Swing signals as Alpaca paper stock positions (owner decision, 2026-12-15); options rules untouched
        try:
            swing_stock.enter(ledger, alp, et_now.date(), now, alp.stock_price, dry_run=not mirror.enabled())
            swing_stock.manage(ledger, alp, et_now.date(), now)
        except Exception as e:
            print(f'swing stock step skipped: {type(e).__name__}: {str(e)[:120]}')
        # V1 M6 options-activity tags (free chain data, side unknown; tags only, never a filter)
        try:
            flow_cfg = json.load(open('config/flow.json')) if os.path.exists('config/flow.json') else None
            flow_t = list(cfg['watchlist']) + sorted({s['ticker'] for s in setups if s.get('status') == 'qualified'} - set(cfg['watchlist']))
            flow.record(ledger, flow_t, chain_fn, parse_cboe, today, now, flow_cfg)
            flow.tag_setups(ledger, [e for e in ledger.read() if e.get('type') == 'setup' and e.get('session') == today], today, now, flow_cfg)
        except Exception as e:
            print(f'flow step skipped: {type(e).__name__}: {str(e)[:120]}')
        # Layer 2: shadow record for every qualified setup (hypothetical; never sent to Alpaca)
        sp = mirror.MIRROR_PROFILE
        try:
            shadow.record(ledger, setups, chain_fn, sp, profiles[sp], cfg['options'], now)
            shadow.manage(ledger, outs, chain_fn, profiles[sp], now, over)
        except Exception as e:
            print(f'shadow step skipped: {type(e).__name__}: {str(e)[:120]}')
        # yesterday's last orders (e.g. the 3:40 PM flatten) often fill after the last scan: reconcile once more
        prev = sorted({f.get('session') for f in ledger.of('paper_fill') if f.get('session') and f['session'] < today})
        if prev:
            try:
                if mirror.reconcile(ledger, alp, prev[-1], now):
                    journal_sync.sync(ledger.read(), prev[-1])
            except Exception as e:
                print(f'previous-session reconcile skipped: {type(e).__name__}: {str(e)[:120]}')
        try:
            n = journal_sync.sync(ledger.read(), today)
            if n:
                print(f'Airtable Paper Trades: {n} row(s) upserted')
        except Exception as e:
            print(f'Airtable sync skipped: {type(e).__name__}: {str(e)[:120]}')
    if live_changed:
        with open(OPP, 'w') as f:
            json.dump(snap, f, indent=1, default=str)
    os.makedirs(os.path.dirname(a.out) or '.', exist_ok=True)
    if briefs:
        with open(os.path.join(os.path.dirname(a.out) or '.', 'briefing.txt'), 'w') as f:
            f.write(brf.text_summary(briefs) + '\n')
    pages = build(ledger.read(), profiles, cfg, health, now, snap, personal.load_profile())
    site_dir = os.path.dirname(a.out) or '.'
    for name, html in pages.items():  # one page per section (owner decision, 2026-12-16)
        with open(os.path.join(site_dir, name), 'w') as f:
            f.write(html)
    with open(a.out, 'w') as f:  # old link: send it to the Today page
        f.write("<!doctype html><meta charset='utf-8'><meta http-equiv='refresh' content='0;url=/today.html'>"
                "<a href='/today.html'>Today</a>")
    json.dump(health, open('state/last_health.json', 'w'), indent=1)
    if a.out == 'site/dashboard.html':
        try:  # plain-English home page for friends and family (itl/report/plain.py)
            from itl.report import plain
            plain.write_home(ledger.read(), None, now)
        except Exception as e:
            print(f'home page skipped: {type(e).__name__}: {str(e)[:120]}')
    if not a.fixture:
        try:  # V1 M7 performance and validation report (reads the ledger only)
            rep = perf.report(ledger.read())
            json.dump(rep, open('state/performance.json', 'w'), indent=1, default=str)
            with open('state/performance.md', 'w') as f:
                f.write(perf.markdown(rep))
        except Exception as e:
            print(f'performance report skipped: {type(e).__name__}: {str(e)[:120]}')
    for h in health:
        print(h)
    return 0 if all(h['ok'] for h in health) or not health else 1


if __name__ == '__main__':
    sys.exit(main())
