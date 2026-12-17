"""Paper execution for a profile. Simulated only: buys fill at the ask, sells at the bid,
plus per-contract fees. This module never talks to a broker; paper-account mirroring
lives in itl/broker and is guarded there.
"""
from itl.paper import risk


def open_position(ledger, profile_name, profile, setup, contract, qty, session, ts):
    state = risk.account_state(profile, ledger.of('cash', 'paper_fill', 'paper_exit', 'halt', 'halt_reset', profile=profile_name), session)
    cost = qty * (contract['ask'] * contract['multiplier']) + qty * profile['fee_per_contract']
    ok, why = risk.check(profile, state, cost)
    if not ok or qty < 1:
        return ledger.append(dict(type='no_trade', profile=profile_name, setup_id=setup.get('id'), session=session, ts=ts,
                                  reasons=why or ['quantity below one whole contract']))
    pid = f"{profile_name}:{setup.get('id')}:{contract['symbol']}"
    return ledger.append(dict(type='paper_fill', profile=profile_name, position_id=pid, setup_id=setup.get('id'), ticker=setup.get('ticker'),
                              session=session, ts=ts, symbol=contract['symbol'], qty=qty, price=contract['ask'],
                              premium_total=round(qty * contract['ask'] * contract['multiplier'], 2),
                              fees=round(qty * profile['fee_per_contract'], 2), quote_asof=contract.get('quote_asof'),
                              feed=contract.get('feed'), fill_model='buy at ask (conservative)',
                              strategy=setup.get('strategy'), direction=setup.get('direction'),
                              contributing=setup.get('contributing') or [f"{setup.get('strategy')}:{setup.get('variant')}"],
                              teachings=contract.get('teachings') or []))


def close_position(ledger, profile_name, profile, fill, bid, session, ts, reason, qty=None, quote_asof=None):
    qty = qty or fill['qty']
    ev = ledger.append(dict(type='paper_exit', profile=profile_name, position_id=fill['position_id'], session=session, ts=ts,
                            qty=qty, price=bid, proceeds_total=round(qty * bid * 100, 2),
                            fees=round(qty * profile['fee_per_contract'], 2), reason=reason, quote_asof=quote_asof,
                            fill_model='sell at bid (conservative)'))
    state = risk.account_state(profile, ledger.of('cash', 'paper_fill', 'paper_exit', 'halt', 'halt_reset', profile=profile_name), session)
    if risk.should_halt(profile, state):
        ledger.append(dict(type='halt', profile=profile_name, session=session, ts=ts, reason='daily loss limit'))
    return ev
