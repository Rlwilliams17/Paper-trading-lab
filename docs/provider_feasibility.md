# Provider feasibility (checked 2026-11-29)

Nothing here was tested with a real account request. "Verified" below means read in official docs.

| Provider | Access | Cost | Fit for v1 |
|---|---|---|---|
| Yahoo chart API | No key, unofficial | Free | 5m bars (~60 days), daily (years). Delay unknown. Used for replay and scans. Already used by Personal Research Lab. |
| CBOE delayed quotes JSON | No key | Free | Option chains with bid/ask, IV, Greeks, OI; ~15 min delayed. Used for eligibility and paper fills, labeled delayed. |
| Webull Cloud MCP (`https://api.webull.com/mcp`) | OAuth login, choose Non-Trading or Trading per account | Uses your app market data entitlements | Manual research from claude.ai. Not a scheduler backend. Non-Trading still includes community post/comment tools, so it is not strictly read-only. Docs list claude.ai web; iPad untested. |
| Webull OpenAPI (REST + MQTT) | Apply in Developer Console (1-2 business days), App Key/Secret, HMAC signing | Needs OpenAPI non-display market data subscription (app subscriptions do not carry over); OPRA non-display for options. Prices not listed. | Possible scheduled backend later. Not without the owner's approval. Key can be created with Market Data permission only; local MCP supports `WEBULL_TOOLSETS=account,market-data` to omit trading tools. Rate limit 300 req/60s for market data. |
| Webull app data (for reference) | In app | Level 1 free; OPRA free if you trade options once a month, else $2.99/mo | Not usable by our code. |
| OpenBB Platform | pip | Free core | Mostly wraps the same free providers (yfinance, cboe). Optional adapter later; no free OPRA/flow. Not a v1 dependency. |

This cloud workspace cannot reach market data hosts (proxy 403), so real scans run in
GitHub Actions, which can.

Sources: developer.webull.com AI-friendly-Resources/mcp, market-data-api overview and
getting-started, rate-limits, IndividualApplicationAPI; github.com/webull-inc/webull-openapi-mcp;
webull.com/help/faq/126.
