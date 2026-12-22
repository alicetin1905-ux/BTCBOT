import pytest
from conftest import MIN, T0, bar

from dbpro.execution.costs import CostModel, Instrument
from dbpro.execution.position import Position, PositionManager, Target
from dbpro.models import Direction
from dbpro.risk.locks import RiskManager
from dbpro.risk.sizing import size_position

L, S = Direction.LONG, Direction.SHORT


# ----------------------------------------------------------------- sizing
def test_risk_not_leverage_determines_size(cfg):
    r = size_position(cfg, 1000, 1000, 50_000, 49_500, [50_500, 51_000, 51_500], L)
    assert r.ok
    assert r.qty == pytest.approx(0.01)                 # 5 USDT risk / 500 distance
    assert r.stop_risk == pytest.approx(5.0)
    cfg5 = cfg.with_overrides({"risk.leverage": 5.0})
    r5 = size_position(cfg5, 1000, 1000, 50_000, 49_500, [50_500, 51_000, 51_500], L)
    assert r5.qty == r.qty and r5.margin < r.margin      # leverage only changes margin


def test_risk_cap_and_multiplier(cfg):
    r = size_position(cfg, 1000, 1000, 50_000, 49_000, [51_000], L, risk_multiplier=0.5)
    assert r.risk_fraction == pytest.approx(0.0025)
    with pytest.raises(Exception):
        cfg.with_overrides({"risk.risk_per_trade": 0.05})   # validator: never above 1%


def test_qty_rounding_and_min_qty(cfg):
    r = size_position(cfg, 1000, 1000, 50_000, 49_990, [50_010], L)
    assert r.ok and abs(r.qty * 1000 - round(r.qty * 1000)) < 1e-9     # multiple of qty_step 0.001
    tiny = size_position(cfg, 10, 10, 50_000, 40_000, [60_000], L)
    assert not tiny.ok and tiny.reason in ("BELOW_MIN_QTY", "BELOW_MIN_NOTIONAL")


def test_margin_cap(cfg):
    r = size_position(cfg, 1000, 100, 50_000, 49_990, [50_010], L)
    assert r.ok and r.margin <= 100 + 1e-6


def test_stop_wrong_side_rejected(cfg):
    assert size_position(cfg, 1000, 1000, 50_000, 50_100, [51_000], L).reason == "STOP_ON_WRONG_SIDE"


def test_tp_split_and_net_rr(cfg):
    r = size_position(cfg, 1000, 1000, 50_000, 49_000, [51_000, 52_000, 53_000], L)
    assert sum(r.tp_qtys) == pytest.approx(r.qty)
    assert r.net_rr < 2.1                          # costs always lower the reward/risk


def test_instrument_rounding_direction(cfg):
    inst = Instrument(cfg.instrument)
    assert inst.stop_away(100.06, L) == pytest.approx(100.0)
    assert inst.stop_away(100.04, S) == pytest.approx(100.1)
    assert inst.target_toward(100.06, L) == pytest.approx(100.0)
    assert inst.target_toward(100.04, S) == pytest.approx(100.1)


def test_cost_model_direction(cfg):
    c = CostModel(cfg.costs)
    assert c.entry_fill(100, L) > 100 and c.entry_fill(100, S) < 100
    assert c.stop_fill(100, L) < 100 and c.stop_fill(100, S) > 100
    assert c.funding(1000, L, 0.0001) > 0 > c.funding(1000, S, 0.0001)


# ----------------------------------------------------------------- position manager
def _pos(cfg, d=L, entry=100.0, stop=99.0):
    s = d.sign
    tq = [0.5, 0.3, 0.2]
    return Position(id="p", signal_id="sig", strategy="breakout_retest", direction=d, level_price=entry - s * 0.3,
                    atr=1.0, entry_ts=T0, entry_price=entry, qty=1.0, remaining=1.0, initial_stop=stop, stop=stop,
                    targets=[Target(entry + s * k, q, k) for k, q in zip((1, 2, 3), tq)], risk_amount=1.0,
                    leverage=3, margin=entry / 3, best_price=entry, worst_price=entry)


def test_stop_checked_before_target_in_same_bar(cfg):
    pm, p = PositionManager(cfg), _pos(cfg)
    fills = pm.apply_path(p, pm.bar_path(bar(T0 + MIN, 100, 102, 98.5, 101), L))
    assert p.state == "CLOSED" and p.exit_reason == "STOP_LOSS"
    assert [f["kind"] for f in fills] == ["STOP_LOSS"]
    assert fills[0]["price"] < 99.0                         # stop slippage applied


def test_tp_requires_trade_through(cfg):
    pm, p = PositionManager(cfg), _pos(cfg)
    pm.apply_path(p, pm.bar_path(bar(T0 + MIN, 100, 101.0, 99.9, 100.5), L))   # touches TP1 exactly
    assert p.tp_hits == 0
    pm.apply_path(p, pm.bar_path(bar(T0 + 2 * MIN, 100.5, 101.1, 100.4, 100.9), L))
    assert p.tp_hits == 1 and p.remaining == pytest.approx(0.5)


def test_breakeven_and_trailing_after_tp1(cfg):
    pm, p = PositionManager(cfg), _pos(cfg)
    pm.apply_path(p, pm.bar_path(bar(T0 + MIN, 100, 101.2, 99.9, 101.1), L))
    assert p.be_moved and p.stop > 100.0                    # break-even covers costs
    assert p.trailing_active
    before = p.stop
    p.best_price = 103.0
    pm.on_5m_close(p, bar(T0 + 5 * MIN, 102, 103, 102, 102.8, tf="5m"), atr=0.5, last_swing=None)
    assert p.stop > before


