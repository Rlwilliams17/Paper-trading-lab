"""Static, iPad-first dashboard in Staart branding. One HTML file; the only external request is Google Fonts.

Sections keep three kinds of evidence apart:
  Our replay results     (computed here, underlying R, with sample sizes)
  Paper account activity (simulated fills per profile)
  Source claims          (instructor-reported, never verified, never scored)
"""
import html
import re
from collections import defaultdict
from datetime import datetime

from itl.bars import ET
from itl.paper import risk
from itl.paper.outcomes import summarize

CSS = """
:root{--bg:#FAF6EF;--card:#FFFFFF;--sage:#CFE3DC;--line:#CFE3DC;--ink:#1F2A44;--mute:#56607A;--acc:#1F8A84;--coral:#F2785C;--up:#17734A;--down:#B42318;--warn:#8A5A00;color-scheme:light}
@media (prefers-color-scheme: dark){:root:not([data-theme="light"]){--bg:#141B2D;--card:#1F2A44;--sage:#2E4A52;--line:#2F3D5E;--ink:#FAF6EF;--mute:#B7C0D0;--acc:#5CC6BE;--coral:#F2785C;--up:#5CD39A;--down:#FF8A80;--warn:#F2C46B;color-scheme:dark}}
:root[data-theme="dark"]{--bg:#141B2D;--card:#1F2A44;--sage:#2E4A52;--line:#2F3D5E;--ink:#FAF6EF;--mute:#B7C0D0;--acc:#5CC6BE;--coral:#F2785C;--up:#5CD39A;--down:#FF8A80;--warn:#F2C46B;color-scheme:dark}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 Inter,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}
h1,h2,.v,.brand{font-family:"Space Grotesk",Inter,-apple-system,sans-serif;font-weight:700;letter-spacing:-.01em}
header{position:sticky;top:env(safe-area-inset-top,0px);background:var(--bg);border-bottom:1px solid var(--line);padding-block:14px;padding-left:max(16px,env(safe-area-inset-left,0px));padding-right:max(16px,env(safe-area-inset-right,0px));z-index:2}
body::before{content:"";position:fixed;inset:0 0 auto;height:env(safe-area-inset-top,0px);z-index:10;background:var(--bg)}
.brand{font-size:15px;color:var(--acc);text-transform:lowercase;margin-bottom:2px}.brand b{color:var(--coral)}
h1{font-size:22px;margin:0}h2{font-size:18px;margin:28px 0 10px}.sub{color:var(--mute);font-size:13px}
main{max-width:1100px;margin:0 auto;padding-block:0 48px;padding-left:max(16px,env(safe-area-inset-left,0px));padding-right:max(16px,env(safe-area-inset-right,0px))}
.grid>*{min-width:0}
.grid{display:grid;gap:14px;grid-template-columns:repeat(auto-fill,minmax(300px,1fr))}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:16px}
.k{color:var(--mute);font-size:13px}.v{font-size:22px;color:var(--ink);font-variant-numeric:tabular-nums}
.chip{display:inline-block;padding:2px 8px;border-radius:999px;font-size:12px;border:1px solid var(--line);background:var(--bg);margin:2px 4px 2px 0}
.q{color:var(--up);border-color:var(--up)}.r{color:var(--warn);border-color:var(--warn)}.bad{color:var(--down);border-color:var(--down)}
table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}td,th{padding:8px 6px;border-bottom:1px solid var(--line);text-align:left;font-size:14px}
th{color:var(--mute);font-weight:600}.scroll{overflow-x:auto}
a{color:var(--acc)}
ul{margin:6px 0 0 18px;padding:0}li{margin:2px 0}
nav{display:flex;gap:8px;overflow-x:auto;margin-top:10px}nav a{color:var(--ink);text-decoration:none;padding:8px 14px;border:1px solid var(--line);background:var(--card);border-radius:999px;white-space:nowrap;font-size:14px;font-weight:500}
nav a.on{background:var(--coral);border-color:var(--coral);color:#1F2A44}
.glance{margin:14px 0 4px;padding:12px 14px;border-radius:12px;background:var(--sage);color:var(--ink);font-size:15px}
details.fold{margin:12px 0}details.fold>summary{cursor:pointer;padding:12px 14px;border:1px solid var(--line);border-radius:12px;background:var(--card);font-weight:600;list-style:none}
details.fold>summary::-webkit-details-marker{display:none}details.fold>summary::after{content:" +";color:var(--acc)}details.fold[open]>summary::after{content:" -"}
details.fold>.card,details.fold>.grid{margin-top:10px}
@media (max-width:640px){
 header{position:static}nav{flex-wrap:wrap;overflow:visible}nav a{padding:7px 12px;font-size:13px}
 h1{font-size:20px}.v{font-size:19px}.grid{grid-template-columns:1fr}
 .scroll table,.scroll tbody,.scroll tr,.scroll td{display:block;width:100%}
 .scroll tr:first-child{display:none}
 .scroll tr{border:1px solid var(--line);border-radius:10px;padding:8px 10px;margin:8px 0;background:var(--bg)}
 .scroll td{border:0;padding:3px 0;display:flex;gap:10px;justify-content:space-between;text-align:right}
 .scroll td::before{content:attr(data-label);color:var(--mute);font-weight:600;text-align:left;flex:0 0 40%}
 .scroll td:not([data-label])::before,.scroll td[data-label=""]::before{content:none}
}
.note{border-left:3px solid var(--acc);padding:10px 14px;background:var(--card);border-radius:8px;color:var(--mute);font-size:14px}
"""


