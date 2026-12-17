"""Source event journal (L014/L016). Records what a channel or instructor showed or claimed.

Rules:
  - A source event never becomes a paper fill or a validated result automatically.
  - Reported percentages are stored as claims, separate from any computed return.
  - Combined multi-leg return is unknown unless every leg's entry premium is known.
  - Recaps summarize earlier events and are excluded from metrics (no double counting).
"""
EVENT_TYPES = {'watch', 'entry_claim', 'add', 'mark', 'trim', 'exit_claim', 'recap', 'test', 'balance_claim'}


def source_event(source, ticker, event_type, displayed_time, legs=(), claim='', evidence='', tz_confidence='assumed ET',
                 airtable_id=None, missing=()):
    if event_type not in EVENT_TYPES:
        raise ValueError(f'unknown event type {event_type}')
    return dict(type='source_observation', source=source, ticker=ticker, event_type=event_type,
                displayed_time=displayed_time, tz_confidence=tz_confidence, legs=[dict(l) for l in legs],
                claim=claim, evidence=evidence, airtable_id=airtable_id, missing=list(missing),
                counts_as_validated=False, excluded_from_metrics=event_type in ('recap', 'balance_claim', 'watch'))


def leg(right, strike, expiry, qty=None, premium=None, multiplier=100, reported_pct=None):
    return dict(right=right, strike=strike, expiry=expiry, qty=qty, premium=premium, multiplier=multiplier,
                reported_pct=reported_pct)


def debit(legs):
    """Total entry debit, or None when any leg premium or quantity is unknown."""
    if not legs or any(l.get('premium') is None or l.get('qty') is None for l in legs):
        return None
    return round(sum(l['premium'] * l['qty'] * l['multiplier'] for l in legs), 2)


def combined_return(legs):
    """Combined % from per-leg reported marks. None unless every leg's entry premium is known."""
    d = debit(legs)
    if d is None or any(l.get('reported_pct') is None for l in legs):
        return None
    value = sum(l['premium'] * l['qty'] * l['multiplier'] * (1 + l['reported_pct'] / 100) for l in legs)
    return round((value - d) / d * 100, 2)


def strangle_breakevens(call_strike, put_strike, total_premium_per_share):
    return round(put_strike - total_premium_per_share, 2), round(call_strike + total_premium_per_share, 2)
