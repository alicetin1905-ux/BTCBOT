"""Liquidity sweep & reclaim — a SEPARATE strategy module (Phase 3).

A sweep alone is not an entry. This module emits its own `sweep_reclaim` signals
only when the reclaim candle closes back inside the level with strength. It never
shares state with the breakout-continuation module and is disabled for trading by
default (``sweep.trade_enabled``).

Bullish sweep: low trades below a relevant low, the candle closes back above it.
Bearish sweep: high trades above a relevant high, the candle closes back below it.
"""
from __future__ import annotations

from dataclasses import dataclass

from ..config import StrategyConfig
from ..core.candles import Candle
from ..models import Direction, Level, Signal, stable_id
from . import scoring


@dataclass
class SweepEvent:
    id: str
    ts: int
    direction: Direction        # direction of the expected reversal
    level: Level
    sweep_extreme: float
    close: float
    wick_atr: float
    rel_volume: float | None

    def to_dict(self) -> dict:
        return {"id": self.id, "ts": self.ts, "direction": self.direction.value, "level": self.level.to_dict(),
                "sweep_extreme": self.sweep_extreme, "close": self.close, "wick_atr": self.wick_atr,
                "rel_volume": self.rel_volume}


class SweepModule:
    def __init__(self, cfg: StrategyConfig):
        self.cfg = cfg

    def evaluate(self, bar: Candle, market) -> tuple[list[SweepEvent], list[Signal]]:
        sc = self.cfg.sweep
        if not sc.enabled:
            return [], []
        atr = market.atr_ref
        if not atr or not market.ready():
            return [], []
        levels = [lv for lv in market.level_snapshot.values() if lv.name in sc.levels]
        levels += [lv for lv in market.equal_levels() if lv.name in sc.levels]
        ind = market.series["5m"].last_ind
        events, signals = [], []
        seen: set[Direction] = set()
        for lv in sorted(levels, key=lambda x: -x.priority):
            if lv.kind == "low" and bar.low < lv.price - sc.min_wick_atr * atr and bar.close > lv.price:
                d, extreme = Direction.LONG, bar.low
            elif lv.kind == "high" and bar.high > lv.price + sc.min_wick_atr * atr and bar.close < lv.price:
                d, extreme = Direction.SHORT, bar.high
            else:
                continue
            if d in seen:
                continue
            seen.add(d)
            ev = SweepEvent(stable_id("sw", lv.name, round(lv.price, 2), bar.ts, d.value), bar.close_ts, d, lv,
                            extreme, bar.close, abs(lv.price - extreme) / atr, ind.get("rel_volume"))
            events.append(ev)
            sig = self._signal(ev, bar, market, atr, ind)
            if sig is not None:
                signals.append(sig)
        return events, signals

    def _signal(self, ev: SweepEvent, bar: Candle, market, atr: float, ind: dict) -> Signal | None:
        d, s = ev.direction, ev.direction.sign
        loc = bar.close_location() if s > 0 else 1 - bar.close_location()
        if loc < 0.6 or (bar.close - bar.open) * s <= 0:
            return None
        st = self.cfg.stops
        stop = ev.sweep_extreme - s * st.sl_buffer_atr * atr
        min_dist = max(st.min_stop_atr * atr, st.min_stop_pct * bar.close)
        if abs(bar.close - stop) < min_dist:
            stop = bar.close - s * min_dist
        risk = abs(bar.close - stop)
        if risk > max(st.max_stop_atr * atr, min_dist):
            return None
        targets = [bar.close + s * r * risk for r in st.tp_r]
        opp_kind = "high" if s > 0 else "low"
        opp = [x.price for x in market.all_levels() if x.kind == opp_kind and s * (x.price - bar.close) > 0]
        room_r = (min(s * (p - bar.close) for p in opp) / risk) if opp else None
        ctx15, ctx1h, ctx4h = market.ctx("15m"), market.ctx("1h"), market.ctx("4h")
        reclaim = 20.0 * (0.5 * min(1.0, (loc - 0.5) / 0.5) + 0.5 * min(1.0, ev.wick_atr / 0.6))
        parts = {
            "breakout": round(reclaim, 2),
            "volume": round(scoring.volume_points(ind.get("rel_volume"), [], 0.0), 2),
            "pullback": round(10.0 + 10.0 * min(1.0, bar.body_ratio / 0.7), 2),
            "structure": round(scoring.structure_points(d, ctx15, ctx1h, ctx4h, market.structure("1h")), 2),
            "momentum": round(scoring.momentum_points(d, ind), 2),
            "liquidity": round(min(10.0, 2.0 * ev.level.priority), 2),
            "rr": round(scoring.rr_points(room_r), 2),
        }
        score = round(sum(parts.values()), 2)
        return Signal(
            id=stable_id("sig", "sweep_reclaim", ev.id), strategy="sweep_reclaim", ts=bar.close_ts, direction=d,
            level=ev.level, entry_ref=bar.close, stop=stop, targets=targets, atr=atr, score=score,
            grade=scoring.grade(score, self.cfg.score), score_breakdown=parts, room_r=room_r, setup_id=None,
            breakout_id=None, context={"sweep": ev.to_dict()},
        )
