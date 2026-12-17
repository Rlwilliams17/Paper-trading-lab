"""Order guard: every broker order passes through check() first. Pure function, no I/O.

The owner's limits are enforced here in code, on top of the simulated-risk gates in
itl/paper/risk.py. Absolute ceilings below cannot be raised by editing config files;
config can only make them tighter.

Live trading is disabled. The broker client has no live endpoint at all, and this guard
rejects any order whose account mode is not 'paper' unless LIVE_APPROVED is True in code,
which requires a reviewed code change after the owner approves live trading in writing.
"""
from datetime import datetime, time as dtime

from itl.bars import ET, is_trading_day

LIVE_APPROVED = False  # flip only in a reviewed PR after the owner's written approval

# Hard ceilings per account mode (config can be stricter, never looser)
CEILINGS = {
    # Paper research environment (owner decision, 2026-12-15): no daily trade count, open-position, loss-count or
    # daily-loss caps (None = off). What stays is a fat-finger check: one order can never exceed twice
    # the fixed $1,000 research position size or 100 contracts. Was $250 / 10 / 5 a day / 2 open / 3 losses / 20%.
    'paper': dict(max_order_usd=2000.0, max_contracts=100, max_trades_per_day=None, max_open_positions=None,
                  max_losses_per_day=None, max_daily_loss_pct=None, account_usd=100000.0),
    'live': dict(max_order_usd=37.50, max_contracts=1, max_trades_per_day=1, max_open_positions=1,
                 max_losses_per_day=2, max_daily_loss_pct=10.0, account_usd=150.0),
}
# New positions only inside these windows (ET). Paper runs all day to collect evidence
# (owner decision, 2026-12-01); live keeps his 9:45-11:00 window. Nothing new after 15:00 (no chasing).
ENTRY_WINDOWS = {'paper': (dtime(9, 45), dtime(15, 0)), 'live': (dtime(9, 45), dtime(11, 0))}
ENTRY_WINDOW = ENTRY_WINDOWS['live']
FLATTEN_AT = dtime(15, 40)                      # everything closed before the 15:45 cutoff


def limits(mode, cfg=None):
    base = dict(CEILINGS[mode])
    for k, v in ((cfg or {}).get(mode) or {}).items():
        if k in base and isinstance(v, (int, float)):
            base[k] = v if base[k] is None else min(base[k], v)  # tighter only
    return base


def entry_window(profile_json=None, mode='live'):
    """Paper: the fixed all-day paper window. Live: the Me tab window, clipped so it can only narrow."""
    if mode == 'paper':
        return ENTRY_WINDOWS['paper']
    try:
        w = profile_json['time']['trading_windows_et'][0]
        s = dtime(*map(int, w['start'].split(':')))
        e = dtime(*map(int, w['end'].split(':')))
        return max(s, ENTRY_WINDOW[0]), min(e, ENTRY_WINDOW[1])
    except (TypeError, KeyError, IndexError, ValueError, AttributeError):
        return ENTRY_WINDOW


