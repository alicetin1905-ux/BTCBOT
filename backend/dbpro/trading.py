"""TradingCore: the single engine shared by the live paper bot and the backtester.

Pipeline per closed 1m bar:
  1. fill pending entries at the bar open (backtest) | live fills happen on decision
  2. funding at 00/08/16 UTC
  3. manage open positions along the bar's conservative price path
  4. ingest the bar into the market engine (builds 5m/15m/1h/4h/1d)
  5. on 5m close: strategy -> graded signals -> risk pre-checks -> decision queue,
     invalidation & trailing for open positions, equity mark-to-market & risk locks
  6. time stops at bar close
"""
from __future__ import annotations

import logging
from collections import deque
from typing import Callable

from .config import StrategyConfig
from .core.candles import TF_MS, Candle
from .engine.market import MarketEngine
from .engine.strategy import StrategyEngine
from .execution.costs import CostModel
from .execution.position import Position, PositionManager, Target
from .models import AIDecision, Direction, Grade, Signal, new_id
from .risk.locks import RiskManager
from .risk.sizing import size_position

log = logging.getLogger(__name__)
FUNDING_INTERVAL = 8 * TF_MS["1h"]


def disabled_ai_decision() -> AIDecision:
    return AIDecision(decision="APPROVE", risk_multiplier=1.0, source="disabled",
                      reasons=["AI layer disabled; deterministic rules only"])


