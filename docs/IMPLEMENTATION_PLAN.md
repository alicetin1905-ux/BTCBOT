# Daily Breakout PRO — Implementation Plan

## 0. Repository inspection

The repository was empty when work started: one branch, no commits, no files. Nothing
existing had to be preserved.

Things found in the build environment that shaped the plan:

| Finding | Consequence |
|---|---|
| `api.bybit.com` and every V5 mirror returned HTTP 403 (CloudFront geo-block) from the build container | The live REST/WebSocket code is written against the documented V5 API, and the host is configurable. It is tested against a local mock WebSocket server and recorded fixtures. It runs against real Bybit wherever Bybit is reachable. |
| `public.bybit.com` (Bybit's official historical archive) is reachable | The backtester uses **real Bybit BTCUSDT linear-perpetual 1-minute klines**, Jan 2022 → Nov 2024 (35 months), from `kline_for_metatrader4/`. A REST paginated downloader is also included, so you can extend the data to the present day where the API is reachable. |
| Python 3.13, Node 22, Docker available | Python/FastAPI backend, React/TypeScript/Vite frontend, Docker Compose |

## 1. Architecture principle: one engine, two drivers

```
               ┌────────────── 1m closed candles ──────────────┐
 Live:  Bybit WS kline.1 (confirm=true) + REST gap backfill      │
 Backtest: Bybit archive 1m klines, replayed chronologically     │
               └───────────────────────┬───────────────────────┘
                                       ▼
                    MarketEngine (aggregates 5m/15m/1h/4h/1d, UTC)
                    indicators, swings, levels, regime — closed bars only
                                       ▼
                    StrategyEngine (on each closed 5m bar)
         BreakoutDetector → LiquidityAnalyzer → PullbackTracker → SetupScorer
         SweepReclaim module (separate, independently switchable)
                                       ▼
                    AI reviewer (optional filter; can only veto / reduce risk)
                                       ▼
                    RiskManager (locks, sizing, instrument rules)
                                       ▼
                    PaperBroker + PositionManager (TP1/2/3, BE, trailing,
                    invalidation, time stop) — driven by a price path
```

The live bot and the backtester call **the same classes**. Only the driver differs.
Because the engine only ever sees *closed* 1m bars and builds higher timeframes from
them, it cannot see a candle before that candle has closed. Daily levels are
reconstructed chronologically by construction.

## 2. Phases → modules

| Phase | Module(s) |
|---|---|
| 1 Market structure | `core/candles.py`, `core/indicators.py`, `engine/market.py`, `engine/swings.py`, `engine/regime.py` |
| 2 Breakout | `engine/breakout.py` |
| 3 Liquidity / fakeouts | `engine/liquidity.py`, `engine/sweep.py` (separate strategy) |
| 4 Pullback | `engine/pullback.py` |
| 5 Setup score | `engine/scoring.py` |
| 6 AI agent | `ai/reviewer.py` (Claude via the Anthropic SDK, structured JSON output; deterministic fail-safe) |
| 7 Execution | `risk/sizing.py`, `execution/paper_broker.py`, `execution/costs.py` |
| 8 Position management | `execution/position.py` |
| 9 Levels | `engine/levels.py` |
| 10 Risk locks | `risk/locks.py` |
| 11 Backtest | `backtest/*` (engine, metrics, walk-forward, sensitivity, Monte Carlo, report) |
| 12 Dashboard | `frontend/` (React + TS + lightweight-charts) |
| 13 24/7 operation | `data/bybit_ws.py`, `data/bybit_rest.py`, `live/feed.py`, `live/bot.py`, `persistence/`, `notify/telegram.py`, `api/server.py` |
| 14 Delivery | Docker, README, `docs/STRATEGY.md`, tests |

## 3. Key modelling decisions

* **Intrabar ambiguity**: each 1m bar is expanded into the conservative path
  `open → adverse extreme → favourable extreme → close`. If a stop and a target sit in
  the same bar, the stop is hit first. A take-profit fills only when price trades
  *through* it by at least one tick.
* **Entries**: the signal comes on the close of the 5m confirmation candle. The order
  fills at the open of the next 1m bar, plus spread and slippage, as a taker. The
  maximum entry extension is checked against the actual fill price.
* **Costs**: taker 0.055% / maker 0.02% (configurable), slippage in bps, half-spread,
  and funding every 8h at 00/08/16 UTC on the open notional (constant rate unless a
  funding history file is supplied).
* **Score ≠ probability**: the backtest reports realised win rate and average R per
  score bucket, in-sample and out-of-sample, so you can see whether higher scores
  actually perform better.
* **AI in backtests is off by default**: an LLM's knowledge of past prices
  contaminates historical evaluation (look-ahead). The documentation says so.
* **Paper only**: there is no private / order-placement API code path. Live order
  execution does not exist in this codebase.