def check(order, mode, day, now_ts, cfg=None, profile_json=None):
    """order: dict(intent='open'|'close', symbol, qty, limit_price, held_qty)
    day: dict(opens_today, losses_today, realized_today_usd, open_positions[, equity_sod])
    Returns (ok, reasons)."""
    why = []
    lim = limits(mode, cfg)
    now = datetime.fromtimestamp(now_ts, ET)
    if mode != 'paper' and not LIVE_APPROVED:
        return False, ['live trading is off (not approved)']
    if mode not in CEILINGS:
        return False, [f'unknown account mode {mode!r}']
    if not is_trading_day(now.date()):
        why.append('not a trading day')
    qty, px = order.get('qty'), order.get('limit_price')
    if not isinstance(qty, int) or qty < 1:
        why.append('quantity must be a whole number of contracts, at least 1')
    if not px or px <= 0:
        why.append('limit price required (no market orders)')
    if order.get('intent') == 'open':
        s, e = entry_window(profile_json, mode)
        if not (s <= now.time() <= e):
            why.append(f'outside entry window {s:%H:%M}-{e:%H:%M} ET')
        if isinstance(qty, int) and qty > lim['max_contracts']:
            why.append(f"{qty} contracts over the {lim['max_contracts']} cap")
        if isinstance(qty, int) and px and qty * px * 100 > lim['max_order_usd']:
            why.append(f"order ${qty * px * 100:,.2f} over the ${lim['max_order_usd']:,.2f} per-trade cap")
        if lim['max_trades_per_day'] is not None and day.get('opens_today', 0) >= lim['max_trades_per_day']:
            why.append(f"already {day['opens_today']} trades today (max {lim['max_trades_per_day']})")
        if lim['max_losses_per_day'] is not None and day.get('losses_today', 0) >= lim['max_losses_per_day']:
            why.append(f"stopped for the day after {day['losses_today']} losses")
        # Basis: start-of-day equity of the simulated account (owner decision, 2026-12-15); the account size if unknown.
        basis = day.get('equity_sod') or lim['account_usd']
        if lim['max_daily_loss_pct'] is not None and -day.get('realized_today_usd', 0) >= basis * lim['max_daily_loss_pct'] / 100:
            why.append(f"stopped for the day: down {lim['max_daily_loss_pct']}% of ${basis:,.2f} start-of-day equity")
        if lim['max_open_positions'] is not None and day.get('open_positions', 0) >= lim['max_open_positions']:
            why.append(f"already {day['open_positions']} open (max {lim['max_open_positions']} at once)")
    elif order.get('intent') == 'close':
        if isinstance(qty, int) and qty > (order.get('held_qty') or 0):
            why.append('cannot sell more contracts than held (no short options)')
    else:
        why.append('intent must be open or close')
    return (not why), why


def must_flatten(now_ts):
    now = datetime.fromtimestamp(now_ts, ET)
    return now.time() >= FLATTEN_AT


# ---- Swing signals as paper stock positions (owner decision, 2026-12-15) ----
STOCK_CEILINGS = dict(max_order_usd=2000.0, max_shares=5000)


def check_stock(order, mode, now_ts):
    """Paper only; limit price required; whole shares; fat-finger cap; entries 9:45 AM-3 PM ET on trading days.
    The stop and target must sit on the right side of the limit price."""
    if mode != 'paper':
        return False, ['stock swing orders run on the paper account only']
    why = []
    now = datetime.fromtimestamp(now_ts, ET)
    qty, px = order.get('qty'), order.get('limit_price')
    if not is_trading_day(now.date()):
        why.append('not a trading day')
    if not isinstance(qty, int) or qty < 1 or qty > STOCK_CEILINGS['max_shares']:
        why.append('quantity must be whole shares, 1 to 5,000')
    if not px or px <= 0:
        why.append('limit price required (no market orders)')
    elif isinstance(qty, int) and qty * px > STOCK_CEILINGS['max_order_usd']:
        why.append(f"order ${qty * px:,.2f} over the ${STOCK_CEILINGS['max_order_usd']:,.0f} cap")
    s, e = ENTRY_WINDOWS['paper']
    if order.get('intent') == 'open' and not (s <= now.time() <= e):
        why.append(f'outside entry window {s:%H:%M}-{e:%H:%M} ET')
    if px and order.get('stop') and order.get('target'):
        long_ = order.get('side') == 'buy'
        if long_ and not (order['stop'] < px < order['target']) or (not long_ and not (order['target'] < px < order['stop'])):
            why.append('stop and target must bracket the entry price')
    return (not why), why


# ---- Crypto trend paper experiment (separate bucket; options limits above are untouched) ----
# Approved by the owner 2026-12-13. Paper only, long only, limit orders only.
# Multi-day holds are allowed here: the no-overnight rule above applies to options.
CRYPTO_CEILINGS = dict(bucket_usd=1000.0, max_order_usd=100.0, max_open_positions=3, max_buys_per_day=2,
                       max_week_loss_usd=100.0, stop_pct=8.0)
