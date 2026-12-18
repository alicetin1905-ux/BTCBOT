# Strategy specification — Daily Breakout PRO

This file states exactly what the code does. Parameter names refer to `config/strategy.yaml`. All
timestamps are UTC, and a day runs 00:00–24:00 UTC.

## 0. Data flow and timing

* Input: closed 1m candles only. In the live bot these are Bybit `kline.1` messages with `confirm=true`;
  REST back-fill covers gaps.
* `MarketEngine` validates each bar (OHLC consistency, non-negative volume, duplicates, gaps). It aggregates
  5m / 15m / 1h / 4h / 1d / 1w candles on UTC bucket boundaries, with weeks starting Monday 00:00. A bucket
  with missing minutes is flagged `complete=False`.
* Strategy decisions happen **only on 5m closes**. Position management also runs on every 1m bar for
  stop and target checks.
* Levels are **snapshotted before** each 5m bar is added. A breakout bar therefore can never raise the
  current-day high it is breaking.
* Indicators are incremental: EMA 20/50/200, ATR 14 (Wilder), RSI 14, MACD 12/26/9, ADX 14, relative
  volume over 20 bars (current bar vs the SMA of the *previous* 20), and VWAP anchored to the UTC day.
* `atr_ref` is the ATR of `breakout.atr_timeframe` (default **15m**) as of the bar *before* the current 5m
  bar. Every ATR-based threshold uses it.

## 1. Levels (`levels.*`)

| Level | Definition | Priority |
|---|---|---|
| PWH / PWL | previous UTC week's high / low | 5 |
| PDH / PDL | previous UTC day's high / low | 4 |
| CDH / CDL | developing current-day high / low | 3 |
| SESH / SESL | previous session's high / low (Asia 00–08, London 08–13, New York 13–21, Late 21–24) | 2 |
| SWH / SWL | unswept fractal swings (3 bars left, 3 right) on 15m / 1h / 4h | 1 |
| EQH / EQL | equal highs / lows: ≥2 unswept 5m/15m swings within 0.1 ATR | 2 |

Only `levels.tradable` (PDH/PDL/PWH/PWL/CDH/CDL) can trigger breakouts. The others serve as opposing
levels, liquidity context and targets. A developing CDH/CDL qualifies only once it is at least 12 bars old
and the day is at least 120 minutes old. At most `max_breakouts_per_level_per_day` (2) accepted breakouts
are allowed per level and direction.

## 2. Breakout detection (`breakout.*`)

A **LONG** breakout of a high level `L` on a closed 5m bar requires:

* `close > L + 0.10·ATR` and `prev_close ≤ L + 0.10·ATR`, i.e. a fresh crossing.

If several levels are crossed at once, the highest-priority one is the reference level.

Reject reasons (any one rejects the breakout; all are logged):

| Code | Condition |
|---|---|
| WRONG_CANDLE_DIRECTION | the candle closes against the breakout |
| WEAK_BODY | body / range < 0.50 |
| WEAK_CLOSE | directional close location < 0.60 |
| LOW_VOLUME | relative volume < 1.20, unless the momentum substitute applies: range ≥ 1 ATR, MACD histogram on the breakout side and rising, and relative volume ≥ 0.9 |
| OVEREXTENDED | close more than 1.5 ATR beyond the level (chasing) |
| EXTENDED_FROM_EMA20 | close more than 3 ATR from the 5m EMA20 |
| INTO_OPPOSING_LEVEL | the next level of the same kind is less than 1 ATR away |
| ABNORMAL_SPREAD | spread > 5 bps (live only) |
| DATA_GAP | incomplete bar, or any gap in the last 120 minutes |
| NO_15M_CONFIRMATION | optional; off by default |
| LEVEL_DAILY_CAP, INDICATORS_NOT_READY | as named |

SHORT breakouts mirror this logic.

Each breakout gets a 0–100 **quality** score: body 25%, close 20%, margin beyond the buffer 15%, relative
volume 25%, level priority 15%.

**Liquidity context** (`engine/liquidity.py`) gives a fakeout risk from 0 to 1 and a 0–10 score. Inputs:

* the rejection wick;
* a volume spike;
* failed breakouts of the same level today;
* an opposite-side sweep shortly before;
* equal highs/lows ahead;
* order-book imbalance and liquidation bias (live only).

These inputs are context and score points, not hard filters.

## 3. Pullback / retest state machine (`pullback.*`)

Accepted breakouts become setups in `WAITING_FOR_PULLBACK`. On each closed 5m bar the setup is checked in
this order:

1. **Invalidation:**
   * the bar trades more than 0.50 ATR back through the level → `PENETRATION_TOO_DEEP`;
   * the bar closes more than 0.15 ATR back through it → `CLOSED_BACK_THROUGH_LEVEL`.
2. **Touch:**
   * The bar must reach the retest zone `[L − 0.15 ATR, L + 0.35 ATR]`.
   * Price must first have extended at least 0.25 ATR beyond the level. The state becomes `RETESTING` and
     the pullback extreme is tracked.
3. **Confirmation**, after a touch, needs all three of:
   * a close beyond `L`;
   * a candle in the breakout direction;
   * a directional close location of at least 0.5.

   It also needs **at least 2** of the optional confirmations:

   * ENGULFING
   * STRONG_CANDLE (body ≥ 0.6 and close location ≥ 0.7)
   * RSI_MOMENTUM (RSI on the breakout side of 50)
   * MACD_MOMENTUM
   * VWAP_ALIGNED
   * VOLUME_EXPANSION
   * HTF_15M_TREND
   * HTF_1H_TREND

   If the touch produces no confirmation within 3 bars, the setup waits for a fresh touch.
