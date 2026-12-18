"""Market structure engine (Phase 1).

Consumes closed 1m candles, builds 5m/15m/1h/4h/1d/1w candles, keeps indicators,
swings, levels, VWAP, regime and data-integrity information. Everything exposed
here is computed from closed bars only.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

from ..config import StrategyConfig
from ..core.candles import MINUTE, TF_MS, Aggregator, Candle, bucket_start, validate_candle
from ..core.indicators import AnchoredVWAP, IndicatorSet
from ..models import Level
from .levels import LevelEngine
from .swings import SwingDetector

HTFS = ("5m", "15m", "1h", "4h", "1d", "1w")
KEEP = {"5m": 600, "15m": 400, "1h": 400, "4h": 300, "1d": 400, "1w": 120}


@dataclass
class TFSeries:
    tf: str
    keep: int
    atr_period: int = 14
    bars: deque = field(init=False)
    ind: deque = field(init=False)
    indicators: IndicatorSet = field(init=False)

    def __post_init__(self):
        self.bars = deque(maxlen=self.keep)
        self.ind = deque(maxlen=self.keep)
        self.indicators = IndicatorSet(atr_period=self.atr_period)

    def update(self, c: Candle, vwap: float | None = None) -> dict:
        snap = self.indicators.update(c.high, c.low, c.close, c.volume)
        snap["vwap"] = vwap
        self.bars.append(c)
        self.ind.append(snap)
        return snap

    @property
    def last(self) -> Candle | None:
        return self.bars[-1] if self.bars else None

    @property
    def last_ind(self) -> dict:
        return self.ind[-1] if self.ind else {}

    def ind_at(self, back: int) -> dict:
        """Indicator snapshot `back` bars ago (0 = last closed)."""
        return self.ind[-1 - back] if len(self.ind) > back else {}


@dataclass
class Microstructure:
    """Live-only order-flow context. Unavailable (None) in backtests."""
    bid: float | None = None
    ask: float | None = None
    last_price: float | None = None
    mark_price: float | None = None
    funding_rate: float | None = None
    ticker_ts: float | None = None            # local receive time (s)
    ob_imbalance: float | None = None         # (bid-ask)/(bid+ask) size within 0.5% of mid
    ob_ts: float | None = None
    liquidations: deque = field(default_factory=lambda: deque(maxlen=2000))  # (ts_ms, side, usd)

    @property
    def spread_bps(self) -> float | None:
        if self.bid and self.ask and self.ask >= self.bid:
            mid = (self.bid + self.ask) / 2
            return (self.ask - self.bid) / mid * 1e4
        return None

    def liquidation_bias(self, now_ms: int, window_ms: int = 15 * MINUTE) -> float | None:
        """+1 => only shorts liquidated (buy pressure), -1 => only longs liquidated."""
        if not self.liquidations:
            return None
        buy = sell = 0.0
        for ts, side, usd in self.liquidations:
            if ts >= now_ms - window_ms:
                # Bybit allLiquidation: side "Buy" => a long position was liquidated
                if side == "Buy":
                    sell += usd
                else:
                    buy += usd
        tot = buy + sell
        return (buy - sell) / tot if tot > 0 else None


class MarketEngine:
    def __init__(self, cfg: StrategyConfig):
        self.cfg = cfg
        atr_p = cfg.breakout.atr_period
        self.series = {tf: TFSeries(tf, KEEP[tf], atr_p) for tf in HTFS}
        self.aggs = {tf: Aggregator(tf) for tf in HTFS}
        self.swings = {tf: SwingDetector(tf, cfg.swing_left, cfg.swing_right) for tf in ("5m", "15m", "1h", "4h")}
        self.levels = LevelEngine(priority=cfg.levels.priority)
        self.vwap = AnchoredVWAP()
        self.last_1m: Candle | None = None
        self.recent_1m: deque[Candle] = deque(maxlen=1440)
        self.gaps: list[tuple[int, int]] = []           # (first missing ts, missing minutes), sorted
        self.invalid_bars = 0
        self.level_snapshot: dict[str, Level] = {}       # levels before the last closed 5m bar
        self.atr_ref: float | None = None                # reference ATR (atr_timeframe) before the last 5m bar
        self.regime: dict = {"trend": "UNKNOWN", "volatility": "NORMAL", "adx": None}
        self._atr_pct_hist: deque[float] = deque(maxlen=720)   # 1h ATR/close, 30 days
        self.micro = Microstructure()

    # ------------------------------------------------------------------ ingest
    def on_1m(self, c: Candle) -> list[Candle]:
        """Ingest a *closed* 1m candle. Returns higher-TF candles closed by it (ascending TF)."""
        if self.last_1m is not None and c.ts <= self.last_1m.ts:
            return []                                  # duplicate / out of order: ignore
        err = validate_candle(c)
        if err:
            self.invalid_bars += 1
            self.gaps.append((c.ts, 1))
            return []
        if self.last_1m is not None and c.ts != self.last_1m.ts + MINUTE:
            missing = (c.ts - self.last_1m.ts) // MINUTE - 1
            self.gaps.append((self.last_1m.ts + MINUTE, int(missing)))
            if len(self.gaps) > 5000:
                self.gaps = self.gaps[-2000:]
        self.last_1m = c
        self.recent_1m.append(c)
        day = bucket_start(c.ts, "1d")
        vwap = self.vwap.update(day, c.high, c.low, c.close, c.volume)

        closed: list[Candle] = []
        for tf in HTFS:
            for bar in self.aggs[tf].add(c):
                closed.append(bar)
                if tf == "5m":
                    self._on_5m(bar, vwap)
                else:
                    self.series[tf].update(bar)
                    if tf in self.swings:
                        self.swings[tf].update(bar)
                    if tf == "1h":
                        self._update_regime()
        return closed

    def _on_5m(self, bar: Candle, vwap: float | None) -> None:
        s = self.series["5m"]
        ref = self.series[self.cfg.breakout.atr_timeframe] if self.cfg.breakout.atr_timeframe != "5m" else s
        self.atr_ref = ref.indicators.atr.value     # ATR as of the bar *before* this one
        self.levels.begin_bar(bar)
        self.level_snapshot = self.levels.snapshot()
        s.update(bar, vwap)
        self.swings["5m"].update(bar)
        self.levels.end_bar(bar)

    # ------------------------------------------------------------------ regime
    def _update_regime(self) -> None:
        s = self.series["1h"]
        ind, bar = s.last_ind, s.last
        adx, atr, e20, e50 = ind.get("adx"), ind.get("atr"), ind.get("ema20"), ind.get("ema50")
        if atr and bar:
            insort_val = atr / bar.close
            self._atr_pct_hist.append(insort_val)
        if adx is None or e20 is None or e50 is None or bar is None:
            return
        if adx >= 25 and e20 > e50 and bar.close > e50:
            trend = "TREND_UP"
        elif adx >= 25 and e20 < e50 and bar.close < e50:
            trend = "TREND_DOWN"
        elif adx < 20:
            trend = "RANGE"
        else:
            trend = "TRANSITION"
        vol = "NORMAL"
        if len(self._atr_pct_hist) >= 100 and atr:
            cur = atr / bar.close
            rank = sum(1 for v in self._atr_pct_hist if v <= cur) / len(self._atr_pct_hist)
            vol = "HIGH_VOL" if rank >= 0.85 else "LOW_VOL" if rank <= 0.15 else "NORMAL"
        self.regime = {"trend": trend, "volatility": vol, "adx": adx}

    # ------------------------------------------------------------------ queries
    def ready(self) -> bool:
        """Enough history for every indicator the strategy uses."""
        return (self.series["5m"].last_ind.get("ema200") is not None
                and self.series["15m"].last_ind.get("ema50") is not None
                and self.series["1h"].last_ind.get("ema50") is not None
                and self.series["4h"].last_ind.get("ema50") is not None
                and self.atr_ref is not None)

    def has_gap(self, now_ts: int, lookback_minutes: int) -> bool:
        lo = now_ts - lookback_minutes * MINUTE
        for ts, n in reversed(self.gaps):
            if ts + n * MINUTE >= lo:
                return True
            if ts < lo - 10 * 1440 * MINUTE:
                break
        return False

    def all_levels(self) -> list[Level]:
        """Levels + unswept HTF swings + equal highs/lows for confluence/opposition checks."""
        out = list(self.level_snapshot.values())
        p = self.cfg.levels.priority
        for tf, pr in (("15m", p["SWH"]), ("1h", p["SWH"] + 1), ("4h", p["SWH"] + 2)):
            for sw in self.swings[tf].unswept("high"):
                out.append(Level("SWH", "high", sw.price, pr, sw.ts, f"{tf} swing high"))
            for sw in self.swings[tf].unswept("low"):
                out.append(Level("SWL", "low", sw.price, pr, sw.ts, f"{tf} swing low"))
        out.extend(self.equal_levels())
        return out

    def equal_levels(self) -> list[Level]:
        """Equal highs / equal lows: >=2 unswept 5m/15m swings within tolerance."""
        atr = self.atr_ref
        if not atr:
            return []
        tol = self.cfg.equal_level_tolerance_atr * atr
        out: list[Level] = []
        for kind, name in (("high", "EQH"), ("low", "EQL")):
            pts = sorted(self.swings["5m"].unswept(kind) + self.swings["15m"].unswept(kind), key=lambda s: s.price)
            i = 0
            while i < len(pts):
                j = i
                while j + 1 < len(pts) and pts[j + 1].price - pts[i].price <= tol:
                    j += 1
                distinct = {s.ts for s in pts[i:j + 1]}
                if len(distinct) >= 2:
                    grp = pts[i:j + 1]
                    price = max(s.price for s in grp) if kind == "high" else min(s.price for s in grp)
                    out.append(Level(name, kind, price, 2, max(s.ts for s in grp), f"Equal {kind}s x{len(distinct)}"))
                i = j + 1
        return out

    def ctx(self, tf: str) -> dict:
        s = self.series[tf]
        bar = s.last
        d = dict(s.last_ind)
        if bar:
            d["close"] = bar.close
            d["ts"] = bar.ts
        return d

    def structure(self, tf: str) -> str:
        """HH/HL vs LH/LL from the last two confirmed swings."""
        sw = self.swings.get(tf)
        if not sw or len(sw.highs) < 2 or len(sw.lows) < 2:
            return "UNKNOWN"
        hh = sw.highs[-1].price > sw.highs[-2].price
        hl = sw.lows[-1].price > sw.lows[-2].price
        if hh and hl:
            return "BULLISH"
        if not hh and not hl:
            return "BEARISH"
        return "MIXED"

    def state(self) -> dict:
        """Compact state for dashboard / AI."""
        return {
            "last_1m_ts": self.last_1m.ts if self.last_1m else None,
            "price": self.last_1m.close if self.last_1m else None,
            "levels": self.levels.state(),
            "vwap": self.vwap.value,
            "regime": self.regime,
            "tf": {tf: {k: self.ctx(tf).get(k) for k in ("close", "ema20", "ema50", "ema200", "atr", "rsi",
                                                         "macd_hist", "adx", "rel_volume")}
                   for tf in ("5m", "15m", "1h", "4h")},
            "structure": {tf: self.structure(tf) for tf in ("15m", "1h", "4h")},
            "equal_levels": [lv.to_dict() for lv in self.equal_levels()],
        }
