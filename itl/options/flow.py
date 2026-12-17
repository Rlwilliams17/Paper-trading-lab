"""V1 M6: our own options-activity metric from free chain data. TAGS ONLY: never qualifies a setup,
never changes priority, never places or sizes an order.

This is NOT an options-flow sweep feed and NOT a replica of any paid or channel product. Free data has
no trade side (we cannot tell whether buyers or sellers started a trade), no sweep/block flags and
no exchange routing. What it does measure, per ticker per scan, for contracts within the chain's
expiry window (about 7 days):
  - call vs put volume and premium (volume x day VWAP x 100) today; side unknown
  - unusual contracts: today's volume >= vol_oi_min x prior-day open interest, with minimum volume and
    premium; each with moneyness (% out of the money), days to expiry and premium
  - repeat activity: a contract flagged as unusual on 2+ scans the same day
A setup's flow tag compares that with its direction (calls for longs, puts for shorts).
Price sweeps (itl/scanners/sweep.py) are a separate, unrelated concept.
"""

DEFAULTS = dict(vol_oi_min=2.0, min_volume=100, min_premium=25000, call_share_lean=0.6, max_tag_lag_s=3600, max_listed=5)


def summarize(chain, session, cfg=None):
    c = dict(DEFAULTS, **(cfg or {}))
    spot = chain.get('spot')
    call_v = put_v = 0
    call_p = put_p = 0.0
    unusual, priced = [], 0
    for k in chain.get('contracts') or []:
        if k.get('volume_date') != session or not k.get('volume'):
            continue
        v = k['volume']
        px = k.get('vwap') or (((k.get('bid') or 0) + (k.get('ask') or 0)) / 2) or 0
        prem = v * px * 100
        priced += bool(k.get('vwap'))
        if k['right'] == 'C':
            call_v, call_p = call_v + v, call_p + prem
        else:
            put_v, put_p = put_v + v, put_p + prem
        oi = k.get('open_interest') or 0
        if v >= c['min_volume'] and prem >= c['min_premium'] and v >= c['vol_oi_min'] * max(oi, 1):
            otm = None
            if spot:
                otm = round(((k['strike'] - spot) if k['right'] == 'C' else (spot - k['strike'])) / spot * 100, 2)
            unusual.append(dict(symbol=k['symbol'], right=k['right'], strike=k['strike'], dte=k.get('dte'), volume=v,
                                open_interest=oi, vol_oi=round(v / max(oi, 1), 1), premium=round(prem), otm_pct=otm))
    tot = call_p + put_p
    unusual.sort(key=lambda u: -u['premium'])
    return dict(call_volume=call_v, put_volume=put_v, call_premium=round(call_p), put_premium=round(put_p),
                call_share=round(call_p / tot, 3) if tot else None,
                put_call_volume=round(put_v / call_v, 2) if call_v else None,
                unusual=unusual[:c['max_listed']], n_unusual=len(unusual), premium_from_vwap=priced,
                note='side unknown (free data); short-dated contracts only')


def tag(setup, summaries, cfg=None):
    """summaries: this ticker's flow events today, oldest first. Uses the latest one at or before now."""
    c = dict(DEFAULTS, **(cfg or {}))
    if not summaries:
        return None
    last = summaries[-1]
    right = 'C' if setup['direction'] == 'long' else 'P'
    seen = {}
    for s in summaries:
        for u in s.get('unusual') or []:
            seen[u['symbol']] = seen.get(u['symbol'], 0) + 1
    share = last.get('call_share')
    lean = None if share is None else 'calls' if share >= c['call_share_lean'] else 'puts' if share <= 1 - c['call_share_lean'] else 'mixed'
    want = 'calls' if right == 'C' else 'puts'
    aligned_unusual = [u for u in last.get('unusual') or [] if u['right'] == right]
    return dict(premium_lean=lean, premium_aligned=lean == want if lean else None,
                unusual_aligned=len(aligned_unusual), unusual_against=len([u for u in last.get('unusual') or [] if u['right'] != right]),
                repeat_aligned=len([u for u in aligned_unusual if seen.get(u['symbol'], 0) >= 2]),
                lag_s=last['ts'] - setup['decided_at'], measure='tag only; side unknown')


def record(ledger, tickers, chain_fn, parse, session, now, cfg=None):
    """One 'flow' event per ticker per 5-minute slot."""
    n = 0
    for t in tickers:
        try:
            payload, meta = chain_fn(t)
            ch = parse(payload, meta['fetched_at'])
        except Exception as e:
            ledger.append(dict(type='flow', id=f'flow:{t}:{now // 300}', ticker=t, session=session, ts=now,
                               error=f'{type(e).__name__}'), now)
            continue
        ledger.append(dict(type='flow', id=f'flow:{t}:{now // 300}', ticker=t, session=session, ts=now,
                           feed=ch['contracts'][0].get('feed') if ch['contracts'] else None, **summarize(ch, session, cfg)), now)
        n += 1
    return n


def tag_setups(ledger, setups, session, now, cfg=None):
    """Attach one flow_tag to each qualified setup of today, from flow seen up to an hour before its decision
    and no later than when it was first logged."""
    c = dict(DEFAULTS, **(cfg or {}))
    events = ledger.read()
    have = {e['setup_id'] for e in events if e.get('type') == 'flow_tag'}
    flows = [e for e in events if e.get('type') == 'flow' and e.get('session') == session and not e.get('error')]
    n = 0
    for s in setups:
        if s.get('status') != 'qualified' or s['id'] in have or s.get('session') != session:
            continue
        # causal: only flow seen by the time the setup was first logged (when an order could have been placed)
        seen_at = s.get('recorded_at') or s['decided_at']
        mine = sorted([f for f in flows if f['ticker'] == s['ticker'] and s['decided_at'] - c['max_tag_lag_s'] <= f['ts'] <= seen_at],
                      key=lambda f: f['ts'])
        tg = tag(s, mine, c)
        if tg is None:
            continue
        ledger.append(dict(type='flow_tag', id=f"flow_tag:{s['id']}", setup_id=s['id'], strategy=s.get('strategy'),
                           ticker=s['ticker'], session=session, ts=now, **tg), now)
        n += 1
    return n
