"""Backtest command line.

  python -m dbpro.backtest.cli run --start 2024-01-01 --end 2025-01-01
  python -m dbpro.backtest.cli report --is 2022-01-01:2024-01-01 --oos 2024-01-01:2026-12-18
"""
from __future__ import annotations

import argparse
import json
import logging
import os

from ..config import load_strategy_config
from .engine import run_backtest
from .metrics import compute_metrics, monte_carlo
from .research import full_report


def main() -> None:
    ap = argparse.ArgumentParser(prog="dbpro.backtest")
    ap.add_argument("--config", default=os.environ.get("DBP_CONFIG", "config/strategy.yaml"))
    ap.add_argument("--data-dir", default=os.environ.get("DATA_DIR", "data"))
    ap.add_argument("--out", default=os.environ.get("REPORTS_DIR", "reports"))
    ap.add_argument("--set", action="append", default=[], help="override, e.g. breakout.buffer_atr=0.2")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--start", required=True)
    r.add_argument("--end", required=True)
    rep = sub.add_parser("report")
    rep.add_argument("--is", dest="is_", default="2022-01-01:2024-01-01")
    rep.add_argument("--oos", default="2024-01-01:2026-12-18")
    rep.add_argument("--workers", type=int, default=os.cpu_count() or 2)
    rep.add_argument("--skip-wf", action="store_true")
    rep.add_argument("--skip-sensitivity", action="store_true")
    sub.add_parser("render", help="re-render BACKTEST_REPORT.md from an existing backtest_report.json")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

    cfg = load_strategy_config(a.config)
    if a.set:
        ov = {}
        for kv in a.set:
            k, v = kv.split("=", 1)
            try:
                ov[k] = json.loads(v)
            except json.JSONDecodeError:
                ov[k] = v
        cfg = cfg.with_overrides(ov)

    if a.cmd == "render":
        from .report import render_markdown
        with open(os.path.join(a.out, "backtest_report.json")) as f:
            rep_json = json.load(f)
        with open(os.path.join(a.out, "BACKTEST_REPORT.md"), "w") as f:
            f.write(render_markdown(rep_json))
        print(f"rendered {os.path.join(a.out, 'BACKTEST_REPORT.md')}")
        return

    if a.cmd == "run":
        res = run_backtest(cfg, a.start, a.end, data_dir=a.data_dir)
        m = compute_metrics(res.trades, res.equity, cfg.risk.initial_equity)
        m["monte_carlo"] = monte_carlo([t["r"] for t in res.trades], cfg.risk.risk_per_trade,
                                       cfg.risk.initial_equity, dd_limit=cfg.risk.max_drawdown)
        os.makedirs(a.out, exist_ok=True)
        path = os.path.join(a.out, f"backtest_{a.start}_{a.end}.json")
        with open(path, "w") as f:
            json.dump({"metrics": m, "trades": res.trades, "breakouts": res.breakouts, "signals": res.signals,
                       "data": res.data, "config": res.config}, f, indent=1, default=str)
        keys = ["trades", "net_pnl", "return_pct", "profit_factor", "win_rate", "avg_r", "max_drawdown", "sharpe"]
        print(json.dumps({k: m.get(k) for k in keys}, indent=1))
        print(f"saved {path} ({res.runtime_s}s)")
    else:
        is_p, oos_p = tuple(a.is_.split(":")), tuple(a.oos.split(":"))
        full_report(cfg, a.data_dir, a.out, is_p, oos_p, a.workers, a.skip_wf, a.skip_sensitivity)
        print(f"report written to {a.out}/BACKTEST_REPORT.md")


if __name__ == "__main__":
    main()
