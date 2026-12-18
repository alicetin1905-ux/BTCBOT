# Daily Breakout PRO — Backtest Report

Generated 2026-12-18T12:43:38.098009+00:00. Data: Bybit public archive (public.bybit.com), BTCUSDT linear perpetual, 1m klines (UTC).

> **No profitability claim is made by this report.** Results are what the rules produced on historical data under the stated cost assumptions. Past results do not predict future results.

## Summary

| Period | Trades | Net PnL (USDT) | Return | PF | Win rate | Avg R | Expectancy $ | Max DD | Sharpe | Sortino | Max consec. losses |
|---|---|---|---|---|---|---|---|---|---|---|---|
| In-sample 2022-01-01 → 2024-01-01 | 34 | -45.98 | -4.60% | 0.59 | 47.1% | -0.279 | -1.352 | 5.74% | -0.97 | -1.18 | 4 |
| Out-of-sample 2024-01-01 → 2026-12-18 | 51 | -88.23 | -8.82% | 0.45 | 47.1% | -0.376 | -1.730 | 9.95% | -1.42 | -1.58 | 4 |
| Full 2022-01-01 → 2026-12-18 | 61 | -101.43 | -10.14% | 0.49 | 45.9% | -0.356 | -1.663 | 10.14% | -1.10 | -1.29 | 7 |
| Walk-forward (stitched OOS) | 48 | -99.12 | -9.54% | 0.43 | 43.8% | -0.431 | -2.065 | 9.88% | -1.32 | -1.49 | 7 |

Initial equity 1000 USDT, 0.5% risk per trade, 3x leverage.

## In Sample detail

- Gross PnL before fees/funding: -10.55 USDT; fees 35.52; funding -0.09. Average gross R -0.062 vs net R -0.279 (**cost impact 0.217 R per trade**).
- Avg win 0.855 R, avg loss -1.287 R, avg holding 21 min, MFE 1.17 R, MAE -0.80 R.
- Exit reasons: {'STOP_LOSS': 18, 'TRAILING_STOP': 12, 'TP3': 4}

**Long vs short**

| Group | Trades | Win rate | Avg R | Total R | PF |
|---|---|---|---|---|---|
| LONG | 12 | 58.3% | 0.066 | 0.80 | 1.11 |
| SHORT | 22 | 40.9% | -0.467 | -10.27 | 0.37 |

**By trend regime**

| Group | Trades | Win rate | Avg R | Total R | PF |
|---|---|---|---|---|---|
| RANGE | 2 | 100.0% | 0.667 | 1.33 | – |
| TRANSITION | 8 | 37.5% | -0.517 | -4.13 | 0.33 |
| TREND_DOWN | 17 | 41.2% | -0.481 | -8.17 | 0.37 |
| TREND_UP | 7 | 57.1% | 0.214 | 1.49 | 1.36 |

**By volatility regime**

| Group | Trades | Win rate | Avg R | Total R | PF |
|---|---|---|---|---|---|
| HIGH_VOL | 15 | 53.3% | -0.194 | -2.91 | 0.66 |
| NORMAL | 19 | 42.1% | -0.345 | -6.56 | 0.55 |

**Score calibration (score is NOT a probability)**

| Group | Trades | Win rate | Avg R | Total R | PF |
|---|---|---|---|---|---|
| 75-80 | 16 | 50.0% | -0.177 | -2.83 | 0.72 |
| 80-85 | 15 | 40.0% | -0.413 | -6.20 | 0.46 |
| 85-90 | 3 | 66.7% | -0.149 | -0.45 | 0.65 |

**Monthly**

| Month | Trades | Net PnL | R |
|---|---|---|---|
| 2022-01 | 1 | -6.48 | -1.32 |
| 2022-02 | 3 | -10.80 | -2.20 |
| 2022-03 | 2 | -4.67 | -0.97 |
| 2022-04 | 2 | 4.08 | 0.85 |
| 2022-05 | 4 | -2.97 | -0.61 |
| 2022-06 | 4 | -14.89 | -3.14 |
| 2022-07 | 2 | 13.42 | 2.80 |
| 2022-08 | 1 | -6.60 | -1.35 |
| 2022-09 | 2 | 6.58 | 1.36 |
| 2022-11 | 4 | -9.90 | -2.06 |
| 2023-03 | 2 | -4.70 | -0.97 |
| 2023-05 | 2 | -12.56 | -2.64 |
| 2023-07 | 1 | -6.45 | -1.38 |
| 2023-10 | 2 | 9.09 | 1.95 |
| 2023-11 | 1 | -6.14 | -1.30 |
| 2023-12 | 1 | 7.02 | 1.52 |