PAGE = '<!--page:%s-->'
# One page per section (owner decision, 2026-12-16: separate pages instead of jump links on one long page).
NAV = [('home', '/', 'Summaries'), ('today', '/today.html', 'Today'), ('picks', '/picks.html', 'Picks'),
       ('me', '/me.html', 'Me'), ('paper', '/paper.html', 'Paper'), ('crypto', '/crypto.html', 'Crypto'),
       ('learn', '/learn.html', 'Learn'),
       ('review', '/review.html', 'Review'), ('settings', '/settings.html', 'Settings')]
PAGES = [(k, h, {'home': 'What the trading robot did', 'today': 'Today', 'picks': 'Picks', 'me': 'Me: goals and limits',
                 'paper': 'Paper accounts and trades', 'crypto': 'Crypto (paper)', 'learn': 'Learn: the strategy rules', 'review': 'Review: results',
                 'settings': 'Settings and data health'}[k]) for k, h, _ in NAV]


def _plain_rule(name):
    try:
        from itl.report.plain import PLAIN
        return PLAIN.get(name, '')
    except Exception:
        return ''


def px(x):
    """Prices to 2 decimals (raw feed floats look like 701.8900146484375)."""
    return f'{x:,.2f}' if isinstance(x, (int, float)) and not isinstance(x, bool) else x


def esc(x):
    return html.escape(str(x))


def t_et(ts):
    return datetime.fromtimestamp(ts, ET).strftime('%a %b %-d, %-I:%M %p ET') if ts else 'n/a'


def latest_outcomes(events):
    """Latest outcome per (setup_id, stop_mode): later sessions can finalize pending ones."""
    best = {}
    for e in events:
        if e.get('type') == 'outcome':
            best[(e['setup_id'], e['stop_mode'])] = e
    return list(best.values())


def scoreboard(events):
    rows = defaultdict(list)
    for o in latest_outcomes(events):
        rows[(o['strategy'], o['variant'], o['status'], o['stop_mode'])].append(o)
    out = []
    for k, os_ in sorted(rows.items()):
        s = summarize(os_)
        out.append((k, s))
    return out


