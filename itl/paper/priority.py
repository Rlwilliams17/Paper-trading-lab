"""One order per opportunity, chosen the same way every time (V1 milestone 1, 2026-12-15).

Several strategies can fire on the same ticker and direction within minutes (X2 and ORB on the
same breakout, for example). Without this, each could send its own Alpaca order. Setups on the
same ticker and direction whose decisions fall within CLUSTER_S of the first one form a cluster.
The cluster sends at most one order and records every contributing strategy.

Priority between clusters (and the leader inside one), first difference wins:
  1. strategy stage rank (config 'stage_rank'; all intraday setups are 'Implemented' today, so equal)
  2. confluence: number of distinct strategies/variants agreeing, more first
  2b. context confluence (V1 M2 tags: RVOL, momentum, trend frames, market, Fibonacci, hourly, Strat, ORB), more first
  3. reward-to-risk to the known target (r_multiple), higher first
  4. earlier decision time
  5. ticker, alphabetical
"""

CLUSTER_S = 15 * 60


def _key(s, stage_rank):
    return (-stage_rank.get(s.get('strategy'), 0), -(s.get('r_multiple') or 0), s.get('decided_at') or 0, s.get('ticker') or '')


def clusters(setups, stage_rank=None, window=CLUSTER_S):
    """setups: qualified setup events. Returns clusters sorted by priority:
    [dict(leader=setup, members=[setups], strategies=[...], key=tuple)]"""
    stage_rank = stage_rank or {}
    groups = []
    for s in sorted(setups, key=lambda s: (s.get('ticker') or '', s.get('direction') or '', s.get('decided_at') or 0)):
        g = groups[-1] if groups else None
        if (g and g['ticker'] == s.get('ticker') and g['direction'] == s.get('direction')
                and (s.get('decided_at') or 0) - g['start'] <= window):
            g['members'].append(s)
        else:
            groups.append(dict(ticker=s.get('ticker'), direction=s.get('direction'), start=s.get('decided_at') or 0, members=[s]))
    out = []
    for g in groups:
        ms = sorted(g['members'], key=lambda s: _key(s, stage_rank))
        lead = ms[0]
        strategies = sorted({f"{m.get('strategy')}:{m.get('variant')}" for m in ms})
        ctx = max(((m.get('context') or {}).get('confluence') or 0) for m in ms)
        k = (-stage_rank.get(lead.get('strategy'), 0), -len(strategies), -ctx, -(lead.get('r_multiple') or 0),
             lead.get('decided_at') or 0, lead.get('ticker') or '')
        out.append(dict(leader=lead, members=ms, strategies=strategies, key=k))
    return sorted(out, key=lambda c: c['key'])