## Out Of Sample detail

- Gross PnL before fees/funding: -32.81 USDT; fees 55.42; funding 0.00. Average gross R -0.143 vs net R -0.376 (**cost impact 0.232 R per trade**).
- Avg win 0.650 R, avg loss -1.287 R, avg holding 25 min, MFE 1.06 R, MAE -0.78 R.
- Exit reasons: {'STOP_LOSS': 26, 'TRAILING_STOP': 21, 'TP3': 3, 'RISK_EMERGENCY_MAX_DRAWDOWN': 1}

> The 10% max-drawdown lock tripped (peak drawdown on 2026-06-04). Positions were flattened and, per the risk rules, the lock requires a manual unlock, so **no further trades were taken in this run**. That is why this period can show fewer trades than its sub-periods combined.

**Long vs short**

| Group | Trades | Win rate | Avg R | Total R | PF |
|---|---|---|---|---|---|
| LONG | 19 | 47.4% | -0.352 | -6.70 | 0.49 |
| SHORT | 32 | 46.9% | -0.389 | -12.46 | 0.43 |

**By trend regime**

| Group | Trades | Win rate | Avg R | Total R | PF |
|---|---|---|---|---|---|
| RANGE | 10 | 10.0% | -1.153 | -11.53 | 0.03 |
| TRANSITION | 10 | 50.0% | -0.403 | -4.03 | 0.39 |
| TREND_DOWN | 20 | 55.0% | -0.204 | -4.08 | 0.64 |
| TREND_UP | 11 | 63.6% | 0.045 | 0.49 | 1.12 |

**By volatility regime**

| Group | Trades | Win rate | Avg R | Total R | PF |
|---|---|---|---|---|---|
| HIGH_VOL | 27 | 55.6% | -0.163 | -4.41 | 0.71 |
| NORMAL | 24 | 37.5% | -0.614 | -14.74 | 0.26 |

**Score calibration (score is NOT a probability)**

| Group | Trades | Win rate | Avg R | Total R | PF |
|---|---|---|---|---|---|
| 75-80 | 22 | 36.4% | -0.610 | -13.42 | 0.28 |
| 80-85 | 18 | 44.4% | -0.501 | -9.02 | 0.31 |
| 85-90 | 9 | 66.7% | 0.222 | 2.00 | 1.64 |
| 90+ | 2 | 100.0% | 0.640 | 1.28 | – |

**Monthly**

| Month | Trades | Net PnL | R |
|---|---|---|---|
| 2024-01 | 3 | 0.12 | 0.03 |
| 2024-02 | 2 | 9.95 | 2.05 |
| 2024-03 | 8 | -8.34 | -1.78 |
| 2024-04 | 3 | -2.62 | -0.55 |
| 2024-05 | 1 | -6.71 | -1.40 |
| 2024-08 | 2 | -4.34 | -0.89 |
| 2024-09 | 1 | 4.22 | 0.87 |
| 2024-10 | 1 | -5.91 | -1.26 |
| 2024-11 | 2 | -5.02 | -1.03 |
| 2024-12 | 2 | -12.75 | -2.69 |
| 2025-02 | 2 | -0.77 | -0.14 |
| 2025-03 | 4 | -15.81 | -3.32 |
| 2025-04 | 1 | -5.76 | -1.29 |
| 2025-05 | 2 | 10.75 | 2.38 |
| 2025-08 | 1 | -6.14 | -1.36 |
| 2025-10 | 1 | -6.01 | -1.35 |
| 2025-11 | 5 | -16.29 | -3.65 |
| 2025-12 | 1 | 1.85 | 0.42 |
| 2026-02 | 6 | -4.26 | -0.93 |
| 2026-03 | 1 | -5.84 | -1.31 |
| 2026-04 | 1 | -5.58 | -1.29 |
| 2026-06 | 1 | -2.96 | -0.68 |