def build(events, profiles, cfg, health, now, opp=None, trader=None):
    setups = [e for e in events if e.get('type') == 'setup']
    sessions = sorted({e['session'] for e in setups} | {e.get('session') for e in events if e.get('type') == 'watchlist'} - {None})
    last = sessions[-1] if sessions else None
    p = []
    built = f"Built {esc(t_et(now))} · research and paper only · pretend money" 
    if any(h.get('source') == 'fixture' for h in health):
        p.append("<div class='note' style='margin-top:12px;border-color:var(--down);color:var(--ink)'><b>MOCK DATA.</b> "
                 "This page was built from a synthetic fixture to demonstrate the workflow. Nothing on it is a real market event.</div>")
    banner_at = len(p)

    p.append(PAGE % 'today')
    p.append(watch_section(events, now))
    p.append(PAGE % 'picks')
    p.append(picks_section(opp, now))
    p.append(PAGE % 'me')
    p.append(me_section(trader))
    p.append(PAGE % 'today')

    # Premarket briefing (latest per ticker for the newest briefing session)
    briefs = [e for e in events if e.get('type') == 'briefing']
    if briefs:
        bs = max(b['session'] for b in briefs)
        latest = {}
        for b in sorted(briefs, key=lambda b: b['built_at']):
            if b['session'] == bs:
                latest[b['ticker']] = b
        session_over = now >= __import__('itl.bars', fromlist=['et_ts']).et_ts(
            datetime.strptime(bs, '%Y-%m-%d').date(), 16, 0)
        day_setups = [e for e in setups if e['session'] == bs]
        p.append(f"<h2 id='today'>Morning game plan for {esc(bs)}</h2><div class='sub'>Tap a ticker to open its plan.</div><div class='grid'>")
        for t, b in latest.items():
            p.append(f"<details class='fold'><summary><b>{esc(t)}</b> game plan</summary>"
                     + brief_card(b, day_setups, session_over, source_levels_for(bs, t)) + "</details>")
        p.append('</div>')

    # Today
    p.append(f"<h2{'' if briefs else ' id=today'}>Setups that passed every rule, {esc(last or '')}</h2><div class='grid'>")
    for w in [e for e in events if e.get('type') == 'watchlist' and e.get('session') == last]:
        items = ''.join(f"<li>{esc(c['pattern'])} · trigger {esc(px(c.get('trigger', c.get('trigger_long'))))}"
                        f"{' / ' + esc(px(c['trigger_short'])) if c.get('trigger_short') else ''}"
                        f"{' · target ' + esc(px(c['target'])) if c.get('target') else ''} <span class='chip'>{esc(c['source'])}</span></li>"
                        for c in w['candidates'])
        p.append(f"<div class='card'><div class='k'>Daily Strat candidates</div><div class='v'>{esc(w['ticker'])}</div><ul>{items}</ul></div>")
    todays = [e for e in setups if e['session'] == last]
    if not todays:
        p.append("<div class='card'><div class='k'>Setups</div><div class='v'>None</div><div class='sub'>No trade is a valid outcome.</div></div>")
    good = [e for e in todays if e['status'] == 'qualified']
    rest = [e for e in todays if e['status'] != 'qualified']
    for e in good:
        p.append(setup_card(e))
    p.append('</div>')
    if todays and not good:
        p.append("<div class='sub'>No setup passed every rule in this session.</div>")
    if rest:
        p.append(f"<details class='fold'><summary>{len(rest)} more setups that were spotted but filtered out</summary><div class='grid'>"
                 + ''.join(setup_card(e) for e in rest) + '</div></details>')

    # Accounts
    p.append(PAGE % 'paper')
    p.append("<h2 id='accounts'>Accounts</h2><div class='grid'>")
    for name, prof in profiles.items():
        if not prof.get('enabled', True):
            continue
        evs = [e for e in events if e.get('profile') == name]
        st = risk.account_state(prof, evs, last)
        label = 'Paper (simulated)' if prof['kind'] == 'paper' else 'Live, manual only (planning profile)'
        p.append(f"<div class='card'><div class='k'>{esc(label)}</div><div class='v'>${st['cash']:,.2f}</div>"
                 f"<div class='sub'>{esc(name)} · start ${prof['starting_cash']:,.0f} · open premium ${st['open_premium']:,.2f}</div>"
                 + (f"<ul><li>Fixed size ${prof['position_usd']:,.0f} a trade · no daily trade, open-position or loss caps (research)</li>"
                    if prof.get('position_usd') else
                    f"<ul><li>Per trade cap {prof['max_premium_per_trade_pct']}% · daily loss stop {prof['max_daily_loss_pct']}%</li>"
                    f"<li>Max {prof['max_trades_per_day']} trades/day · cooldown after {prof['cooldown_after_losses']} losses</li>") +
                 f"<li>{'HALTED today' if st['halted'] else 'Not halted'}</li></ul>"
                 f"<div class='sub'>{esc(prof.get('_limits_status', ''))}</div></div>")
    p.append('</div>')

    fills = [e for e in events if e.get('type') in ('paper_fill', 'paper_exit', 'no_trade')]
    elig = [e for e in events if e.get('type') == 'eligibility']
    p.append(f"<div class='card scroll' style='margin-top:12px'><div class='k'>Paper trade log ({len(fills)}) · contract checks ({len(elig)})</div>")
    if fills or elig:
        p.append("<table><tr><th>When</th><th>Profile</th><th>Event</th><th>Detail</th></tr>")
        for e in sorted(fills + elig, key=lambda e: e.get('ts', 0), reverse=True)[:30]:
            if e['type'] == 'paper_fill':
                d = f"BUY {e['qty']} {e['symbol']} @ {e['price']} ask · ${e['premium_total'] + e['fees']:,.2f} incl fees · {e.get('feed')}"
            elif e['type'] == 'paper_exit':
                d = f"SELL {e['qty']} @ {e['price']} bid · {e['reason']}"
            elif e['type'] == 'no_trade':
                d = 'no trade: ' + '; '.join(e['reasons'])
            else:
                d = (f"fits: {e['pick']['symbol']} x{e['pick']['qty']} ~${e['pick']['est_cost']}" if e.get('pick') else
                     'no eligible contract: ' + '; '.join(e.get('reasons', [])))
            p.append(f"<tr><td>{esc(t_et(e.get('ts')))}</td><td>{esc(e.get('profile') or '')}</td><td>{esc(e['type'])}</td><td>{esc(d)}</td></tr>")
        p.append('</table>')
    else:
        p.append("<div class='sub'>No paper trades yet. Paper fills only happen in a live session with a real, eligible option quote.</div>")
    p.append('</div>')

    # Learn: strategy registry with provenance
    p.append(PAGE % 'learn')
    try:
        from itl import perf
        from itl.report import plain
        hl = plain.highlights(perf.report(events))
    except Exception:
        hl = []
    if hl:
        p.append("<h2>Highlights so far</h2><div class='card'><ul>" + ''.join(f'<li>{esc(x)}</li>' for x in hl) +
                 "</ul><div class='sub'>Paper practice results. Small samples can flip quickly; nothing here is validated yet.</div></div>")
    p.append("<h2 id='learn'>Learn: strategy rules in this build</h2><div class='grid'>")
    for name, sc in cfg['strategies'].items():
        prov = ''.join(f"<li>{esc(k)} = {esc(sc['params'].get(k))} <span class='chip {'q' if str(v).startswith('source') else 'r'}'>{esc(v)}</span></li>"
                       for k, v in sc.get('provenance', {}).items())
        p.append(f"<div class='card'><div class='k'>{'enabled' if sc.get('enabled') else 'disabled'} · variants {esc(', '.join(sc.get('variants', [sc['params'].get('variant_name', 'base')])))}</div>"
                 f"<div class='v'>{esc(name.upper())}</div><p>{esc(_plain_rule(name))}</p>"
                 f"<details><summary class='sub'>Exact settings</summary><ul>{prov}</ul><div class='sub'>Green = from source material. Amber = our experimental choice, to be tested.</div></details></div>")
    p.append('</div>')

    # Scoreboard
    p.append(PAGE % 'review')
    p.append(review_glance(events))
    p.append("<details class='fold'><summary>Full replay table (every variant)</summary>")
    p.append("<div class='note' style='margin-top:12px'>Replay results use underlying price in R multiples (stock proxy). "
             "They are not option P&amp;L and not a validated edge. Small samples are flagged.</div>")
    p.append("<h2 id='scores'>Review: our replay results</h2><div class='card scroll'><table><tr><th>Strategy</th><th>Variant</th><th>Status</th>"
             "<th>Stop</th><th>N</th><th>Win</th><th>Avg R</th><th>Note</th></tr>")
    for (s, v, status, mode), sm in scoreboard(events):
        p.append(f"<tr><td>{esc(s)}</td><td>{esc(v)}</td><td>{esc(status)}</td><td>{esc(mode)}</td><td>{sm['n']}</td>"
                 f"<td>{pct(sm)}</td>"
                 f"<td>{'' if not sm['n'] else sm['expectancy_r']}</td><td class='sub'>{esc(sm['note'])}</td></tr>")
    p.append("</table><div class='sub'>Rejected setups are scored too, so we can see whether the filters help.</div></div></details>")

    # Staged entry comparison (same setups, same exits)
    st = {}
    for e in events:
        if e.get('type') == 'staging':
            st[(e['setup_id'], e['variant'])] = e
    if st:
        agg = defaultdict(list)
        for (sid, v), e in st.items():
            agg[(v, e['status'])].append(e)
        p.append("<details class='fold'><summary>Staged entry comparison</summary>")
        p.append("<h2>Review: staged entry variants</h2><div class='card scroll'><table><tr><th>Variant</th><th>Setups</th>"
                 "<th>N</th><th>Adds filled</th><th>Avg R of full risk</th></tr>")
        for (v, status), es in sorted(agg.items()):
            rs = [e['r_of_full_risk'] for e in es if e['r_of_full_risk'] is not None]
            fill = sum(e['qty_filled'] for e in es) / max(1, sum(e['qty_planned'] for e in es))
            p.append(f"<tr><td>{esc(v)}</td><td>{esc(status)}</td><td>{len(rs)}</td><td>{fill * 100:.0f}% of planned</td>"
                     f"<td>{(sum(rs) / len(rs)) if rs else 0:.2f}</td></tr>")
        p.append("</table><div class='sub'>Underlying proxy on 10 hypothetical units (real $150-$2,500 accounts usually cannot split like this; see whole-contract checks). Adds fill only if price reaches them before the stop. "
                 "R is measured against full planned size, so smaller fills mean smaller wins and losses. Not option P&amp;L.</div></div></details>")

    # Setup history
    p.append("<details class='fold'><summary>Recent setups (last 24)</summary><div class='grid'>")
    for e in sorted(setups, key=lambda e: e['decided_at'], reverse=True)[:24]:
        p.append(setup_card(e))
    p.append('</div></details>')

    # Source claims
    claims = [e for e in events if e.get('type') == 'source_observation']
    p.append(f"<h2 id='claims'>Source claims ({len(claims)})</h2><div class='note'>Instructor-reported trades and gains. "
             "Kept for comparison only. Never counted as our results.</div>")
    if claims:
        p.append("<div class='card scroll'><table><tr><th>When</th><th>Source</th><th>Ticker</th><th>Claim</th></tr>")
        for c in claims[-30:]:
            p.append(f"<tr><td>{esc(c.get('displayed_time', ''))}</td><td>{esc(c.get('source', ''))}</td><td>{esc(c.get('ticker', ''))}</td>"
                     f"<td>{esc(c.get('claim', ''))}</td></tr>")
        p.append('</table></div>')

    # Data health
    p.append(PAGE % 'settings')
    p.append("<h2 id='data'>Settings and data health</h2><div class='sub'>Limits live in config/profiles.json and are research defaults, not approved live rules.</div>")
    p.append("<div class='card scroll'><table><tr><th>Ticker</th><th>Status</th><th>Bars</th><th>New events</th><th>Source</th><th>Notes</th></tr>")
    for h in health:
        if h['ok']:
            f = h.get('freshness') or {}
            p.append(f"<tr><td>{esc(h['ticker'])}</td><td>{esc(f.get('status', 'ok'))}</td><td>{h['bars']}</td><td>{h['new_events']}</td>"
                     f"<td>{esc(h.get('source'))} ({esc(h.get('delay'))})</td><td class='sub'>{esc('; '.join(f.get('notes', [])))}</td></tr>")
        else:
            p.append(f"<tr><td>{esc(h['ticker'])}</td><td class='bad'>failed</td><td></td><td></td><td></td><td class='sub'>{esc(h['error'])}</td></tr>")
    p.append('</table></div>')
    return assemble(p, banner_at, built)


