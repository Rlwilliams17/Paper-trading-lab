"""Risk gates per profile (L002 exposure, L016 discipline, $100/$1000 profiles).

Every gate returns (ok, reasons). A failed gate is a valid outcome: "no trade" is logged.
There is no size escalation after wins and no automatic reset after a halt.
"""


def account_state(profile, events, day):
    """Cash, open premium, today's realized P&L and trade count from ledger events for one profile."""
    cash = profile['starting_cash']
    open_prem, realized_today, trades_today, streak, halted = 0.0, 0.0, 0, 0, False
    opens = {}
    sod = None  # start-of-day equity: the 20% daily loss basis (owner decision, 2026-12-15)
    for e in sorted(events, key=lambda e: e.get('ts', e.get('recorded_at', 0))):
        t = e.get('type')
        if sod is None and e.get('session') is not None and str(e.get('session')) >= str(day):
            sod = cash + sum(opens.values())
        if t == 'cash':
            cash += e['amount']
        elif t == 'paper_fill':
            cost = e['premium_total'] + e['fees']
            cash -= cost
            opens[e['position_id']] = cost
            if e.get('session') == day:
                trades_today += 1
        elif t == 'paper_exit':
            proceeds = e['proceeds_total'] - e['fees']
            cash += proceeds
            cost = opens.pop(e['position_id'], 0.0)
            pnl = proceeds - cost
            if e.get('session') == day:
                realized_today += pnl
            streak = streak + 1 if pnl < 0 else 0
        elif t == 'halt' and e.get('session') == day:
            halted = True
        elif t == 'halt_reset' and e.get('session') == day:
            halted = False
    open_prem = sum(opens.values())
    if sod is None:
        sod = cash + open_prem  # nothing happened today yet: equity now is the start-of-day equity
    return dict(equity_sod=round(sod, 2), cash=round(cash, 2), open_premium=round(open_prem, 2), realized_today=round(realized_today, 2),
                trades_today=trades_today, loss_streak=streak, halted=halted,
                equity_basis=round(cash + open_prem, 2))


def check(profile, state, cost):
    """A limit set to None is off (the paper research profile, the owner 2026-12-15). Cash is always checked."""
    reasons = []
    eq = state['equity_basis'] or profile['starting_cash']
    if state['halted']:
        reasons.append('profile halted today; manual reset required')
    if cost > state['cash']:
        reasons.append(f"cost ${cost:,.2f} exceeds cash ${state['cash']:,.2f}")
    if profile.get('max_premium_per_trade_pct') is not None and cost > eq * profile['max_premium_per_trade_pct'] / 100:
        reasons.append(f"cost ${cost:,.2f} over per-trade cap {profile['max_premium_per_trade_pct']}% of ${eq:,.2f}")
    if profile.get('max_open_premium_pct') is not None and state['open_premium'] + cost > eq * profile['max_open_premium_pct'] / 100:
        reasons.append('would exceed open premium cap')
    if profile.get('max_daily_loss_pct') is not None and -state['realized_today'] >= _sod(profile, state) * profile['max_daily_loss_pct'] / 100:
        reasons.append('daily loss limit reached')
    if profile.get('max_trades_per_day') is not None and state['trades_today'] >= profile['max_trades_per_day']:
        reasons.append('max trades per day reached')
    if profile.get('cooldown_after_losses') is not None and state['loss_streak'] >= profile['cooldown_after_losses']:
        reasons.append(f"cooldown after {state['loss_streak']} losses in a row")
    return (not reasons), reasons


def _sod(profile, state):
    return state.get('equity_sod') or state.get('equity_basis') or profile['starting_cash']


def should_halt(profile, state):
    if profile.get('max_daily_loss_pct') is None:
        return False
    return -state['realized_today'] >= _sod(profile, state) * profile['max_daily_loss_pct'] / 100
