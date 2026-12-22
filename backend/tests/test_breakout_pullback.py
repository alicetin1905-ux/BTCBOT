from collections import deque
from types import SimpleNamespace

import pytest
from conftest import MIN, T0

from dbpro.core.candles import Candle
from dbpro.engine.breakout import BreakoutDetector
from dbpro.engine.market import Microstructure
from dbpro.engine.pullback import step
from dbpro.engine.scoring import WEIGHTS, grade, rr_points, volume_points
from dbpro.models import BreakoutEvent, Direction, Grade, Level, LiquidityContext, Setup, SetupState

FIVE = 5 * MIN
DAY_TS = T0 + 10 * 60 * MIN          # 10:00 UTC, well into the day
PDH = Level("PDH", "high", 100.0, 4, T0 - 1440 * MIN, "Previous day high")


class StubMarket:
    """Minimal stand-in for MarketEngine exposing what the detector reads."""

    def __init__(self, bars, ind, atr=1.0, levels=None, extra=None, spread=1.0, ready=True, gap=False):
        self.level_snapshot = levels or {"PDH": PDH}
        self.atr_ref = atr
        self.series = {"5m": SimpleNamespace(bars=deque(bars), last_ind=ind, last=bars[-1]),
                       "15m": SimpleNamespace(last=None)}
        self.micro = Microstructure(bid=100.0, ask=100.0 * (1 + spread / 1e4))
        self._extra, self._ready, self._gap = extra or [], ready, gap

    def all_levels(self):
        return list(self.level_snapshot.values()) + self._extra

    def equal_levels(self):
        return []

    def ready(self):
        return self._ready

    def has_gap(self, ts, minutes):
        return self._gap


def five(i, o, h, l, c, v=10.0, complete=True):
    return Candle(DAY_TS + i * FIVE, o, h, l, c, v, "5m", complete, 5)


GOOD_IND = {"rel_volume": 1.6, "ema20": 99.5, "macd_hist": 0.1, "macd_hist_prev": 0.05, "rsi": 60}


def test_valid_breakout_accepted(cfg):
    prev, b = five(0, 99.6, 99.9, 99.5, 99.8), five(1, 99.8, 100.45, 99.8, 100.4)
    ev = BreakoutDetector(cfg).evaluate(b, StubMarket([prev, b], GOOD_IND), [])
    assert len(ev) == 1
    e = ev[0]
    assert e.direction is Direction.LONG and e.level.name == "PDH"
    assert e.accepted, e.reject_reasons
    assert e.extension_atr == pytest.approx(0.4)


def test_requires_fresh_cross(cfg):
    prev, b = five(0, 100.2, 100.4, 100.15, 100.3), five(1, 100.3, 100.6, 100.3, 100.55)
    assert BreakoutDetector(cfg).evaluate(b, StubMarket([prev, b], GOOD_IND), []) == []


def test_close_must_exceed_buffer(cfg):
    prev, b = five(0, 99.6, 99.9, 99.5, 99.8), five(1, 99.8, 100.1, 99.8, 100.05)   # buffer = 0.10 ATR
    assert BreakoutDetector(cfg).evaluate(b, StubMarket([prev, b], GOOD_IND), []) == []


@pytest.mark.parametrize("bar_args,ind,kw,reason", [
    ((99.8, 101.5, 99.8, 100.4), GOOD_IND, {}, "WEAK_BODY"),
    ((99.8, 100.45, 99.8, 100.4), {**GOOD_IND, "rel_volume": 0.8}, {}, "LOW_VOLUME"),
    ((99.8, 102.0, 99.8, 101.9), {**GOOD_IND, "ema20": 99.0}, {}, "OVEREXTENDED"),
    ((99.8, 100.45, 99.8, 100.4), GOOD_IND, {"spread": 20.0}, "ABNORMAL_SPREAD"),
    ((99.8, 100.45, 99.8, 100.4), GOOD_IND, {"gap": True}, "DATA_GAP"),
    ((99.8, 100.45, 99.8, 100.4), GOOD_IND, {"ready": False}, "INDICATORS_NOT_READY"),
    ((99.8, 100.45, 99.8, 100.4), GOOD_IND, {"extra": [Level("SWH", "high", 100.8, 2, T0)]}, "INTO_OPPOSING_LEVEL"),
])
def test_breakout_rejections(cfg, bar_args, ind, kw, reason):
    prev, b = five(0, 99.6, 99.9, 99.5, 99.8), five(1, *bar_args)
    ev = BreakoutDetector(cfg).evaluate(b, StubMarket([prev, b], ind, **kw), [])
    assert ev and not ev[0].accepted and reason in ev[0].reject_reasons


def test_short_breakout_of_low(cfg):
    pdl = Level("PDL", "low", 100.0, 4, T0 - 1440 * MIN)
    prev, b = five(0, 100.4, 100.5, 100.1, 100.2), five(1, 100.2, 100.2, 99.55, 99.6)
    ind = {**GOOD_IND, "ema20": 100.5, "macd_hist": -0.1, "macd_hist_prev": -0.05}
    ev = BreakoutDetector(cfg).evaluate(b, StubMarket([prev, b], ind, levels={"PDL": pdl}), [])
    assert ev[0].direction is Direction.SHORT and ev[0].accepted, ev[0].reject_reasons


