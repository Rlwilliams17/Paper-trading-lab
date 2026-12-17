"""Read-only check of the Alpaca PAPER account. Places no orders.

Run by the 'Broker check' workflow after the owner adds the repo secrets. Prints only
non-sensitive facts (never keys or the account number).
"""
import sys

from itl.broker.alpaca import AlpacaPaper, BrokerError


def main():
    c = AlpacaPaper()
    if not c.available:
        print('Alpaca paper keys are not set. Add ALPACA_API_KEY and ALPACA_SECRET_KEY as repository secrets.')
        return 1
    try:
        a = c.account()
    except BrokerError as e:
        print(f'Could not read the paper account: {e}')
        return 1
    print('Connected to Alpaca PAPER account')
    for k in ('status', 'currency', 'cash', 'equity', 'buying_power', 'options_buying_power',
              'options_trading_level', 'options_approved_level', 'pattern_day_trader', 'trading_blocked'):
        print(f'  {k}: {a.get(k)}')
    try:
        print(f'  open positions: {len(c.positions())}')
    except BrokerError as e:
        print(f'  positions unavailable: {e}')
    try:
        payload, meta = c.chain('SPY')
        opts = payload['data']['options']
        quoted = sum(1 for o in opts if o.get('ask'))
        print(f"  SPY option data: {len(opts)} contracts within 7 days, {quoted} with quotes, spot {payload['data']['current_price']} ({meta['delay']})")
    except Exception as e:
        print(f'  option data unavailable: {type(e).__name__}: {str(e)[:160]}')
    eq = float(a.get('equity') or 0)
    if abs(eq - 2500) > 1:
        print(f'  note: paper equity is {eq:,.2f}; orders are still sized to the $2,500 profile and $125 cap.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
