"""Validation research: in/out-of-sample, walk-forward, parameter sensitivity, Monte Carlo.

All runs replay real Bybit 1m data through the production TradingCore.
Runs are parallelised across processes; each process loads its own data slice.
"""
from __future__ import annotations

import concurrent.futures as cf
import datetime as dt
import itertools
import json
import logging
import os

from dateutil.relativedelta import relativedelta

from ..config import StrategyConfig
from .engine import run_backtest
from .metrics import compute_metrics, monte_carlo

log = logging.getLogger(__name__)

# Pre-registered walk-forward candidate grid (kept deliberately small).
WF_GRID: dict[str, list] = {
    "score.min_score_to_trade": [75, 80],
    "stops.trailing_mode": ["atr", "none"],
    "pullback.min_optional_confirmations": [2, 3],
}

# One-at-a-time sensitivity around the defaults.
SENSITIVITY: dict[str, list] = {
    "breakout.buffer_atr": [0.05, 0.20],
    "breakout.min_body_ratio": [0.40, 0.60],
    "breakout.min_rel_volume": [1.0, 1.5],
    "pullback.max_wait_bars": [8, 18],
    "pullback.zone_outer_atr": [0.25, 0.50],
    "stops.sl_buffer_atr": [0.05, 0.25],
    "score.min_score_to_trade": [70, 80],
    "stops.trailing_mode": ["none", "swing"],
    "breakout.atr_timeframe": ["5m"],
}

KEYS = ["trades", "total_r", "avg_r", "win_rate", "profit_factor", "max_drawdown", "return_pct", "sharpe"]


def _job(args: tuple) -> dict:
    base, overrides, start, end, data_dir = args
    cfg = StrategyConfig.model_validate(base).with_overrides(overrides)
    r = run_backtest(cfg, start, end, data_dir=data_dir, collect_events=False)
    m = compute_metrics(r.trades, r.equity, cfg.risk.initial_equity)
    return {"overrides": overrides, "start": start, "end": end, "metrics": m, "trades": r.trades,
            "equity": r.equity, "runtime_s": r.runtime_s}


def run_many(base: StrategyConfig, jobs: list[tuple[dict, str, str]], data_dir: str, workers: int) -> list[dict]:
    payload = [(base.model_dump(), ov, s, e, data_dir) for ov, s, e in jobs]
    if workers <= 1:
        return [_job(p) for p in payload]
    with cf.ProcessPoolExecutor(workers) as ex:
        return list(ex.map(_job, payload))


def _objective(m: dict, min_trades: int) -> float:
    if m.get("trades", 0) < min_trades:
        return float("-inf")
    return float(m.get("total_r", 0.0)) - 10.0 * float(m.get("max_drawdown", 0.0))


def walk_forward(base: StrategyConfig, start: str, end: str, data_dir: str, workers: int,
                 train_months: int = 12, test_months: int = 6, min_trades: int = 8) -> dict:
    s0, e0 = dt.date.fromisoformat(start), dt.date.fromisoformat(end)
    windows = []
    t = s0
    while True:
        tr_s, tr_e = t, t + relativedelta(months=train_months)
        te_s, te_e = tr_e, min(tr_e + relativedelta(months=test_months), e0)
        if te_s >= e0 or (te_e - te_s).days < 30:
            break
        windows.append((tr_s.isoformat(), tr_e.isoformat(), te_s.isoformat(), te_e.isoformat()))
        t = t + relativedelta(months=test_months)
    combos = [dict(zip(WF_GRID, vals)) for vals in itertools.product(*WF_GRID.values())]
    train_jobs = [(c, w[0], w[1]) for w in windows for c in combos]
    log.info("walk-forward: %d windows x %d combos", len(windows), len(combos))
    train_res = run_many(base, train_jobs, data_dir, workers)
    chosen = []
    for w in windows:
        cands = [r for r in train_res if r["start"] == w[0] and r["end"] == w[1]]
        best = max(cands, key=lambda r: _objective(r["metrics"], min_trades))
        if _objective(best["metrics"], min_trades) == float("-inf"):
            best = next(r for r in cands if r["overrides"] == combos[0])   # fall back to defaults
        chosen.append(best["overrides"])
    test_res = run_many(base, [(c, w[2], w[3]) for c, w in zip(chosen, windows)], data_dir, workers)
    # stitch out-of-sample segments into one compounded equity curve
    trades, equity, scale = [], [], 1.0
    init = base.risk.initial_equity
    out_windows = []
    for w, c, tr in zip(windows, chosen, test_res):
        trades.extend(tr["trades"])
        seg = tr["equity"]
        for ts, eq in seg:
            equity.append((ts, init * scale * eq / init))
        if seg:
            scale *= seg[-1][1] / init
        train_best = next(r for r in train_res if r["start"] == w[0] and r["overrides"] == c)
        out_windows.append({"train": [w[0], w[1]], "test": [w[2], w[3]], "chosen": c,
                            "train_metrics": {k: train_best["metrics"].get(k) for k in KEYS},
                            "test_metrics": {k: tr["metrics"].get(k) for k in KEYS}})
    trades.sort(key=lambda x: x["exit_ts"])
    return {"grid": WF_GRID, "train_months": train_months, "test_months": test_months, "windows": out_windows,
            "oos_metrics": compute_metrics(trades, equity, init), "oos_trades": trades, "oos_equity": equity}


