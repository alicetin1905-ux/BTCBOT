"""Fees, slippage, spread, funding and exchange price/quantity rounding."""
from __future__ import annotations

import math

from ..config import CostConfig, InstrumentConfig
from ..models import Direction


def _round_to(x: float, step: float, mode: str) -> float:
    n = x / step
    n = math.floor(n + 1e-9) if mode == "floor" else math.ceil(n - 1e-9) if mode == "ceil" else round(n)
    # avoid float noise like 0.30000000000000004
    decimals = max(0, -int(math.floor(math.log10(step)))) if step < 1 else 0
    return round(n * step, decimals + 2)


class Instrument:
    def __init__(self, cfg: InstrumentConfig):
        self.cfg = cfg

    @property
    def tick(self) -> float:
        return self.cfg.tick_size

    def price_floor(self, p: float) -> float:
        return _round_to(p, self.cfg.tick_size, "floor")

    def price_ceil(self, p: float) -> float:
        return _round_to(p, self.cfg.tick_size, "ceil")

    def price_round(self, p: float) -> float:
        return _round_to(p, self.cfg.tick_size, "round")

    def qty_floor(self, q: float) -> float:
        return _round_to(q, self.cfg.qty_step, "floor")

    def stop_away(self, stop: float, d: Direction) -> float:
        """Round a stop to the tick, away from the entry (never tighter than computed)."""
        return self.price_floor(stop) if d is Direction.LONG else self.price_ceil(stop)

    def target_toward(self, tp: float, d: Direction) -> float:
        """Round a take-profit to the tick, toward the entry (never further than computed)."""
        return self.price_floor(tp) if d is Direction.LONG else self.price_ceil(tp)


class CostModel:
    def __init__(self, cfg: CostConfig):
        self.cfg = cfg

    def _adj(self, bps: float) -> float:
        return (bps + self.cfg.half_spread_bps) / 1e4

    def entry_fill(self, ref_price: float, d: Direction) -> float:
        """Market entry: pay half-spread + slippage."""
        return ref_price * (1 + d.sign * self._adj(self.cfg.market_slippage_bps))

    def market_exit_fill(self, ref_price: float, d: Direction) -> float:
        return ref_price * (1 - d.sign * self._adj(self.cfg.market_slippage_bps))

    def stop_fill(self, trigger_price: float, d: Direction) -> float:
        """Stop-market exit from the trigger (or gap) price: worse by stop slippage + half-spread."""
        return trigger_price * (1 - d.sign * self._adj(self.cfg.stop_slippage_bps))

    def fee(self, notional: float, maker: bool) -> float:
        return abs(notional) * (self.cfg.maker_fee if maker else self.cfg.taker_fee)

    def funding(self, notional: float, d: Direction, rate: float) -> float:
        """Funding *cost* (positive = paid). Positive rate: longs pay shorts."""
        return abs(notional) * rate * d.sign

    def round_trip_cost_per_unit(self, entry: float, exit_price: float, exit_maker: bool, stop_exit: bool) -> float:
        """Estimated fees + slippage per unit of quantity for a full round trip."""
        c = self.cfg
        slip_in = entry * self._adj(c.market_slippage_bps)
        slip_out = 0.0 if exit_maker else exit_price * self._adj(c.stop_slippage_bps if stop_exit else c.market_slippage_bps)
        fees = entry * c.taker_fee + exit_price * (c.maker_fee if exit_maker else c.taker_fee)
        return slip_in + slip_out + fees
