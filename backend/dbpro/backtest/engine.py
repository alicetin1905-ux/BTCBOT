"""Event-driven backtester (Phase 11).

Replays real Bybit 1m klines chronologically through the *same* TradingCore used
live. Higher timeframes and daily/weekly levels are rebuilt bar by bar, so no
future data is reachable. A warm-up period before `start` primes indicators
with trading disabled.
"""
from __future__ import annotations

import datetime as dt
import time
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from ..config import StrategyConfig
from ..core.candles import Candle
from ..data.archive import KlineStore
from ..trading import TradingCore


@dataclass
class BacktestResult:
    config: dict
    start: str
    end: str
    trades: list[dict]
    equity: list[tuple[int, float]]          # (ts, mark-to-market equity)
    breakouts: dict = field(default_factory=dict)
    signals: dict = field(default_factory=dict)
    data: dict = field(default_factory=dict)
    runtime_s: float = 0.0


def _to_utc(x: str | dt.datetime) -> dt.datetime:
    if isinstance(x, dt.datetime):
        return x if x.tzinfo else x.replace(tzinfo=dt.timezone.utc)
    return dt.datetime.fromisoformat(x).replace(tzinfo=dt.timezone.utc)


def trade_record(p) -> dict:
    gross = p.realized_gross
    return {
        "id": p.id, "signal_id": p.signal_id, "strategy": p.strategy, "direction": p.direction.value,
        "entry_ts": p.entry_ts, "exit_ts": p.exit_ts, "entry": p.entry_price, "initial_stop": p.initial_stop,
        "qty": p.qty, "risk_amount": p.risk_amount, "gross_pnl": gross, "fees": p.fees, "funding": p.funding,
        "net_pnl": p.net_pnl(), "r": p.r_multiple(), "gross_r": gross / p.risk_amount if p.risk_amount else 0.0,
        "exit_reason": p.exit_reason, "tp_hits": p.tp_hits, "score": p.score, "grade": p.grade,
        "regime_trend": p.regime.get("trend", "UNKNOWN"), "regime_vol": p.regime.get("volatility", "UNKNOWN"),
        "mfe_r": p.mfe_r(), "mae_r": p.mae_r(), "holding_min": (p.exit_ts - p.entry_ts) / 60_000 if p.exit_ts else None,
        "level_price": p.level_price, "leverage": p.leverage, "margin": p.margin,
    }


def load_bars(data_dir: str, start: dt.datetime, end: dt.datetime, warmup_days: int) -> pd.DataFrame:
    store = KlineStore(data_dir)
    return store.load(start - dt.timedelta(days=warmup_days), end)


def run_backtest(cfg: StrategyConfig, start: str | dt.datetime, end: str | dt.datetime, data_dir: str = "data",
                 bars: pd.DataFrame | None = None, funding_series: dict[int, float] | None = None,
                 collect_events: bool = True) -> BacktestResult:
    t0 = time.time()
    s, e = _to_utc(start), _to_utc(end)
    df = bars if bars is not None else load_bars(data_dir, s, e, cfg.data.warmup_days)
    if df.empty:
        raise ValueError("no data for requested period")
    start_ms, end_ms = int(s.timestamp() * 1000), int(e.timestamp() * 1000)
    df = df[(df["ts"] >= start_ms - cfg.data.warmup_days * 86_400_000) & (df["ts"] < end_ms)]

    core = TradingCore(cfg, live=False, funding_series=funding_series)
    bo_stats: dict = {"total": 0, "accepted": 0, "by_level": {}, "reject_reasons": {}, "outcomes": {}}
    sig_stats: dict = {"by_status": {}, "by_reason": {}}

    def listener(kind: str, p: dict) -> None:
        if kind == "breakout" and p["ts"] >= start_ms:
            bo_stats["total"] += 1
            bo_stats["accepted"] += int(p["accepted"])
            bo_stats["by_level"][p["level"]["name"]] = bo_stats["by_level"].get(p["level"]["name"], 0) + 1
            for r in p["reject_reasons"]:
                bo_stats["reject_reasons"][r] = bo_stats["reject_reasons"].get(r, 0) + 1
        elif kind == "setup" and p["updated_ts"] >= start_ms and p["end_reason"]:
            k = f'{p["state"]}:{p["end_reason"]}'
            bo_stats["outcomes"][k] = bo_stats["outcomes"].get(k, 0) + 1
        elif kind == "signal" and p["signal"]["ts"] >= start_ms:
            st = p["status"]
            sig_stats["by_status"][st] = sig_stats["by_status"].get(st, 0) + 1
            for r in p["reasons"]:
                sig_stats["by_reason"][r] = sig_stats["by_reason"].get(r, 0) + 1

    if collect_events:
        core.listeners.append(listener)

    ts_a = df["ts"].to_numpy(dtype=np.int64).tolist()
    o, h, l, c, v = (df[k].to_numpy(dtype=float).tolist() for k in ("open", "high", "low", "close", "volume"))
    core.trading_enabled = False
    i_start = int(np.searchsorted(np.asarray(ts_a, dtype=np.int64), start_ms))
    for i in range(len(ts_a)):
        if i == i_start:
            core.trading_enabled = True
            core.risk.s.peak_equity = core.risk.s.balance
            core.equity_curve.clear()
            core.equity_curve.append((start_ms, core.risk.s.balance, core.risk.s.balance))
        core.on_1m_bar(Candle(ts_a[i], o[i], h[i], l[i], c[i], v[i]))
    # close anything still open at the end of the test at the last close (marked as such)
    if core.open_positions():
        core.flatten(ts_a[-1] + 60_000, c[-1], "END_OF_BACKTEST")

    trades = [trade_record(p) for p in core.closed if p.entry_ts >= start_ms]
    equity = [(t, eq) for t, _, eq in core.equity_curve if t >= start_ms]
    expected = (end_ms - start_ms) // 60_000
    got = int(np.sum((np.asarray(ts_a) >= start_ms)))
    return BacktestResult(
        config=cfg.model_dump(), start=s.isoformat(), end=e.isoformat(), trades=trades, equity=equity,
        breakouts=bo_stats, signals=sig_stats,
        data={"bars": got, "expected_bars": int(expected), "coverage": got / expected if expected else 0,
              "gaps_detected": len(core.market.gaps), "first_ts": ts_a[0], "last_ts": ts_a[-1],
              "sources": df["source"].value_counts().to_dict() if "source" in df else {}},
        runtime_s=round(time.time() - t0, 1),
    )