def assemble(p, banner_at, built):
    """Split the section list at PAGE markers into one HTML page per section. Returns {filename: html}."""
    banner = ''.join(x for x in p[:banner_at] if not x.startswith('<!--page:'))
    pages, cur = {}, 'today'
    for x in p[banner_at:]:
        if x.startswith('<!--page:'):
            cur = x[9:-3]
            continue
        pages.setdefault(cur, []).append(x)
    out = {}
    for key, _, title in PAGES:
        if key in ('home', 'crypto'):  # built elsewhere (itl/report/plain.py)
            continue
        body = ''.join(pages.get(key, [])) or "<div class='card'><div class='sub'>Nothing here yet.</div></div>"
        out[f'{key}.html'] = page_html(key, title, built, banner + glance(key) + body)
    return out


GLANCE = {
    'today': 'The plan for each ticker before the open, then every setup the scanner found in the latest session. '
             'Green tags mean a setup passed every rule; amber means it was spotted but filtered out.',
    'picks': 'The stocks the screener likes most right now, ranked by quality and timing, plus a lookout list. '
             'A pick is a "watch this", not a trade.',
    'me': 'Your own goals, trading hours and limits. The robot uses these for live-money planning only.',
    'paper': 'The practice account: cash left, the size of each trade, and every practice buy and sell.',
    'learn': 'What we have learned so far in plain English, then the exact rules each setup follows.',
    'review': 'How each setup has done. Start with the summary below; the detailed tables are folded away.',
    'settings': 'Behind the scenes: where the data comes from and whether each ticker updated cleanly.',
}


