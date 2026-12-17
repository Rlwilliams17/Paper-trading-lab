"""Upsert signal records into the Airtable Signal Journal (REST). Optional: needs the
AIRTABLE_TOKEN secret (a personal access token scoped to this base, records write only)."""
import json
import os
import urllib.error
import urllib.request

BASE = os.environ.get('AIRTABLE_BASE_ID', '')
TABLE = os.environ.get('AIRTABLE_SIGNALS_TABLE', 'Signal Journal')
F = dict(id='Id', source='Source', ticker='Ticker', ts='Ts',
         contract='Contract', quotes='Quotes', outcome='Outcome', ret='Ret',
         risk='Risk', evidence='Evidence', status='Status')


def configured():
    return bool(os.environ.get('AIRTABLE_TOKEN'))


def _yn(v):
    return 'unknown' if v is None else 'yes' if v else 'no'


def fields(sig):
    leg = (sig.get('legs') or [{}])[0]
    contract = ' '.join(str(x) for x in (sig.get('ticker'), leg.get('expiry'),
                                          f"{leg.get('strike'):g}{leg.get('right')}" if leg.get('strike') else None) if x)
    if sig.get('level') is not None:
        contract = f"{sig.get('ticker')} {sig.get('trigger')} {sig['level']:g} for {'calls' if sig.get('right') == 'C' else 'puts'}"
    o = sig.get('outcome') or {}
    f = sig.get('fit') or {}
    quotes = f"alert {sig['price']}" if sig.get('price') else 'alert price not given'
    if o.get('status') == 'scored':
        quotes += f"; high after {o['max_price']}; last {o['close_price']}"
    out = {
        F['id']: sig['signal_id'],
        F['source']: sig['source'],
        F['ticker']: sig.get('ticker') or '?',
        F['ts']: sig['displayed_time'],
        F['contract']: f"{sig['event_type']}: {contract}".strip(),
        F['quotes']: quotes,
        F['outcome']: (f"max {o['max_pct']:+}% / last {o['close_pct']:+}% ({o['basis']})" if o.get('status') == 'scored'
                       else 'not scored yet'),
        F['risk']: (f"1 contract ${f.get('cost_1_contract')}; fits live $37.50: {_yn(f.get('fits_live'))}; "
                    f"fits paper $250: {_yn(f.get('fits_paper'))}; in 9:45-11:00 window: {_yn(f.get('in_window'))}; "
                    f"our scanner agreed: {'yes' if sig.get('linked_setups') else 'no'}"),
        F['evidence']: (sig.get('claim') or '')[:900] + (f"\nMissing: {', '.join(sig['missing'])}" if sig.get('missing') else ''),
        F['status']: 'Complete' if o.get('status') == 'scored' else 'Needs verification' if sig.get('parse_status') != 'parsed' else 'In progress',
    }
    if o.get('status') == 'scored':
        out[F['ret']] = o['close_pct']
    return out


def upsert(signals):
    return upsert_rows(TABLE, F['id'], [fields(s) for s in signals])


def upsert_rows(table, merge_field, rows):
    """Upsert rows (dicts keyed by field id) into an Airtable table, 10 per request."""
    tok = os.environ.get('AIRTABLE_TOKEN', '')
    if not tok or not rows:
        return 0
    n = 0
    for i in range(0, len(rows), 10):
        body = dict(performUpsert=dict(fieldsToMergeOn=[merge_field]), typecast=True,
                    records=[dict(fields=r) for r in rows[i:i + 10]])
        req = urllib.request.Request(f'https://api.airtable.com/v0/{BASE}/{table}', data=json.dumps(body).encode(),
                                     method='PATCH', headers={'Authorization': f'Bearer {tok}', 'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                n += len(json.loads(r.read().decode()).get('records') or [])
        except urllib.error.HTTPError as e:
            raise RuntimeError(f'Airtable HTTP {e.code}: {e.read().decode()[:160]}') from None
    return n
