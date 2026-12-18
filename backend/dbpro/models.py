"""Domain objects shared by the strategy, execution, persistence and API layers."""
from __future__ import annotations

import hashlib
import uuid
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class Direction(str, Enum):
    LONG = "LONG"
    SHORT = "SHORT"

    @property
    def sign(self) -> int:
        return 1 if self is Direction.LONG else -1


class SetupState(str, Enum):
    WAITING_FOR_PULLBACK = "WAITING_FOR_PULLBACK"
    RETESTING = "RETESTING"
    CONFIRMED = "CONFIRMED"
    INVALIDATED = "INVALIDATED"
    EXPIRED = "EXPIRED"
    CONTINUED_NO_RETEST = "CONTINUED_NO_RETEST"


class BreakoutOutcome(str, Enum):
    PENDING = "PENDING"
    REJECTED = "REJECTED"                  # failed entry filters at breakout time
    VALID_RETEST = "VALID_RETEST"          # breakout followed by a valid retest
    CONTINUATION = "CONTINUATION"          # immediate continuation, no retest
    FAILED = "FAILED"                      # closed back through the level
    EXPIRED = "EXPIRED"                    # no retest within the wait window


class Grade(str, Enum):
    REJECT = "REJECT"
    MONITOR = "MONITOR"
    ELIGIBLE = "ELIGIBLE"
    HIGH_QUALITY = "HIGH_QUALITY"


def stable_id(*parts: Any, n: int = 16) -> str:
    return hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()[:n]


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


@dataclass(slots=True)
class Level:
    name: str            # PDH, PDL, CDH, CDL, PWH, PWL, SESH, SESL, SWH, SWL, EQH, EQL
    kind: str            # "high" | "low"
    price: float
    priority: int
    set_ts: int          # when the level value was established (ms)
    label: str = ""      # human readable, e.g. "London session high"

    @property
    def major(self) -> bool:
        return self.priority >= 3

    def to_dict(self) -> dict:
        return {"name": self.name, "kind": self.kind, "price": self.price, "priority": self.priority,
                "set_ts": self.set_ts, "label": self.label}


@dataclass
class LiquidityContext:
    fakeout_risk: float = 0.0          # 0..1
    score: float = 5.0                 # 0..10 for the setup score
    wick_ratio: float = 0.0            # adverse wick / body of the breakout bar
    volume_spike: bool = False
    prior_opposite_sweep: bool = False
    failed_breakouts_today: int = 0
    equal_levels_beyond: list[float] = field(default_factory=list)  # liquidity magnets ahead
    orderbook_imbalance: float | None = None
    liquidation_bias: float | None = None   # +1 = shorts being liquidated, -1 = longs
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class BreakoutEvent:
    id: str
    ts: int                     # close time of the breakout 5m candle
    bar_ts: int                 # open time of the breakout 5m candle
    direction: Direction
    level: Level
    also_broken: list[str]
    close: float
    atr: float
    body_ratio: float
    close_location: float       # directional (1 = closed at the extreme in breakout direction)
    rel_volume: float | None
    extension_atr: float
    room_atr: float | None
    quality: float              # 0..100
    accepted: bool
    reject_reasons: list[str]
    classification: list[str]
    liquidity: LiquidityContext
    outcome: BreakoutOutcome = BreakoutOutcome.PENDING

    def to_dict(self) -> dict:
        d = {k: getattr(self, k) for k in ("id", "ts", "bar_ts", "also_broken", "close", "atr", "body_ratio",
                                           "close_location", "rel_volume", "extension_atr", "room_atr", "quality",
                                           "accepted", "reject_reasons", "classification")}
        d["direction"] = self.direction.value
        d["level"] = self.level.to_dict()
        d["liquidity"] = self.liquidity.to_dict()
        d["outcome"] = self.outcome.value
        return d


@dataclass
class Setup:
    id: str
    breakout: BreakoutEvent
    state: SetupState
    created_ts: int
    atr: float
    bars: int = 0
    max_extension: float = 0.0      # in price units, favourable excursion beyond level
    touched: bool = False
    touch_bar: int | None = None
    touch_ts: int | None = None
    pullback_extreme: float | None = None   # pullback low (long) / high (short)
    pullback_volumes: list[float] = field(default_factory=list)
    confirmations: list[str] = field(default_factory=list)
    end_reason: str = ""
    updated_ts: int = 0
    breakout_volume: float = 0.0

    @property
    def direction(self) -> Direction:
        return self.breakout.direction

    @property
    def level_price(self) -> float:
        return self.breakout.level.price

    def zone(self, inner_atr: float, outer_atr: float) -> tuple[float, float]:
        s, L = self.direction.sign, self.level_price
        a, b = L - s * inner_atr * self.atr, L + s * outer_atr * self.atr
        return (min(a, b), max(a, b))

    def to_dict(self, inner_atr: float = 0.15, outer_atr: float = 0.35) -> dict:
        lo, hi = self.zone(inner_atr, outer_atr)
        return {"id": self.id, "breakout_id": self.breakout.id, "direction": self.direction.value,
                "level": self.breakout.level.to_dict(), "state": self.state.value, "created_ts": self.created_ts,
                "updated_ts": self.updated_ts, "atr": self.atr, "bars": self.bars,
                "max_extension": self.max_extension, "touched": self.touched, "touch_ts": self.touch_ts,
                "pullback_extreme": self.pullback_extreme, "confirmations": self.confirmations,
                "end_reason": self.end_reason, "zone_low": lo, "zone_high": hi}


@dataclass
class Signal:
    id: str
    strategy: str                  # "breakout_retest" | "sweep_reclaim"
    ts: int                        # decision time (close of confirmation candle)
    direction: Direction
    level: Level
    entry_ref: float               # confirmation candle close
    stop: float
    targets: list[float]
    atr: float
    score: float
    grade: Grade
    score_breakdown: dict[str, float]
    room_r: float | None
    setup_id: str | None
    breakout_id: str | None
    context: dict[str, Any] = field(default_factory=dict)  # structured market data (AI input)

    @property
    def risk_per_unit(self) -> float:
        return abs(self.entry_ref - self.stop)

    def to_dict(self) -> dict:
        return {"id": self.id, "strategy": self.strategy, "ts": self.ts, "direction": self.direction.value,
                "level": self.level.to_dict(), "entry_ref": self.entry_ref, "stop": self.stop,
                "targets": self.targets, "atr": self.atr, "score": self.score, "grade": self.grade.value,
                "score_breakdown": self.score_breakdown, "room_r": self.room_r, "setup_id": self.setup_id,
                "breakout_id": self.breakout_id, "context": self.context}


@dataclass
class AIDecision:
    decision: str                  # APPROVE | REJECT | REDUCE_RISK
    risk_multiplier: float         # 0..1, can only reduce risk
    source: str                    # "claude" | "failsafe" | "disabled"
    regime: str = ""
    breakout_quality: str = ""
    fakeout_risk: str = ""
    pullback_assessment: str = ""
    reasons: list[str] = field(default_factory=list)
    data_issues: list[str] = field(default_factory=list)
    latency_ms: float = 0.0
    error: str = ""

    @property
    def approved(self) -> bool:
        return self.decision in ("APPROVE", "REDUCE_RISK") and self.risk_multiplier > 0

    def to_dict(self) -> dict:
        return asdict(self)