def glance(key):
    t = GLANCE.get(key)
    return f"<div class='glance'><b>What this page shows:</b> {esc(t)}</div>" if t else ''


def review_glance(events):
    """Phone-friendly summary: one row per setup (qualified setups, close-based stop, all variants together)."""
    agg = defaultdict(list)
    for o in latest_outcomes(events):
        if o['status'] == 'qualified' and o['stop_mode'] == 'close':
            agg[o['strategy']].append(o)
    if not agg:
        return "<div class='card'><div class='sub'>No finished setups to review yet.</div></div>"
    rows = []
    for k, os_ in sorted(agg.items()):
        sm = summarize(os_)
        if not sm['n']:
            continue
        r = sm['expectancy_r']
        verdict = ('too few to judge' if sm['n'] < 20 else 'working so far' if r > 0.1 else 'roughly break-even' if r > -0.1 else 'losing so far')
        cls = 'r' if sm['n'] < 20 else 'q' if r > 0.1 else 'bad' if r <= -0.1 else 'r'
        rows.append(f"<tr><td><b>{esc(k.upper())}</b></td><td>{sm['n']}</td><td>{pct(sm)}</td>"
                    f"<td><span class='chip {cls}'>{esc(verdict)}</span></td></tr>")
    return ("<h2>Each setup at a glance</h2><div class='card scroll'><table><tr><th>Setup</th><th>Setups seen</th><th>Win rate</th>"
            "<th>Verdict</th></tr>" + ''.join(rows) + "</table><div class='sub'>From replaying every qualified setup on stock "
            "prices (not option P&amp;L). We need about 20 before a verdict means much. Real practice-trade results are on the "
            "Paper and Learn pages.</div></div>")


def label_tables(html_text):
    """Copy each column header onto its cells (data-label), so tables can stack into cards on phones."""
    def one(m):
        t = m.group(0)
        heads = re.findall(r'<th>(.*?)</th>', t)
        if not heads:
            return t

        def row(rm):
            i = [-1]

            def cell(cm):
                i[0] += 1
                lab = re.sub('<[^>]+>', '', heads[i[0]]) if i[0] < len(heads) else ''
                return f"<td data-label=\"{lab}\"{cm.group(1)}>"
            return re.sub(r'<td([^>]*)>', cell, rm.group(0))
        return re.sub(r'<tr>(?:(?!</tr>).)*<td.*?</tr>', row, t, flags=re.S)
    return re.sub(r'<table>.*?</table>', one, html_text, flags=re.S)


