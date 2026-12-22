import { useEffect, useState } from "react";
import { cls, getJSON, num, pct, usd, type Any } from "../api";
import EquityChart from "./EquityChart";
import { Card } from "./Panels";

const ROWS: [string, string, (v: Any) => string][] = [
  ["Trades", "trades", (v) => String(v ?? 0)],
  ["Net PnL", "net_pnl", (v) => usd(v)],
  ["Return", "return_pct", (v) => pct(v)],
  ["Win rate", "win_rate", (v) => pct(v, 1)],
  ["Profit factor", "profit_factor", (v) => num(v, 2)],
  ["Expectancy / trade", "expectancy_usd", (v) => usd(v)],
  ["Avg R (net)", "avg_r", (v) => num(v, 3)],
  ["Total R (net)", "total_r", (v) => num(v, 2)],
  ["Max drawdown", "max_drawdown", (v) => pct(v)],
  ["Sharpe (daily, √365)", "sharpe", (v) => num(v, 2)],
  ["Sortino", "sortino", (v) => num(v, 2)],
  ["Max consecutive losses", "max_consecutive_losses", (v) => String(v ?? "–")],
  ["Avg holding (min)", "avg_holding_min", (v) => num(v, 0)],
];

function Breakdown({ title, data }: { title: string; data: Any }) {
  const entries = Object.entries<Any>(data ?? {});
  if (!entries.length) return null;
  return (
    <table className="mini">
      <thead><tr><th>{title}</th><th>Trades</th><th>Win%</th><th>PF</th><th>Avg R</th><th>Total R</th><th>Net</th></tr></thead>
      <tbody>
        {entries.map(([k, b]) => (
          <tr key={k}><td>{k}</td><td>{b.trades}</td><td>{pct(b.win_rate, 0)}</td><td>{num(b.profit_factor, 2)}</td>
            <td className={cls(b.avg_r)}>{num(b.avg_r, 2)}</td><td className={cls(b.total_r)}>{num(b.total_r, 2)}</td>
            <td className={cls(b.net_pnl)}>{usd(b.net_pnl)}</td></tr>
        ))}
      </tbody>
    </table>
  );
}

function MC({ title, mc }: { title: string; mc: Any }) {
  if (!mc) return null;
  if (!mc.shuffle) return <div className="muted small">{title}: {mc.note ?? "n/a"} ({mc.n_trades} trades)</div>;
  return (
    <table className="mini">
      <thead><tr><th>{title} ({mc.n_trades} trades, {mc.simulations} sims)</th><th>Final p5</th><th>p50</th><th>p95</th><th>DD p50</th><th>DD p95</th><th>P(loss)</th><th>P(DD ≥ limit)</th></tr></thead>
      <tbody>
        {["shuffle", "bootstrap"].map((m) => (
          <tr key={m}><td>{m}</td><td>{usd(mc[m].final_equity.p5)}</td><td>{usd(mc[m].final_equity.p50)}</td><td>{usd(mc[m].final_equity.p95)}</td>
            <td>{pct(mc[m].max_drawdown.p50)}</td><td>{pct(mc[m].max_drawdown.p95)}</td><td>{pct(mc[m].prob_loss, 1)}</td><td>{pct(mc[m].prob_dd_breach, 1)}</td></tr>
        ))}
      </tbody>
    </table>
  );
}