## Full detail

- Gross PnL before fees/funding: -36.03 USDT; fees 65.64; funding -0.24. Average gross R -0.128 vs net R -0.356 (**cost impact 0.228 R per trade**).
- Avg win 0.749 R, avg loss -1.294 R, avg holding 21 min, MFE 1.10 R, MAE -0.77 R.
- Exit reasons: {'STOP_LOSS': 32, 'TRAILING_STOP': 23, 'TP3': 5, 'RISK_EMERGENCY_MAX_DRAWDOWN': 1}

> The 10% max-drawdown lock tripped (peak drawdown on 2025-02-05). Positions were flattened and, per the risk rules, the lock requires a manual unlock, so **no further trades were taken in this run**. That is why this period can show fewer trades than its sub-periods combined.

**Long vs short**

| Group | Trades | Win rate | Avg R | Total R | PF |
|---|---|---|---|---|---|
| LONG | 27 | 44.4% | -0.329 | -8.87 | 0.57 |
| SHORT | 34 | 47.1% | -0.378 | -12.85 | 0.42 |

**By trend regime**

| Group | Trades | Win rate | Avg R | Total R | PF |
|---|---|---|---|---|---|
| RANGE | 10 | 20.0% | -0.891 | -8.91 | 0.14 |
| TRANSITION | 11 | 45.5% | -0.423 | -4.65 | 0.38 |
| TREND_DOWN | 26 | 50.0% | -0.353 | -9.19 | 0.45 |
| TREND_UP | 14 | 57.1% | 0.074 | 1.03 | 1.14 |

**By volatility regime**

| Group | Trades | Win rate | Avg R | Total R | PF |
|---|---|---|---|---|---|
| HIGH_VOL | 26 | 57.7% | -0.135 | -3.50 | 0.74 |
| NORMAL | 35 | 37.1% | -0.521 | -18.22 | 0.37 |

**Score calibration (score is NOT a probability)**

| Group | Trades | Win rate | Avg R | Total R | PF |
|---|---|---|---|---|---|
| 75-80 | 30 | 40.0% | -0.428 | -12.84 | 0.45 |
| 80-85 | 21 | 42.9% | -0.419 | -8.79 | 0.43 |
| 85-90 | 7 | 71.4% | -0.010 | -0.07 | 0.98 |
| 90+ | 3 | 66.7% | -0.008 | -0.02 | 0.95 |

**Monthly**

| Month | Trades | Net PnL | R |
|---|---|---|---|
| 2022-01 | 1 | -6.48 | -1.32 |
| 2022-02 | 3 | -10.80 | -2.20 |
| 2022-03 | 2 | -4.67 | -0.97 |
| 2022-04 | 2 | 4.08 | 0.85 |
| 2022-05 | 4 | -2.97 | -0.61 |
| 2022-06 | 4 | -14.89 | -3.14 |
| 2022-07 | 2 | 13.42 | 2.80 |
| 2022-08 | 1 | -6.60 | -1.35 |
| 2022-09 | 2 | 6.58 | 1.36 |
| 2022-11 | 4 | -9.90 | -2.06 |
| 2023-03 | 2 | -4.70 | -0.97 |
| 2023-05 | 2 | -12.56 | -2.64 |
| 2023-07 | 1 | -6.45 | -1.38 |
| 2023-10 | 2 | 9.09 | 1.95 |
| 2023-11 | 1 | -6.14 | -1.30 |
| 2023-12 | 1 | 7.02 | 1.52 |
| 2024-01 | 3 | 0.10 | 0.05 |
| 2024-02 | 2 | 9.68 | 2.10 |
| 2024-03 | 6 | -3.56 | -0.75 |
| 2024-04 | 4 | -8.95 | -1.94 |
| 2024-05 | 1 | -6.63 | -1.42 |
| 2024-07 | 1 | -6.54 | -1.41 |
| 2024-08 | 2 | -4.39 | -0.93 |
| 2024-09 | 1 | 4.07 | 0.91 |
| 2024-10 | 1 | -5.51 | -1.26 |
| 2024-11 | 1 | -6.40 | -1.40 |
| 2024-12 | 2 | -11.73 | -2.69 |
| 2025-01 | 2 | -12.57 | -2.84 |
| 2025-02 | 1 | -3.01 | -0.67 |

