"""Performance metrics for backtests and live paper trading."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd


def _streak(rs: list[float], losing: bool = True) -> int:
    best = cur = 0
    for r in rs:
        hit = r < 0 if losing else r > 0
        cur = cur + 1 if hit else 0
        best = max(best, cur)
    return best


def _group(df: pd.DataFrame, col: str) -> dict:
    out = {}
    for k, g in df.groupby(col):
        out[str(k)] = summary_block(g)
    return out


def summary_block(df: pd.DataFrame) -> dict:
    if df.empty:
        return {"trades": 0}
    wins, losses = df[df.net_pnl > 0], df[df.net_pnl <= 0]
    gw, gl = wins.net_pnl.sum(), -losses.net_pnl.sum()
    return {
        "trades": int(len(df)),
        "net_pnl": round(float(df.net_pnl.sum()), 2),
        "win_rate": round(float(len(wins) / len(df)), 4),
        "profit_factor": round(float(gw / gl), 3) if gl > 0 else None,
        "avg_r": round(float(df.r.mean()), 3),
        "total_r": round(float(df.r.sum()), 2),
        "expectancy_usd": round(float(df.net_pnl.mean()), 3),
    }


def equity_stats(equity: list[tuple[int, float]], initial: float) -> dict:
    if not equity:
        return {"max_drawdown": 0.0, "sharpe": None, "sortino": None}
    e = pd.Series([x[1] for x in equity], index=pd.to_datetime([x[0] for x in equity], unit="ms", utc=True))
    e = e[~e.index.duplicated(keep="last")].sort_index()
    peak = e.cummax()
    dd = (peak - e) / peak
    daily = e.resample("1D").last().ffill()
    rets = daily.pct_change().dropna()
    sharpe = sortino = None
    if len(rets) > 30 and rets.std() > 0:
        sharpe = float(rets.mean() / rets.std() * math.sqrt(365))
        downside = rets[rets < 0]
        dstd = math.sqrt((downside ** 2).sum() / len(rets)) if len(downside) else 0
        sortino = float(rets.mean() / dstd * math.sqrt(365)) if dstd > 0 else None
    return {
        "max_drawdown": round(float(dd.max()), 4),
        "max_drawdown_usd": round(float((peak - e).max()), 2),
        "max_drawdown_date": str(dd.idxmax().date()) if len(dd) else None,
        "sharpe": round(sharpe, 3) if sharpe is not None else None,
        "sortino": round(sortino, 3) if sortino is not None else None,
        "final_equity": round(float(e.iloc[-1]), 2),
        "return_pct": round(float(e.iloc[-1] / initial - 1), 4),
        "days": int(len(daily)),
    }


def compute_metrics(trades: list[dict], equity: list[tuple[int, float]], initial: float) -> dict:
    out: dict = {"initial_equity": initial}
    out.update(equity_stats(equity, initial))
    if not trades:
        out.update({"trades": 0})
        return out
    df = pd.DataFrame(trades).sort_values("exit_ts")
    out.update(summary_block(df))
    rs = df.r.tolist()
    out["avg_win_r"] = round(float(df[df.r > 0].r.mean()), 3) if (df.r > 0).any() else None
    out["avg_loss_r"] = round(float(df[df.r <= 0].r.mean()), 3) if (df.r <= 0).any() else None
    out["max_consecutive_losses"] = _streak(rs, True)
    out["max_consecutive_wins"] = _streak(rs, False)
    gross = float(df.gross_pnl.sum())
    fees, funding = float(df.fees.sum()), float(df.funding.sum())
    out["costs"] = {
        "gross_pnl_before_costs": round(gross, 2), "fees": round(fees, 2), "funding": round(funding, 2),
        "slippage_spread_included_in_fills": True,
        "avg_gross_r": round(float(df.gross_r.mean()), 3),
        "fee_impact_r_per_trade": round(float((df.gross_r - df.r).mean()), 3),
        "fees_pct_of_gross_profit": round(fees / gross, 3) if gross > 0 else None,
    }
    out["long_short"] = _group(df, "direction")
    out["by_strategy"] = _group(df, "strategy")
    out["by_regime_trend"] = _group(df, "regime_trend")
    out["by_regime_vol"] = _group(df, "regime_vol")
    out["by_exit_reason"] = {k: int(v) for k, v in df.exit_reason.value_counts().items()}
    out["by_grade"] = _group(df, "grade")
    month = pd.to_datetime(df.exit_ts, unit="ms", utc=True).dt.strftime("%Y-%m")
    out["monthly"] = {m: {"trades": int(len(g)), "net_pnl": round(float(g.net_pnl.sum()), 2),
                          "total_r": round(float(g.r.sum()), 2)} for m, g in df.groupby(month)}
    bins = [0, 75, 80, 85, 90, 101]
    labels = ["<75", "75-80", "80-85", "85-90", "90+"]
    df["score_bucket"] = pd.cut(df.score, bins=bins, labels=labels, right=False)
    out["score_calibration"] = {str(k): summary_block(g) for k, g in df.groupby("score_bucket", observed=True)}
    out["avg_holding_min"] = round(float(df.holding_min.mean()), 1)
    out["mfe_r_avg"] = round(float(df.mfe_r.mean()), 3)
    out["mae_r_avg"] = round(float(df.mae_r.mean()), 3)
    return out


def monte_carlo(rs: list[float], risk_fraction: float, initial: float, n: int = 10_000, seed: int = 7,
                dd_limit: float = 0.10) -> dict:
    """Trade-sequence Monte Carlo: shuffles (permutation) and bootstrap resampling of R outcomes.

    Equity compounds as equity *= (1 + risk_fraction * R). Reports the distribution of
    final equity and maximum drawdown, and the probability of breaching `dd_limit`.
    """
    if len(rs) < 5:
        return {"n_trades": len(rs), "note": "too few trades for Monte Carlo"}
    rng = np.random.default_rng(seed)
    r = np.asarray(rs, dtype=float)
    out = {"n_trades": int(len(r)), "simulations": n, "risk_fraction": risk_fraction}
    for mode in ("shuffle", "bootstrap"):
        if mode == "shuffle":
            idx = np.argsort(rng.random((n, len(r))), axis=1)
            sims = r[idx]
        else:
            sims = r[rng.integers(0, len(r), size=(n, len(r)))]
        growth = np.cumprod(1 + risk_fraction * sims, axis=1) * initial
        peak = np.maximum.accumulate(np.concatenate([np.full((n, 1), initial), growth], axis=1), axis=1)[:, 1:]
        dd = ((peak - growth) / peak).max(axis=1)
        final = growth[:, -1]
        pct = lambda a, q: round(float(np.percentile(a, q)), 4)  # noqa: E731
        out[mode] = {
            "final_equity": {"p5": pct(final, 5), "p25": pct(final, 25), "p50": pct(final, 50),
                             "p75": pct(final, 75), "p95": pct(final, 95)},
            "max_drawdown": {"p50": pct(dd, 50), "p95": pct(dd, 95), "p99": pct(dd, 99)},
            "prob_loss": round(float((final < initial).mean()), 4),
            "prob_dd_breach": round(float((dd >= dd_limit).mean()), 4),
        }
    return out