export default function Backtest() {
  const [rep, setRep] = useState<Any>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    getJSON("/api/backtest").then(setRep).catch((e) => setErr(String(e)));
  }, []);
  if (err) return <div className="card"><p className="muted">No backtest report available ({err}). Run <code>python -m dbpro.backtest.cli report</code>.</p></div>;
  if (!rep) return <div className="card muted">Loading report…</div>;
  const cols: [string, Any, string[]][] = [
    ["In-sample", rep.in_sample, rep.periods?.in_sample],
    ["Out-of-sample", rep.out_of_sample, rep.periods?.out_of_sample],
    ["Full period", rep.full, rep.periods?.full],
  ];
  if (rep.walk_forward) cols.push(["Walk-forward OOS", rep.walk_forward.oos_metrics, []]);
  return (
    <div className="bt">
      <div className="disclaimer">
        Historical simulation on Bybit public-archive 1m data with fees, slippage, spread and funding. Past results do not
        predict future results; nothing here is evidence of future profitability. AI filter disabled in backtests.
      </div>
      <Card title="Summary" right={<span className="muted small">generated {rep.generated_at?.slice(0, 16)} UTC</span>}>
        <table className="mini wide">
          <thead><tr><th />{cols.map(([n, , p]) => <th key={n}>{n}<br /><small className="muted">{p?.join(" → ")}</small></th>)}</tr></thead>
          <tbody>
            {ROWS.map(([label, key, f]) => (
              <tr key={key}><td>{label}</td>{cols.map(([n, m]) => <td key={n} className={["net_pnl", "total_r", "avg_r", "return_pct"].includes(key) ? cls(m?.[key]) : ""}>{f(m?.[key])}</td>)}</tr>
            ))}
            <tr><td>Fee+funding impact (R/trade)</td>{cols.map(([n, m]) => <td key={n}>{num(m?.costs?.fee_impact_r_per_trade, 3)}</td>)}</tr>
            <tr><td>Avg gross R (before costs)</td>{cols.map(([n, m]) => <td key={n} className={cls(m?.costs?.avg_gross_r)}>{num(m?.costs?.avg_gross_r, 3)}</td>)}</tr>
          </tbody>
        </table>
      </Card>
      {rep.equity_curve && <Card title="Equity curve — full period"><EquityChart data={rep.equity_curve} height={260} /></Card>}
      <div className="grid2">
        <Card title="Breakdown (full period)">
          <Breakdown title="Direction" data={rep.full?.long_short} />
          <Breakdown title="Strategy" data={rep.full?.by_strategy} />
          <Breakdown title="Trend regime" data={rep.full?.by_regime_trend} />
          <Breakdown title="Volatility" data={rep.full?.by_regime_vol} />
          <Breakdown title="Score bucket" data={rep.full?.score_calibration} />
          <div className="small muted">Exit reasons: {Object.entries<Any>(rep.full?.by_exit_reason ?? {}).map(([k, v]) => `${k} ${v}`).join(" · ")}</div>
        </Card>
        <Card title="Robustness">
          <MC title="MC out-of-sample" mc={rep.monte_carlo_oos} />
          <MC title="MC full" mc={rep.monte_carlo_full} />
          <MC title="MC walk-forward OOS" mc={rep.monte_carlo_walk_forward} />
          {rep.walk_forward && (
            <table className="mini">
              <thead><tr><th>WF test window</th><th>Chosen params</th><th>Train R</th><th>Test trades</th><th>Test R</th></tr></thead>
              <tbody>
                {rep.walk_forward.windows.map((w: Any, i: number) => (
                  <tr key={i}><td>{w.test.join(" → ")}</td><td className="small">{Object.entries<Any>(w.chosen ?? {}).map(([k, v]) => `${k.split(".").pop()}=${v}`).join(", ")}</td>
                    <td className={cls(w.train_metrics?.total_r)}>{num(w.train_metrics?.total_r, 2)}</td><td>{w.test_metrics?.trades ?? 0}</td>
                    <td className={cls(w.test_metrics?.total_r)}>{num(w.test_metrics?.total_r, 2)}</td></tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
      </div>
      {rep.sensitivity_in_sample && (
        <Card title="Parameter sensitivity (in-sample only, one at a time)">
          <table className="mini wide">
            <thead><tr><th>Override</th><th>Trades</th><th>Win%</th><th>PF</th><th>Total R</th><th>Max DD</th></tr></thead>
            <tbody>
              {rep.sensitivity_in_sample.map((s: Any, i: number) => (
                <tr key={i}><td>{Object.entries<Any>(s.overrides ?? {}).map(([k, v]) => `${k}=${v}`).join(", ") || "baseline"}</td>
                  <td>{s.trades ?? 0}</td><td>{pct(s.win_rate, 0)}</td><td>{num(s.profit_factor, 2)}</td>
                  <td className={cls(s.total_r)}>{num(s.total_r, 2)}</td><td>{pct(s.max_drawdown)}</td></tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}
    </div>
  );
}
