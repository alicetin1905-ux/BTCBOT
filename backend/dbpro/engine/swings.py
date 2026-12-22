"""Fractal swing highs/lows, confirmed only after `right` bars have closed (no repaint)."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass

from ..core.candles import Candle


@dataclass(slots=True)
class Swing:
    kind: str          # "high" | "low"
    price: float
    ts: int            # open time of the swing bar
    confirmed_ts: int  # close time of the bar that confirmed it
    tf: str
    swept_ts: int | None = None   # first time price traded beyond it after confirmation

    def to_dict(self) -> dict:
        return {"kind": self.kind, "price": self.price, "ts": self.ts, "confirmed_ts": self.confirmed_ts,
                "tf": self.tf, "swept_ts": self.swept_ts}


class SwingDetector:
    def __init__(self, tf: str, left: int = 3, right: int = 3, keep: int = 60):
        self.tf, self.left, self.right = tf, left, right
        self.window: deque[Candle] = deque(maxlen=left + right + 1)
        self.highs: deque[Swing] = deque(maxlen=keep)
        self.lows: deque[Swing] = deque(maxlen=keep)

    def update(self, c: Candle) -> list[Swing]:
        """Feed a closed bar; returns swings newly confirmed by it."""
        # mark sweeps of existing swings first (the current bar is after their confirmation)
        for s in self.highs:
            if s.swept_ts is None and c.high > s.price:
                s.swept_ts = c.close_ts
        for s in self.lows:
            if s.swept_ts is None and c.low < s.price:
                s.swept_ts = c.close_ts
        self.window.append(c)
        out: list[Swing] = []
        if len(self.window) < self.window.maxlen:
            return out
        w = list(self.window)
        mid = w[self.left]
        left, right = w[: self.left], w[self.left + 1:]
        if all(mid.high > b.high for b in left) and all(mid.high >= b.high for b in right):
            s = Swing("high", mid.high, mid.ts, c.close_ts, self.tf)
            if any(b.high > mid.high for b in right):
                s.swept_ts = c.close_ts
            self.highs.append(s)
            out.append(s)
        if all(mid.low < b.low for b in left) and all(mid.low <= b.low for b in right):
            s = Swing("low", mid.low, mid.ts, c.close_ts, self.tf)
            self.lows.append(s)
            out.append(s)
        return out

    def last(self, kind: str) -> Swing | None:
        d = self.highs if kind == "high" else self.lows
        return d[-1] if d else None

    def unswept(self, kind: str) -> list[Swing]:
        d = self.highs if kind == "high" else self.lows
        return [s for s in d if s.swept_ts is None]
