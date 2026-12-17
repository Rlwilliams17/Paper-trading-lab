"""SEC EDGAR insider trades (Form 4) for the day's picks. Free, official, no key.

The SEC asks automated clients to send a User-Agent naming who they are with a contact
email. That comes from the SEC_USER_AGENT environment variable (repo variable); without it
this step is skipped. We stay far under the SEC's 10 requests a second.

Only open-market purchases (code P) and sales (code S) are counted: grants, option exercises
and tax withholding are routine and say little. Context only, never a trade filter.
"""
import json
import os
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, timedelta

from itl.data.providers import cached

TICKERS = 'https://www.sec.gov/files/company_tickers.json'
SUBS = 'https://data.sec.gov/submissions/CIK{cik:010d}.json'
DOC = 'https://www.sec.gov/Archives/edgar/data/{cik}/{acc}/{doc}'


class Edgar:
    name = 'sec_edgar'

    def __init__(self, user_agent=None, pause=0.15):
        self.ua = user_agent if user_agent is not None else os.environ.get('SEC_USER_AGENT', '')
        self.pause = pause

    @property
    def available(self):
        return '@' in (self.ua or '')

    def _get(self, url, raw=False):
        time.sleep(self.pause)
        req = urllib.request.Request(url, headers={'User-Agent': self.ua, 'Accept-Encoding': 'identity'})
        with urllib.request.urlopen(req, timeout=20) as r:
            body = r.read().decode()
        return body if raw else json.loads(body)

    def cik_map(self):
        payload, _, _ = cached('sec_company_tickers', 7 * 86400, lambda: self._get(TICKERS))
        return {v['ticker'].upper().replace('.', '-'): int(v['cik_str']) for v in payload.values()}

    def form4s(self, cik, since, max_n=8):
        subs, _, _ = cached(f'sec_subs_{cik}', 12 * 3600, lambda: self._get(SUBS.format(cik=cik)))
        r = (subs.get('filings') or {}).get('recent') or {}
        out = []
        for form, fdate, acc, doc in zip(r.get('form', []), r.get('filingDate', []), r.get('accessionNumber', []),
                                         r.get('primaryDocument', [])):
            if form == '4' and fdate >= since:
                out.append(dict(date=fdate, acc=acc, doc=doc))
            if len(out) >= max_n:
                break
        return out

    def filing(self, cik, f):
        url = DOC.format(cik=cik, acc=f['acc'].replace('-', ''), doc=f['doc'].split('/')[-1])
        xml, _, _ = cached(f"sec_f4_{f['acc']}", None, lambda: self._get(url, raw=True))
        return parse_form4(xml)

    def insiders(self, tickers, today, days=30):
        """{ticker: summary} for each ticker; summary has buys/sells counts and dollars."""
        if not self.available:
            return dict(_skipped='SEC_USER_AGENT not set (SEC asks for a name and contact email)')
        ciks = self.cik_map()
        since = str((today if isinstance(today, date) else date.fromisoformat(str(today))) - timedelta(days=days))
        out = {}
        for t in tickers:
            cik = ciks.get(t.upper())
            if not cik:
                continue
            try:
                txs = []
                for f in self.form4s(cik, since):
                    txs += [dict(x, filed=f['date']) for x in self.filing(cik, f)]
                out[t] = summarize(txs, days)
            except Exception as e:
                out[t] = dict(error=f'{type(e).__name__}')
        return out


def _val(node, path):
    x = node.find(path)
    return x.text.strip() if x is not None and x.text else None


def parse_form4(xml):
    """Open-market buys and sells from a Form 4 XML: [{who, code, shares, price, value}]."""
    root = ET.fromstring(xml)
    who = _val(root, './reportingOwner/reportingOwnerId/rptOwnerName') or 'insider'
    title = _val(root, './reportingOwner/reportingOwnerRelationship/officerTitle')
    out = []
    for tx in root.findall('./nonDerivativeTable/nonDerivativeTransaction'):
        code = _val(tx, './transactionCoding/transactionCode')
        if code not in ('P', 'S'):
            continue
        try:
            sh = float(_val(tx, './transactionAmounts/transactionShares/value') or 0)
            px = float(_val(tx, './transactionAmounts/transactionPricePerShare/value') or 0)
        except ValueError:
            continue
        out.append(dict(who=who, title=title, code=code, shares=sh, price=px, value=round(sh * px)))
    return out


def summarize(txs, days=30):
    buys = [t for t in txs if t['code'] == 'P']
    sells = [t for t in txs if t['code'] == 'S']
    bv, sv = sum(t['value'] for t in buys), sum(t['value'] for t in sells)
    note = None
    if buys:
        note = f"insider buying: {len(buys)} open-market buy(s), ${bv:,.0f} in {days} days"
    elif sells:
        note = f"insider selling: {len(sells)} sale(s), ${sv:,.0f} in {days} days"
    return dict(buys=len(buys), buy_value=bv, sells=len(sells), sell_value=sv, note=note,
                buyers=sorted({t['who'] for t in buys})[:3])
