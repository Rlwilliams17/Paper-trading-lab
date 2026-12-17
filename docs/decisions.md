# Implementation decisions (reversible research defaults)

| Topic | Default | Provenance | Where |
|---|---|---|---|
| Strat equality | Equal high/low is not a break | Proposed, source silent | `itl/ta/strat.py` |
| Opening range | Exactly 3 complete 5m RTH bars 9:30-9:45 ET; missing bar = no ORB | Source | `itl/ta/opening_range.py` |
| ORB volume | Trigger bar volume strictly > previous bar | Source | config |
| ORB context | Bounce = a completed bar wicked within 0.05% of a known support and closed above it; reject mirrored | Experimental | config |
| ORB/X2 entry cutoff | No new setups at or after 15:00 ET | Experimental | config |
| Min reward | ORB 2.0R (source preference), X2 1.5R (experimental) | Mixed | config |
| X2 base | >= 2 bars after first attempt, no close back through the reference beyond 0.05% | Experimental | config |
| X2 volume | Second break bar volume > previous bar | Experimental reading of "rising volume" | config |
| X2 dedupe | One setup per direction per session; other references listed | Ours, avoids double counting | `itl/scanners/x2.py` |
| Swing pivots | 2 bars left/right, known at close of 2nd right bar | Experimental | `itl/ta/levels.py` |
| Targets | Nearest known level beyond entry in trade direction | Source ("next level"), mechanics ours | `itl/ta/levels.py` |
| Stops for outcomes | Both touch and close variants scored; same-bar stop+target counts as stop | Conservative | `itl/paper/outcomes.py` |
| Options | 0-1 DTE, spread <= 15% of mid, <= 1% OTM, OI >= 100, quote age <= 30 min, closest to ATM first | 0/1DTE from source, rest experimental | config |
| Paper fills | Buy ask, sell bid, $0.65/contract fee placeholder | Conservative; fee unverified | config |
| Risk limits | Paper: 10%/trade, 20% open, 6% daily loss halt, 3 trades/day, cooldown after 2 losses. Live-manual $100: 50%/trade, 1 trade/day | Placeholders, NOT approved by the owner | `config/profiles.json` |
| Paper broker | Alpaca PAPER via REST from Actions; limit orders only, day TIF, buy_to_open / sell_to_close; flatten after 15:40 ET | the owner asked for agent trading 2026-11-30; live off | `itl/broker/` |
| Order guard ceilings | Paper: $125/order, 3 opens/day, stop after 2 losses or 10% down, entries 9:45-11:00 ET. Live (disabled): 1 contract, $37.50, 1/day | the owner's Me tab; config can only tighten | `itl/broker/guard.py` |
| Option data fallback | Alpaca free indicative feed when CBOE is blocked (not OPRA, labeled on every fill) | Free; paid OPRA is $99/mo | `itl/broker/alpaca.py` |
| Crypto trend experiment | Paper only; BTC ETH SOL XRP LINK (watch LTC AVAX); 20-day closing high above 50-day to buy; close under 20-day or -8% to sell; $100 a position, 3 held, 2 buys/day, weekly pause at -$100; multi-day holds | Approved by the owner 2026-12-13 | `config/crypto.json`, `itl/crypto/`, `guard.CRYPTO_CEILINGS` |
| Crypto discovery | Scan every USD coin on Alpaca; auto-trade breakouts off the core list with >= $2,000/day Alpaca volume; stablecoins, gold tokens and meme coins hard-blocked; same limits | the owner chose auto-trade 2026-12-14 | `itl/crypto/discover.py`, `guard.CRYPTO_BLOCKED` |
| Wallet tracker | Watch only; Etherscan free key; 15 wallets picked monthly from 11 Ethereum tokens Alpaca trades; copy test exits on wallet sell or 30 days | the owner said yes 2026-12-14; Etherscan chosen by the owner | `itl/wallets/`, `config/wallets.json` |

Open questions for the owner/ChatGPT: real risk limits, fee schedule, whether to enable the schedule,
where the dashboard should live (GitHub artifact now; free hosting needs approval).
| 2026-12-15 | 20% paper daily loss stop measured against start-of-day equity of the simulated $2,500 account, in both the simulator (itl/paper/risk.py) and the Alpaca guard | the owner (approved in thread) | Before: guard used a fixed $2,500, simulator used current equity |
| 2026-12-15 | V1 M1: one order per ticker+direction within 15 min, deterministic priority (stage, confluence, R, time, ticker), every contributing strategy recorded | Claude, under the owner's V1 direction | Prevents duplicate orders; no limit changes |
| 2026-12-15 | Shadow layer: every qualified setup gets a hypothetical record (option-priced at the decision quote, else underlying-only), never written to Paper Trades | the owner's V1 direction | Lets strategies be judged alone; paused strategies keep a path back |
| 2026-12-15 | V1 M2 context tags (RVOL, momentum, MTF trend, regime/VIX/breadth, Fibonacci, hourly momentum) recorded on every setup; used only for priority and later analysis, never to qualify | Claude, the owner approved all V1 steps | Thresholds are hypotheses in config/context.json |
| 2026-12-15 | V1 M3 price sweep, break and retest, intraday CHoCH scanners run shadow-only (execution='shadow') until their shadow record is reviewed | Claude, the owner approved all V1 steps | Thresholds are hypotheses in config/strategies.json |
| 2026-12-15 | V1 M4 exit variants (breakeven, partial at +1R, 8 EMA runner, time exits, staged L005 and +20% option exits) measured in shadow only beside the unchanged baseline; changing the live paper exit needs the owner's approval after the evidence bar | Claude, the owner approved all V1 steps | No risk-limit or order change |
| 2026-12-15 | V1 M5 swing layer (daily BOS, divergence at support, hedge watch, squeeze strangle candidates, LEAPS watch) runs shadow-only on the underlying; replayed history kept apart from forward results | Claude, the owner approved all V1 steps | No overnight options; no order path |
| 2026-12-15 | V1 M6 options-activity tags from free Alpaca chain data (volume/OI, premium, moneyness, DTE, repeat), side unknown; recorded only, never a filter or priority input until reviewed | Claude, the owner approved all V1 steps | No paid data; distinct from price sweeps |
| 2026-12-15 | V1 M7 performance and validation report with the approved criteria; meeting them only flags a strategy for the owner's review, never auto-promotes | Claude, the owner approved all V1 steps | Paper and shadow never summed |
| 2026-12-15 | Paper research environment: full $100k Alpaca paper balance, fixed $1,000 a trade, no daily count / open / loss caps or auto-pause; sweep, retest, CHoCH on paper; liquidity, one-order-per-opportunity, entry window, flatten and no-overnight rules kept | the owner (thread message 2026-12-15) | Supersedes the 2026-12-13 $250 / 5 a day / 2 open / 3 losses / 20% set. Live untouched |
| 2026-12-15 | Swing signals (daily BOS, divergence, hedge) traded as Alpaca paper share positions: ~$1,000 each, bracket stop/target from the signal, 10-trading-day time exit, hedges as paper shorts; flatten is options-only | the owner (thread message 2026-12-15) | Crypto and every other rule unchanged; swing options stay shadow |
| 2026-12-15 | Execution hygiene after the first paper day: unfilled closes become market closes after 5 min; unfilled opens cancelled after 10 min | the owner (asked to apply the day's learnings) | Order plumbing only; rules, sizing and limits unchanged |
