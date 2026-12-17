"""Option chain model and contract eligibility (L008). Read-only. Never forces a pick.

Parses the CBOE delayed-quotes JSON shape (same feed the Research Lab uses). Every
contract keeps its quote timestamp and the feed's delay label.
"""
import re
from datetime import datetime, date

OPT_RE = re.compile(r'^([A-Z.]+)(\d{6})([CP])(\d{8})$')


def parse_cboe(payload, fetched_at, today=None):
    d = payload.get('data') or {}
    spot = d.get('current_price') or d.get('close')
    asof = payload.get('timestamp') or d.get('last_trade_time')
    feed = payload.get('_feed') or 'cboe_delayed'
    delay = payload.get('_delay') or 'about 15 min delayed (per CBOE)'
    out = []
    for o in d.get('options') or []:
        m = OPT_RE.match(o.get('option') or '')
        if not m:
            continue
        exp = datetime.strptime(m.group(2), '%y%m%d').date()
        today_ = today or date.today()
        out.append(dict(symbol=o['option'], underlying=m.group(1), right=m.group(3), strike=int(m.group(4)) / 1000,
                        expiry=str(exp), dte=(exp - today_).days, bid=o.get('bid'), ask=o.get('ask'),
                        volume=o.get('volume'), open_interest=o.get('open_interest'), iv=o.get('iv'),
                        vwap=o.get('vwap'), volume_date=o.get('volume_date', str(today_) if feed == 'cboe_delayed' else None),
                        delta=o.get('delta'), gamma=o.get('gamma'), theta=o.get('theta'), vega=o.get('vega'),
                        multiplier=100, quote_asof=asof, fetched_at=fetched_at, feed=feed,
                        delay=delay))
    return dict(spot=spot, asof=asof, contracts=out)


def eligible(chain, direction, cfg, budget, fee_per_contract, now_ts=None):
    """Return (pick, ranked_ok, rejections). direction long -> calls, short -> puts.

    cfg: dte_min, dte_max, max_spread_pct, max_otm_pct, min_open_interest, max_quote_age_s[, max_oi_pct]
    budget: max dollars for the whole position including fees
    """
    right = 'C' if direction == 'long' else 'P'
    spot = chain['spot']
    rejects, ok = {}, []
    for c in chain['contracts']:
        if c['right'] != right:
            continue
        why = []
        if not (cfg['dte_min'] <= c['dte'] <= cfg['dte_max']):
            continue  # outside the window is not a rejection, just out of scope
        bid, ask = c.get('bid') or 0, c.get('ask') or 0
        if ask <= 0:
            why.append('no ask')
        if bid <= 0:
            why.append('no bid (cannot exit at a real price)')
        mid = (bid + ask) / 2 if ask > 0 else 0
        spread_pct = (ask - bid) / mid * 100 if mid > 0 else None
        if spread_pct is not None and spread_pct > cfg['max_spread_pct']:
            why.append(f'spread {spread_pct:.0f}% > {cfg["max_spread_pct"]}%')
        otm = (c['strike'] - spot) / spot * 100 if right == 'C' else (spot - c['strike']) / spot * 100
        if otm > cfg['max_otm_pct']:
            why.append(f'{otm:.1f}% OTM > {cfg["max_otm_pct"]}%')
        if (c.get('open_interest') or 0) < cfg['min_open_interest']:
            why.append('open interest too low')
        cost1 = ask * c['multiplier'] + fee_per_contract
        if cost1 > budget:
            why.append(f'1 contract ${cost1:,.2f} > budget ${budget:,.2f}')
        if now_ts and c.get('fetched_at') and now_ts - c['fetched_at'] > cfg['max_quote_age_s']:
            why.append('stale quote')
        if why:
            rejects[c['symbol']] = why
            continue
        qty = int(budget // cost1)
        cap = cfg.get('max_oi_pct')
        if cap and c.get('open_interest'):
            lim = int(c['open_interest'] * cap / 100)
            if lim < 1:
                rejects[c['symbol']] = [f'1 contract is over {cap}% of open interest']
                continue
            qty = min(qty, lim)  # liquidity: never more than max_oi_pct of open interest
        ok.append(dict(c, mid=round(mid, 3), spread_pct=round(spread_pct, 1), otm_pct=round(otm, 2), qty=qty,
                       est_cost=round(qty * cost1, 2), max_loss=round(qty * cost1, 2),
                       breakeven=round(c['strike'] + ask if right == 'C' else c['strike'] - ask, 2)))
    # closest to the money first, then tighter spread; never pick far OTM just because it is cheap
    ok.sort(key=lambda c: (abs(c['otm_pct']), c['spread_pct']))
    return (ok[0] if ok else None), ok, rejects
