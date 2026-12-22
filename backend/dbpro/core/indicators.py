"""Incremental (streaming) technical indicators.

Each indicator is updated with one *closed* candle at a time and only uses past
values, so the result for bar t is identical whether computed live or in a
backtest. Values are ``None`` until the indicator has enough history.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field


class EMA:
    __slots__ = ("period", "alpha", "value", "_n", "_seed")

    def __init__(self, period: int):
        self.period = period
        self.alpha = 2.0 / (period + 1)
        self.value: float | None = None
        self._n = 0
        self._seed = 0.0

    def update(self, x: float) -> float | None:
        self._n += 1
        if self._n < self.period:
            self._seed += x
            return None
        if self._n == self.period:
            self._seed += x
            self.value = self._seed / self.period   # SMA seed
            return self.value
        self.value += self.alpha * (x - self.value)  # type: ignore[operator]
        return self.value


class Wilder:
    """Wilder's smoothing (RMA) seeded with an SMA."""
    __slots__ = ("period", "value", "_n", "_seed")

    def __init__(self, period: int):
        self.period = period
        self.value: float | None = None
        self._n = 0
        self._seed = 0.0

    def update(self, x: float) -> float | None:
        self._n += 1
        if self._n <= self.period:
            self._seed += x
            if self._n == self.period:
                self.value = self._seed / self.period
            return self.value
        self.value = (self.value * (self.period - 1) + x) / self.period  # type: ignore[operator]
        return self.value


class ATR:
    __slots__ = ("rma", "prev_close", "value")

    def __init__(self, period: int = 14):
        self.rma = Wilder(period)
        self.prev_close: float | None = None
        self.value: float | None = None

    def update(self, high: float, low: float, close: float) -> float | None:
        if self.prev_close is None:
            tr = high - low
        else:
            tr = max(high - low, abs(high - self.prev_close), abs(low - self.prev_close))
        self.prev_close = close
        self.value = self.rma.update(tr)
        return self.value


class RSI:
    __slots__ = ("up", "down", "prev", "value")

    def __init__(self, period: int = 14):
        self.up = Wilder(period)
        self.down = Wilder(period)
        self.prev: float | None = None
        self.value: float | None = None

    def update(self, close: float) -> float | None:
        if self.prev is None:
            self.prev = close
            return None
        ch = close - self.prev
        self.prev = close
        u = self.up.update(max(ch, 0.0))
        d = self.down.update(max(-ch, 0.0))
        if u is None or d is None:
            return None
        if d == 0:
            self.value = 100.0 if u > 0 else 50.0
        else:
            self.value = 100.0 - 100.0 / (1.0 + u / d)
        return self.value


class MACD:
    __slots__ = ("fast", "slow", "signal", "macd", "sig", "hist", "prev_hist")

    def __init__(self, fast: int = 12, slow: int = 26, signal: int = 9):
        self.fast, self.slow, self.signal = EMA(fast), EMA(slow), EMA(signal)
        self.macd = self.sig = self.hist = self.prev_hist = None

    def update(self, close: float):
        f, s = self.fast.update(close), self.slow.update(close)
        if f is None or s is None:
            return None
        self.macd = f - s
        self.sig = self.signal.update(self.macd)
        if self.sig is not None:
            self.prev_hist = self.hist
            self.hist = self.macd - self.sig
        return self.macd


class SMA:
    __slots__ = ("period", "buf", "total", "value")

    def __init__(self, period: int):
        self.period = period
        self.buf: deque[float] = deque()
        self.total = 0.0
        self.value: float | None = None

    def update(self, x: float) -> float | None:
        self.buf.append(x)
        self.total += x
        if len(self.buf) > self.period:
            self.total -= self.buf.popleft()
        self.value = self.total / self.period if len(self.buf) == self.period else None
        return self.value


class ADX:
    """Wilder ADX / DMI."""

    def __init__(self, period: int = 14):
        self.period = period
        self.tr = Wilder(period)
        self.pdm = Wilder(period)
        self.ndm = Wilder(period)
        self.dx = Wilder(period)
        self.prev: tuple[float, float, float] | None = None
        self.value: float | None = None
        self.plus_di: float | None = None
        self.minus_di: float | None = None

    def update(self, high: float, low: float, close: float) -> float | None:
        if self.prev is None:
            self.prev = (high, low, close)
            return None
        ph, pl, pc = self.prev
        self.prev = (high, low, close)
        up, dn = high - ph, pl - low
        pdm = up if (up > dn and up > 0) else 0.0
        ndm = dn if (dn > up and dn > 0) else 0.0
        tr = max(high - low, abs(high - pc), abs(low - pc))
        a, p, n = self.tr.update(tr), self.pdm.update(pdm), self.ndm.update(ndm)
        if a is None or p is None or n is None or a == 0:
            return None
        self.plus_di, self.minus_di = 100 * p / a, 100 * n / a
        s = self.plus_di + self.minus_di
        dx = 100 * abs(self.plus_di - self.minus_di) / s if s > 0 else 0.0
        self.value = self.dx.update(dx)
        return self.value


@dataclass
class AnchoredVWAP:
    """VWAP anchored to the UTC day. Fed with 1m bars for precision."""
    anchor: int | None = None
    pv: float = 0.0
    vol: float = 0.0
    value: float | None = None

    def update(self, day_start: int, high: float, low: float, close: float, volume: float) -> float | None:
        if self.anchor != day_start:
            self.anchor, self.pv, self.vol = day_start, 0.0, 0.0
        tp = (high + low + close) / 3.0
        self.pv += tp * volume
        self.vol += volume
        self.value = self.pv / self.vol if self.vol > 0 else tp
        return self.value


@dataclass
class IndicatorSet:
    """Standard indicator bundle maintained for every timeframe."""
    atr_period: int = 14
    vol_period: int = 20
    ema20: EMA = field(init=False)
    ema50: EMA = field(init=False)
    ema200: EMA = field(init=False)
    atr: ATR = field(init=False)
    rsi: RSI = field(init=False)
    macd: MACD = field(init=False)
    vol_sma: SMA = field(init=False)
    adx: ADX = field(init=False)

    def __post_init__(self):
        self.ema20, self.ema50, self.ema200 = EMA(20), EMA(50), EMA(200)
        self.atr = ATR(self.atr_period)
        self.rsi = RSI(14)
        self.macd = MACD()
        self.vol_sma = SMA(self.vol_period)
        self.adx = ADX(14)

    def update(self, high: float, low: float, close: float, volume: float) -> dict:
        """Update with a closed bar and return the snapshot.

        ``vol_sma_prev`` is the average volume of the *previous* N bars (excluding
        the current one) and is what relative volume is measured against.
        """
        vol_sma_prev = self.vol_sma.value
        prev_hist = self.macd.hist
        self.ema20.update(close)
        self.ema50.update(close)
        self.ema200.update(close)
        self.atr.update(high, low, close)
        self.rsi.update(close)
        self.macd.update(close)
        self.vol_sma.update(volume)
        self.adx.update(high, low, close)
        return {
            "ema20": self.ema20.value, "ema50": self.ema50.value, "ema200": self.ema200.value,
            "atr": self.atr.value, "rsi": self.rsi.value,
            "macd": self.macd.macd, "macd_signal": self.macd.sig, "macd_hist": self.macd.hist,
            "macd_hist_prev": prev_hist,
            "vol_sma_prev": vol_sma_prev,
            "rel_volume": (volume / vol_sma_prev) if vol_sma_prev else None,
            "adx": self.adx.value, "plus_di": self.adx.plus_di, "minus_di": self.adx.minus_di,
        }