## Walk-forward validation

Train 12 months → test 6 months, rolling. Parameters are chosen on each training window only (objective: total R − 10×maxDD, ≥8 trades) from the pre-registered grid `{'score.min_score_to_trade': [75, 80], 'stops.trailing_mode': ['atr', 'none'], 'pullback.min_optional_confirmations': [2, 3]}`.

| Train | Test | Chosen | Train trades / R | Test trades / R / PF |
|---|---|---|---|---|
| 2022-01-01→2023-01-01 | 2023-01-01→2023-07-01 | `{'score.min_score_to_trade': 80, 'stops.trailing_mode': 'atr', 'pullback.min_optional_confirmations': 2}` | 12 / -4.87 | 3 / -2.35 / 0.15 |
| 2022-07-01→2023-07-01 | 2023-07-01→2024-01-01 | `{'score.min_score_to_trade': 80, 'stops.trailing_mode': 'atr', 'pullback.min_optional_confirmations': 2}` | 9 / -3.22 | 3 / 0.59 / 1.44 |
| 2023-01-01→2024-01-01 | 2024-01-01→2024-07-01 | `{'score.min_score_to_trade': 75, 'stops.trailing_mode': 'atr', 'pullback.min_optional_confirmations': 2}` | 9 / -2.74 | 17 / -1.65 / 0.80 |
| 2023-07-01→2024-07-01 | 2024-07-01→2025-01-01 | `{'score.min_score_to_trade': 80, 'stops.trailing_mode': 'atr', 'pullback.min_optional_confirmations': 2}` | 15 / -0.81 | 2 / -0.50 / 0.65 |
| 2024-01-01→2025-01-01 | 2025-01-01→2025-07-01 | `{'score.min_score_to_trade': 80, 'stops.trailing_mode': 'atr', 'pullback.min_optional_confirmations': 2}` | 13 / -2.30 | 5 / -1.15 / 0.69 |
| 2024-07-01→2025-07-01 | 2025-07-01→2026-01-01 | `{'score.min_score_to_trade': 75, 'stops.trailing_mode': 'atr', 'pullback.min_optional_confirmations': 2}` | 16 / -7.76 | 10 / -6.85 / 0.26 |
| 2025-01-01→2026-01-01 | 2026-01-01→2026-07-01 | `{'score.min_score_to_trade': 80, 'stops.trailing_mode': 'atr', 'pullback.min_optional_confirmations': 2}` | 9 / -1.70 | 6 / -6.14 / 0.07 |
| 2025-07-01→2026-07-01 | 2026-07-01→2026-12-18 | `{'score.min_score_to_trade': 80, 'stops.trailing_mode': 'atr', 'pullback.min_optional_confirmations': 2}` | 10 / -6.66 | 2 / -2.62 / 0.00 |

## Parameter sensitivity (in-sample only, one parameter at a time)

