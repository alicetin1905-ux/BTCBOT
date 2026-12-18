"""Pullback / retest state machine (Phase 4).

WAITING_FOR_PULLBACK --touch--> RETESTING --confirmation close--> CONFIRMED
        |                           |
        +--> INVALIDATED (penetration too deep / close back through the level)
        +--> EXPIRED (no confirmation within max_wait_bars)
        +--> CONTINUED_NO_RETEST (price ran away; never chased)

All transitions happen on closed 5m candles only.
"""
from __future__ import annotations

from ..config import PullbackConfig
from ..core.candles import Candle
from ..models import BreakoutOutcome, Direction, Setup, SetupState

TERMINAL = {SetupState.CONFIRMED, SetupState.INVALIDATED, SetupState.EXPIRED, SetupState.CONTINUED_NO_RETEST}


def _fav(c: Candle, d: Direction) -> float:
    return c.high if d is Direction.LONG else c.low


def _adv(c: Candle, d: Direction) -> float:
    return c.low if d is Direction.LONG else c.high


def optional_confirmations(bar: Candle, prev: Candle | None, d: Direction, ind5: dict, ctx15: dict,
                           ctx1h: dict) -> list[str]:
    s = d.sign
    out = []
    if prev is not None:
        prev_against = (prev.close - prev.open) * s < 0
        if prev_against and s * (bar.close - prev.open) > 0 and s * (bar.open - prev.close) <= 0:
            out.append("ENGULFING")
    if bar.body_ratio >= 0.6 and (bar.close_location() if s > 0 else 1 - bar.close_location()) >= 0.7:
        out.append("STRONG_CANDLE")
    rsi = ind5.get("rsi")
    if rsi is not None and s * (rsi - 50) > 0:
        out.append("RSI_MOMENTUM")
    h, hp = ind5.get("macd_hist"), ind5.get("macd_hist_prev")
    if h is not None and hp is not None and (s * h > 0 or s * (h - hp) > 0):
        out.append("MACD_MOMENTUM")
    vwap = ind5.get("vwap")
    if vwap is not None and s * (bar.close - vwap) > 0:
        out.append("VWAP_ALIGNED")
    rv = ind5.get("rel_volume")
    if rv is not None and rv >= 1.0:
        out.append("VOLUME_EXPANSION")
    c15, e15 = ctx15.get("close"), ctx15.get("ema20")
    e15b = ctx15.get("ema50")
    if c15 is not None and e15 is not None and e15b is not None and s * (c15 - e15) > 0 and s * (e15 - e15b) > 0:
        out.append("HTF_15M_TREND")
    e1a, e1b = ctx1h.get("ema20"), ctx1h.get("ema50")
    if e1a is not None and e1b is not None and s * (e1a - e1b) > 0:
        out.append("HTF_1H_TREND")
    return out


def step(setup: Setup, bar: Candle, prev: Candle | None, cfg: PullbackConfig, ind5: dict, ctx15: dict,
         ctx1h: dict) -> SetupState:
    """Advance one setup by one closed 5m bar. Mutates and returns the new state."""
    if setup.state in TERMINAL:
        return setup.state
    d, s, L, atr = setup.direction, setup.direction.sign, setup.level_price, setup.atr
    setup.bars += 1
    setup.updated_ts = bar.close_ts
    bo = setup.breakout
    ext_before = setup.max_extension

    # 1. level failure checks (adverse side)
    adverse_pen = s * (L - _adv(bar, d))            # how far price went back through the level
    if adverse_pen > cfg.max_penetration_atr * atr:
        return _end(setup, SetupState.INVALIDATED, "PENETRATION_TOO_DEEP", BreakoutOutcome.FAILED)
    if s * (L - bar.close) > cfg.zone_inner_atr * atr:
        return _end(setup, SetupState.INVALIDATED, "CLOSED_BACK_THROUGH_LEVEL", BreakoutOutcome.FAILED)

    setup.max_extension = max(setup.max_extension, s * (_fav(bar, d) - L))

    # 2. touch of the retest zone
    zone_edge = L + s * cfg.zone_outer_atr * atr
    in_zone = s * (_adv(bar, d) - zone_edge) <= 0
    if not setup.touched and in_zone and ext_before >= cfg.min_extension_atr * atr:
        setup.touched = True
        setup.touch_bar = setup.bars
        setup.touch_ts = bar.ts
        setup.pullback_extreme = _adv(bar, d)
        setup.state = SetupState.RETESTING
    elif setup.touched:
        pe = setup.pullback_extreme
        setup.pullback_extreme = _adv(bar, d) if pe is None else (min(pe, bar.low) if s > 0 else max(pe, bar.high))

    if setup.touched:
        setup.pullback_volumes.append(bar.volume)
        # 3. confirmation: candle-close back beyond the level in breakout direction
        closes_beyond = s * (bar.close - L) > 0
        directional = (bar.close - bar.open) * s > 0
        loc = bar.close_location() if s > 0 else 1 - bar.close_location()
        if closes_beyond and directional and loc >= 0.5:
            conf = optional_confirmations(bar, prev, d, ind5, ctx15, ctx1h)
            if len(conf) >= cfg.min_optional_confirmations:
                setup.confirmations = conf
                return _end(setup, SetupState.CONFIRMED, "RETEST_CONFIRMED", BreakoutOutcome.VALID_RETEST)
        if setup.bars - (setup.touch_bar or 0) >= cfg.confirm_window_bars:
            # this touch did not produce a confirmation; allow a fresh touch
            setup.touched = False
            setup.state = SetupState.WAITING_FOR_PULLBACK
            setup.pullback_volumes.clear()
    elif setup.max_extension >= cfg.continuation_cancel_atr * atr:
        return _end(setup, SetupState.CONTINUED_NO_RETEST, "RAN_WITHOUT_RETEST", BreakoutOutcome.CONTINUATION)

    if setup.bars >= cfg.max_wait_bars:
        outcome = BreakoutOutcome.CONTINUATION if setup.max_extension >= 1.0 * atr and not setup.touched \
            else BreakoutOutcome.EXPIRED
        return _end(setup, SetupState.EXPIRED, "RETEST_WINDOW_EXPIRED", outcome)
    return setup.state


def _end(setup: Setup, state: SetupState, reason: str, outcome: BreakoutOutcome) -> SetupState:
    setup.state = state
    setup.end_reason = reason
    setup.breakout.outcome = outcome
    return state
