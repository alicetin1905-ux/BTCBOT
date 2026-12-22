"""Breakout detection and breakout quality (Phase 2 + level classification from Phase 9).

Evaluated on every closed 5m candle against the levels as they stood *before*
that candle. Every crossing is recorded as a BreakoutEvent, accepted or not,
with explicit rejection reasons.
"""
from __future__ import annotations

from ..config import StrategyConfig
from ..core.candles import TF_MS, Candle
from ..models import BreakoutEvent, Direction, Level, stable_id
from . import liquidity

HIGH_LEVELS = {"CDH", "PDH", "PWH"}
LOW_LEVELS = {"CDL", "PDL", "PWL"}


def _clip(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def classify(level: Level, direction: Direction, close: float, atr: float, opposing: list[Level]) -> list[str]:
    tags = []
    if level.name in ("SWH", "SWL", "SESH", "SESL", "EQH", "EQL"):
        tags.append("MINOR_INTRADAY_LEVEL")
    elif level.name in ("CDH", "CDL"):
        tags.append("MAJOR_DAILY_LEVEL")
    elif level.name in ("PDH", "PDL"):
        tags.append("PREVIOUS_DAY_RANGE")
    elif level.name in ("PWH", "PWL"):
        tags.append("WEEKLY_LEVEL")
    s = direction.sign
    for lv in opposing:
        if lv.priority >= 3 and 0 < s * (lv.price - close) <= 1.5 * atr:
            tags.append(f"INTO_HTF_{'RESISTANCE' if s > 0 else 'SUPPORT'}:{lv.name}")
            break
    return tags


def quality_score(body_ratio: float, close_loc: float, margin_atr: float, rel_vol: float | None,
                  priority: int) -> float:
    """Deterministic 0..100 breakout-candle quality."""
    q_body = _clip((body_ratio - 0.4) / 0.5)                 # 0.4 -> 0, 0.9 -> 1
    q_close = _clip((close_loc - 0.5) / 0.45)                # 0.5 -> 0, 0.95 -> 1
    # margin beyond the buffer: best between ~0.15 and ~0.8 ATR, worse when tiny or chasing
    if margin_atr <= 0.8:
        q_margin = _clip(margin_atr / 0.15) if margin_atr < 0.15 else 1.0
    else:
        q_margin = _clip(1.0 - (margin_atr - 0.8) / 0.7)
    q_vol = 0.0 if rel_vol is None else _clip((rel_vol - 0.9) / 1.4)   # 0.9 -> 0, 2.3 -> 1
    q_prio = _clip(priority / 5)
    return round(100 * (0.25 * q_body + 0.20 * q_close + 0.15 * q_margin + 0.25 * q_vol + 0.15 * q_prio), 2)


class BreakoutDetector:
    def __init__(self, cfg: StrategyConfig):
        self.cfg = cfg
        self.counts: dict[tuple[int, str, str], int] = {}   # (day, level, dir) -> accepted breakouts

    def evaluate(self, bar: Candle, market, recent_events: list) -> list[BreakoutEvent]:
        cfg, bc = self.cfg, self.cfg.breakout
        snap = market.level_snapshot
        atr = market.atr_ref
        series = market.series["5m"]
        if atr is None or len(series.bars) < 2:
            return []
        prev = series.bars[-2]
        ind = series.last_ind
        day_start = bar.ts - (bar.ts % TF_MS["1d"])
        buffer = bc.buffer_atr * atr

        crossed: dict[Direction, list[Level]] = {Direction.LONG: [], Direction.SHORT: []}
        for name in cfg.levels.tradable:
            lv = snap.get(name)
            if lv is None:
                continue
            if name in ("CDH", "CDL"):
                age_bars = (bar.ts - lv.set_ts) // TF_MS["5m"]
                minutes_in = (bar.ts - day_start) // TF_MS["1m"]
                if age_bars < cfg.levels.developing_min_age_bars or minutes_in < cfg.levels.developing_min_minutes_into_day:
                    continue
            if name in HIGH_LEVELS and bar.close > lv.price + buffer and prev.close <= lv.price + buffer:
                crossed[Direction.LONG].append(lv)
            elif name in LOW_LEVELS and bar.close < lv.price - buffer and prev.close >= lv.price - buffer:
                crossed[Direction.SHORT].append(lv)

        events: list[BreakoutEvent] = []
        all_lv = market.all_levels()
        for d, lvls in crossed.items():
            if not lvls:
                continue
            s = d.sign
            # reference level: highest priority; ties -> outermost (the last one price crossed)
            ref = max(lvls, key=lambda lv: (lv.priority, s * lv.price))
            also = [lv.name for lv in lvls if lv is not ref]
            events.append(self._build(bar, d, ref, also, atr, ind, market, all_lv, recent_events, day_start))
        return events

    def _build(self, bar: Candle, d: Direction, lv: Level, also: list[str], atr: float, ind: dict,
               market, all_lv: list[Level], recent_events: list, day_start: int) -> BreakoutEvent:
        bc = self.cfg.breakout
        s = d.sign
        reasons: list[str] = []
        body_ratio = bar.body_ratio
        close_loc = bar.close_location() if d is Direction.LONG else 1.0 - bar.close_location()
        rel_vol = ind.get("rel_volume")
        ext = s * (bar.close - lv.price) / atr
        margin = ext - bc.buffer_atr

        if (d is Direction.LONG and not bar.bullish) or (d is Direction.SHORT and not bar.bearish):
            reasons.append("WRONG_CANDLE_DIRECTION")
        if body_ratio < bc.min_body_ratio:
            reasons.append("WEAK_BODY")
        if close_loc < bc.min_close_location:
            reasons.append("WEAK_CLOSE")
        vol_ok = rel_vol is not None and rel_vol >= bc.min_rel_volume
        mom_ok = False
        if bc.allow_momentum_substitute and rel_vol is not None and rel_vol >= bc.rel_volume_floor:
            hist, hist_prev = ind.get("macd_hist"), ind.get("macd_hist_prev")
            macd_ok = hist is not None and hist_prev is not None and s * hist > 0 and s * (hist - hist_prev) > 0
            mom_ok = bar.range >= bc.momentum_min_range_atr * atr and macd_ok
        if not (vol_ok or mom_ok):
            reasons.append("LOW_VOLUME")
        if ext > bc.max_extension_atr:
            reasons.append("OVEREXTENDED")
        ema20 = ind.get("ema20")
        if ema20 is not None and s * (bar.close - ema20) / atr > bc.max_ema20_distance_atr:
            reasons.append("EXTENDED_FROM_EMA20")
        # nearest opposing level beyond the close
        opposing = [x for x in all_lv if x.kind == lv.kind and s * (x.price - bar.close) > 0]
        room = min((s * (x.price - bar.close) for x in opposing), default=None)
        room_atr = room / atr if room is not None else None
        if room_atr is not None and room_atr < bc.min_room_atr:
            reasons.append("INTO_OPPOSING_LEVEL")
        spread = market.micro.spread_bps
        if spread is not None and spread > bc.max_spread_bps:
            reasons.append("ABNORMAL_SPREAD")
        if not bar.complete or market.has_gap(bar.close_ts, bc.data_gap_lookback_minutes):
            reasons.append("DATA_GAP")
        if bc.require_15m_confirmation:
            c15 = market.series["15m"].last
            if c15 is None or s * (c15.close - lv.price) <= 0:
                reasons.append("NO_15M_CONFIRMATION")
        key = (day_start, lv.name, d.value)
        if self.counts.get(key, 0) >= self.cfg.levels.max_breakouts_per_level_per_day:
            reasons.append("LEVEL_DAILY_CAP")
        if not market.ready():
            reasons.append("INDICATORS_NOT_READY")

        liq = liquidity.analyze(d, lv, bar, market, recent_events, rel_vol)
        q = quality_score(body_ratio, close_loc, margin, rel_vol, lv.priority)
        accepted = not reasons
        if accepted:
            self.counts[key] = self.counts.get(key, 0) + 1
        return BreakoutEvent(
            id=stable_id("bo", lv.name, round(lv.price, 2), bar.ts, d.value),
            ts=bar.close_ts, bar_ts=bar.ts, direction=d, level=lv, also_broken=also, close=bar.close, atr=atr,
            body_ratio=round(body_ratio, 4), close_location=round(close_loc, 4),
            rel_volume=round(rel_vol, 4) if rel_vol is not None else None,
            extension_atr=round(ext, 4), room_atr=round(room_atr, 4) if room_atr is not None else None,
            quality=q, accepted=accepted, reject_reasons=reasons,
            classification=classify(lv, d, bar.close, atr, opposing), liquidity=liq,
        )