def test_stop_never_loosens(cfg):
    pm, p = PositionManager(cfg), _pos(cfg)
    p.trailing_active, p.stop = True, 99.8
    pm.on_5m_close(p, bar(T0 + 5 * MIN, 100, 100.1, 99.9, 100, tf="5m"), atr=5.0, last_swing=None)
    assert p.stop == 99.8


def test_gap_through_stop_fills_at_open(cfg):
    pm, p = PositionManager(cfg), _pos(cfg)
    fills = pm.apply_path(p, pm.bar_path(bar(T0 + MIN, 98.0, 98.5, 97.5, 98.2), L))
    assert fills[0]["price"] < 98.0                          # filled from the gap open, not the stop


def test_short_position_full_targets(cfg):
    pm, p = PositionManager(cfg), _pos(cfg, S, 100.0, 101.0)
    pm.apply_path(p, pm.bar_path(bar(T0 + MIN, 100, 100.1, 96.5, 97), S))
    assert p.state == "CLOSED" and p.tp_hits == 3 and p.net_pnl() > 0


def test_level_invalidation_before_tp1(cfg):
    pm, p = PositionManager(cfg), _pos(cfg)
    fills = pm.on_5m_close(p, bar(T0 + 5 * MIN, 99.9, 99.9, 99.3, 99.4, tf="5m"), atr=1.0, last_swing=None)
    assert fills and p.exit_reason == "LEVEL_INVALIDATED"


def test_funding_and_time_stop(cfg):
    pm, p = PositionManager(cfg), _pos(cfg)
    cost = pm.apply_funding(p, T0 + 8 * 60 * MIN, 100.0, 0.0001)
    assert cost == pytest.approx(0.01) and pm.apply_funding(p, T0 + 8 * 60 * MIN, 100.0, 0.0001) == 0
    assert pm.time_stop(p, T0 + cfg.stops.max_holding_minutes * MIN, 100.0)["kind"] == "TIME_STOP"


def test_position_roundtrip_dict(cfg):
    p = _pos(cfg)
    q = Position.from_dict(p.to_dict(100.5))
    assert q.targets[0].price == p.targets[0].price and q.direction is L


# ----------------------------------------------------------------- risk locks
def _rm(cfg):
    rm = RiskManager(cfg.risk)
    rm.roll(T0, 1000)
    return rm


def test_daily_loss_lock_and_reset(cfg):
    rm = _rm(cfg)
    assert rm.mark_to_market(T0 + MIN, 979) == ["DAILY_LOSS"]
    assert "LOCK:DAILY_LOSS" in rm.check_entry("x", "LONG", [], T0 + MIN)
    rm.roll(T0 + 1440 * MIN, 979)
    assert "DAILY_LOSS" not in rm.s.locks


def test_weekly_and_max_drawdown_locks(cfg):
    rm = _rm(cfg)
    rm.s.day_start_equity = 960          # isolate weekly check from daily
    rm.mark_to_market(T0 + MIN, 949)
    assert "WEEKLY_LOSS" in rm.s.locks
    rm.mark_to_market(T0 + 2 * MIN, 899)
    assert "MAX_DRAWDOWN" in rm.s.locks and rm.s.locks["MAX_DRAWDOWN"]["until"] == "manual"
    rm.roll(T0 + 7 * 1440 * MIN, 899)
    assert "MAX_DRAWDOWN" in rm.s.locks and "WEEKLY_LOSS" not in rm.s.locks
    assert rm.unlock("MAX_DRAWDOWN", T0, "manual")


def test_consecutive_losses(cfg):
    rm = _rm(cfg)
    rm.on_close(-5, -1.0, T0)
    assert not rm.locked
    rm.on_close(-5, -1.0, T0)
    assert "CONSECUTIVE_LOSSES" in rm.s.locks


def test_entry_limits(cfg):
    rm = _rm(cfg)
    for i in range(cfg.risk.max_entries_per_day):
        assert rm.check_entry(f"s{i}", "LONG", [], T0) == []
        rm.on_entry(f"s{i}", T0)
    assert "MAX_ENTRIES_PER_DAY" in rm.check_entry("new", "LONG", [], T0)
    assert "DUPLICATE_SIGNAL" in rm.check_entry("s0", "LONG", [], T0)
    fake = [type("P", (), {"direction": S})()]
    assert "OPPOSITE_POSITION_OPEN" in rm.check_entry("n2", "LONG", fake, T0)
    assert "MAX_POSITIONS" in rm.check_entry("n3", "SHORT", fake * cfg.risk.max_positions, T0)


def test_data_failure_lock(cfg):
    rm = _rm(cfg)
    rm.data_failure(T0, "ws down")
    assert rm.locked
    rm.data_recovered(T0 + MIN)
    assert not rm.locked


def test_risk_state_persistence(cfg):
    rm = _rm(cfg)
    rm.on_entry("a", T0)
    rm.data_failure(T0, "x")
    rm2 = RiskManager.from_dict(cfg.risk, rm.to_dict())
    assert rm2.s.entries_today == 1 and "DATA_FAILURE" in rm2.s.locks and "a" in rm2.s.seen_signals
