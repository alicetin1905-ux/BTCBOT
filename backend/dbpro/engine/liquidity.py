"""Liquidity context and fakeout-risk assessment (Phase 3).

Produces a LiquidityContext for a breakout using only information available at
the breakout candle's close. Order-book imbalance and liquidation data are used
when present (live), and are simply absent in backtests.
"""
from __future__ import annotations

from ..core.candles import MINUTE, Candle
from ..models import BreakoutOutcome, Direction, Level, LiquidityContext


def _fav_wick(c: Candle, d: Direction) -> float:
    """Wick against the breakout direction at the breakout extreme (upper wick for longs)."""
    return c.upper_wick() if d is Direction.LONG else c.lower_wick()


def analyze(direction: Direction, level: Level, bar: Candle, market, recent_events: list,
            rel_volume: float | None) -> LiquidityContext:
    atr = market.atr_ref or bar.range or 1.0
    ctx = LiquidityContext()
    risk = 0.0
    s = direction.sign

    # 1. rejection wick at the breakout extreme
    body = max(bar.body, 1e-9)
    ctx.wick_ratio = _fav_wick(bar, direction) / body
    if ctx.wick_ratio > 1.0:
        risk += 0.25
        ctx.notes.append("long rejection wick on breakout candle")
    elif ctx.wick_ratio > 0.5:
        risk += 0.10

    # 2. volume spike -> possible climax / stop run
    if rel_volume is not None and rel_volume >= 3.0:
        ctx.volume_spike = True
        if ctx.wick_ratio > 0.5:
            risk += 0.15
            ctx.notes.append("volume spike with wick: possible stop-run climax")

    # 3. failed breakouts of the same level earlier today
    day_start = bar.ts - (bar.ts % (1440 * MINUTE))
    failed = [e for e in recent_events
              if e.ts >= day_start and e.level.name == level.name and e.direction is direction
              and e.outcome is BreakoutOutcome.FAILED]
    ctx.failed_breakouts_today = len(failed)
    if failed:
        risk += 0.15 * min(len(failed), 2)
        ctx.notes.append(f"{len(failed)} failed breakout(s) of {level.name} today")

    # 4. opposite-side liquidity swept recently (stop hunt before the real move) -> supportive
    lookback = list(market.series["5m"].bars)[-25:-1]
    opp_kind = "low" if direction is Direction.LONG else "high"
    opp_levels = [lv for lv in market.level_snapshot.values() if lv.kind == opp_kind]
    opp_levels += [lv for lv in market.equal_levels() if lv.kind == opp_kind]
    for b in lookback:
        for lv in opp_levels:
            if direction is Direction.LONG and b.low < lv.price < b.close:
                ctx.prior_opposite_sweep = True
            if direction is Direction.SHORT and b.high > lv.price > b.close:
                ctx.prior_opposite_sweep = True
    if ctx.prior_opposite_sweep:
        risk -= 0.10
        ctx.notes.append("opposite-side liquidity swept before breakout")

    # 5. equal highs/lows ahead act as magnets (targets)
    for lv in market.equal_levels():
        dist = s * (lv.price - bar.close)
        if lv.kind == level.kind and 0 < dist <= 4 * atr:
            ctx.equal_levels_beyond.append(lv.price)
    if ctx.equal_levels_beyond:
        risk -= 0.05
        ctx.notes.append("resting equal-level liquidity ahead")

    # 6. live microstructure
    m = market.micro
    if m.ob_imbalance is not None:
        ctx.orderbook_imbalance = m.ob_imbalance
        aligned = s * m.ob_imbalance
        if aligned < -0.3:
            risk += 0.10
            ctx.notes.append("order book leaning against breakout")
        elif aligned > 0.3:
            risk -= 0.05
    lb = m.liquidation_bias(bar.close_ts)
    if lb is not None:
        ctx.liquidation_bias = lb
        if s * lb > 0.6:
            ctx.notes.append("breakout driven by forced liquidations (may exhaust)")
            risk += 0.05

    ctx.fakeout_risk = max(0.0, min(1.0, 0.2 + risk))
    score = 10.0 * (1.0 - ctx.fakeout_risk)
    if ctx.prior_opposite_sweep:
        score += 1.0
    if ctx.equal_levels_beyond:
        score += 1.0
    ctx.score = max(0.0, min(10.0, score))
    return ctx