def nav_html(active):
    return '<nav>' + ''.join(f"<a href='{href}'{' class=on' if key == active else ''}>{esc(label)}</a>"
                             for key, href, label in ((k, h, t) for k, h, t in NAV)) + '</nav>'


def page_html(active, title, sub, body, extra_css=''):
    return (f"<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            f"<meta name='viewport' content='width=device-width,initial-scale=1,viewport-fit=cover'><meta name='robots' content='noindex,nofollow'>"
            f"<title>{esc(title)} · staart trading lab</title>"
            f"<link rel='preconnect' href='https://fonts.googleapis.com'><link rel='preconnect' href='https://fonts.gstatic.com' crossorigin>"
            f"<link rel='stylesheet' href='https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600&family=Space+Grotesk:wght@600;700&display=swap'>"
            f"<style>{CSS}{extra_css}</style></head><body>"
            f"<header><div class='brand'>staart<b>.</b> trading lab</div><h1>{esc(title)}</h1><div class='sub'>{sub}</div>{nav_html(active)}</header>"
            f"<main>{label_tables(body)}</main></body></html>")


def setup_card(e):
    cls = 'q' if e['status'] == 'qualified' else 'r'
    tgt = e.get('target') or {}
    tags = ''.join(f"<span class='chip'>{esc(t)}</span>" for t in e.get('tags', []))
    rej = ''.join(f'<li>{esc(r)}</li>' for r in e.get('rejections', []))
    return (f"<div class='card'><div class='k'>{esc(e['strategy'].upper())} {esc(e['variant'])} · {esc(t_et(e['decided_at']))}</div>"
            f"<div class='v'>{esc(e['ticker'])} {'▲ long' if e['direction'] == 'long' else '▼ short'}</div>"
            f"<span class='chip {cls}'>{esc(e['status'])}</span>{tags}"
            f"<div class='sub'>Entry ref {e['entry_ref']} · stop {e['stop_ref']} · target {esc(tgt.get('price', 'none'))}"
            f"{' (' + esc(tgt.get('kind')) + ')' if tgt else ''} · {esc(e.get('r_multiple'))}R</div>"
            f"<ul>{''.join(f'<li>{esc(r)}</li>' for r in e['reasons'])}</ul>"
            f"{'<div class=k>Rejected because</div><ul>' + rej + '</ul>' if rej else ''}</div>")


def pct(sm):
    return f"{sm['win_rate'] * 100:.0f}%" if sm.get('n') else ''


def brief_card(b, day_setups, session_over, src=None):
    from itl.briefing import lifecycle
    obs = ''.join(f'<li>{esc(o)}</li>' for o in b['observations'])
    sc = []
    for s in b['scenarios']:
        state, hit = lifecycle(s, b['ticker'], day_setups, session_over)
        cls = 'q' if state.startswith('triggered (') else 'r' if 'rejected' in state else ''
        sc.append(f"<li><b>If {esc(s['direction'])}</b>: {esc(s['watch'])}. Trigger {esc(s['trigger'])}. "
                  f"Invalid {esc(s['invalidation'])}. Target {esc(s['target'] or 'none known')}. "
                  f"<span class='chip {cls}'>{esc(state)}</span></li>")
    nt = ''.join(f'<li>{esc(n)}</li>' for n in b['no_trade'])
    built = t_et(b['built_at'])
    return (f"<div class='card'><div class='k'>Built {esc(built)} · {esc(b['data'].get('source') or '')}</div>"
            f"<div class='v'>{esc(b['ticker'])}</div><div class='k'>Observations</div><ul>{obs}</ul>"
            f"<div class='k'>Conditional scenarios (not predictions)</div><ul>{''.join(sc)}</ul>"
            f"<div class='k'>No-trade conditions</div><ul>{nt}</ul>{source_levels_html(src)}</div>")


def _age(ts, now):
    if not ts:
        return 'age unknown'
    m = max(0, now - ts) // 60
    return f'{m} min old' if m < 120 else f'{m // 60} h old'


