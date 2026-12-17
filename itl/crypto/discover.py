"""Discovery scan: rank every USD coin Alpaca trades by trend, momentum and dollar volume.

The owner (2026-12-14) chose auto-trade: a discovered coin can be bought when it is in a breakout,
has enough volume on Alpaca, and is not a blocked kind (guard.CRYPTO_BLOCKED: stablecoins, gold
tokens, meme coins). Same limits as the core list. Meme coins still show on the board, labeled.
"""
from itl.broker.guard import CRYPTO_BLOCKED
from itl.crypto import trend

MEME = {'DOGE', 'SHIB', 'PEPE', 'BONK', 'WIF', 'TRUMP', 'FLOKI', 'MEME', 'POPCAT', 'PENGU'}
STABLE = CRYPTO_BLOCKED - MEME
# Alpaca's own venue volume is small (BTC ~$300k a day, LINK ~$5k in Dec 2026) and is not market-wide
# liquidity. Require at least 20x our $100 order on Alpaca so a paper fill there is realistic.
MIN_DOLLAR_VOL = 2_000


def universe(assets):
    """USD pairs Alpaca lists as active and tradable, minus stablecoins and gold tokens."""
    out = []
    for a in assets or []:
        sym = a.get('symbol') or ''
        base, _, quote = sym.partition('/')
        if quote == 'USD' and a.get('tradable') and a.get('status') == 'active' and base not in STABLE:
            out.append(sym)
    return sorted(set(out))


def dollar_volume(bars, days):
    xs = [b['c'] * b.get('v', 0) for b in bars[-days:]]
    return sum(xs) / len(xs) if xs else 0.0


def scan(bars_by_pair, now, tcfg, known=(), min_dollar_vol=None):
    """Ranked rows for coins NOT on the known (core) list. Stablecoins and gold tokens are skipped."""
    rows = []
    for p, raw in bars_by_pair.items():
        if p in known or p.split('/')[0] in STABLE:
            continue
        bars = trend.complete(raw, now)
        r = trend.read(bars, tcfg)
        if not r:
            continue
        dv30 = dollar_volume(bars, 30)
        dv7 = dollar_volume(bars, 7)
        rows.append(dict(pair=p, **r, dollar_vol_30d=round(dv30), vol_surge=round(dv7 / dv30, 2) if dv30 else None,
                         meme=p.split('/')[0] in MEME, thin=dv30 < (min_dollar_vol or MIN_DOLLAR_VOL)))
    return sorted(rows, key=lambda r: (trend.ORDER[r['state']], r['thin'], -r['momentum_pct']))


def eligible(rows):
    """Discovered pairs the engine may buy this run."""
    return {r['pair'] for r in rows if r['state'] == 'breakout' and not r['thin'] and r['pair'].split('/')[0] not in CRYPTO_BLOCKED}


def standouts(rows, n=3):
    return [r for r in rows if r['state'] in ('breakout', 'uptrend') and not r['thin']][:n]


def text(rows, n=3):
    top = standouts(rows, n)
    if not rows:
        return ''
    if not top:
        return f'Discovery ({len(rows)} other Alpaca coins scanned): none in an uptrend with enough volume.'
    out = [f'Discovery ({len(rows)} other Alpaca coins scanned). Breakouts can be bought under the same limits; meme coins never:']
    for r in top:
        tags = (' [meme, not traded]' if r['meme'] else ' [buy signal]' if r['pair'] in eligible([r]) else '') + (f", volume {r['vol_surge']:.1f}x its 30-day pace" if r['vol_surge'] and r['vol_surge'] >= 1.5 else '')
        out.append(f"{r['pair'].split('/')[0]}: {r['state']}, {r['momentum_pct']:+.1f}% over 30 days, "
                   f"${r['dollar_vol_30d']:,.0f} a day traded on Alpaca{tags}")
    return '\n'.join(out)
