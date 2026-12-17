# Paper Trading Lab

A research and paper-trading engine for intraday stock and options setups. It scans completed 5-minute bars for rule-based setups, logs every decision (including the trades it skipped and why), scores outcomes honestly, and only ever places orders in a **paper** account behind hard guardrails.

Python standard library only. 207 offline tests. Runs on free GitHub Actions minutes.

> Research and paper trading only. Nothing here is financial advice, and there is no live order path.

```mermaid
flowchart LR
    A[Free market data<br/>Yahoo, CBOE, FRED, EDGAR] --> B[Bars + known levels<br/>no lookahead]
    B --> C[Scanners<br/>ORB, X2, Strat, sweep, retest, CHoCH]
    C --> D[Risk gates]
    D -->|pass| E[Paper engine<br/>buy ask, sell bid, fees]
    D -->|fail| F[(Append-only ledger<br/>every rejection logged)]
    E --> F
    E --> G[Order guard] --> H[Alpaca PAPER]
    F --> I[Scorecard + dashboard]
```

## Why I built it

I wanted to learn intraday setups without paying for the lesson with real money. The rule: no size increase until 20 or more paper trades show positive expectancy. That only works if the testing is honest, so most of this codebase is about not fooling myself.

## Rules the code enforces

- **No lookahead.** Decisions use completed bars only. Every level carries a `known_at` time, and prefix-stability tests check that adding future bars never changes a past decision.
- **Every rejection is logged.** "No trade" is a valid outcome and shows up in the data.
- **Conservative fills.** Buy at the ask, sell at the bid, whole contracts only, fees included. If a stop and target hit on the same bar, it counts as the stop.
- **Two stop conventions.** Outcomes are scored in R under both touch and close stops, so results don't depend on a flattering choice.
- **Stale data can't confirm a signal.** Delayed quotes are labeled everywhere they appear.
- **Outside claims stay outside.** Ideas from courses or other traders are journaled as claims. They can never be marked validated and never count in metrics.

## Order guard

The paper broker sits behind `itl/broker/guard.py`. Config can only tighten its ceilings, never loosen them:

- Limit orders only, day time-in-force, fixed entry windows, nothing new after 3 PM ET, flatten before the close
- Per-order dollar caps and a fat-finger contract cap
- Live trading is disabled in code, not just in config
- Orders only fire when the repo variable `PAPER_ORDERS_ENABLED=true`; otherwise every order is a logged dry run

## Try it

```bash
# Tests: no network needed
python -m unittest discover -s tests -t .

# Replay the sample session and build the dashboard pages
ITL_LEDGER=state/demo_ledger.jsonl python run_scan.py --fixture MOCK=fixtures/MOCK_SPY_5m.json --out site/demo.html
```

The sample replay finds 44 setups, scores 88 outcomes and logs near misses and skipped sessions, all offline.

## Layout

| Path | What |
|---|---|
| `itl/bars.py` | Bar type, ET sessions, holidays and early closes |
| `itl/ta/` | Indicators (EMA, RSI, MACD, Bollinger, ATR, VWAP), Strat patterns, levels, opening range |
| `itl/scanners/` | One state machine per strategy. Adding a strategy is one module plus a config entry |
| `itl/options/` | Chain parsing, contract eligibility, flow |
| `itl/paper/` | Ledger, risk gates, outcomes, exits, paper engine, scorecard, shadow trades |
| `itl/broker/` | Alpaca paper client and the order guard |
| `itl/data/` | Free data providers, freshness checks, cross-checks |
| `itl/crypto/` | Separate crypto trend paper experiment |
| `itl/report/` | Static, phone-friendly dashboard pages |
| `config/` | Strategies with provenance, risk profiles, universe, example trader profile |
| `docs/` | Implementation decisions and data provider research |

Every tunable default is listed in [docs/decisions.md](docs/decisions.md) with where it came from: an outside source, my own experiment, or a conservative placeholder.

## Schedule

Workflows in `.github/workflows/` are off by default. Scheduled runs only do work when their repo variable is set (`SCAN_ENABLED`, `CRYPTO_ENABLED`). Optional integrations (Alpaca paper, Airtable journal, Slack) are listed in `.env.example`.

## How it was built

I set the goals, risk rules and review process, and built it iteratively with Claude as a coding partner. I review and approve every change. It shares a pattern with my other automations: scheduled GitHub Actions, a ledger as the source of truth, and a human making the final call.

## License

MIT
