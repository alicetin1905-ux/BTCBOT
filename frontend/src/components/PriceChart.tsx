import { useEffect, useRef } from "react";
import {
  CandlestickSeries, ColorType, createChart, createSeriesMarkers, CrosshairMode, HistogramSeries, LineSeries, LineStyle,
  type IChartApi, type IPriceLine, type ISeriesApi, type ISeriesMarkersPluginApi, type SeriesMarker, type Time,
  type UTCTimestamp,
} from "lightweight-charts";
import { getJSON, type Any, type TzMode } from "../api";

const LEVEL_COLORS: Record<string, string> = {
  CDH: "#f0b90b", CDL: "#f0b90b", PDH: "#3b82f6", PDL: "#3b82f6", PWH: "#a855f7", PWL: "#a855f7",
  SESH: "#64748b", SESL: "#64748b",
};

interface Props {
  tf: string;
  tz: TzMode;
  state: Any;
  trades: Any[];
  barVersion: number;
  livePartial: Any;
}

function tzFormatter(tz: TzMode) {
  return (t: number) => {
    const d = new Date(t * 1000);
    return d.toLocaleString(undefined, {
      month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false,
      ...(tz === "UTC" ? { timeZone: "UTC" } : {}),
    });
  };
}

export default function PriceChart({ tf, tz, state, trades, barVersion, livePartial }: Props) {
  const el = useRef<HTMLDivElement>(null);
  const chart = useRef<IChartApi | null>(null);
  const s = useRef<Record<string, ISeriesApi<Any>>>({});
  const markers = useRef<ISeriesMarkersPluginApi<Time> | null>(null);
  const lines = useRef<IPriceLine[]>([]);
  const tfSec = useRef(300);
  const lastBarTime = useRef(0);

  // create chart once
  useEffect(() => {
    if (!el.current) return;
    const c = createChart(el.current, {
      layout: { background: { type: ColorType.Solid, color: "#0b0e14" }, textColor: "#8b95a7", fontSize: 11 },
      grid: { vertLines: { color: "#151b26" }, horzLines: { color: "#151b26" } },
      crosshair: { mode: CrosshairMode.Normal },
      rightPriceScale: { borderColor: "#1e2633" },
      timeScale: { borderColor: "#1e2633", timeVisible: true, secondsVisible: false },
      autoSize: true,
    });
    s.current.candles = c.addSeries(CandlestickSeries, {
      upColor: "#16c784", downColor: "#ea3943", borderVisible: false, wickUpColor: "#16c784", wickDownColor: "#ea3943",
    });
    s.current.volume = c.addSeries(HistogramSeries, { priceFormat: { type: "volume" }, priceScaleId: "vol", lastValueVisible: false, priceLineVisible: false });
    c.priceScale("vol").applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
    s.current.ema20 = c.addSeries(LineSeries, { color: "#f97316", lineWidth: 1, priceLineVisible: false, lastValueVisible: false });
    s.current.ema50 = c.addSeries(LineSeries, { color: "#22d3ee", lineWidth: 1, priceLineVisible: false, lastValueVisible: false });
    s.current.ema200 = c.addSeries(LineSeries, { color: "#e879f9", lineWidth: 2, priceLineVisible: false, lastValueVisible: false });
    s.current.vwap = c.addSeries(LineSeries, { color: "#94a3b8", lineWidth: 1, lineStyle: LineStyle.Dotted, priceLineVisible: false, lastValueVisible: false });
    markers.current = createSeriesMarkers(s.current.candles, []);
    chart.current = c;
    return () => {
      c.remove();
      chart.current = null;
      s.current = {};
    };
  }, []);

  // timezone-aware axis labels
  useEffect(() => {
    const f = tzFormatter(tz);
    chart.current?.applyOptions({
      localization: { timeFormatter: (t: Time) => f(t as number) },
      timeScale: {
        tickMarkFormatter: (t: Time) => {
          const d = new Date((t as number) * 1000);
          return d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit", hour12: false, ...(tz === "UTC" ? { timeZone: "UTC" } : {}) });
        },
      },
    });
  }, [tz]);

  // load candles on timeframe change and when a new bar closes
  useEffect(() => {
    let cancelled = false;
    getJSON(`/api/candles?tf=${tf}&limit=600`).then((d: Any) => {
      if (cancelled || !s.current.candles) return;
      tfSec.current = d.tf_seconds;
      const bars = d.bars as Any[];
      const all = d.partial ? [...bars, d.partial] : bars;
      s.current.candles.setData(all.map((b) => ({ time: b.time as UTCTimestamp, open: b.open, high: b.high, low: b.low, close: b.close })));
      s.current.volume.setData(all.map((b) => ({ time: b.time as UTCTimestamp, value: b.volume, color: b.close >= b.open ? "#16c78455" : "#ea394355" })));
      for (const k of ["ema20", "ema50", "ema200", "vwap"]) {
        s.current[k].setData(bars.filter((b) => b[k] != null).map((b) => ({ time: b.time as UTCTimestamp, value: b[k] })));
      }
      lastBarTime.current = all.length ? all[all.length - 1].time : 0;
    }).catch(() => undefined);
    return () => { cancelled = true; };
  }, [tf, barVersion]);

  // live update of the forming candle (1m partial from the exchange stream)
  useEffect(() => {
    if (!livePartial || !s.current.candles) return;
    const t = Math.floor(Number(livePartial.start) / 1000 / tfSec.current) * tfSec.current;
    if (t < lastBarTime.current) return;
    const close = Number(livePartial.close);
    if (tf === "1m") {
      s.current.candles.update({ time: t as UTCTimestamp, open: Number(livePartial.open), high: Number(livePartial.high), low: Number(livePartial.low), close });
    } else {
      const data = s.current.candles.data();
      const last = data[data.length - 1] as Any;
      if (last && last.time === t) {
        s.current.candles.update({ ...last, high: Math.max(last.high, close), low: Math.min(last.low, close), close });
      }
    }
  }, [livePartial, tf]);

  // levels, retest zones, SL/TP lines, markers
  useEffect(() => {
    const cs = s.current.candles;
    if (!cs || !state?.market) return;
    lines.current.forEach((l) => cs.removePriceLine(l));
    lines.current = [];
    const add = (price: number, color: string, title: string, style: LineStyle = LineStyle.Dashed, width = 1) =>
      price && lines.current.push(cs.createPriceLine({ price, color, lineWidth: width as 1, lineStyle: style, axisLabelVisible: true, title }));
    const lv = state.market.levels?.levels ?? {};
    for (const [name, l] of Object.entries<Any>(lv)) add(l.price, LEVEL_COLORS[name] ?? "#64748b", name, LineStyle.Dashed);
    for (const st of state.setups ?? []) {
      add(st.zone_high, "#38bdf8", "retest", LineStyle.Dotted);
      add(st.zone_low, "#38bdf8", "zone", LineStyle.Dotted);
    }
    for (const p of state.positions ?? []) {
      add(p.entry_price, "#e2e8f0", `ENTRY ${p.direction}`, LineStyle.Solid, 2);
      add(p.stop, "#ea3943", "SL", LineStyle.Solid, 2);
      p.targets.forEach((t: Any, i: number) => !t.filled && add(t.price, "#16c784", `TP${i + 1}`, LineStyle.Solid));
    }
    const sec = tfSec.current;
    const snap = (ms: number) => (Math.floor(ms / 1000 / sec) * sec) as UTCTimestamp;
    const mk: SeriesMarker<Time>[] = [];
    for (const b of state.recent_breakouts ?? []) {
      const long = b.direction === "LONG";
      mk.push({ time: snap(b.bar_ts), position: long ? "aboveBar" : "belowBar", color: b.accepted ? "#f0b90b" : "#475569",
        shape: long ? "arrowUp" : "arrowDown", text: b.accepted ? `BO ${b.level.name}` : "" });
    }
    for (const t of [...(trades ?? []), ...(state.positions ?? [])]) {
      const long = t.direction === "LONG";
      mk.push({ time: snap(t.entry_ts), position: long ? "belowBar" : "aboveBar", color: "#e2e8f0", shape: "circle", text: `${long ? "BUY" : "SELL"}` });
      if (t.exit_ts) mk.push({ time: snap(t.exit_ts), position: long ? "aboveBar" : "belowBar", color: t.net_pnl > 0 ? "#16c784" : "#ea3943", shape: "square", text: t.exit_reason });
    }
    mk.sort((a, b) => (a.time as number) - (b.time as number));
    markers.current?.setMarkers(mk);
  }, [state, trades, barVersion]);

  return <div className="chart" ref={el} />;
}
