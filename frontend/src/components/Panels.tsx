import { cls, fmtTime, num, pct, usd, type Any, type TzMode } from "../api";

export function Card({ title, children, right }: { title: string; children: React.ReactNode; right?: React.ReactNode }) {
  return (
    <section className="card">
      <header><h3>{title}</h3>{right}</header>
      {children}
    </section>
  );
}

const Row = ({ k, v, c }: { k: string; v: React.ReactNode; c?: string }) => (
  <div className="row"><span className="k">{k}</span><span className={`v ${c ?? ""}`}>{v}</span></div>
);

export function LevelsCard({ state }: { state: Any }) {
  const lv = state?.market?.levels?.levels ?? {};
  const price = state?.ticker?.last;
  const items = ["CDH", "CDL", "PDH", "PDL", "PWH", "PWL", "SESH", "SESL"];
  return (
    <Card title="Levels">
      {items.map((n) => {
        const l = lv[n];
        const dist = l && price ? ((price - l.price) / l.price) * 100 : null;
        return <Row key={n} k={l?.label ?? n} v={<>{num(l?.price)} <small className={cls(dist)}>{dist === null ? "" : `${dist > 0 ? "+" : ""}${dist.toFixed(2)}%`}</small></>} />;
      })}
      <Row k="VWAP (UTC day)" v={num(state?.market?.vwap)} />
      <Row k="Session" v={`${state?.market?.levels?.session ?? "–"}  H ${num(state?.market?.levels?.session_high)} / L ${num(state?.market?.levels?.session_low)}`} />
    </Card>
  );
}

export function RegimeCard({ state }: { state: Any }) {
  const r = state?.market?.regime ?? {};
  const st = state?.market?.structure ?? {};
  const tfx = state?.market?.tf ?? {};
  return (
    <Card title="Market regime">
      <div className="badges">
        <span className={`badge ${r.trend?.includes("UP") ? "pos" : r.trend?.includes("DOWN") ? "neg" : ""}`}>{r.trend ?? "–"}</span>
        <span className="badge">{r.volatility ?? "–"}</span>
        <span className="badge">ADX {num(r.adx, 1)}</span>
      </div>
      <table className="mini">
        <thead><tr><th>TF</th><th>EMA20</th><th>EMA50</th><th>EMA200</th><th>RSI</th><th>Struct</th></tr></thead>
        <tbody>
          {["5m", "15m", "1h", "4h"].map((tf) => {
            const x = tfx[tf] ?? {};
            return (
              <tr key={tf}><td>{tf}</td><td>{num(x.ema20, 0)}</td><td>{num(x.ema50, 0)}</td>
                <td>{num(x.ema200, 0)}</td><td>{num(x.rsi, 0)}</td><td>{st[tf] ?? "–"}</td></tr>
            );
          })}
        </tbody>
      </table>
    </Card>
  );
}