def pick_card(r, rank_no=None):
    tr = r.get('trigger') or {}
    bias_cls = 'q' if r['bias'] == 'long' else 'bad' if r['bias'] == 'short' else 'r'
    head = (f"<div class='k'>{'#' + str(rank_no) + ' · ' if rank_no else ''}{esc(r.get('sector') or '')}</div>"
            f"<div class='v'>{esc(r['ticker'])} <span class='sub'>${r['price']:,.2f}</span></div>"
            f"<span class='chip {bias_cls}'>{esc(r['bias'])}</span><span class='chip'>score {r['total']}</span>"
            f"<span class='chip'>quality {r['quality']} · timing {r['timing']}</span>")
    body = []
    lv = (r.get('live') or {})
    if lv:
        cls = 'q' if lv['state'] == 'triggered' else 'bad' if lv['state'] == 'invalidated' else 'r'
        body.append(f"<div style='margin-top:6px'><span class='chip {cls}'>{esc(lv['state'])}</span><span class='sub'>{esc(lv['note'])}</span></div>")
    pb = [x for x in r.get('playbook') or []]
    if pb:
        body.append("<div style='margin-top:6px'>" + ''.join(f"<span class='chip'>{esc(x['name'])}</span>" for x in pb) +
                    "<span class='sub'> channel teachings, hypotheses</span></div>")
    f = r.get('fit')
    if f:
        cls = {'good': 'q', 'partial': 'r', 'poor': 'bad'}.get(f['level'], '')
        body.append(f"<div style='margin-top:6px'><span class='chip {cls}'>fit for you: {esc(f['level'])}</span>"
                    f"<span class='sub'>{esc('; '.join(f['notes']))}</span></div>")
    if tr and r['state'] == 'active':
        line = f"<b>Trigger</b>: {esc(tr['pattern'])}, {esc(tr['direction'])} through {tr['level']}"
        if tr.get('invalidation'):
            line += f", invalid past {tr['invalidation']}"
        line += f". Target {tr['target']} (about {tr['r_est']}R)." if tr.get('target') and tr.get('r_est') else '. No clear target in the 20-day range.'
        body.append(f"<p style='margin:8px 0'>{line}</p>")
    if r.get('watch_for'):
        body.append(f"<p style='margin:8px 0'><b>Becomes active on</b>: {esc(r['watch_for'])}</p>")
    o = r.get('options')
    if o:
        fits = ', '.join(f"{esc(k)} {'fits' if v else 'over cap'}" for k, v in (o.get('fits') or {}).items())
        body.append(f"<div class='sub'>Options: {esc(o.get('note', ''))}{' · ' + fits if fits else ''}</div>")
    body.append("<div class='k' style='margin-top:8px'>Why timing</div><ul>" +
                ''.join(f'<li>{esc(x)}</li>' for x in r['reasons_timing'] or ['no timing signal yet']) + '</ul>')
    body.append("<div class='k' style='margin-top:6px'>Why quality</div><ul>" +
                ''.join(f'<li>{esc(x)}</li>' for x in r['reasons_quality']) + '</ul>')
    body.append(f"<div class='sub'>Last daily bar {esc(r['last_bar'])} · ATR {r['atr']} ({r['atr_pct']}%)</div>")
    return f"<div class='card'>{head}{''.join(body)}</div>"


def picks_section(opp, now):
    if not opp:
        return ("<h2 id='picks'>Opportunities</h2><div class='card'><div class='sub'>No opportunity screen yet. "
                "It runs once per trading day with the 9:00 AM ET scan.</div></div>")
    ec = opp.get('earnings_calendar') or {}
    earn = 'earnings dates checked (Nasdaq calendar)' if ec.get('verified') else 'earnings calendar unavailable: dates not verified'
    if ec.get('failed') and ec.get('verified'):
        earn += f" ({len(ec['failed'])} of {len(ec.get('dates', []))} days missing)"
    p = [f"<h2 id='picks'>Top {len(opp['active'])} for {esc(opp['session'])}</h2>",
         f"<div class='sub' style='margin-bottom:10px'>Screened {opp['screened']} of {opp['universe']} well-covered names "
         f"(Research Lab sector leaders) · built {esc(t_et(opp['built_at']))} ({esc(_age(opp.get('data', {}).get('oldest_fetch'), now))} daily data) · "
         f"{esc(earn)} · options from CBOE, about 15 min delayed. {esc(opp['note'])}</div>"]
    live = opp.get('live') or {}
    for r in opp['active']:
        r['live'] = live.get(r['ticker'])
    dead = [r['ticker'] for r in opp['active'] if (r.get('live') or {}).get('state') == 'invalidated']
    if dead and opp['lookout']:
        p.append(f"<div class='note' style='margin-bottom:10px'>{esc(', '.join(dead))} expired today. Next up from the lookout: "
                 f"<b>{esc(opp['lookout'][0]['ticker'])}</b> (it still needs its own trigger).</div>")
    ch = opp.get('changes') or []
    if ch:
        moved = [c for c in ch if c['change'] != 'held']
        p.append(f"<details class='fold'><summary>What changed since {esc(opp.get('previous_session') or 'last list')} ({len(moved)})</summary>"
                 f"<div class='card' style='margin-bottom:12px'><ul>" +
                 (''.join(f"<li><b>{esc(c['ticker'])}</b> {esc(c['change'])}: {esc(c['why'])}</li>" for c in moved) or '<li>No changes</li>') +
                 f"</ul><div class='sub'>Held: {esc(', '.join(c['ticker'] for c in ch if c['change'] == 'held') or 'none')}</div></div></details>")
    p.append("<div class='grid'>" + (''.join(pick_card(r, i + 1) for i, r in enumerate(opp['active'])) or
             "<div class='card'><div class='v'>No active setups</div><div class='sub'>Nothing has a clean trigger for this session. No trade is a valid outcome.</div></div>") + '</div>')
    p.append(f"<h2>On the lookout ({len(opp['lookout'])})</h2><div class='grid'>" +
             ''.join(pick_card(r) for r in opp['lookout']) + '</div>')
    if opp.get('errors'):
        p.append(f"<div class='sub' style='margin-top:8px'>Fetch problems: {esc(', '.join(opp['errors']))}</div>")
    return ''.join(p)


