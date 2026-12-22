"""Strategy orchestrator: breakout -> liquidity -> pullback -> score -> signal.

Driven once per closed 5m candle by the TradingCore (live or backtest).
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

from ..config import StrategyConfig
from ..core.candles import Candle
from ..models import BreakoutEvent, BreakoutOutcome, Direction, Grade, Setup, SetupState, Signal, stable_id
from . import pullback, scoring
from .breakout import BreakoutDetector
from .market import MarketEngine
from .sweep import SweepEvent, SweepModule


@dataclass
class StrategyOutput:
    breakouts: list[BreakoutEvent] = field(default_factory=list)
    setups_changed: list[Setup] = field(default_factory=list)
    signals: list[Signal] = field(default_factory=list)          # graded; may include REJECT/MONITOR
    sweeps: list[SweepEvent] = field(default_factory=list)


class StrategyEngine:
    def __init__(self, cfg: StrategyConfig, market: MarketEngine):
        self.cfg = cfg
        self.market = market
        self.detector = BreakoutDetector(cfg)
        self.sweeps = SweepModule(cfg)
        self.setups: dict[str, Setup] = {}
        self.recent_events: deque[BreakoutEvent] = deque(maxlen=300)
        self.recent_setups: deque[Setup] = deque(maxlen=200)

    def active_setups(self) -> list[Setup]:
        return [s for s in self.setups.values() if s.state not in pullback.TERMINAL]

    def on_5m_close(self, bar: Candle) -> StrategyOutput:
        out = StrategyOutput()
        m = self.market
        series = m.series["5m"]
        prev = series.bars[-2] if len(series.bars) >= 2 else None
        ind5 = series.last_ind
        ctx15, ctx1h = m.ctx("15m"), m.ctx("1h")

        # 1. advance existing setups with this bar (they were created on earlier bars)
        for st in list(self.setups.values()):
            before = (st.state, st.touched)
            state = pullback.step(st, bar, prev, self.cfg.pullback, ind5, ctx15, ctx1h)
            if (state, st.touched) != before:
                out.setups_changed.append(st)
            if state is SetupState.CONFIRMED:
                sig = self._make_signal(st, bar)
                if sig is not None:
                    out.signals.append(sig)
            if state in pullback.TERMINAL:
                self.recent_setups.append(st)
                del self.setups[st.id]

        # 2. new breakouts
        for ev in self.detector.evaluate(bar, m, list(self.recent_events)):
            self.recent_events.append(ev)
            out.breakouts.append(ev)
            if not ev.accepted:
                ev.outcome = BreakoutOutcome.REJECTED
                continue
            dup = any(s.breakout.level.name == ev.level.name and s.direction is ev.direction
                      for s in self.setups.values())
            if dup:
                continue
            st = Setup(id=stable_id("setup", ev.id), breakout=ev, state=SetupState.WAITING_FOR_PULLBACK,
                       created_ts=ev.ts, atr=ev.atr, updated_ts=ev.ts, breakout_volume=bar.volume,
                       max_extension=max(0.0, ev.direction.sign * ((bar.high if ev.direction is Direction.LONG
                                                                     else bar.low) - ev.level.price)))
            self.setups[st.id] = st
            out.setups_changed.append(st)

        # 3. separate sweep-reclaim module
        sw_events, sw_signals = self.sweeps.evaluate(bar, m)
        out.sweeps.extend(sw_events)
        out.signals.extend(sw_signals)
        return out

    # ------------------------------------------------------------------ signal
    def _make_signal(self, st: Setup, bar: Candle) -> Signal | None:
        cfg, m = self.cfg, self.market
        d, s, atr = st.direction, st.direction.sign, st.atr
        L = st.level_price
        stop = st.pullback_extreme - s * cfg.stops.sl_buffer_atr * atr
        entry = bar.close
        risk = s * (entry - stop)
        reasons = []
        min_dist = max(cfg.stops.min_stop_atr * atr, cfg.stops.min_stop_pct * entry)
        if risk < min_dist:
            stop = entry - s * min_dist     # widen to the minimum, never tighten
            risk = s * (entry - stop)
        if risk > max(cfg.stops.max_stop_atr * atr, min_dist):
            reasons.append("STOP_TOO_WIDE")
        if s * (entry - L) > cfg.pullback.max_entry_distance_atr * atr:
            reasons.append("ENTRY_TOO_FAR_FROM_LEVEL")
        targets = [entry + s * r * risk for r in cfg.stops.tp_r]
        opp = [x.price for x in m.all_levels() if x.kind == st.breakout.level.kind and s * (x.price - entry) > 0]
        room_r = (min(s * (p - entry) for p in opp) / risk) if (opp and risk > 0) else None

        ind5 = m.series["5m"].last_ind
        bo = st.breakout
        penetration = max(0.0, s * (L - st.pullback_extreme)) / atr
        bars_to_touch = st.touch_bar or st.bars
        parts = {
            "breakout": round(bo.quality / 100 * 20, 2),
            "volume": round(scoring.volume_points(bo.rel_volume, st.pullback_volumes, st.breakout_volume), 2),
            "pullback": round(scoring.pullback_points(
                penetration, cfg.pullback.zone_inner_atr, bars_to_touch,
                bar.close_location() if s > 0 else 1 - bar.close_location(), bar.body_ratio,
                len(st.confirmations)), 2),
            "structure": round(scoring.structure_points(d, m.ctx("15m"), m.ctx("1h"), m.ctx("4h"),
                                                        m.structure("1h")), 2),
            "momentum": round(scoring.momentum_points(d, ind5), 2),
            "liquidity": round(bo.liquidity.score, 2),
            "rr": round(scoring.rr_points(room_r), 2),
        }
        score = round(sum(parts.values()), 2)
        g = scoring.grade(score, cfg.score)
        if reasons:
            g = Grade.REJECT
        ctx = self._context(st, bar, entry, stop, targets, risk, room_r, parts, reasons)
        return Signal(id=stable_id("sig", "breakout_retest", st.id), strategy="breakout_retest", ts=bar.close_ts,
                      direction=d, level=bo.level, entry_ref=entry, stop=stop, targets=targets, atr=atr,
                      score=score, grade=g, score_breakdown=parts, room_r=room_r, setup_id=st.id,
                      breakout_id=bo.id, context=ctx)

    def _context(self, st: Setup, bar: Candle, entry, stop, targets, risk, room_r, parts, reasons) -> dict:
        """Structured, factual market data for logging and the AI reviewer."""
        m = self.market
        lv = m.levels.state()
        r = lambda x: round(x, 2) if isinstance(x, float) else x  # noqa: E731
        tfs = {}
        for tf in ("5m", "15m", "1h", "4h"):
            c = m.ctx(tf)
            tfs[tf] = {k: r(c.get(k)) for k in ("close", "ema20", "ema50", "ema200", "atr", "rsi", "macd_hist",
                                               "rel_volume", "adx")}
            tfs[tf]["structure"] = m.structure(tf) if tf != "5m" else None
        return {
            "symbol": self.cfg.instrument.symbol,
            "price": r(bar.close),
            "levels": {k: r(v["price"]) for k, v in lv["levels"].items()},
            "vwap": r(m.vwap.value),
            "regime": m.regime,
            "timeframes": tfs,
            "breakout": st.breakout.to_dict(),
            "setup": st.to_dict(self.cfg.pullback.zone_inner_atr, self.cfg.pullback.zone_outer_atr),
            "plan": {"direction": st.direction.value, "entry": r(entry), "stop": r(stop),
                     "targets": [r(t) for t in targets], "risk_per_unit": r(risk),
                     "room_to_opposing_level_r": r(room_r) if room_r is not None else None},
            "score_breakdown": parts,
            "hard_reject_reasons": reasons,
        }
