"""Daily / weekly / session level engine (Phase 9).

Levels are maintained from *closed 5m bars* in chronological order:

* CDH/CDL  current developing UTC-day high/low, *before* the bar being evaluated
* PDH/PDL  previous completed UTC day (available only after 00:00 UTC)
* PWH/PWL  previous completed ISO week (Mon 00:00 UTC)
* SESH/SESL previous completed trading session high/low (Asia/London/New York)

``begin_bar`` must be called with each new closed 5m bar *before* the strategy
evaluates it (it performs day/week/session rollovers), then ``snapshot`` gives the
levels as they stood before that bar, then ``end_bar`` folds the bar in.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from ..core.candles import TF_MS, Candle, bucket_start
from ..models import Level

SESSIONS = (("ASIA", 0, 8), ("LONDON", 8, 13), ("NEWYORK", 13, 21), ("LATE", 21, 24))


def session_of(ts: int) -> tuple[str, int]:
    """Session name and its start timestamp for a bar open time."""
    day = bucket_start(ts, "1d")
    hour = (ts - day) // TF_MS["1h"]
    for name, a, b in SESSIONS:
        if a <= hour < b:
            return name, day + a * TF_MS["1h"]
    raise AssertionError("unreachable")


@dataclass
class _HL:
    high: float | None = None
    high_ts: int = 0
    low: float | None = None
    low_ts: int = 0

    def add(self, c: Candle):
        if self.high is None or c.high > self.high:
            self.high, self.high_ts = c.high, c.ts
        if self.low is None or c.low < self.low:
            self.low, self.low_ts = c.low, c.ts


@dataclass
class LevelEngine:
    priority: dict[str, int]
    day_start: int | None = None
    week_start: int | None = None
    session: tuple[str, int] | None = None
    day: _HL = field(default_factory=_HL)
    week: _HL = field(default_factory=_HL)
    ses: _HL = field(default_factory=_HL)
    prev_day: _HL | None = None
    prev_day_start: int | None = None
    prev_week: _HL | None = None
    prev_ses: _HL | None = None
    prev_ses_name: str = ""
    day_open: float | None = None

    def begin_bar(self, c: Candle) -> list[str]:
        """Roll day/week/session if this bar starts a new one. Returns rollovers performed."""
        rolled = []
        d = bucket_start(c.ts, "1d")
        if self.day_start != d:
            if self.day_start is not None and self.day.high is not None:
                self.prev_day, self.prev_day_start = self.day, self.day_start
            self.day, self.day_start, self.day_open = _HL(), d, c.open
            rolled.append("day")
        w = bucket_start(c.ts, "1w")
        if self.week_start != w:
            if self.week_start is not None and self.week.high is not None:
                self.prev_week = self.week
            self.week, self.week_start = _HL(), w
            rolled.append("week")
        s = session_of(c.ts)
        if self.session != s:
            if self.session is not None and self.ses.high is not None:
                self.prev_ses, self.prev_ses_name = self.ses, self.session[0]
            self.ses, self.session = _HL(), s
            rolled.append("session")
        return rolled

    def end_bar(self, c: Candle) -> None:
        self.day.add(c)
        self.week.add(c)
        self.ses.add(c)

    def snapshot(self) -> dict[str, Level]:
        p = self.priority
        out: dict[str, Level] = {}
        if self.day.high is not None:
            out["CDH"] = Level("CDH", "high", self.day.high, p["CDH"], self.day.high_ts, "Current day high")
            out["CDL"] = Level("CDL", "low", self.day.low, p["CDL"], self.day.low_ts, "Current day low")
        if self.prev_day is not None:
            out["PDH"] = Level("PDH", "high", self.prev_day.high, p["PDH"], self.prev_day.high_ts, "Previous day high")
            out["PDL"] = Level("PDL", "low", self.prev_day.low, p["PDL"], self.prev_day.low_ts, "Previous day low")
        if self.prev_week is not None:
            out["PWH"] = Level("PWH", "high", self.prev_week.high, p["PWH"], self.prev_week.high_ts, "Previous week high")
            out["PWL"] = Level("PWL", "low", self.prev_week.low, p["PWL"], self.prev_week.low_ts, "Previous week low")
        if self.prev_ses is not None:
            n = self.prev_ses_name.title()
            out["SESH"] = Level("SESH", "high", self.prev_ses.high, p["SESH"], self.prev_ses.high_ts, f"{n} session high")
            out["SESL"] = Level("SESL", "low", self.prev_ses.low, p["SESL"], self.prev_ses.low_ts, f"{n} session low")
        return out

    def state(self) -> dict:
        snap = self.snapshot()
        return {
            "levels": {k: v.to_dict() for k, v in snap.items()},
            "session": self.session[0] if self.session else None,
            "session_high": self.ses.high, "session_low": self.ses.low,
            "week_high": self.week.high, "week_low": self.week.low,
            "day_open": self.day_open, "day_start": self.day_start,
        }


def merge_zones(levels: list[Level], width: float) -> list[dict]:
    """Group levels within `width` of each other into liquidity zones."""
    zs: list[dict] = []
    for lv in sorted(levels, key=lambda x: x.price):
        if zs and lv.price - zs[-1]["high"] <= width:
            z = zs[-1]
            z["high"] = max(z["high"], lv.price)
            z["levels"].append(lv.name)
            z["strength"] += lv.priority
        else:
            zs.append({"low": lv.price, "high": lv.price, "levels": [lv.name], "strength": lv.priority})
    return zs