export function SetupCard({ state, tz }: { state: Any; tz: TzMode }) {
  const setups: Any[] = state?.setups ?? [];
  const bos: Any[] = state?.recent_breakouts ?? [];
  return (
    <Card title="Breakout / pullback state">
      {setups.length === 0 && <div className="muted">No active setup — monitoring levels.</div>}
      {setups.map((s) => (
        <div key={s.id} className="setup">
          <div className="badges">
            <span className={`badge ${s.direction === "LONG" ? "pos" : "neg"}`}>{s.direction}</span>
            <span className="badge warn">{s.state}</span>
            <span className="badge">{s.level.name} {num(s.level.price)}</span>
          </div>
          <Row k="Retest zone" v={`${num(s.zone_low)} – ${num(s.zone_high)}`} />
          <Row k="Bars waited / max ext." v={`${s.bars} / ${num(s.max_extension)}`} />
          <Row k="Pullback extreme" v={num(s.pullback_extreme)} />
        </div>
      ))}
      <h4>Recent breakouts</h4>
      <table className="mini">
        <tbody>
          {bos.slice(0, 6).map((b) => (
            <tr key={b.id}>
              <td>{fmtTime(b.ts, tz)}</td><td className={b.direction === "LONG" ? "pos" : "neg"}>{b.direction}</td>
              <td>{b.level.name}</td><td>Q {num(b.quality, 0)}</td>
              <td className={b.accepted ? "pos" : "muted"}>{b.accepted ? "valid" : b.reject_reasons.slice(0, 2).join(", ")}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </Card>
  );
}

export function SignalCard({ state, tz }: { state: Any; tz: TzMode }) {
  const rec = state?.last_signal;
  const sig = rec?.signal;
  const cfg = state?.config?.score ?? {};
  if (!sig) return <Card title="Setup score & plan"><div className="muted">No signal yet.</div></Card>;
  const parts: [string, number][] = [["breakout", 20], ["volume", 15], ["pullback", 20], ["structure", 15], ["momentum", 10], ["liquidity", 10], ["rr", 10]];
  return (
    <Card title="Setup score & plan" right={<span className="muted">{fmtTime(sig.ts, tz)}</span>}>
      <div className="score">
        <div className={`big ${sig.score >= (cfg.high_quality_from ?? 85) ? "pos" : sig.score >= (cfg.min_score_to_trade ?? 75) ? "warn" : "neg"}`}>{num(sig.score, 1)}</div>
        <div>
          <div className="badges"><span className="badge">{sig.grade}</span><span className="badge">{sig.strategy}</span>
            <span className={`badge ${sig.direction === "LONG" ? "pos" : "neg"}`}>{sig.direction}</span></div>
          <div className="muted small">Status: {rec.status} {rec.reasons?.length ? `— ${rec.reasons.join(", ")}` : ""}</div>
          <div className="muted small">Score ranks quality; it is not a win probability.</div>
        </div>
      </div>
      {parts.map(([k, max]) => (
        <div key={k} className="bar"><span>{k}</span><div><i style={{ width: `${((sig.score_breakdown?.[k] ?? 0) / max) * 100}%` }} /></div><b>{num(sig.score_breakdown?.[k], 1)}/{max}</b></div>
      ))}
      <Row k="Entry (ref)" v={num(sig.entry_ref)} />
      <Row k="Stop loss" v={num(sig.stop)} c="neg" />
      {sig.targets.map((t: number, i: number) => <Row key={i} k={`TP${i + 1}`} v={num(t)} c="pos" />)}
      <Row k="Room to opposing level" v={sig.room_r ? `${num(sig.room_r, 2)} R` : "open"} />
    </Card>
  );
}

export function AICard({ state, tz }: { state: Any; tz: TzMode }) {
  const ai = state?.ai ?? {};
  const last = ai.recent?.[0];
  const p = last?.payload ?? {};
  return (
    <Card title="AI analysis" right={<span className="badge">{ai.mode === "off" ? "disabled" : ai.mode}</span>}>
      {ai.mode === "off" && <div className="muted small">The AI filter is off; deterministic rules decide. Enable with <code>ai.mode: filter</code> and an Anthropic API key.</div>}
      {last ? (
        <>
          <div className="badges">
            <span className={`badge ${p.decision === "REJECT" ? "neg" : p.decision === "APPROVE" ? "pos" : "warn"}`}>{p.decision}</span>
            <span className="badge">risk ×{num(p.risk_multiplier, 2)}</span>
            <span className="badge">{p.source}</span>
            {p.regime && <span className="badge">{p.regime}</span>}
            {p.fakeout_risk && <span className="badge">fakeout {p.fakeout_risk}</span>}
          </div>
          <ul className="reasons">{(p.reasons ?? []).map((r: string, i: number) => <li key={i}>{r}</li>)}</ul>
          {p.data_issues?.length > 0 && <div className="neg small">Data issues: {p.data_issues.join("; ")}</div>}
          <div className="muted small">{fmtTime(last.ts, tz)} · {num(p.latency_ms, 0)} ms {p.error ? `· ${p.error}` : ""}</div>
        </>
      ) : <div className="muted">No AI review yet.</div>}
    </Card>
  );
}

export function PositionsCard({ state, tz }: { state: Any; tz: TzMode }) {
  const ps: Any[] = state?.positions ?? [];
  return (
    <Card title={`Open paper positions (${ps.length})`}>
      {ps.length === 0 && <div className="muted">Flat.</div>}
      {ps.map((p) => (
        <div key={p.id} className="setup">
          <div className="badges">
            <span className={`badge ${p.direction === "LONG" ? "pos" : "neg"}`}>{p.direction}</span>
            <span className="badge">{p.strategy}</span><span className="badge">score {num(p.score, 0)}</span>
            {p.be_moved && <span className="badge warn">BE</span>}{p.trailing_active && <span className="badge warn">trailing</span>}
          </div>
          <Row k="Entry" v={`${num(p.entry_price)} @ ${fmtTime(p.entry_ts, tz)}`} />
          <Row k="Stop (initial)" v={`${num(p.stop)} (${num(p.initial_stop)})`} c="neg" />
          <Row k="Targets" v={p.targets.map((t: Any, i: number) => `${t.filled ? "✓" : ""}TP${i + 1} ${num(t.price)}`).join("  ")} />
          <Row k="Qty / remaining" v={`${p.qty} / ${p.remaining} BTC`} />
          <Row k="Risk / leverage / margin" v={`${usd(p.risk_amount)} / ${p.leverage}x / ${usd(p.margin)}`} />
          <Row k="Unrealized" v={usd(p.unrealized)} c={cls(p.unrealized)} />
          <Row k="Net PnL (R)" v={`${usd(p.net_pnl)} (${num(p.r_multiple, 2)}R)`} c={cls(p.net_pnl)} />
        </div>
      ))}
    </Card>
  );
}

export function AccountCard({ state, perf }: { state: Any; perf: Any }) {
  const a = state?.account ?? {};
  const r = state?.risk ?? {};
  const m = perf?.metrics ?? {};
  const locks = Object.entries<Any>(r.locks ?? {});
  return (
    <Card title="Account & risk (paper)">
      <Row k="Equity / balance" v={`${usd(a.equity)} / ${usd(a.balance)}`} />
      <Row k="Unrealized PnL" v={usd(a.unrealized)} c={cls(a.unrealized)} />
      <Row k="Realized PnL (all)" v={usd(m.net_pnl ?? 0)} c={cls(m.net_pnl)} />
      <Row k="Daily PnL" v={`${usd(r.day_pnl)} (${pct(r.day_pnl_pct)})`} c={cls(r.day_pnl)} />
      <Row k="Weekly PnL" v={`${usd(r.week_pnl)} (${pct(r.week_pnl_pct)})`} c={cls(r.week_pnl)} />
      <Row k="Drawdown / max seen" v={`${pct(r.drawdown)} / ${pct(r.max_drawdown_seen)}`} />
      <Row k="Margin used / free" v={`${usd(a.used_margin)} / ${usd(a.free_margin)}`} />
      <Row k="Risk per trade / leverage" v={`${pct(a.risk_per_trade, 1)} / ${a.leverage}x`} />
      <Row k="Entries today / consec. losses" v={`${r.entries_today ?? 0} / ${r.consecutive_losses ?? 0}`} />
      {locks.length > 0 ? (
        <div className="lock">{locks.map(([n, l]) => <div key={n}>⛔ {n}: {l.reason} (until {l.until})</div>)}</div>
      ) : <div className="muted small">No risk locks active.</div>}
    </Card>
  );
}

export function TradesTable({ trades, tz }: { trades: Any[]; tz: TzMode }) {
  return (
    <Card title={`Trade history (${trades.length})`}>
      <div className="scroll">
        <table className="mini wide">
          <thead><tr><th>Entry</th><th>Exit</th><th>Side</th><th>Strategy</th><th>Entry px</th><th>Qty</th><th>Exit reason</th><th>Fees</th><th>Net PnL</th><th>R</th><th>Score</th></tr></thead>
          <tbody>
            {trades.map((t) => (
              <tr key={t.id}>
                <td>{fmtTime(t.entry_ts, tz)}</td><td>{fmtTime(t.exit_ts, tz)}</td>
                <td className={t.direction === "LONG" ? "pos" : "neg"}>{t.direction}</td><td>{t.strategy}</td>
                <td>{num(t.entry_price)}</td><td>{t.qty}</td><td>{t.exit_reason}</td><td>{usd(t.fees)}</td>
                <td className={cls(t.net_pnl)}>{usd(t.net_pnl)}</td><td className={cls(t.r_multiple)}>{num(t.r_multiple, 2)}</td><td>{num(t.score, 0)}</td>
              </tr>
            ))}
            {trades.length === 0 && <tr><td colSpan={11} className="muted">No closed paper trades yet.</td></tr>}
          </tbody>
        </table>
      </div>
    </Card>
  );
}
