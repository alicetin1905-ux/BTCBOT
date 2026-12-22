"""Candles and UTC-aligned multi-timeframe aggregation from closed 1m bars.

The engine is fed *closed* 1-minute candles only. Higher timeframes are built
here and a higher-timeframe candle is emitted only once its final 1m bar has
closed, so no consumer can ever see an unfinished 5m/15m/1h/4h/1d candle (no
look-ahead, no repainting).
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

MINUTE = 60_000
TF_MS: dict[str, int] = {
    "1m": MINUTE,
    "5m": 5 * MINUTE,
    "15m": 15 * MINUTE,
    "1h": 60 * MINUTE,
    "4h": 240 * MINUTE,
    "1d": 1440 * MINUTE,
    "1w": 7 * 1440 * MINUTE,
}
# Unix epoch (1970-01-01) was a Thursday; ISO weeks start Monday 00:00 UTC.
WEEK_OFFSET_MS = 4 * 1440 * MINUTE


def bucket_start(ts: int, tf: str) -> int:
    size = TF_MS[tf]
    if tf == "1w":
        return ts - ((ts - WEEK_OFFSET_MS) % size)
    return ts - (ts % size)


def utc(ts_ms: int) -> dt.datetime:
    return dt.datetime.fromtimestamp(ts_ms / 1000, tz=dt.timezone.utc)


@dataclass(slots=True)
class Candle:
    ts: int            # open time, ms UTC
    open: float
    high: float
    low: float
    close: float
    volume: float
    tf: str = "1m"
    complete: bool = True   # False if built from a bucket with missing 1m bars
    n: int = 1              # number of 1m bars aggregated

    @property
    def close_ts(self) -> int:
        return self.ts + TF_MS[self.tf]

    @property
    def range(self) -> float:
        return self.high - self.low

    @property
    def body(self) -> float:
        return abs(self.close - self.open)

    @property
    def body_ratio(self) -> float:
        r = self.high - self.low
        return self.body / r if r > 0 else 0.0

    @property
    def bullish(self) -> bool:
        return self.close > self.open

    @property
    def bearish(self) -> bool:
        return self.close < self.open

    def close_location(self) -> float:
        """0 = closed at low, 1 = closed at high."""
        r = self.high - self.low
        return (self.close - self.low) / r if r > 0 else 0.5

    def upper_wick(self) -> float:
        return self.high - max(self.open, self.close)

    def lower_wick(self) -> float:
        return min(self.open, self.close) - self.low

    def to_dict(self) -> dict:
        return {"ts": self.ts, "open": self.open, "high": self.high, "low": self.low,
                "close": self.close, "volume": self.volume, "tf": self.tf}


def validate_candle(c: Candle) -> str | None:
    """Basic sanity checks; returns an error string or None."""
    if not (c.low <= min(c.open, c.close) and c.high >= max(c.open, c.close)):
        return "ohlc_inconsistent"
    if c.low <= 0 or c.volume < 0:
        return "non_positive_price_or_negative_volume"
    if c.ts % MINUTE != 0:
        return "misaligned_timestamp"
    return None


@dataclass
class _Partial:
    ts: int
    open: float
    high: float
    low: float
    close: float
    volume: float
    n: int


@dataclass
class Aggregator:
    """Builds one higher timeframe from consecutive closed 1m bars."""
    tf: str
    cur: _Partial | None = None
    expected: int = field(init=False)

    def __post_init__(self):
        self.expected = TF_MS[self.tf] // MINUTE

    def _emit(self) -> Candle:
        p = self.cur
        assert p is not None
        return Candle(p.ts, p.open, p.high, p.low, p.close, p.volume, self.tf, p.n == self.expected, p.n)

    def add(self, c: Candle) -> list[Candle]:
        """Add a closed 1m bar. Returns higher-TF candles closed by this bar (0, 1 or 2).

        If a data gap means the bucket changed before it was complete, the old
        bucket is emitted first, flagged ``complete=False``.
        """
        out: list[Candle] = []
        b = bucket_start(c.ts, self.tf)
        if self.cur is not None and self.cur.ts != b:
            out.append(self._emit())
            self.cur = None
        if self.cur is None:
            self.cur = _Partial(b, c.open, c.high, c.low, c.close, c.volume, 1)
        else:
            p = self.cur
            if c.high > p.high:
                p.high = c.high
            if c.low < p.low:
                p.low = c.low
            p.close = c.close
            p.volume += c.volume
            p.n += 1
        if c.ts + MINUTE == b + TF_MS[self.tf]:
            out.append(self._emit())
            self.cur = None
        return out

    def partial(self) -> Candle | None:
        """The still-forming candle (for display only; never used by strategy)."""
        if self.cur is None:
            return None
        c = self._emit()
        c.complete = False
        return c
