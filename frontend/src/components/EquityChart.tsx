import { useEffect, useRef } from "react";
import { AreaSeries, ColorType, createChart, type IChartApi, type ISeriesApi, type UTCTimestamp } from "lightweight-charts";

export default function EquityChart({ data, height = 180 }: { data: { time: number; value: number }[]; height?: number }) {
  const el = useRef<HTMLDivElement>(null);
  const chart = useRef<IChartApi | null>(null);
  const series = useRef<ISeriesApi<"Area"> | null>(null);

  useEffect(() => {
    if (!el.current) return;
    const c = createChart(el.current, {
      layout: { background: { type: ColorType.Solid, color: "transparent" }, textColor: "#8b95a7", fontSize: 10 },
      grid: { vertLines: { visible: false }, horzLines: { color: "#151b26" } },
      rightPriceScale: { borderVisible: false },
      timeScale: { borderVisible: false },
      autoSize: true,
    });
    series.current = c.addSeries(AreaSeries, { lineColor: "#3b82f6", topColor: "#3b82f633", bottomColor: "#3b82f605", lineWidth: 2 });
    chart.current = c;
    return () => c.remove();
  }, []);

  useEffect(() => {
    if (!series.current) return;
    const seen = new Set<number>();
    const pts = data
      .filter((d) => (seen.has(d.time) ? false : (seen.add(d.time), true)))
      .sort((a, b) => a.time - b.time)
      .map((d) => ({ time: d.time as UTCTimestamp, value: d.value }));
    series.current.setData(pts);
    chart.current?.timeScale().fitContent();
  }, [data]);

  return <div ref={el} style={{ height, width: "100%" }} />;
}
