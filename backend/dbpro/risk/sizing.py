"""Position sizing (Phase 7).

quantity = risk amount / |entry - stop|

Leverage only determines the *margin* posted; it never changes the dollar risk.
Quantity is floored to the exchange step: rounding can only reduce risk.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

from ..config import StrategyConfig
from ..execution.costs import CostModel, Instrument
from ..models import Direction


@dataclass
class SizingResult:
    ok: bool
    reason: str = ""
    qty: float = 0.0
    notional: float = 0.0
    margin: float = 0.0
    leverage: float = 0.0
    risk_fraction: float = 0.0
    risk_amount: float = 0.0          # equity * risk fraction (budget)
    stop_risk: float = 0.0            # qty * |entry - stop| (gross, after rounding)
    stop_risk_with_costs: float = 0.0 # incl. entry/exit fees and slippage
    est_entry_fee: float = 0.0
    est_exit_fees: float = 0.0
    est_slippage: float = 0.0
    est_funding_8h: float = 0.0
    net_rr: float = 0.0               # TP-weighted net reward / net risk
    tp_qtys: list[float] = field(default_factory=list)
    stop: float = 0.0
    targets: list[float] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def size_position(cfg: StrategyConfig, equity: float, free_margin: float, entry: float, stop: float,
                  targets: list[float], d: Direction, risk_multiplier: float = 1.0) -> SizingResult:
    inst, costs, rc = Instrument(cfg.instrument), CostModel(cfg.costs), cfg.risk
    s = d.sign
    stop = inst.stop_away(stop, d)
    targets = [inst.target_toward(t, d) for t in targets]
    dist = s * (entry - stop)
    if dist <= 0:
        return SizingResult(False, "STOP_ON_WRONG_SIDE")
    risk_multiplier = max(0.0, min(1.0, risk_multiplier))
    frac = min(rc.risk_per_trade * risk_multiplier, rc.max_risk_per_trade)
    if frac <= 0:
        return SizingResult(False, "ZERO_RISK")
    risk_amount = equity * frac
    qty = inst.qty_floor(risk_amount / dist)
    lev = min(rc.leverage, cfg.instrument.max_leverage)
    if qty * entry / lev > free_margin:
        qty = inst.qty_floor(free_margin * lev / entry)
        if qty < cfg.instrument.min_qty:
            return SizingResult(False, "INSUFFICIENT_MARGIN")
    if qty < cfg.instrument.min_qty:
        return SizingResult(False, "BELOW_MIN_QTY", risk_amount=risk_amount)
    notional = qty * entry
    if notional < cfg.instrument.min_notional:
        return SizingResult(False, "BELOW_MIN_NOTIONAL", risk_amount=risk_amount)

    # split into partial take-profits, respecting min qty
    fr = cfg.stops.tp_fractions
    tq = [inst.qty_floor(qty * f) for f in fr[:-1]]
    tq.append(round(qty - sum(tq), 8))
    for i in range(len(tq) - 1):
        if 0 < tq[i] < cfg.instrument.min_qty or tq[i] == 0:
            tq[-1] = round(tq[-1] + tq[i], 8)
            tq[i] = 0.0

    entry_fee = costs.fee(notional, maker=False)
    slip_in = qty * entry * (cfg.costs.market_slippage_bps + cfg.costs.half_spread_bps) / 1e4
    stop_exit_cost = qty * costs.round_trip_cost_per_unit(entry, stop, exit_maker=False, stop_exit=True)
    stop_risk = qty * dist
    gross_reward = sum(q * s * (t - entry) for q, t in zip(tq, targets))
    exit_fees_tp = sum(costs.fee(q * t, maker=cfg.costs.tp_as_maker) for q, t in zip(tq, targets))
    net_reward = gross_reward - entry_fee - slip_in - exit_fees_tp
    net_risk = stop_risk + stop_exit_cost
    return SizingResult(
        ok=True, qty=qty, notional=notional, margin=notional / lev, leverage=lev, risk_fraction=frac,
        risk_amount=risk_amount, stop_risk=stop_risk, stop_risk_with_costs=net_risk,
        est_entry_fee=entry_fee, est_exit_fees=exit_fees_tp, est_slippage=slip_in,
        est_funding_8h=costs.funding(notional, d, cfg.costs.funding_rate_8h),
        net_rr=net_reward / net_risk if net_risk > 0 else 0.0, tp_qtys=tq, stop=stop, targets=targets,
    )