def test_level_daily_cap(cfg):
    det = BreakoutDetector(cfg)
    prev, b = five(0, 99.6, 99.9, 99.5, 99.8), five(1, 99.8, 100.45, 99.8, 100.4)
    for i in range(cfg.levels.max_breakouts_per_level_per_day):
        assert det.evaluate(b, StubMarket([prev, b], GOOD_IND), [])[0].accepted
    assert "LEVEL_DAILY_CAP" in det.evaluate(b, StubMarket([prev, b], GOOD_IND), [])[0].reject_reasons


# ----------------------------------------------------------------- pullback state machine
def _setup(direction=Direction.LONG, level=PDH):
    ev = BreakoutEvent("bo1", DAY_TS + 2 * FIVE, DAY_TS + FIVE, direction, level, [], 100.4, 1.0, 0.8, 0.9, 1.6, 0.4,
                       3.0, 70, True, [], [], LiquidityContext())
    return Setup("s1", ev, SetupState.WAITING_FOR_PULLBACK, ev.ts, atr=1.0, breakout_volume=20)


CONF_IND = {"rsi": 60, "macd_hist": 0.1, "macd_hist_prev": 0.0, "vwap": 99.0, "rel_volume": 1.5}
CTX = {"close": 101, "ema20": 100, "ema50": 99}


def test_retest_then_confirmation(cfg):
    s = _setup()
    pc = cfg.pullback
    assert step(s, five(2, 100.4, 100.9, 100.4, 100.8), None, pc, CONF_IND, CTX, CTX) is SetupState.WAITING_FOR_PULLBACK
    st = step(s, five(3, 100.8, 100.8, 100.25, 100.3), None, pc, CONF_IND, CTX, CTX)   # touches zone (<= L+0.35)
    assert st is SetupState.RETESTING and s.touched and s.pullback_extreme == 100.25
    prev = five(3, 100.8, 100.8, 100.25, 100.3)
    st = step(s, five(4, 100.3, 100.95, 100.28, 100.9), prev, pc, CONF_IND, CTX, CTX)
    assert st is SetupState.CONFIRMED and s.end_reason == "RETEST_CONFIRMED"
    assert len(s.confirmations) >= pc.min_optional_confirmations


def test_touch_requires_prior_extension(cfg):
    s = _setup()
    # first bar after breakout dips straight into the zone with no extension -> not a retest yet
    step(s, five(2, 100.4, 100.42, 100.2, 100.3), None, cfg.pullback, CONF_IND, CTX, CTX)
    assert not s.touched


def test_deep_penetration_invalidates(cfg):
    s = _setup()
    step(s, five(2, 100.4, 100.9, 100.4, 100.8), None, cfg.pullback, CONF_IND, CTX, CTX)
    st = step(s, five(3, 100.8, 100.8, 99.4, 100.1), None, cfg.pullback, CONF_IND, CTX, CTX)
    assert st is SetupState.INVALIDATED and s.end_reason == "PENETRATION_TOO_DEEP"


def test_close_back_through_level_invalidates(cfg):
    s = _setup()
    st = step(s, five(2, 100.4, 100.4, 99.7, 99.75), None, cfg.pullback, CONF_IND, CTX, CTX)
    assert st is SetupState.INVALIDATED and s.end_reason == "CLOSED_BACK_THROUGH_LEVEL"


def test_runaway_is_not_chased(cfg):
    s = _setup()
    st = step(s, five(2, 100.4, 103.2, 100.4, 103.0), None, cfg.pullback, CONF_IND, CTX, CTX)
    assert st is SetupState.CONTINUED_NO_RETEST


def test_expiry(cfg):
    s = _setup()
    st = None
    for i in range(cfg.pullback.max_wait_bars):
        st = step(s, five(2 + i, 100.6, 100.75, 100.6, 100.7), None, cfg.pullback, CONF_IND, CTX, CTX)
    assert st is SetupState.EXPIRED


# ----------------------------------------------------------------- scoring
def test_weights_sum_to_100():
    assert sum(WEIGHTS.values()) == 100


def test_grade_thresholds(cfg):
    sc = cfg.score
    assert grade(60, sc) is Grade.REJECT
    assert grade(70, sc) is Grade.MONITOR
    assert grade(80, sc) is Grade.ELIGIBLE
    assert grade(90, sc) is Grade.HIGH_QUALITY


def test_component_bounds():
    assert 0 <= volume_points(None, [], 0) <= WEIGHTS["volume"]
    assert volume_points(2.5, [1, 1], 10) <= WEIGHTS["volume"]
    assert rr_points(None) <= WEIGHTS["rr"] and rr_points(0.2) < rr_points(3.0)