# Hourly crypto breakout (The owner chose 2026-12-16, paper only): its own $1,000 bucket, $100 a trade,
# evenings 4 PM-3 AM ET. More buys a night than the daily trend rule; same per-trade and weekly caps.
CRYPTO_HOURLY_CEILINGS = dict(bucket_usd=1000.0, max_order_usd=100.0, max_open_positions=3, max_buys_per_day=6,
                              max_week_loss_usd=100.0, stop_pct=2.0)
# The owner (2026-12-14) chose to let the engine trade coins it discovers, not only the core list.
# Hard blocks that no config or discovery result can lift: stablecoins, gold tokens, meme coins,
# and anything not quoted in USD.
CRYPTO_CORE = frozenset({'BTC/USD', 'ETH/USD', 'SOL/USD', 'XRP/USD', 'LINK/USD'})
CRYPTO_BLOCKED = frozenset({'USDT', 'USDC', 'USDG', 'DAI', 'PYUSD', 'PAXG', 'XAUT',
                            'DOGE', 'SHIB', 'PEPE', 'BONK', 'WIF', 'TRUMP', 'FLOKI', 'MEME', 'POPCAT', 'PENGU'})


def crypto_limits(cfg=None, ceilings=None):
    base = dict(ceilings or CRYPTO_CEILINGS)
    for k, v in (cfg or {}).items():
        if k in base and isinstance(v, (int, float)) and not isinstance(v, bool):
            base[k] = min(base[k], v)  # tighter only
    return base


def check_crypto(order, mode, day, cfg=None, allowed=None, ceilings=None):
    """order: dict(intent='buy'|'sell', pair, qty (float), limit_price, held_qty)
    day: dict(buys_today, open_positions, week_realized_usd, held_pairs)
    allowed: pairs eligible this run (core list plus coins that passed the discovery filters);
    default is the core list. Blocked categories are refused whatever is passed. Returns (ok, reasons)."""
    if mode != 'paper':
        return False, ['crypto runs on the paper account only']
    lim = crypto_limits(cfg, ceilings)
    ok_pairs = set(allowed) if allowed is not None else CRYPTO_CORE
    why = []
    qty, px = order.get('qty'), order.get('limit_price')
    if not isinstance(qty, (int, float)) or isinstance(qty, bool) or qty <= 0:
        why.append('quantity must be positive')
    if not px or px <= 0:
        why.append('limit price required (no market orders)')
    if order.get('intent') == 'buy':
        base_sym, _, quote = (order.get('pair') or '').partition('/')
        if quote != 'USD' or base_sym in CRYPTO_BLOCKED:
            why.append(f"{order.get('pair')} is a blocked kind of coin (stablecoin, gold token, meme coin or non-USD pair)")
        elif order.get('pair') not in ok_pairs:
            why.append(f"{order.get('pair')} is not eligible this run (core list or passed discovery filters)")
        if order.get('pair') in (day.get('held_pairs') or ()):
            why.append(f"already holding {order.get('pair')}")
        if not why and qty * px > lim['max_order_usd'] + 0.01:
            why.append(f"order ${qty * px:,.2f} over the ${lim['max_order_usd']:,.2f} per-position cap")
        if day.get('buys_today', 0) >= lim['max_buys_per_day']:
            why.append(f"already {day['buys_today']} buys today (max {lim['max_buys_per_day']})")
        if day.get('open_positions', 0) >= lim['max_open_positions']:
            why.append(f"already {day['open_positions']} coins held (max {lim['max_open_positions']})")
        if -day.get('week_realized_usd', 0) >= lim['max_week_loss_usd']:
            why.append(f"paused for the week: down ${lim['max_week_loss_usd']:,.0f}")
    elif order.get('intent') == 'sell':
        if isinstance(qty, (int, float)) and qty > (order.get('held_qty') or 0) + 1e-12:
            why.append('cannot sell more than held (no shorting)')
    else:
        why.append('intent must be buy or sell')
    return (not why), why
