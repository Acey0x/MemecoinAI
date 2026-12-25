# EDGE

**Enhanced Detection & Grading Engine**

EDGE is a Python pipeline that scans trending DEX pairs, scores them with market and safety checks, and surfaces the results through paper trading, Telegram alerts, and a live dashboard. Market data comes from the public DexScreener API. The default runtime is observational and paper-trading only.

This repository is a public engineering snapshot of the EDGE modules. Operational notes from the original launch live in [`LAUNCH_README.md`](LAUNCH_README.md). Where the two documents differ, this README follows the current source.

> **Disclaimer.** EDGE does not place live orders. Scores, alerts, and paper-trade results are research outputs, not financial advice. Token markets can move quickly, and third-party APIs can be incomplete or unavailable.

## Architecture

Two entry points share the same data and scoring modules:

- `dashboard_server.py` is the Railway web process. It serves `dashboard.html`, scans DexScreener on a 60-second loop, scores pairs with `signal_aggregator`, broadcasts results over WebSocket, and can send Telegram alerts.
- `trial_bot.py` is a local paper-trading loop. It fetches trending pairs, runs the six-layer `enhanced_vamp` check, scores survivors with `signal_aggregator`, records chart context from `chart_analyzer`, and writes a JSON session report.

`twitter_whales.py` no longer calls a Twitter API. It implements `OnChainActivityMonitor`, which flags unusual buy/sell and volume activity from DexScreener pair data. `trial_bot.py` constructs that monitor; the current scan loop does not invoke it. `dashboard.html` still has an Activity tab that can render `activity` WebSocket messages if they are broadcast.

```mermaid
flowchart TD
    dexscreener["DexScreener public API"]
    scanner["crypto_scanner"]
    vamp["enhanced_vamp - 6-layer checks"]
    whales["twitter_whales - on-chain activity"]
    chart["chart_analyzer"]
    aggregator["signal_aggregator"]
    trial["trial_bot - paper trading"]
    telegram["telegram_notifier"]
    server["dashboard_server"]
    ui["dashboard.html"]
    controller["bot_controller"]

    dexscreener --> scanner
    scanner --> aggregator
    scanner --> whales
    scanner --> chart
    scanner --> trial
    scanner --> server
    aggregator --> trial
    aggregator --> server
    vamp --> trial
    chart --> trial
    whales -.-> trial
    trial --> telegram
    server --> telegram
    server --> ui
    ui --> server
    server --> controller
    trial --> controller
```

Solid arrows are call or data paths used by the current entry points. The dotted arrow marks `twitter_whales`, which `trial_bot` constructs and does not call in the scan loop.

### Runtime paths

| Path | What actually runs |
| --- | --- |
| Dashboard / Railway | `crypto_scanner` → `signal_aggregator` → `dashboard_server` + `dashboard.html`, with optional `telegram_notifier` alerts |
| Paper trading | `crypto_scanner` → `enhanced_vamp` → `signal_aggregator` → `chart_analyzer` on entry → `trial_bot` + `telegram_notifier` |
| Shared control | `dashboard.html` sends pause, resume, close-all, and config updates to `dashboard_server`, which writes them into `bot_controller` |

`signal_aggregator` scores momentum, activity, liquidity, a market-structure safety check from `crypto_scanner.CryptoEvaluator`, and a keyword niche. The six-layer GoPlus / Honeypot.is / contract / ownership / trading / tax checks live in `enhanced_vamp` and are applied by `trial_bot` before a paper entry.

## Features

### Market scan (`crypto_scanner.py`)

`CryptoDataClient` reads DexScreener without an API key. It pulls boosted/trending tokens, falls back to chain search, enriches addresses with live pair data, and filters by liquidity, 24h volume, and 5-minute price change. `CryptoEvaluator` then applies simple market-structure checks: liquidity, volume, and 1-hour sell pressure.

### Six-layer safety check (`enhanced_vamp.py`)

`EnhancedVAMPDetector.check_token()` rejects a token if any layer records a failure:

1. **GoPlus Security** — honeypot, blacklist, hidden owner, mintable supply, owner balance changes, and related flags
2. **Honeypot.is** — independent honeypot result and simulated buy/sell tax above 10%
3. **Contract presence** — Web3 check that bytecode exists on the configured Ethereum RPC
4. **Ownership and supply** — creator concentration, holder count, and single-holder liquidity
5. **Trading restrictions** — pausable transfers and modifiable personal slippage
6. **Tax analysis** — buy/sell tax above 10%, and owner-modifiable tax

If Honeypot.is is unreachable, that layer currently passes rather than failing the whole check. Layer 3 confirms that contract code exists; it does not query Etherscan source verification.

### On-chain activity (`twitter_whales.py`)

Despite the filename, this module watches DexScreener transaction counts, buy ratio, and volume spikes. Alerts are labeled `EXTREME`, `HIGH`, or `MEDIUM`. `TwitterWhaleMonitor` remains as an alias for `OnChainActivityMonitor`.

### Chart context (`chart_analyzer.py`)

`ChartAnalyzer` derives support, resistance, a short-window RSI proxy, buy ratio, and volume trend from live pair fields (`m5`, `h1`, `h6`, `h24`). It tags patterns such as `DIP_BUY`, `BREAKOUT`, `CONSOLIDATION`, `UPTREND`, `REVERSAL`, and `BUY_PRESSURE`, then returns an entry zone, stop, and target. Results are cached for 60 seconds.

### Signal scoring (`signal_aggregator.py`)

Each pair is scored out of 100:

| Component | Range | Source |
| --- | --- | --- |
| Momentum | 0–30 | 5-minute spike, with 1-hour and 24-hour adjustments |
| Activity | 0–25 | 1-hour trade count and buy ratio |
| Liquidity | 0–20 | Pair liquidity in USD |
| Safety | 0–15 | `CryptoEvaluator` decision |
| Niche | 0–10 | Keyword match on name/symbol (`AI`, `Meme`, `Gaming`, `DeFi`, `RWA`, `Layer2`, or `Other`) |

Decisions: `BUY` at 70+, `WATCHLIST` at 55–69, otherwise `PASS`.

### Paper trading (`trial_bot.py`)

Default session: `$10,000` starting balance, 60 minutes, one scan per minute. Entries require a passing VAMP check and aggregator confidence at or above `bot_controller`’s `min_confidence` (default 80). Open positions are marked to live DexScreener prices and closed on stop-loss, take-profit, dashboard close-all, or session end. The session report is written to `trial_bot_YYYYMMDD_HHMMSS.json`.

Default risk settings in `bot_controller.py`:

| Setting | Default |
| --- | --- |
| `min_confidence` | 80% |
| `position_size` | 5% of balance |
| `stop_loss_pct` | 15% |
| `take_profit_pct` | 30% |
| `max_open_trades` | 3 |
| `max_drawdown_pct` | 20% circuit breaker |

### Dashboard (`dashboard_server.py`, `dashboard.html`)

The server binds HTTP and WebSocket on the same port, serves `dashboard.html` at `/` and `/dashboard.html`, and streams `signal`, `spike`, and `bot_status` messages. The UI includes live signals, a coin watchlist, activity and spike views, display filters, logs, CSV/JSON export, and controls for pause, resume, close-all, and risk settings.

### Telegram (`telegram_notifier.py`)

Alerts cover startup, BUY signals, trade entry/exit, hourly scan summaries, and session reports. Per-token cooldown is 300 seconds, with a cap of 10 signal messages per hour. Delivery uses the Telegram Bot HTTP API.

## Project structure

| Path | Role |
| --- | --- |
| `crypto_scanner.py` | DexScreener client and market-structure evaluator |
| `enhanced_vamp.py` | Six-layer token safety checks |
| `twitter_whales.py` | On-chain activity monitor (`OnChainActivityMonitor`) |
| `chart_analyzer.py` | Pair-data chart patterns, entry zone, stop, and target |
| `signal_aggregator.py` | Multi-factor confidence score and BUY / WATCHLIST / PASS decision |
| `trial_bot.py` | Paper-trading loop and JSON session report |
| `telegram_notifier.py` | Telegram alerts with cooldown and hourly caps |
| `bot_controller.py` | Shared pause, config, PnL, and circuit-breaker state |
| `dashboard_server.py` | HTTP + WebSocket server and scan loop |
| `dashboard.html` | Browser dashboard |
| `requirements.txt` | Python dependencies |
| `runtime.txt` | Pins Python 3.11 for Railway / Nixpacks |
| `Procfile` | Process type `web`: `python dashboard_server.py` |
| `railway.json` | Nixpacks build and Railway deploy settings |
| `LAUNCH_README.md` | Original launch notes |

## Requirements

- Python 3.11 (`runtime.txt`)
- Packages listed in `requirements.txt`

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

DexScreener, GoPlus, and Honeypot.is are called as public HTTP APIs. `enhanced_vamp.py` also uses a public Ethereum RPC endpoint through Web3.

## Quick start

Run the dashboard locally:

```bash
python dashboard_server.py
```

Then open [http://localhost:8000/dashboard.html](http://localhost:8000/dashboard.html). The server defaults to port `8000` when `PORT` is unset. On localhost, `dashboard.html` opens its WebSocket against port `8000`.

Run a paper-trading session:

```bash
python trial_bot.py
```

That starts `TrialBot` with a `$10,000` paper balance for 60 minutes and writes `trial_bot_*.json` in the working directory.

Run the standalone VAMP check:

```bash
python enhanced_vamp.py
```

## Environment variables

Only one environment variable is read by the current code:

| Name | Used by | Purpose |
| --- | --- | --- |
| `PORT` | `dashboard_server.py` | HTTP and WebSocket listen port. Defaults to `8000`. Railway sets this automatically. |

Telegram bot credentials and chat/thread IDs are currently defined as constants in `telegram_notifier.py`, not as environment variables. Do not commit live credentials to a public repository. DexScreener access does not require a key.

`python-dotenv` is listed in `requirements.txt`, but the modules do not load a `.env` file.

## Railway deployment

Railway uses the checked-in process files:

- [`Procfile`](Procfile): `web: python dashboard_server.py`
- [`railway.json`](railway.json): Nixpacks builder, start command `python dashboard_server.py`, restart on failure, up to 10 retries
- [`runtime.txt`](runtime.txt): `python-3.11`

Deploy steps:

1. Create a Railway service from this repository.
2. Confirm the start command is `python dashboard_server.py`.
3. Let Railway inject `PORT`. The dashboard and WebSocket share that port.
4. After the service is live, open `/dashboard.html` on the generated Railway URL.

The web process runs the scanner dashboard. `trial_bot.py` is a separate paper-trading entry point and is not started by the Procfile.

## Scoring and control notes

- Dashboard scans request pairs with at least `$20,000` liquidity, `$5,000` 24h volume, and an 8% 5-minute move, then keep a 5-minute cooldown per token.
- `trial_bot.py` uses the same liquidity and volume floors, evaluates up to eight pairs per cycle, and skips new entries while paused, circuit-broken, or at `max_open_trades`.
- The dashboard Control tab can change confidence, position size, stop-loss, take-profit, max open trades, and circuit-breaker drawdown for the running process. Those values live in memory.

## License

No license file is included in this repository.