def sensitivity(base: StrategyConfig, start: str, end: str, data_dir: str, workers: int) -> list[dict]:
    jobs = [({}, start, end)] + [({k: v}, start, end) for k, vals in SENSITIVITY.items() for v in vals]
    res = run_many(base, jobs, data_dir, workers)
    return [{"overrides": r["overrides"], **{k: r["metrics"].get(k) for k in KEYS}} for r in res]


def full_report(base: StrategyConfig, data_dir: str, out_dir: str, is_period: tuple[str, str],
                oos_period: tuple[str, str], workers: int = 4, skip_wf: bool = False,
                skip_sensitivity: bool = False) -> dict:
    os.makedirs(out_dir, exist_ok=True)
    full = (is_period[0], oos_period[1])
    log.info("running IS / OOS / full-period backtests")
    is_r, oos_r, full_r = run_many(base, [({}, *is_period), ({}, *oos_period), ({}, *full)], data_dir, workers)
    report: dict = {
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "data_source": "Bybit public archive (public.bybit.com), BTCUSDT linear perpetual, 1m klines (UTC)",
        "config": base.model_dump(),
        "periods": {"in_sample": is_period, "out_of_sample": oos_period, "full": full},
        "in_sample": is_r["metrics"], "out_of_sample": oos_r["metrics"], "full": full_r["metrics"],
        "assumptions": {
            "intrabar": "1m bars expanded open->adverse->favourable->close (stop before target when ambiguous)",
            "tp_fill": "limit at target; requires trade-through by >= 1 tick",
            "entry": "market at open of the 1m bar after the 5m confirmation close, + slippage + half-spread",
            "fees": {"taker": base.costs.taker_fee, "maker": base.costs.maker_fee},
            "slippage_bps": {"market": base.costs.market_slippage_bps, "stop": base.costs.stop_slippage_bps},
            "half_spread_bps": base.costs.half_spread_bps,
            "funding": f"constant {base.costs.funding_rate_8h} per 8h (no historical funding series supplied)",
            "ai_layer": "disabled in backtests (an LLM's knowledge of historical prices would leak future data)",
        },
    }
    rf = base.risk.risk_per_trade
    report["monte_carlo_oos"] = monte_carlo([t["r"] for t in oos_r["trades"]], rf, base.risk.initial_equity,
                                            dd_limit=base.risk.max_drawdown)
    report["monte_carlo_full"] = monte_carlo([t["r"] for t in full_r["trades"]], rf, base.risk.initial_equity,
                                             dd_limit=base.risk.max_drawdown)
    if not skip_wf:
        log.info("walk-forward")
        wf = walk_forward(base, full[0], full[1], data_dir, workers)
        report["walk_forward"] = {k: v for k, v in wf.items() if k not in ("oos_trades", "oos_equity")}
        report["monte_carlo_walk_forward"] = monte_carlo([t["r"] for t in wf["oos_trades"]], rf,
                                                         base.risk.initial_equity, dd_limit=base.risk.max_drawdown)
    if not skip_sensitivity:
        log.info("sensitivity (in-sample only)")
        report["sensitivity_in_sample"] = sensitivity(base, is_period[0], is_period[1], data_dir, workers)
    with open(os.path.join(out_dir, "backtest_report.json"), "w") as f:
        json.dump(report, f, indent=1, default=str)
    with open(os.path.join(out_dir, "backtest_trades.json"), "w") as f:
        json.dump({"full": full_r["trades"], "equity": full_r["equity"]}, f, default=str)
    from .report import render_markdown
    with open(os.path.join(out_dir, "BACKTEST_REPORT.md"), "w") as f:
        f.write(render_markdown(report))
    return report
