import { useCallback, useEffect, useRef, useState } from "react";
import { fmtTime, getJSON, num, tzLabel, type Any, type TzMode } from "./api";
import Backtest from "./components/Backtest";
import EquityChart from "./components/EquityChart";
import { AccountCard, AICard, Card, LevelsCard, PositionsCard, RegimeCard, SetupCard, SignalCard, TradesTable } from "./components/Panels";
import PriceChart from "./components/PriceChart";

const TFS = ["1m", "5m", "15m", "1h", "4h", "1d"];

function useLocalStorage<T>(key: string, init: T): [T, (v: T) => void] {
  const [v, setV] = useState<T>(() => {
    try {
      const s = localStorage.getItem(key);
      return s ? (JSON.parse(s) as T) : init;
    } catch {
      return init;
    }
  });
  const set = (x: T) => {
    setV(x);
    localStorage.setItem(key, JSON.stringify(x));
  };
  return [v, set];
}

export default function App() {
  const [tab, setTab] = useLocalStorage<"live" | "backtest">("dbp.tab", "live");
  const [tz, setTz] = useLocalStorage<TzMode>("dbp.tz", "local");
  const [tf, setTf] = useLocalStorage("dbp.tf", "5m");
  const [state, setState] = useState<Any>(null);
  const [trades, setTrades] = useState<Any[]>([]);
  const [perf, setPerf] = useState<Any>(null);
  const [events, setEvents] = useState<Any[]>([]);
  const [apiErr, setApiErr] = useState<string | null>(null);
  const [wsUp, setWsUp] = useState(false);
  const [tick, setTick] = useState<Any>(null);
  const [barVersion, setBarVersion] = useState(0);
  const wsRef = useRef<WebSocket | null>(null);

  const refresh = useCallback(async () => {
    try {
      setState(await getJSON("/api/state"));
      setApiErr(null);
    } catch (e) {
      setApiErr(String(e));
    }
  }, []);
  const refreshSlow = useCallback(async () => {
    try {
      const [t, p, ev] = await Promise.all([getJSON("/api/trades?limit=300"), getJSON("/api/performance"), getJSON("/api/events?limit=60")]);
      setTrades(t);
      setPerf(p);
      setEvents(ev);
    } catch {
      /* surfaced through the state poll */
    }
  }, []);

  useEffect(() => {
    refresh();
    refreshSlow();
    const a = setInterval(refresh, 2000);
    const b = setInterval(refreshSlow, 15000);
    return () => {
      clearInterval(a);
      clearInterval(b);
    };
  }, [refresh, refreshSlow]);

  // live push channel with automatic reconnect
  useEffect(() => {
    let closed = false;
    let retry: ReturnType<typeof setTimeout>;
    const connect = () => {
      const proto = location.protocol === "https:" ? "wss" : "ws";
      const ws = new WebSocket(`${proto}://${location.host}/ws`);
      wsRef.current = ws;
      ws.onopen = () => setWsUp(true);
      ws.onclose = () => {
        setWsUp(false);
        if (!closed) retry = setTimeout(connect, 2000);
      };
      ws.onmessage = (ev) => {
        const msg = JSON.parse(ev.data);
        if (msg.type === "tick") setTick(msg.payload);
        else if (msg.type === "bar") {
          if (msg.payload.ts % 300000 === 0) setBarVersion((v) => v + 1);
        } else {
          setEvents((e) => [msg, ...e].slice(0, 100));
          if (["trade_open", "trade_close", "tp_fill", "signal", "lock", "unlock", "setup", "breakout"].includes(msg.type)) {
            refresh();
            if (msg.type.startsWith("trade")) refreshSlow();
          }
        }
      };
    };
    connect();
    return () => {
      closed = true;
      clearTimeout(retry);
      wsRef.current?.close();
    };
  }, [refresh, refreshSlow]);

  const price = tick?.price ?? state?.ticker?.last;
  const conn = state?.connection ?? {};
  const critical = conn.critical;
  const phase = tick?.phase ?? state?.phase ?? "OFFLINE";

  return (
    <div className="app">
      <header className="top">
        <div className="brand">DAILY BREAKOUT <b>PRO</b></div>
        <span className="badge paper">PAPER</span>
        <div className="price">{state?.symbol ?? "BTCUSDT"} <b>{num(price, 1)}</b></div>
        <div className="small muted">bid {num(tick?.bid ?? state?.ticker?.bid, 1)} · ask {num(tick?.ask ?? state?.ticker?.ask, 1)} · mark {num(tick?.mark ?? state?.ticker?.mark, 1)}</div>
        <div className="small muted">funding {state?.ticker?.funding_rate != null ? (state.ticker.funding_rate * 100).toFixed(4) + "%" : "–"}</div>
        <div className="spacer" />
        <div className="status">
          <span className={`dot ${phase === "RUNNING" && !critical ? "ok" : critical ? "bad" : "warn"}`} />
          {phase}
          <span className="muted small"> · exch WS {conn.ws ? "up" : "down"} ({conn.reconnects ?? 0} reconnects) · ticker {num(conn.ticker_age_s, 1)}s · UI {wsUp ? "live" : "polling"}</span>
        </div>
        <div className="seg">
          <button className={tz === "local" ? "on" : ""} onClick={() => setTz("local")}>Local ({tzLabel("local")})</button>
          <button className={tz === "UTC" ? "on" : ""} onClick={() => setTz("UTC")}>UTC</button>
        </div>
        <div className="seg">
          <button className={tab === "live" ? "on" : ""} onClick={() => setTab("live")}>Live</button>
          <button className={tab === "backtest" ? "on" : ""} onClick={() => setTab("backtest")}>Backtest</button>
        </div>
      </header>

      {apiErr && <div className="alert">API unreachable: {apiErr}</div>}
      {critical && <div className="alert">CRITICAL DATA FAILURE: {critical} — new entries blocked until data recovers.</div>}
      {(conn.warnings ?? []).map((w: string, i: number) => <div key={i} className="warnbar">{w}</div>)}

      {tab === "backtest" ? <Backtest /> : (
        <main className="grid">
          <div className="col-main">
            <section className="card chartcard">
              <header>
                <div className="seg">{TFS.map((x) => <button key={x} className={tf === x ? "on" : ""} onClick={() => setTf(x)}>{x}</button>)}</div>
                <div className="legend small">
                  <span style={{ color: "#f0b90b" }}>■ CDH/CDL</span><span style={{ color: "#3b82f6" }}>■ PDH/PDL</span>
                  <span style={{ color: "#a855f7" }}>■ PWH/PWL</span><span style={{ color: "#64748b" }}>■ Session</span>
                  <span style={{ color: "#f97316" }}>— EMA20</span><span style={{ color: "#22d3ee" }}>— EMA50</span>
                  <span style={{ color: "#e879f9" }}>— EMA200</span><span style={{ color: "#94a3b8" }}>┄ VWAP</span>
                  <span className="muted">times: {tzLabel(tz)}</span>
                </div>
              </header>
              <PriceChart tf={tf} tz={tz} state={state} trades={trades} barVersion={barVersion} livePartial={tick?.partial} />
            </section>
            <div className="grid3">
              <SignalCard state={state} tz={tz} />
              <SetupCard state={state} tz={tz} />
              <AICard state={state} tz={tz} />
            </div>
            <PositionsCard state={state} tz={tz} />
            <TradesTable trades={trades} tz={tz} />
          </div>
          <aside className="col-side">
            <AccountCard state={state} perf={perf} />
            <Card title="Equity (paper)"><EquityChart data={perf?.equity ?? []} /></Card>
            <LevelsCard state={state} />
            <RegimeCard state={state} />
            <Card title="Event log">
              <div className="events">
                {events.map((e, i) => (
                  <div key={i} className={`ev ev-${e.type}`}>
                    <span className="muted">{fmtTime(e.ts, tz)}</span> <b>{e.type}</b>{" "}
                    {e.payload?.message ?? e.payload?.reason ?? e.payload?.name ?? e.payload?.status ?? ""}
                  </div>
                ))}
              </div>
            </Card>
          </aside>
        </main>
      )}
      <footer className="small muted">
        Paper trading only — no orders are sent to any exchange. Daily levels use UTC day boundaries. Setup scores rank
        quality and are not win probabilities.
      </footer>
    </div>
  );
}