4. **No chasing:**
   * an extension of 3 ATR without a retest → `CONTINUED_NO_RETEST`;
   * no confirmation within 12 bars → `EXPIRED`.

## 4. Signal and setup score (`stops.*`, `score.*`)

On `CONFIRMED`:

* Entry reference = the confirmation close.
* Stop = the pullback extreme beyond the level, plus 0.10 ATR. It is widened, never tightened, to at least
  `max(0.30 ATR, min_stop_pct·price)`.
* Rejections:
  * `STOP_TOO_WIDE` if the stop distance exceeds 2 ATR;
  * `ENTRY_TOO_FAR_FROM_LEVEL` if the entry is more than 1 ATR from the level.
* Targets are at 1R, 2R and 3R. `room_r` is the distance to the next opposing level, in R.

Score components (sum 0–100):

| Component | Max | Basis |
|---|---|---|
| breakout | 20 | breakout quality / 5 |
| volume | 15 | breakout relative volume plus a quiet pullback (lower volume than the breakout) |
| pullback | 20 | penetration depth, bars to touch, confirmation candle, number of confirmations |
| structure | 15 | 15m / 1h EMA alignment, 1h swing structure, 4h EMA50/200 alignment |
| momentum | 10 | RSI in a healthy band, MACD histogram sign and slope |
| liquidity | 10 | liquidity-context score |
| rr | 10 | room to the next opposing level in R |

Grades:

| Score | Grade | Trades? |
|---|---|---|
| below 65 | REJECT | no |
| 65–74 | MONITOR | no (logged only) |
| 75–84 | ELIGIBLE | yes |
| 85 and above | HIGH_QUALITY | yes |

**The score ranks setup quality. It is not a win probability.** The report's score-calibration table shows
how each bucket actually performed.

A separate **sweep-reclaim** module detects wicks through a level that close back inside. It is detected and
logged, but `sweep.trade_enabled: false` by default.

## 5. Risk screen and sizing (`risk.*`, `costs.*`, `instrument.*`)

A signal is entered only if all of these hold:

* trading is enabled and the data is OK;
* the grade is eligible;
* there is no risk lock;
* it is not a duplicate signal;
* fewer than 2 positions are open;
* fewer than 3 entries have been made today;
* there is no opposite-direction position;
* sizing succeeds;
* **net reward-to-risk after costs is at least 1.0**.

Sizing:

* `qty = floor_to_step(equity × 0.5% × ai_multiplier / |entry − stop|)`.
* Leverage (3x) only sets the margin. If the margin exceeds free margin, qty is reduced.
* Minimum qty and minimum notional are enforced.
* Stops are rounded away from the entry and targets toward it.
* TP quantities are split 50/30/20, respecting the minimum qty.

Entry happens at the next 1m bar's open (backtest) or the fresh ticker price (live). If the fill has moved
more than 0.5 ATR past the reference, is more than 1 ATR from the level, or is through the stop, the trade
is skipped. Targets are then recomputed from the actual fill.

## 6. Position management

* Every 1m bar is modelled as open → adverse extreme → favourable extreme → close, so the **stop is checked
  first**.
* TPs are limit fills that require a trade-through of at least 1 tick.
* Stop fills include 2 bp slippage and half-spread, or fill at the open when price gaps through the stop.
* After TP1, the stop moves to break-even plus fees paid plus the estimated exit cost. Trailing starts:
  1.5 × ATR from the best price (mode `atr`) or behind the last 5m swing (mode `swing`). Stops only ever
  tighten.
* Before TP1, a 5m close more than 0.25 ATR back through the breakout level exits the position
  (`LEVEL_INVALIDATED`).
* Time stop after 720 minutes. Funding is charged at 00/08/16 UTC on open notional.

## 7. Risk locks

| Lock | Trigger | Released |
|---|---|---|
| DAILY_LOSS | equity ≤ day start − 2% (mark-to-market) | next UTC day |
| WEEKLY_LOSS | equity ≤ week start − 5% | next UTC Monday |
| CONSECUTIVE_LOSSES | 2 losses in a row (loss = R < −0.1) | next UTC day |
| MAX_DRAWDOWN | 10% from peak equity; positions flattened | **manual** (`POST /api/risk/unlock/MAX_DRAWDOWN`) |
| DATA_FAILURE | WebSocket down > 10 s, ticker stale, or candles late | when data recovers |

Locks block new entries only. Open positions keep their stops (except MAX_DRAWDOWN, which flattens them).
Martingale, grid, averaging down and revenge trading have no code path.

## 8. AI quality filter

* Input: the signal and the engine-computed context, i.e. levels, indicators, regime, liquidity, score
  breakdown and data-quality flags. The prompt forbids inventing data, and `data_issues` in the response
  force reduced risk.
* Output: `APPROVE | REJECT | REDUCE_RISK` with `risk_multiplier ∈ [0, 1]`, validated strictly.
* The multiplier can only **reduce** position size; values below 0.25 become a rejection.
* Applied after the AI responds, in code: every lock, limit, the stop, sizing, data checks and the
  net-R:R floor.
* Failure handling follows `ai.failsafe`. The AI layer is disabled in backtests.
