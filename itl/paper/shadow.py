"""Layer 2: shadow testing (V1 milestone 1, 2026-12-15). HYPOTHETICAL, never an Alpaca trade.

Every qualified setup gets one shadow record, whether or not it was executed, so each strategy
can be judged on its own even when portfolio limits, competing signals, contract cost or a
pause kept it from using paper capital. Records say why a setup was not executed.

Pricing, most realistic first:
  'option quote': the contract our filters would pick with the nominal per-trade budget
                  ($250 = starting cash x per-trade %), bought at the ASK of the chain fetched for
                  the decision (quote_lag_s says how late that chain was), sold at the BID at the
                  underlying stop/target or the session end. Fees included.
  'underlying only': no quote was taken in time (setup older than the 60-minute window or the
                  chain failed). Result is the underlying R multiple only: NOT an option return.
Only bars and quotes available at decision time are used; exits use the same underlying
outcome rules as the paper engine (stop touch, target, session end).
"""
from itl.options.chain import parse_cboe
from itl.paper import forward, staging

TYPES = ('shadow_open', 'shadow_mark', 'shadow_exit')


def _variants(o, marks, exit_bid):
    """V1 M4: option exit variants (L005 staged, +20% all out, ...) on this trade's own bid marks.
    Marks are only taken when a scan runs (about hourly), so intrabar peaks are missed, and the path
    ends at the baseline exit, so a runner cannot outlive it: a coarse, conservative comparison. Returns {variant: return % before fees}."""
    path = sorted(marks) + ([(10 ** 12, exit_bid)] if exit_bid is not None else [])
    if not path or not o.get('entry'):
        return {}
    return {v: staging.simulate_exits(v, o['qty'], o['entry'], path)['ret_pct'] for v in staging.EXIT_VARIANTS}


def _why_not(setup_id, events, profile):
    """Reasons a setup did not become an actual paper fill (empty if it did)."""
    for e in events:
        if e.get('type') == 'paper_fill' and e.get('profile') == profile and e.get('setup_id') == setup_id:
            return []
    out = []
    for e in events:
        if e.get('setup_id') != setup_id:
            continue
        if e.get('type') == 'merged':
            out += e.get('reasons') or ['merged into a higher-ranked setup']
        elif e.get('type') == 'eligibility' and e.get('profile') in (profile, None) and not e.get('ok'):
            out += e.get('reasons') or ['not eligible']
        elif e.get('type') == 'no_trade' and e.get('profile') == profile:
            out += e.get('reasons') or ['risk gate']
    return out or ['not checked within the 60-minute window (no scan ran in time)']


def _session_of(ts):
    from datetime import datetime
    from itl.bars import ET
    return str(datetime.fromtimestamp(ts, ET).date())


def record(ledger, setups, chains_fn, profile_name, profile, opt_cfg, now):
    """Open one shadow record per qualified setup that has none yet."""
    events = ledger.read()
    have = {e['setup_id'] for e in events if e.get('type') == 'shadow_open'}
    elig = {}
    for e in events:
        if e.get('type') == 'eligibility' and e.get('profile') == profile_name and e.get('pick'):
            elig[e['setup_id']] = e
    nominal = profile.get('position_usd') or profile['starting_cash'] * profile['max_premium_per_trade_pct'] / 100
    n = 0
    for s in setups:
        if s.get('status') != 'qualified' or s['id'] in have:
            continue
        executed = any(e.get('type') == 'paper_fill' and e.get('setup_id') == s['id'] and e.get('profile') == profile_name for e in events)
        shadow_only = s.get('execution') == 'shadow'
        # a merged setup is still worth judging alone; decide only once its leader was decided
        if not executed and not shadow_only and s['id'] not in {e['setup_id'] for e in events if e.get('type') in ('eligibility', 'merged')} \
                and now - s['decided_at'] <= forward.MAX_SETUP_AGE_S:
            continue  # the forward loop has not looked at it yet
        base = dict(type='shadow_open', id=f"shadow:{s['id']}", setup_id=s['id'], strategy=s.get('strategy'), variant=s.get('variant'),
                    ticker=s.get('ticker'), direction=s.get('direction'), session=s.get('session'), decided_at=s.get('decided_at'),
                    entry_ref=s.get('entry_ref'), stop_ref=s.get('stop_ref'), executed=executed, profile=profile_name,
                    not_executed=[] if executed else (['shadow-only strategy: not yet eligible for paper orders (V1 M3)'] if shadow_only
                                                      else _why_not(s['id'], events, profile_name)), ts=now,
                    measure='HYPOTHETICAL shadow trade, not an Alpaca order')
        pick, lag = None, None
        e = elig.get(s['id'])
        if e:
            pick, lag = e['pick'], e['ts'] - s['decided_at']
        elif chains_fn and now - s['decided_at'] <= forward.MAX_SETUP_AGE_S:
            try:
                payload, meta = chains_fn(s['ticker'])
                chain = parse_cboe(payload, meta['fetched_at'])
                p, _, _, _ = forward._select(chain, s, opt_cfg, nominal, profile['fee_per_contract'], now)
                if p:
                    pick, lag = {k: p[k] for k in ('symbol', 'strike', 'expiry', 'bid', 'ask', 'qty', 'est_cost', 'spread_pct')}, now - s['decided_at']
                else:
                    base['pricing_note'] = 'no contract within the nominal budget passed the filters'
            except Exception as ex:
                base['pricing_note'] = f'chain unavailable: {type(ex).__name__}'
        if pick:
            fees = pick['qty'] * profile['fee_per_contract']
            ledger.append(dict(base, pricing='option quote', symbol=pick['symbol'], qty=pick['qty'], entry=pick['ask'],
                               spread_pct=pick.get('spread_pct'), cost=round(pick['qty'] * pick['ask'] * 100 + fees, 2),
                               quote_lag_s=lag), now)
        else:
            ledger.append(dict(base, pricing='underlying only'), now)
        n += 1
    return n


