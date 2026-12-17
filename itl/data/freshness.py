"""Data freshness gate (L012). Distinguishes real-time, delayed, historical and unknown.
Delayed data can never confirm a live 5m signal; historical replay is allowed explicitly.
"""


def classify(meta, last_bar_end, now_ts, mode):
    """mode: 'replay' (historical, completed sessions) or 'live' (forward, in-session)."""
    age = now_ts - last_bar_end if last_bar_end else None
    status, notes = 'ok', []
    if last_bar_end is None:
        return dict(status='missing', notes=['no bars returned'], age_s=None, mode=mode)
    if mode == 'live':
        if 'delay' in meta and 'real-time' not in meta['delay']:
            status = 'delayed'
            notes.append(f"feed is {meta['delay']}: signals are research only, not live confirmation")
        if age is not None and age > 900:
            status = 'stale'
            notes.append(f'last bar ended {age // 60} min ago')
    else:
        notes.append('historical replay of completed bars')
    return dict(status=status, notes=notes, age_s=age, mode=mode, source=meta.get('source'))
