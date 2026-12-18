"""Render the research report as Markdown."""
from __future__ import annotations


def _f(x, pct: bool = False, nd: int = 2) -> str:
    if x is None:
        return "–"
    if isinstance(x, float):
        return f"{x * 100:.{nd}f}%" if pct else f"{x:.{nd}f}"
    return str(x)


def _summary_row(name: str, m: dict) -> str:
    return (f"| {name} | {m.get('trades', 0)} | {_f(m.get('net_pnl'))} | {_f(m.get('return_pct'), True)} | "
            f"{_f(m.get('profit_factor'))} | {_f(m.get('win_rate'), True, 1)} | {_f(m.get('avg_r'), nd=3)} | "
            f"{_f(m.get('expectancy_usd'), nd=3)} | {_f(m.get('max_drawdown'), True)} | {_f(m.get('sharpe'))} | "
            f"{_f(m.get('sortino'))} | {m.get('max_consecutive_losses', '–')} |")


def render_markdown(r: dict) -> str:
    L: list[str] = []
    p = r["periods"]
    L += ["# Daily Breakout PRO — Backtest Report", "",
          f"Generated {r['generated_at']}. Data: {r['data_source']}.", "",
          "> **No profitability claim is made by this report.** Results are what the rules produced on "
          "historical data under the stated cost assumptions. Past results do not predict future results.", "",
          "## Summary", "",
          "| Period | Trades | Net PnL (USDT) | Return | PF | Win rate | Avg R | Expectancy $ | Max DD | Sharpe | Sortino | Max consec. losses |",
          "|---|---|---|---|---|---|---|---|---|---|---|---|",
          _summary_row(f"In-sample {p['in_sample'][0]} → {p['in_sample'][1]}", r["in_sample"]),
          _summary_row(f"Out-of-sample {p['out_of_sample'][0]} → {p['out_of_sample'][1]}", r["out_of_sample"]),
          _summary_row(f"Full {p['full'][0]} → {p['full'][1]}", r["full"])]
    if "walk_forward" in r:
        L.append(_summary_row("Walk-forward (stitched OOS)", r["walk_forward"]["oos_metrics"]))
    L += ["", "Initial equity 1000 USDT, 0.5% risk per trade, 3x leverage.", ""]

    for name in ("in_sample", "out_of_sample", "full"):
        m = r[name]
        if not m.get("trades"):
            continue
        L += [f"## {name.replace('_', ' ').title()} detail", ""]
        c = m.get("costs", {})
        L += [f"- Gross PnL before fees/funding: {_f(c.get('gross_pnl_before_costs'))} USDT; fees "
              f"{_f(c.get('fees'))}; funding {_f(c.get('funding'))}. Average gross R "
              f"{_f(c.get('avg_gross_r'), nd=3)} vs net R {_f(m.get('avg_r'), nd=3)} "
              f"(**cost impact {_f(c.get('fee_impact_r_per_trade'), nd=3)} R per trade**).",
              f"- Avg win {_f(m.get('avg_win_r'), nd=3)} R, avg loss {_f(m.get('avg_loss_r'), nd=3)} R, "
              f"avg holding {_f(m.get('avg_holding_min'), nd=0)} min, MFE {_f(m.get('mfe_r_avg'))} R, "
              f"MAE {_f(m.get('mae_r_avg'))} R.",
              f"- Exit reasons: {m.get('by_exit_reason')}", ""]
        if (m.get("by_exit_reason") or {}).get("RISK_EMERGENCY_MAX_DRAWDOWN"):
            L += [f"> The {r['config']['risk']['max_drawdown']:.0%} max-drawdown lock tripped "
                  f"(peak drawdown on {m.get('max_drawdown_date')}). Positions were flattened and, per the "
                  "risk rules, the lock requires a manual unlock, so **no further trades were taken in this "
                  "run**. That is why this period can show fewer trades than its sub-periods combined.", ""]
        for title, key in (("Long vs short", "long_short"), ("By trend regime", "by_regime_trend"),
                           ("By volatility regime", "by_regime_vol"), ("Score calibration (score is NOT a probability)",
                                                                      "score_calibration")):
            L += [f"**{title}**", "", "| Group | Trades | Win rate | Avg R | Total R | PF |", "|---|---|---|---|---|---|"]
            for k, g in m.get(key, {}).items():
                L.append(f"| {k} | {g.get('trades')} | {_f(g.get('win_rate'), True, 1)} | {_f(g.get('avg_r'), nd=3)} | "
                         f"{_f(g.get('total_r'))} | {_f(g.get('profit_factor'))} |")
            L.append("")
        L += ["**Monthly**", "", "| Month | Trades | Net PnL | R |", "|---|---|---|---|"]
        for mo, g in m.get("monthly", {}).items():
            L.append(f"| {mo} | {g['trades']} | {_f(g['net_pnl'])} | {_f(g['total_r'])} |")
        L.append("")

    if "walk_forward" in r:
        wf = r["walk_forward"]
        L += ["## Walk-forward validation", "",
              f"Train {wf['train_months']} months → test {wf['test_months']} months, rolling. Parameters are chosen on "
              f"each training window only (objective: total R − 10×maxDD, ≥8 trades) from the pre-registered grid "
              f"`{wf['grid']}`.", "",
              "| Train | Test | Chosen | Train trades / R | Test trades / R / PF |", "|---|---|---|---|---|"]
        for w in wf["windows"]:
            tm, sm = w["train_metrics"], w["test_metrics"]
            L.append(f"| {w['train'][0]}→{w['train'][1]} | {w['test'][0]}→{w['test'][1]} | `{w['chosen']}` | "
                     f"{tm.get('trades')} / {_f(tm.get('total_r'))} | {sm.get('trades')} / {_f(sm.get('total_r'))} / "
                     f"{_f(sm.get('profit_factor'))} |")
        L.append("")

    if "sensitivity_in_sample" in r:
        L += ["## Parameter sensitivity (in-sample only, one parameter at a time)", "",
              "| Override | Trades | Total R | Avg R | Win rate | PF | Max DD |", "|---|---|---|---|---|---|---|"]
        for s in r["sensitivity_in_sample"]:
            L.append(f"| `{s['overrides'] or 'defaults'}` | {s['trades']} | {_f(s.get('total_r'))} | "
                     f"{_f(s.get('avg_r'), nd=3)} | {_f(s.get('win_rate'), True, 1)} | {_f(s.get('profit_factor'))} | "
                     f"{_f(s.get('max_drawdown'), True)} |")
        L += ["", "Sensitivity rows are diagnostics, not a search for a better parameter set: no value was changed "
              "because of them. Identical rows mean the parameter never changed a decision in this sample (e.g. "
              "swing trailing: with ~20-minute holding times a confirmed 5m swing rarely sits above the "
              "break-even stop, so it behaves like no trailing).", ""]

    for key, title in (("monte_carlo_oos", "Monte Carlo — out-of-sample trades"),
                       ("monte_carlo_walk_forward", "Monte Carlo — walk-forward OOS trades"),
                       ("monte_carlo_full", "Monte Carlo — full-period trades")):
        mc = r.get(key)
        if not mc:
            continue
        L += [f"## {title}", ""]
        if "note" in mc:
            L += [mc["note"], ""]
            continue
        L += [f"{mc['simulations']} simulations of {mc['n_trades']} trades at {mc['risk_fraction']:.2%} risk. "
              "Shuffle re-orders the same trades, so its final equity is fixed and only the drawdown path varies; "
              "bootstrap resamples trades with replacement.", "",
              "| Mode | Final equity p5 / p50 / p95 | Max DD p50 / p95 / p99 | P(loss) | P(DD ≥ limit) |",
              "|---|---|---|---|---|"]
        for mode in ("shuffle", "bootstrap"):
            x = mc[mode]
            fe, dd = x["final_equity"], x["max_drawdown"]
            L.append(f"| {mode} | {fe['p5']:.0f} / {fe['p50']:.0f} / {fe['p95']:.0f} | {dd['p50']:.1%} / "
                     f"{dd['p95']:.1%} / {dd['p99']:.1%} | {x['prob_loss']:.1%} | {x['prob_dd_breach']:.1%} |")
        L.append("")

    L += ["## Assumptions", ""]
    for k, v in r["assumptions"].items():
        L.append(f"- **{k}**: {v}")
    L.append("")
    return "\n".join(L)