def manage(ledger, outcomes_by_setup, chains_fn, profile, now, session_over):
    """Close open shadow records: option-priced ones at the BID, underlying-only ones on the final R."""
    events = ledger.read()
    closed = {e['setup_id'] for e in events if e.get('type') == 'shadow_exit'}
    marks = {}
    for e in events:
        if e.get('type') == 'shadow_mark':
            marks.setdefault(e['setup_id'], []).append((e['ts'], e['bid']))
    cache = {}

    def chain_of(t):
        if t not in cache:
            try:
                payload, meta = chains_fn(t)
                cache[t] = parse_cboe(payload, meta['fetched_at'])
            except Exception:
                cache[t] = None
        return cache[t]
    n = 0
    for o in [e for e in events if e.get('type') == 'shadow_open' and e['setup_id'] not in closed]:
        out = outcomes_by_setup.get(o['setup_id']) or {}
        final = out.get('result') in ('stop', 'target')
        if not (final or session_over):
            if o.get('pricing') == 'option quote' and chains_fn and o.get('session') == _session_of(now):
                ch = chain_of(o['ticker'])
                q = next((c for c in ch['contracts'] if c['symbol'] == o['symbol']), None) if ch else None
                if q and q.get('bid'):
                    ledger.append(dict(type='shadow_mark', id=f"shadow_mark:{o['setup_id']}:{now // 300}", setup_id=o['setup_id'],
                                       ts=now, bid=q['bid'], quote_asof=ch.get('asof'), measure='HYPOTHETICAL shadow mark'), now)
            continue
        reason = out.get('result') if final else 'session end'
        base = dict(type='shadow_exit', id=f"shadow_exit:{o['setup_id']}", setup_id=o['setup_id'], strategy=o.get('strategy'),
                    variant=o.get('variant'), ticker=o.get('ticker'), session=o.get('session'), ts=now, reason=reason,
                    executed=o.get('executed'), pricing=o.get('pricing'), measure='HYPOTHETICAL shadow trade, not an Alpaca order')
        if o.get('pricing') == 'option quote':
            chain = chain_of(o['ticker']) if chains_fn else None
            q = next((c for c in chain['contracts'] if c['symbol'] == o['symbol']), None) if chain else None
            if not q or not q.get('bid'):
                if session_over:
                    ledger.append(dict(base, exit=0.0, pnl=round(-o['cost'], 2), note='no bid at session end: counted as a total loss',
                                       exit_variants=_variants(o, marks.get(o['setup_id'], []), 0.0)), now)
                    n += 1
                continue
            fees = o['qty'] * profile['fee_per_contract']
            pnl = o['qty'] * q['bid'] * 100 - fees - o['cost']
            ledger.append(dict(base, exit=q['bid'], pnl=round(pnl, 2), quote_asof=chain.get('asof'), underlying_r=out.get('r'),
                               exit_variants=_variants(o, marks.get(o['setup_id'], []), q['bid'])), now)
        else:
            ledger.append(dict(base, underlying_r=out.get('r')), now)
        n += 1
    return n


def tally(events, session=None):
    """Per strategy: shadow trades closed, option-priced P&L, underlying-only R (kept apart)."""
    opens = {e['setup_id']: e for e in events if e.get('type') == 'shadow_open'}
    agg = {}
    for x in events:
        if x.get('type') != 'shadow_exit' or (session and x.get('session') != session):
            continue
        k = x.get('strategy') or 'unknown'
        a = agg.setdefault(k, dict(n_option=0, wins=0, pnl=0.0, n_underlying=0, r=0.0, executed=0))
        a['executed'] += bool((opens.get(x['setup_id']) or {}).get('executed'))
        if x.get('pricing') == 'option quote' and x.get('pnl') is not None:
            a['n_option'] += 1
            a['wins'] += x['pnl'] > 0
            a['pnl'] = round(a['pnl'] + x['pnl'], 2)
        elif x.get('underlying_r') is not None:
            a['n_underlying'] += 1
            a['r'] = round(a['r'] + x['underlying_r'], 2)
    return agg


def lines(events, session=None):
    out = []
    for k, a in sorted(tally(events, session).items()):
        parts = []
        if a['n_option']:
            parts.append(f"{a['wins']}W-{a['n_option'] - a['wins']}L option-priced ${a['pnl']:+,.2f}")
        if a['n_underlying']:
            parts.append(f"{a['n_underlying']} underlying-only {a['r']:+.2f}R")
        out.append(f"{k}: " + '; '.join(parts))
    return out


def variant_line(events, min_n=30):
    """One line: mean option return per exit variant vs the baseline shadow exit, same trades."""
    rows = [x for x in events if x.get('type') == 'shadow_exit' and x.get('exit_variants')]
    opens = {e['setup_id']: e for e in events if e.get('type') == 'shadow_open'}
    base = []
    for x in rows:
        o = opens.get(x['setup_id']) or {}
        if o.get('entry') and x.get('exit') is not None:  # gross, like the variants (fees excluded on both sides)
            base.append((x, (x['exit'] - o['entry']) / o['entry'] * 100))
    if not base:
        return None
    n = len(base)
    bmean = sum(b for _, b in base) / n
    means = {v: sum(x['exit_variants'].get(v, 0) for x, _ in base) / n for v in staging.EXIT_VARIANTS}
    v, m = max(means.items(), key=lambda kv: kv[1])
    return (f"Option exit variants (hypothetical, scan-time marks): best {v} {m:+.1f}% vs baseline {bmean:+.1f}% per trade "
            f"(n={n}{'' if n >= min_n else ', too small'})")
