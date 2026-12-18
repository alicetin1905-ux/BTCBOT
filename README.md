# Daily Breakout PRO — BTCUSDT paper-trading system

A rules-based breakout → pullback → confirmation system for Bybit BTCUSDT linear perpetual, with an optional
AI quality filter, hard risk locks, a realistic backtester, and a live **paper-trading** runtime with a dashboard.

> **Paper only.** No code path places orders on any exchange. The app refuses to start unless `TRADING_MODE=paper`.
> Live execution would need explicit authorisation and a separate, reviewed implementation.
>
> **No profitability claim.** On 2022-01 → 2026-12 Bybit data the default rules **lose money after costs**
> in-sample, out-of-sample and in walk-forward testing (see [Backtest results](#backtest-results)). Treat
> this as research infrastructure, not a money-maker.

```
backend/   Python engine, backtester, live bot, API          (dbpro/…, tests/)
frontend/  React + TypeScript dashboard (TradingView Lightweight Charts)
config/    strategy.yaml — every strategy / risk / cost parameter
docs/      IMPLEMENTATION_PLAN.md, STRATEGY.md, schema.sql
reports/   BACKTEST_REPORT.md + JSON produced by the research run
```

## How it works (one paragraph)

The same `TradingCore` drives both backtests and the live bot. It is fed **closed 1-minute bars** and builds
5m/15m/1h/4h/1d/1w candles itself on UTC boundaries, so no indicator or level can see a candle before it closes.
Daily/weekly/session levels (PDH/PDL/PWH/PWL/CDH/CDL…) are snapshotted *before* each 5m bar. A breakout needs a
fresh 5m close beyond a level by 0.10 ATR, with body, close-location, relative-volume, extension, spread and
data-gap filters. Accepted breakouts open a pullback state machine. It waits up to 12 bars for a retest of the
0.15–0.35 ATR zone with ≤0.50 ATR penetration, then a confirming close plus ≥2 of 8 confirmations. Each confirmed
setup gets a 0–100 deterministic score. Signals that pass score, risk-lock, sizing and net-R:R checks are
entered at the next bar. Positions get TP 1R/2R/3R (50/30/20), break-even plus costs after TP1, and ATR trailing.
Full details: [docs/STRATEGY.md](docs/STRATEGY.md).

## Install

Requires Python ≥ 3.11 (developed on 3.13) and Node ≥ 20.

```bash
# backend
cd backend
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt          # add requirements-postgres.txt for PostgreSQL
pytest                                       # 81 tests (2 use real data and skip if it is absent)

# dashboard
cd ../frontend
npm install
npm run build                                # type-check + production build into frontend/dist
```

Copy `.env.example` to `.env` and adjust (everything has a safe default).

## 1. Get historical data (real Bybit data)

```bash
cd backend
python -m dbpro.data.archive --data-dir ../data --start 2022-01-01 --end 2026-12-17 --workers 3
```

Downloads from Bybit's public archive (`public.bybit.com`) into month-partitioned parquet files,
`data/klines_1m/BTCUSDT/YYYY-MM.parquet` (UTC 1-minute OHLCV):

* `kline_for_metatrader4/` monthly files are used where complete. They are stamped in **UTC+3 with no DST**
  and shifted to UTC; this was checked against the raw trade tape, which matched on close and volume
  for 100% of minutes.
* Days missing or truncated in those files (e.g. Dec 2023 – Mar 2024) are rebuilt from the raw trade tape
  (`trading/BTCUSDT/*.csv.gz`) aggregated to exact UTC minutes. Trade-tape bars win when both exist.

The bundled run covers **2022-01-01 → 2026-12-17 with 0 incomplete days**. Re-running only fetches what is missing.

## 2. Backtest and research

```bash
cd backend
# single run (writes reports/backtest_<start>_<end>.json, prints a summary)
python -m dbpro.backtest.cli --config ../config/strategy.yaml --data-dir ../data --out ../reports \
    run --start 2024-01-01 --end 2025-01-01

# what-if without editing the YAML
python -m dbpro.backtest.cli --config ../config/strategy.yaml --data-dir ../data --set stops.trailing_mode=none \
    run --start 2024-01-01 --end 2025-01-01

# full research report: IS / OOS / full, walk-forward, sensitivity, Monte Carlo (≈10 min on 4 cores)
python -m dbpro.backtest.cli --config ../config/strategy.yaml --data-dir ../data --out ../reports \
    report --is 2022-01-01:2024-01-01 --oos 2024-01-01:2026-12-18 --workers 4
python -m dbpro.backtest.cli --out ../reports render       # re-render the markdown from the JSON
```

Modelling assumptions (all in `config/strategy.yaml`):

* **Fills:** entries are market orders at the next 1m open plus slippage (1 bp) and half-spread.
* **Intrabar path:** each 1m bar is expanded open → adverse extreme → favourable extreme → close, so a stop
  is assumed hit before a target in the same bar. Take-profits are limits that need price to **trade through
  by ≥ 1 tick**. Stops fill with 2 bp slippage, or at the open when price gaps through.
* **Costs:** taker 0.055% / maker 0.02%; funding 0.01% per 8h at 00/08/16 UTC (constant, because no
  historical funding series is bundled).
* **AI:** the AI layer is off in backtests. A language model knows historical prices, so it would leak the
  future.
* **Warm-up:** a 45-day warm-up with trading disabled. Open positions are flattened at the end of the run.

### Backtest results

From [`reports/BACKTEST_REPORT.md`](reports/BACKTEST_REPORT.md) (1000 USDT start, 0.5% risk per trade, 3x leverage):

| Period | Trades | Net PnL | PF | Win rate | Avg R (net) | Max DD |
|---|---|---|---|---|---|---|
| In-sample 2022–2023 | 34 | −46.0 USDT (−4.6%) | 0.59 | 47.1% | −0.28 | 5.7% |
| Out-of-sample 2024 → 2026-12 | 51 | −88.2 USDT (−8.8%) | 0.45 | 47.1% | −0.38 | 9.95% |
| Walk-forward, stitched OOS | 48 | −99.1 USDT (−9.5%) | 0.43 | 43.8% | −0.43 | 9.9% |

* The rules are already slightly negative **before** costs: average gross R is −0.06 in-sample and −0.14
  out-of-sample. Fees, slippage and funding then cost about 0.22 R per trade.
* The full-period and out-of-sample runs hit the **10% max-drawdown lock**. That lock needs a manual unlock,
  so trading stopped in those runs. This is the risk engine working as designed.
* There are few signals: about 7–17 a year. Most breakouts fail a filter, and many confirmed setups are blocked
  because their net reward-to-risk after costs is under 1.
* Calibration: one parameter was chosen before any out-of-sample run. ATR for breakout and stop thresholds
  uses the 15m timeframe instead of 5m, because 5m stops were inside the cost noise (6 trades in 2 years).
  Sensitivity and walk-forward results did not change any other parameter. They are diagnostics only.

**Conclusion:** on this data the strategy shows no edge. Before risking money, it needs a genuinely different
hypothesis, not tuning these parameters until the past looks good.

## 3. Run the live paper bot

```bash
cd backend
DBP_CONFIG=../config/strategy.yaml REPORTS_DIR=../reports STATIC_DIR=../frontend/dist \
DATABASE_URL=sqlite:///../data/dbpro.sqlite DISPLAY_TZ=Europe/Berlin \
python -m dbpro.main
# dashboard: http://localhost:8000      health: http://localhost:8000/health
```

On start-up the bot:

1. loads instrument rules (tick, qty step, min qty/notional) from Bybit;
2. restores risk state and open paper positions from the DB;
3. warms up 45 days of 1m candles (DB cache + REST backfill) and replays them through the engine, so levels,
   indicators and swings match what a backtest would show;
4. subscribes to Bybit public WebSocket `kline.1`, `tickers`, `orderbook.50` and `allLiquidation`.

What keeps it running unattended:

* a JSON ping every 20 s, and a forced reconnect after 30 s of silence (exponential back-off with jitter);
* REST back-fill of any missed minutes;
* a watchdog that checks WebSocket state, ticker freshness and candle lateness. After a 10 s grace period it
  sets a `DATA_FAILURE` lock that blocks new entries, and clears it on recovery. The bot never silently
  trades on stale data;
* everything persisted to SQLite (WAL) or PostgreSQL: candles, breakouts, setups, signals, AI reviews,
  trades, fills, risk events, equity;
* graceful shutdown on SIGINT/SIGTERM.

For development without exchange access, `tests/mock_bybit.py` serves the V5 REST and WebSocket endpoints from
local parquet history:

```bash
cd backend
python tests/mock_bybit.py --data-dir ../data --port 8765 --drop-ws-after 75 &
BYBIT_REST_URL=http://127.0.0.1:8765 BYBIT_WS_URL=ws://127.0.0.1:8765/v5/public/linear \
DBP_CONFIG=../config/strategy.yaml STATIC_DIR=../frontend/dist python -m dbpro.main
```

> **Exchange access note:** this project was built in an environment where `api.bybit.com` returns HTTP 403
> (geo-block). The live path was verified end to end against the mock above: warm-up, WebSocket drop and
> recovery, the DATA_FAILURE lock and unlock, restart recovery, and dashboard. It has **not** run against
> the real Bybit endpoints. Do that first and watch `/health`. If Bybit is blocked where you are, point
> `BYBIT_REST_URL` and `BYBIT_WS_URL` at an endpoint you are permitted to use.

### Time zones

Daily and weekly levels, sessions, risk days and funding always use **UTC** (a "day" starts at 00:00 UTC,
01:00 CET). The dashboard shows local browser time by default, with a **Local / UTC** toggle. Telegram
messages show `DISPLAY_TZ` time plus UTC. For UTC+1, `Europe/Berlin` follows summer time; `Etc/GMT-1` is
fixed UTC+1 (the POSIX sign is inverted).

## 4. Dashboard

The dark trading terminal shows:

* candles with EMA20/50/200, VWAP and volume, and lines for PDH/PDL, PWH/PWL, CDH/CDL and session levels;
* retest zones, entry/SL/TP lines, and breakout and trade markers;
* the current setup state, the last signal with its score breakdown, AI analysis, open positions (risk, size,
  leverage, margin, uPnL), account and risk-lock status, equity curve, trade history and event log;
* a **Backtest** tab that reads `reports/backtest_report.json`.

It polls `/api/state` every 2 s and takes ticks and events from `/ws`. For development, run `npm run dev`;
Vite proxies to `VITE_API_TARGET`, default `http://localhost:8000`.

API: `GET /health`, `/api/state`, `/api/candles?tf=5m&limit=600`, `/api/trades`, `/api/performance`,
`/api/events`, `/api/risk/log`, `/api/backtest`, `/api/schema`, `WS /ws`. Locks that need a manual reset
(max drawdown) are cleared with `POST /api/risk/unlock/MAX_DRAWDOWN` and header `X-Admin-Token: $ADMIN_TOKEN`.

## 5. Optional AI quality filter

Set `ai.mode` in `config/strategy.yaml`:

* `off` (default): rules only.
* `advisory`: the AI's opinion is logged but never blocks or resizes a trade.
* `filter`: the AI may **reject** a trade or **reduce** its risk multiplier (0.25–1.0). It can never raise risk,
  move a stop, change position size beyond that multiplier, or bypass a lock, data check or limit. Those are
  enforced in code after the AI returns.

The reviewer calls Claude (`claude-opus-5-5` by default) with structured JSON output validated against a strict
schema, built only from engine-computed facts. Server-side refusal fallbacks (`fallbacks="default"`) are enabled,
so a refused request is retried on a fallback model. Timeouts, invalid output, refusals or missing credentials
apply the `ai.failsafe` policy (`allow_reduced` at 0.5× risk by default; `reject` or `allow` are also available).

Credentials: on your own machine run `ant auth login` (browser sign-in; the SDK picks it up), or set
`ANTHROPIC_API_KEY`.

## 6. Telegram

Set `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`. You get messages for trade open/close, TP fills, risk
lock/unlock, data failures/recovery, and start/stop. They are rate-limited and queued, so Telegram problems
never block trading logic.

## 7. Docker

```bash
cp .env.example .env
docker compose up -d --build                     # http://localhost:8000
docker compose --profile postgres up -d          # optional PostgreSQL (set DATABASE_URL in .env)
```

A multi-stage build compiles the dashboard and serves it from FastAPI. `./data` (DB and klines),
`./reports` and `./config` are mounted as volumes. The container health check uses `/health`.
(The Dockerfile could not be built in the development sandbox, which had no Docker daemon. Its steps,
`npm ci && npm run build`, pip install, and `python -m dbpro.main` with `STATIC_DIR`, were each run
successfully outside Docker.)

## Risk rules (enforced in code, not configurable above the caps)

| Rule | Default |
|---|---|
| Risk per trade | 0.5% of equity (hard cap 1%; validator rejects more) |
| Leverage | 3x (changes margin only, never risk) |
| Max open positions | 2 (no opposite-direction positions) |
| Max entries per UTC day | 3 |
| Consecutive losses | 2 → locked until next UTC day |
| Daily loss | 2% → locked until next UTC day |
| Weekly loss | 5% → locked until next UTC week (Monday) |
| Max drawdown | 10% → positions flattened, **manual** unlock required |
| Data failure | entries blocked until data recovers |
| Forbidden | martingale, grid, averaging down, revenge trading. There is no code path for any of them. |

## Tests

`cd backend && pytest` runs 81 tests:

* candle aggregation (UTC buckets, weeks start Monday, gaps), indicators, level rollover;
* no look-ahead: the breakout bar cannot move its own level, and on real data every event emitted before a
  cutoff is byte-identical whether or not later data exists;
* breakout filters, the pullback state machine, scoring;
* sizing: leverage ≠ risk, rounding, min qty, margin cap;
* position management: stop before target, TP trade-through, gaps, break-even, trailing, invalidation, funding;
* risk locks and persistence;
* AI output validation and fail-safe policies;
* archive parsing (UTC+3 shift, trade tape), the order book, the DB, and the API.