| Override | Trades | Total R | Avg R | Win rate | PF | Max DD |
|---|---|---|---|---|---|---|
| `defaults` | 34 | -9.47 | -0.279 | 47.1% | 0.59 | 5.74% |
| `{'breakout.buffer_atr': 0.05}` | 34 | -11.11 | -0.327 | 44.1% | 0.54 | 6.50% |
| `{'breakout.buffer_atr': 0.2}` | 36 | -11.28 | -0.313 | 47.2% | 0.54 | 6.62% |
| `{'breakout.min_body_ratio': 0.4}` | 35 | -10.62 | -0.303 | 45.7% | 0.56 | 6.31% |
| `{'breakout.min_body_ratio': 0.6}` | 33 | -12.23 | -0.370 | 42.4% | 0.50 | 7.01% |
| `{'breakout.min_rel_volume': 1.0}` | 34 | -9.47 | -0.279 | 47.1% | 0.59 | 5.74% |
| `{'breakout.min_rel_volume': 1.5}` | 31 | -8.02 | -0.259 | 48.4% | 0.61 | 5.08% |
| `{'pullback.max_wait_bars': 8}` | 33 | -8.13 | -0.246 | 48.5% | 0.62 | 5.13% |
| `{'pullback.max_wait_bars': 18}` | 35 | -10.77 | -0.308 | 45.7% | 0.55 | 6.37% |
| `{'pullback.zone_outer_atr': 0.25}` | 32 | -6.19 | -0.193 | 50.0% | 0.69 | 5.00% |
| `{'pullback.zone_outer_atr': 0.5}` | 33 | -8.54 | -0.259 | 48.5% | 0.60 | 5.66% |
| `{'stops.sl_buffer_atr': 0.05}` | 28 | -2.67 | -0.095 | 53.6% | 0.83 | 2.63% |
| `{'stops.sl_buffer_atr': 0.25}` | 42 | -5.60 | -0.133 | 52.4% | 0.77 | 4.86% |
| `{'score.min_score_to_trade': 70}` | 34 | -9.47 | -0.279 | 47.1% | 0.59 | 5.74% |
| `{'score.min_score_to_trade': 80}` | 18 | -6.65 | -0.370 | 44.4% | 0.48 | 4.31% |
| `{'stops.trailing_mode': 'none'}` | 34 | -9.73 | -0.286 | 47.1% | 0.58 | 5.85% |
| `{'stops.trailing_mode': 'swing'}` | 34 | -9.73 | -0.286 | 47.1% | 0.58 | 5.85% |
| `{'breakout.atr_timeframe': '5m'}` | 6 | -1.83 | -0.306 | 33.3% | 0.62 | 1.97% |

Sensitivity rows are diagnostics, not a search for a better parameter set: no value was changed because of them. Identical rows mean the parameter never changed a decision in this sample (e.g. swing trailing: with ~20-minute holding times a confirmed 5m swing rarely sits above the break-even stop, so it behaves like no trailing).

## Monte Carlo — out-of-sample trades

10000 simulations of 51 trades at 0.50% risk. Shuffle re-orders the same trades, so its final equity is fixed and only the drawdown path varies; bootstrap resamples trades with replacement.

| Mode | Final equity p5 / p50 / p95 | Max DD p50 / p95 / p99 | P(loss) | P(DD ≥ limit) |
|---|---|---|---|---|
| shuffle | 908 / 908 / 908 | 9.8% / 11.2% / 11.8% | 100.0% | 39.4% |
| bootstrap | 856 / 908 / 964 | 10.0% / 14.8% / 16.6% | 99.7% | 50.2% |

## Monte Carlo — walk-forward OOS trades

10000 simulations of 48 trades at 0.50% risk. Shuffle re-orders the same trades, so its final equity is fixed and only the drawdown path varies; bootstrap resamples trades with replacement.

| Mode | Final equity p5 / p50 / p95 | Max DD p50 / p95 / p99 | P(loss) | P(DD ≥ limit) |
|---|---|---|---|---|
| shuffle | 901 / 901 / 901 | 10.5% / 11.8% / 12.6% | 100.0% | 82.4% |
| bootstrap | 850 / 900 / 958 | 10.7% / 15.5% / 17.3% | 99.7% | 58.8% |

## Monte Carlo — full-period trades

10000 simulations of 61 trades at 0.50% risk. Shuffle re-orders the same trades, so its final equity is fixed and only the drawdown path varies; bootstrap resamples trades with replacement.

| Mode | Final equity p5 / p50 / p95 | Max DD p50 / p95 / p99 | P(loss) | P(DD ≥ limit) |
|---|---|---|---|---|
| shuffle | 896 / 896 / 896 | 11.2% / 12.7% / 13.5% | 100.0% | 100.0% |
| bootstrap | 838 / 896 / 961 | 11.3% / 16.7% / 18.8% | 99.7% | 65.3% |

## Assumptions

- **intrabar**: 1m bars expanded open->adverse->favourable->close (stop before target when ambiguous)
- **tp_fill**: limit at target; requires trade-through by >= 1 tick
- **entry**: market at open of the 1m bar after the 5m confirmation close, + slippage + half-spread
- **fees**: {'taker': 0.00055, 'maker': 0.0002}
- **slippage_bps**: {'market': 1.0, 'stop': 2.0}
- **half_spread_bps**: 0.1
- **funding**: constant 0.0001 per 8h (no historical funding series supplied)
- **ai_layer**: disabled in backtests (an LLM's knowledge of historical prices would leak future data)