TO_SET = "<span class='chip r'>to set</span>"


def me_section(tp):
    if not tp:
        return "<h2 id='me'>Me</h2><div class='card'><div class='sub'>No profile yet (config/trader_profile.json).</div></div>"

    def val(x):
        if isinstance(x, list):
            if x and isinstance(x[0], dict):
                return ', '.join(f"{w.get('start')} to {w.get('end')} {w.get('label', '')}".strip() for w in x)
            return ', '.join(str(i) for i in x)
        if isinstance(x, bool):
            return 'yes' if x else 'no'
        return str(x)

    def row(k, v):
        t = isinstance(v, str) and v.strip().upper().startswith('TBD')
        return (f"<tr><td>{esc(k.replace('_', ' '))}</td><td>"
                + (TO_SET if t else esc(val(v))) + "</td></tr>")
    lim, tm = tp.get('limits') or {}, tp.get('time') or {}
    goals = ''.join("<li>" + (TO_SET + ' ' if g.upper().startswith('TBD') else '') + esc(g.replace('TBD: ', '')) + "</li>"
                    for g in tp.get('goals', []))
    status = 'Confirmed by you' if tp.get('confirmed') else 'Draft from your brief: placeholders marked "to set" do not filter anything yet'
    return (f"<h2 id='me'>Me: goals, limits and time</h2><div class='sub' style='margin-bottom:10px'>{esc(status)}. "
            "Edit config/trader_profile.json in the GitHub app; the next scan uses it.</div><div class='grid'>"
            f"<div class='card'><div class='k'>Goals</div><ul>{goals}</ul></div>"
            f"<div class='card scroll'><div class='k'>Limits</div><table>{''.join(row(k, v) for k, v in lim.items())}</table></div>"
            f"<div class='card scroll'><div class='k'>Time (ET)</div><table>{''.join(row(k, v) for k, v in tm.items() if not k.startswith('_'))}</table>"
            f"<div class='sub'>Example windows: {esc(val(tm.get('_example_trading_windows_et') or []))}</div></div>"
            f"<div class='card'><div class='k'>How picks use this</div><ul><li>Each pick is matched to the channel's setups "
            "(15-minute ORB, X2 breakout, The Strat) and checked against your windows, budget and earnings rule.</li>"
            "<li>A pick that clearly doesn't fit drops to the lookout with the reason.</li>"
            f"<li>{esc(tp.get('teachings_note', ''))}</li></ul></div></div>")


def source_levels_for(session, ticker, path='config/source_levels.json'):
    import json
    try:
        blk = json.load(open(path))['sessions'].get(session) or {}
    except (OSError, ValueError, KeyError):
        return None
    lv = (blk.get('levels') or {}).get(ticker)
    return dict(source=blk.get('source'), levels=lv) if lv else None


def source_levels_html(src):
    if not src:
        return ''
    items = ''.join(f"<li>{esc(x['price'])} {esc(x['kind'])}{': ' + esc(x['note']) if x.get('note') else ''}</li>" for x in src['levels'])
    return (f"<div class='k'>Channel levels (source observation, not ours, not validated)</div><ul>{items}</ul>"
            f"<div class='sub'>{esc(src['source'])}</div>")


def watch_section(events, now):
    ws = [e for e in events if e.get('type') == 'channel_watch']
    if not ws:
        return ''
    sess = max(e['session'] for e in ws)
    if sess != datetime.fromtimestamp(now, ET).strftime('%Y-%m-%d'):
        return ''  # channel notes are one-day only; they never carry forward
    latest = {}
    for e in sorted([e for e in ws if e['session'] == sess], key=lambda e: e.get('ts', 0)):
        latest[(e['ticker'], e['level'])] = e
    rows = ''
    for e in latest.values():
        cls = {'confirmed': 'q', 'rejected': 'q', 'failed': 'bad'}.get(e['state'], 'r')
        rows += (f"<tr><td><b>{esc(e['ticker'])}</b></td><td>{esc(e['text'])}</td>"
                 f"<td><span class='chip {cls}'>{esc(e['state'])}</span></td><td>{esc(e['note'])}</td></tr>")
    src = next(iter(latest.values())).get('source') or ''
    return (f"<h2 id='watch'>Channel watchlist for {esc(sess)}</h2><div class='card scroll'>"
            f"<table><tr><th>Ticker</th><th>Call</th><th>Status</th><th>What happened</th></tr>{rows}</table>"
            f"<div class='sub'>{esc(src)}. Source observations: checked on completed 5m bars with the class's rule "
            "(close above on rising volume), never paper-traded, not validated. Near-the-money 0-1DTE contracts on "
            "TSLA and AMZN usually cost far more than your $37.50 live cap and often more than the $250 paper cap.</div></div>")