class TradingCore:
    def __init__(self, cfg: StrategyConfig, *, live: bool = False, risk_state: dict | None = None,
                 positions: list[Position] | None = None, funding_series: dict[int, float] | None = None,
                 keep_closed: int | None = None):
        self.cfg = cfg
        self.live = live
        self.market = MarketEngine(cfg)
        self.strategy = StrategyEngine(cfg, self.market)
        self.pm = PositionManager(cfg)
        self.costs = CostModel(cfg.costs)
        self.risk = RiskManager.from_dict(cfg.risk, risk_state) if risk_state else RiskManager(cfg.risk)
        self.positions: dict[str, Position] = {p.id: p for p in (positions or [])}
        self.closed: deque[Position] | list[Position] = deque(maxlen=keep_closed) if keep_closed else []
        self.pending: list[tuple[Signal, AIDecision]] = []
        self.signal_log: deque[dict] = deque(maxlen=500)
        self.equity_curve: list[tuple[int, float, float]] = []
        self.funding_series = funding_series or {}
        self.trading_enabled = True
        self.listeners: list[Callable[[str, dict], None]] = []
        self.last_price: float | None = None
        self.last_bar_ts: int | None = None
        self.data_ok = True
        # Live recovery: bars at or before this ts were already processed before a restart,
        # so positions/risk counters must not be touched again while replaying them.
        self.manage_after_ts: int = -1

    # ------------------------------------------------------------------ events
    def emit(self, kind: str, payload: dict) -> None:
        for fn in self.listeners:
            try:
                fn(kind, payload)
            except Exception:  # listeners must never break trading logic
                log.exception("listener failed for %s", kind)

    def _drain_risk_events(self) -> None:
        for ev in self.risk.events:
            self.emit(ev["type"], ev)
        self.risk.events.clear()

    # ------------------------------------------------------------------ accounting
    def open_positions(self) -> list[Position]:
        return [p for p in self.positions.values() if p.state == "OPEN"]

    def equity(self, price: float | None = None) -> float:
        price = price if price is not None else self.last_price
        return self.risk.s.balance + sum(p.net_pnl(price) for p in self.open_positions())

    def used_margin(self) -> float:
        return sum(p.margin * (p.remaining / p.qty) for p in self.open_positions() if p.qty)

    def free_margin(self, price: float | None = None) -> float:
        return max(0.0, self.equity(price) - self.used_margin())

    # ------------------------------------------------------------------ main loop
    def on_1m_bar(self, bar: Candle) -> list[Signal]:
        """Process one closed 1m bar. Returns signals awaiting an AI/approval decision."""
        if self.last_bar_ts is not None and bar.ts <= self.last_bar_ts:
            return []
        managing = bar.ts > self.manage_after_ts
        if not managing:
            # replaying history only: rebuild indicators, levels and strategy state
            for c in self.market.on_1m(bar):
                if c.tf == "5m":
                    self.strategy.on_5m_close(c)
            self.last_price, self.last_bar_ts = bar.close, bar.ts
            return []
        self.risk.roll(bar.ts, self.equity(bar.open))
        self._drain_risk_events()

        # 1. pending entries fill at this bar's open (next tradable price after the signal)
        if self.pending:
            pend, self.pending = self.pending, []
            for sig, dec in pend:
                self.enter(sig, dec, bar.open, bar.ts)

        # 2. funding
        if bar.ts % FUNDING_INTERVAL == 0:
            rate = self.funding_series.get(bar.ts)
            if rate is None:
                rate = self.market.micro.funding_rate if (self.live and self.market.micro.funding_rate is not None) \
                    else self.cfg.costs.funding_rate_8h
            for p in self.open_positions():
                c = self.pm.apply_funding(p, bar.ts, bar.open, rate)
                if c:
                    self.emit("funding", {"position_id": p.id, "ts": bar.ts, "cost": c, "rate": rate})

        # 3. manage open positions along the conservative intrabar path
        for p in self.open_positions():
            if bar.ts < p.entry_ts:
                continue
            fills = self.pm.apply_path(p, self.pm.bar_path(bar, p.direction))
            self._after_fills(p, fills, bar.close_ts)

        # 4. market data
        closed = self.market.on_1m(bar)
        self.last_price = bar.close
        self.last_bar_ts = bar.ts

        # 5. time stops (at bar close)
        for p in self.open_positions():
            f = self.pm.time_stop(p, bar.close_ts, bar.close)
            if f:
                self._after_fills(p, [f], bar.close_ts)

        review: list[Signal] = []
        for c in closed:
            if c.tf == "5m":
                review.extend(self._on_5m_close(c))
            elif c.tf == "1h" and not self.open_positions():
                self.equity_curve.append((c.close_ts, self.risk.s.balance, self.equity(c.close)))
        if self.open_positions():
            self._mtm(bar.close_ts, bar.close)
        return review

    def on_tick(self, price: float, ts_ms: int) -> None:
        """Live: manage stops/targets on every ticker update."""
        self.last_price = price
        for p in self.open_positions():
            fills = self.pm.apply_path(p, [(ts_ms, price, True)])
            self._after_fills(p, fills, ts_ms)
        if self.open_positions():
            self._mtm(ts_ms, price)

    # ------------------------------------------------------------------ 5m logic
    def _on_5m_close(self, bar: Candle) -> list[Signal]:
        m = self.market
        atr = m.series[self.cfg.breakout.atr_timeframe].last_ind.get("atr")
        out = self.strategy.on_5m_close(bar)
        for ev in out.breakouts:
            self.emit("breakout", ev.to_dict())
        for st in out.setups_changed:
            self.emit("setup", st.to_dict(self.cfg.pullback.zone_inner_atr, self.cfg.pullback.zone_outer_atr))
        for sw in out.sweeps:
            self.emit("sweep", sw.to_dict())

        # position management on the closed 5m candle
        for p in self.open_positions():
            sw = m.swings["5m"].last("low" if p.direction is Direction.LONG else "high")
            fills = self.pm.on_5m_close(p, bar, atr, sw.price if sw else None)
            self._after_fills(p, fills, bar.close_ts)

        self._mtm(bar.close_ts, bar.close)
        if self.open_positions():
            self.equity_curve.append((bar.close_ts, self.risk.s.balance, self.equity(bar.close)))
        return self._screen(out.signals, bar.close_ts)

    def _screen(self, signals: list[Signal], ts: int) -> list[Signal]:
        """Score threshold + risk pre-checks. Returns signals that need a decision."""
        cfg = self.cfg
        actionable = []
        for sig in signals:
            reasons: list[str] = []
            if not self.trading_enabled:
                reasons.append("TRADING_DISABLED")
            if sig.strategy == "sweep_reclaim" and not cfg.sweep.trade_enabled:
                reasons.append("SWEEP_MODULE_TRADING_DISABLED")
            if sig.grade in (Grade.REJECT, Grade.MONITOR) or sig.score < cfg.score.min_score_to_trade:
                reasons.append(f"SCORE_{sig.grade.value}")
            if not self.data_ok:
                reasons.append("DATA_NOT_OK")
            reasons += self.risk.check_entry(sig.id, sig.direction.value, self.open_positions(), ts)
            if not reasons:
                sz = size_position(cfg, self.equity(), self.free_margin(), sig.entry_ref, sig.stop, sig.targets,
                                   sig.direction, self._risk_mult(sig))
                if not sz.ok:
                    reasons.append(f"SIZING:{sz.reason}")
                elif sz.net_rr < cfg.risk.min_net_rr:
                    reasons.append("NET_RR_TOO_LOW")
            status = "AWAITING_DECISION" if not reasons else "SKIPPED"
            self._log_signal(sig, status, reasons)
            if not reasons:
                actionable.append(sig)
                if not self.live:
                    self.pending.append((sig, disabled_ai_decision()))
            else:
                self.risk.mark_seen(sig.id)
        return actionable

    def _risk_mult(self, sig: Signal) -> float:
        sc = self.cfg.score
        return sc.risk_multiplier_high_quality if sig.grade is Grade.HIGH_QUALITY else sc.risk_multiplier_eligible

    def _log_signal(self, sig: Signal, status: str, reasons: list[str], decision: AIDecision | None = None) -> None:
        rec = {"signal": sig.to_dict(), "status": status, "reasons": reasons,
               "decision": decision.to_dict() if decision else None}
        self.signal_log.append(rec)
        self.emit("signal", rec)

    # ------------------------------------------------------------------ entries
    def enter(self, sig: Signal, decision: AIDecision, ref_price: float, ts: int) -> Position | None:
        cfg, s = self.cfg, sig.direction.sign
        reasons: list[str] = []
        if not decision.approved:
            reasons.append(f"AI_{decision.decision}")
        if not self.trading_enabled:
            reasons.append("TRADING_DISABLED")
        reasons += self.risk.check_entry(sig.id, sig.direction.value, self.open_positions(), ts)
        fill = self.costs.entry_fill(ref_price, sig.direction)
        if abs(fill - sig.entry_ref) > cfg.pullback.max_entry_extension_atr * sig.atr:
            reasons.append("ENTRY_EXTENDED")
        if sig.strategy == "breakout_retest" and s * (fill - sig.level.price) > cfg.pullback.max_entry_distance_atr * sig.atr:
            reasons.append("ENTRY_TOO_FAR_FROM_LEVEL")
        if s * (fill - sig.stop) <= 0:
            reasons.append("PRICE_THROUGH_STOP")
        mult = self._risk_mult(sig) * max(0.0, min(1.0, decision.risk_multiplier))
        sz = None
        if not reasons:
            risk_unit = s * (fill - sig.stop)
            targets = [fill + s * r * risk_unit for r in cfg.stops.tp_r]
            sz = size_position(cfg, self.equity(ref_price), self.free_margin(ref_price), fill, sig.stop, targets,
                               sig.direction, mult)
            if not sz.ok:
                reasons.append(f"SIZING:{sz.reason}")
        if reasons:
            self.risk.mark_seen(sig.id)
            self._log_signal(sig, "ENTRY_REJECTED", reasons, decision)
            return None
        assert sz is not None
        pos = Position(
            id=new_id("trd"), signal_id=sig.id, strategy=sig.strategy, direction=sig.direction,
            level_price=sig.level.price, atr=sig.atr, entry_ts=ts, entry_price=fill, qty=sz.qty, remaining=sz.qty,
            initial_stop=sz.stop, stop=sz.stop,
            targets=[Target(price=t, qty=q, r=r) for t, q, r in zip(sz.targets, sz.tp_qtys, cfg.stops.tp_r)],
            risk_amount=sz.stop_risk, leverage=sz.leverage, margin=sz.margin, score=sig.score,
            grade=sig.grade.value, ai=decision.to_dict(), sizing=sz.to_dict(), best_price=fill, worst_price=fill,
            regime=dict(self.market.regime),
        )
        fee = self.costs.fee(fill * sz.qty, maker=False)
        pos.fees += fee
        pos.fills.append({"ts": ts, "kind": "ENTRY", "price": fill, "qty": sz.qty, "gross": 0.0, "fee": fee,
                          "maker": False, "ref_price": ref_price})
        self.positions[pos.id] = pos
        self.risk.on_entry(sig.id, ts)
        self._log_signal(sig, "ENTERED", [], decision)
        self.emit("trade_open", pos.to_dict(ref_price))
        return pos

    # ------------------------------------------------------------------ exits / risk
    def _after_fills(self, p: Position, fills: list[dict], ts: int) -> None:
        if not fills:
            return
        for f in fills:
            self.emit("fill", {"position_id": p.id, **f})
        if p.state == "CLOSED":
            del self.positions[p.id]
            self.closed.append(p)
            self.risk.on_close(p.net_pnl(), p.r_multiple(), ts)
            self.emit("trade_close", p.to_dict())
            self.equity_curve.append((ts, self.risk.s.balance, self.equity()))
            self._drain_risk_events()
        else:
            self.emit("trade_update", p.to_dict(self.last_price))

    def _mtm(self, ts: int, price: float) -> None:
        new = self.risk.mark_to_market(ts, self.equity(price))
        self._drain_risk_events()
        if "MAX_DRAWDOWN" in new and self.cfg.risk.flatten_on_max_drawdown:
            self.flatten(ts, price, "RISK_EMERGENCY_MAX_DRAWDOWN")

    def flatten(self, ts: int, price: float, reason: str) -> None:
        for p in self.open_positions():
            f = self.pm.close_market(p, ts, price, reason)
            self._after_fills(p, [f] if f else [], ts)

    def set_data_ok(self, ok: bool, ts: int, reason: str = "") -> None:
        if ok == self.data_ok:
            return
        self.data_ok = ok
        if ok:
            self.risk.data_recovered(ts)
        else:
            self.risk.data_failure(ts, reason or "market data failure")
        self._drain_risk_events()
