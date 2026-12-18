"""Deterministic 0-100 setup score (Phase 5).

The score ranks setup quality. It is NOT a probability of winning; the
backtester reports realised performance per score bucket (in- and out-of-sample)
so that any probability statement can be calibrated empirically.
"""
from __future__ import annotations

from ..config import ScoreConfig
from ..models import Direction, Grade

WEIGHTS = {"breakout": 20, "volume": 15, "pullback": 20, "structure": 15, "momentum": 10, "liquidity": 10, "rr": 10}


def _clip(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def _piecewise(x: float, pts: list[tuple[float, float]]) -> float:
    if x <= pts[0][0]:
        return pts[0][1]
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return pts[-1][1]


def volume_points(rel_volume: float | None, pullback_vols: list[float], breakout_volume: float) -> float:
    pts = 0.0
    if rel_volume is not None:
        pts += _piecewise(rel_volume, [(0.9, 0.0), (1.2, 5.0), (1.5, 8.0), (2.0, 10.0)])
    if pullback_vols and breakout_volume > 0:
        ratio = (sum(pullback_vols) / len(pullback_vols)) / breakout_volume
        pts += 5.0 if ratio <= 0.7 else 2.5 if ratio <= 1.0 else 0.0
    return min(pts, 15.0)


def pullback_points(penetration_atr: float, inner_atr: float, bars_to_touch: int, conf_close_loc: float,
                    conf_body_ratio: float, n_confirmations: int) -> float:
    if penetration_atr <= inner_atr / 2:
        depth = 6.0
    elif penetration_atr <= inner_atr:
        depth = 4.0
    else:
        depth = 2.0
    timing = 4.0 if 2 <= bars_to_touch <= 8 else 2.0
    candle = 6.0 * _clip(0.6 * _clip((conf_close_loc - 0.5) / 0.5) + 0.4 * _clip(conf_body_ratio / 0.8))
    conf = 4.0 * min(n_confirmations, 4) / 4
    return depth + timing + candle + conf


def _trend_pts(d: Direction, close, fast, slow, full: float) -> float:
    if close is None or fast is None or slow is None:
        return 0.0
    s = d.sign
    a = s * (close - fast) > 0
    b = s * (fast - slow) > 0
    return full if (a and b) else full / 2 if (a or b) else 0.0


def structure_points(d: Direction, ctx15: dict, ctx1h: dict, ctx4h: dict, structure_1h: str) -> float:
    p = _trend_pts(d, ctx15.get("close"), ctx15.get("ema20"), ctx15.get("ema50"), 5.0)
    p1 = _trend_pts(d, ctx1h.get("close"), ctx1h.get("ema20"), ctx1h.get("ema50"), 4.0)
    want = "BULLISH" if d is Direction.LONG else "BEARISH"
    p1 += 1.0 if structure_1h == want else 0.0
    e200 = ctx4h.get("ema200") or ctx4h.get("ema50")
    p4 = _trend_pts(d, ctx4h.get("close"), ctx4h.get("ema50"), e200, 5.0) if ctx4h.get("ema200") else \
        (5.0 if ctx4h.get("close") is not None and ctx4h.get("ema50") is not None
         and d.sign * (ctx4h["close"] - ctx4h["ema50"]) > 0 else 0.0)
    return p + p1 + p4


def momentum_points(d: Direction, ind5: dict) -> float:
    rsi, h, hp = ind5.get("rsi"), ind5.get("macd_hist"), ind5.get("macd_hist_prev")
    pts = 0.0
    if rsi is not None:
        r = rsi if d is Direction.LONG else 100 - rsi
        pts += 5.0 if 52 <= r <= 70 else 3.0 if 70 < r <= 78 else 2.0 if 50 <= r < 52 else 0.0
    if h is not None and hp is not None:
        s = d.sign
        pos, rising = s * h > 0, s * (h - hp) > 0
        pts += 5.0 if (pos and rising) else 2.5 if (pos or rising) else 0.0
    return pts


def rr_points(room_r: float | None) -> float:
    if room_r is None:
        return 10.0     # no opposing level ahead (price discovery)
    return _piecewise(room_r, [(1.0, 0.0), (1.5, 4.0), (2.0, 7.0), (3.0, 10.0)])


def grade(score: float, cfg: ScoreConfig) -> Grade:
    if score < cfg.reject_below:
        return Grade.REJECT
    if score < cfg.monitor_below:
        return Grade.MONITOR
    if score < cfg.high_quality_from:
        return Grade.ELIGIBLE
    return Grade.HIGH_QUALITY
