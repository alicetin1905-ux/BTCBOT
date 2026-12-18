"""Paper positions and deterministic position management (Phases 7-8).

Price is fed as an ordered *path* of points. In backtests each closed 1m bar is
expanded to the conservative path ``open -> adverse extreme -> favourable
extreme -> close``: when a stop and a target are both inside one bar, the stop is
assumed to trade first. Take-profits fill only when price trades *through* them
by at least one tick. In live paper trading each ticker update is one point.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

from ..config import StrategyConfig
from ..core.candles import Candle
from ..models import Direction
from .costs import CostModel, Instrument


@dataclass
class Target:
    price: float
    qty: float
    r: float
    filled: bool = False
    fill_ts: int | None = None


@dataclass
class Position:
    id: str
    signal_id: str
    strategy: str
    direction: Direction
    level_price: float
    atr: float
    entry_ts: int
    entry_price: float
    qty: float
    remaining: float
    initial_stop: float
    stop: float
    targets: list[Target]
    risk_amount: float            # qty * |entry - initial_stop| (gross dollars at risk)
    leverage: float
    margin: float
    score: float = 0.0
    grade: str = ""
    ai: dict = field(default_factory=dict)
    sizing: dict = field(default_factory=dict)
    realized_gross: float = 0.0
    fees: float = 0.0
    funding: float = 0.0
    state: str = "OPEN"
    exit_reason: str = ""
    exit_ts: int | None = None
    best_price: float = 0.0       # most favourable price since entry
    worst_price: float = 0.0
    tp_hits: int = 0
    be_moved: bool = False
    trailing_active: bool = False
    regime: dict = field(default_factory=dict)
    fills: list[dict] = field(default_factory=list)
    last_funding_ts: int = 0

    # ---------------------------------------------------------------- metrics
    @property
    def risk_per_unit(self) -> float:
        return abs(self.entry_price - self.initial_stop)

    def unrealized_gross(self, price: float) -> float:
        return self.direction.sign * (price - self.entry_price) * self.remaining

    def net_pnl(self, price: float | None = None) -> float:
        u = self.unrealized_gross(price) if (price is not None and self.remaining > 0) else 0.0
        return self.realized_gross + u - self.fees - self.funding

    def r_multiple(self, price: float | None = None) -> float:
        return self.net_pnl(price) / self.risk_amount if self.risk_amount > 0 else 0.0

    def mfe_r(self) -> float:
        return self.direction.sign * (self.best_price - self.entry_price) / self.risk_per_unit if self.risk_per_unit else 0

    def mae_r(self) -> float:
        return self.direction.sign * (self.worst_price - self.entry_price) / self.risk_per_unit if self.risk_per_unit else 0

    def to_dict(self, price: float | None = None) -> dict:
        d = asdict(self)
        d["direction"] = self.direction.value
        d["net_pnl"] = self.net_pnl(price if self.state == "OPEN" else None)
        d["r_multiple"] = self.r_multiple(price if self.state == "OPEN" else None)
        d["unrealized"] = self.unrealized_gross(price) if (price is not None and self.state == "OPEN") else 0.0
        d["mfe_r"], d["mae_r"] = self.mfe_r(), self.mae_r()
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Position":
        d = dict(d)
        for k in ("net_pnl", "r_multiple", "unrealized", "mfe_r", "mae_r"):
            d.pop(k, None)
        d["direction"] = Direction(d["direction"])
        d["targets"] = [Target(**t) for t in d["targets"]]
        return cls(**d)


class PositionManager:
    """Pure, deterministic management rules. Emits fill dicts; never touches I/O."""

    def __init__(self, cfg: StrategyConfig):
        self.cfg = cfg
        self.costs = CostModel(cfg.costs)
        self.inst = Instrument(cfg.instrument)

    # ------------------------------------------------------------------ fills
    def _fill(self, pos: Position, ts: int, price: float, qty: float, kind: str, maker: bool) -> dict:
        qty = min(qty, pos.remaining)
        gross = pos.direction.sign * (price - pos.entry_price) * qty
        fee = self.costs.fee(price * qty, maker)
        pos.realized_gross += gross
        pos.fees += fee
        pos.remaining = round(pos.remaining - qty, 8)
        f = {"ts": ts, "kind": kind, "price": price, "qty": qty, "gross": gross, "fee": fee, "maker": maker}
        pos.fills.append(f)
        if pos.remaining <= 1e-9:
            pos.remaining = 0.0
            pos.state = "CLOSED"
            pos.exit_ts = ts
            pos.exit_reason = pos.exit_reason or kind
        return f

    def close_market(self, pos: Position, ts: int, ref_price: float, reason: str) -> dict | None:
        if pos.state != "OPEN":
            return None
        pos.exit_reason = reason
        return self._fill(pos, ts, self.costs.market_exit_fill(ref_price, pos.direction), pos.remaining, reason, False)

    # ------------------------------------------------------------------ path
    def bar_path(self, bar: Candle, d: Direction) -> list[tuple[int, float, bool]]:
        """(ts, price, fill_at_observed_price) points; conservative intrabar order."""
        adverse, favourable = (bar.low, bar.high) if d is Direction.LONG else (bar.high, bar.low)
        return [(bar.ts, bar.open, True), (bar.ts, adverse, False), (bar.ts, favourable, False),
                (bar.ts, bar.close, False)]

    def apply_path(self, pos: Position, points: list[tuple[int, float, bool]]) -> list[dict]:
        fills: list[dict] = []
        s, tick = pos.direction.sign, self.inst.tick
        for ts, p, observed in points:
            if pos.state != "OPEN":
                break
            if s * (p - pos.best_price) > 0:
                pos.best_price = p
            if s * (p - pos.worst_price) < 0:
                pos.worst_price = p
            # stop first (conservative)
            if s * (p - pos.stop) <= 0:
                trigger = p if observed else pos.stop
                reason = "STOP_LOSS"
                if pos.trailing_active:
                    reason = "TRAILING_STOP"
                elif pos.be_moved:
                    reason = "BREAKEVEN_STOP"
                pos.exit_reason = reason
                fills.append(self._fill(pos, ts, self.costs.stop_fill(trigger, pos.direction), pos.remaining,
                                        reason, False))
                break
            # take-profits: must trade through by one tick
            for i, t in enumerate(pos.targets):
                if t.filled or t.qty <= 0:
                    continue
                if s * (p - t.price) >= tick - 1e-9:
                    t.filled, t.fill_ts = True, ts
                    pos.tp_hits += 1
                    fills.append(self._fill(pos, ts, t.price, t.qty, f"TP{i + 1}", self.cfg.costs.tp_as_maker))
                    if i == 0:
                        self._after_tp1(pos)
                else:
                    break   # targets are ordered; a later one cannot fill before an earlier one
            if pos.state != "OPEN":
                break
        return fills

    def _after_tp1(self, pos: Position) -> None:
        st = self.cfg.stops
        s = pos.direction.sign
        if st.breakeven_after_tp1:
            be = pos.entry_price
            if st.breakeven_include_costs and pos.remaining > 0:
                # cover fees paid so far + the estimated exit cost of the remainder
                est_exit = pos.entry_price * (self.cfg.costs.taker_fee
                                              + (self.cfg.costs.stop_slippage_bps + self.cfg.costs.half_spread_bps) / 1e4)
                be = pos.entry_price + s * (pos.fees / pos.qty + est_exit)
            be = self.inst.price_ceil(be) if s > 0 else self.inst.price_floor(be)
            if s * (be - pos.stop) > 0:
                pos.stop = be
                pos.be_moved = True
        if st.trailing_mode != "none" and st.trailing_after_tp1_only:
            pos.trailing_active = True

    # ------------------------------------------------------------------ 5m management
    def on_5m_close(self, pos: Position, bar: Candle, atr: float | None, last_swing: float | None) -> list[dict]:
        """Invalidation and trailing, evaluated on closed 5m candles only."""
        if pos.state != "OPEN":
            return []
        st, s = self.cfg.stops, pos.direction.sign
        # breakout-level failure before TP1 (breakout strategy only)
        if pos.strategy == "breakout_retest" and pos.tp_hits == 0:
            if s * (pos.level_price - bar.close) > st.invalidation_close_atr * pos.atr:
                f = self.close_market(pos, bar.close_ts, bar.close, "LEVEL_INVALIDATED")
                return [f] if f else []
        if st.trailing_mode != "none" and (pos.trailing_active or not st.trailing_after_tp1_only):
            pos.trailing_active = True
            new = None
            if st.trailing_mode == "atr" and atr:
                new = pos.best_price - s * st.trailing_atr_mult * atr
            elif st.trailing_mode == "swing" and last_swing is not None:
                new = last_swing - s * st.sl_buffer_atr * (atr or pos.atr)
            if new is not None:
                new = self.inst.stop_away(new, pos.direction)
                if s * (new - pos.stop) > 0 and s * (bar.close - new) > 0:
                    pos.stop = new
        return []

    def time_stop(self, pos: Position, now_ts: int, price: float) -> dict | None:
        if pos.state == "OPEN" and now_ts - pos.entry_ts >= self.cfg.stops.max_holding_minutes * 60_000:
            return self.close_market(pos, now_ts, price, "TIME_STOP")
        return None

    def apply_funding(self, pos: Position, ts: int, mark: float, rate: float) -> float:
        if pos.state != "OPEN" or ts <= pos.entry_ts or ts == pos.last_funding_ts:
            return 0.0
        cost = self.costs.funding(pos.remaining * mark, pos.direction, rate)
        pos.funding += cost
        pos.last_funding_ts = ts
        pos.fills.append({"ts": ts, "kind": "FUNDING", "price": mark, "qty": pos.remaining, "gross": 0.0,
                          "fee": 0.0, "funding": cost, "rate": rate})
        return cost
