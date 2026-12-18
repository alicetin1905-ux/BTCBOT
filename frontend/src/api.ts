// Thin API client + shared formatting helpers.
/* eslint-disable @typescript-eslint/no-explicit-any */
export type Any = any;

export async function getJSON<T = Any>(path: string): Promise<T> {
  const r = await fetch(path);
  if (!r.ok) throw new Error(`${path}: HTTP ${r.status}`);
  return r.json();
}

export type TzMode = "local" | "UTC";

export function fmtTime(ms: number | null | undefined, tz: TzMode, withDate = true): string {
  if (!ms) return "–";
  const d = new Date(ms);
  const opts: Intl.DateTimeFormatOptions = {
    hour: "2-digit", minute: "2-digit", hour12: false,
    ...(withDate ? { month: "2-digit", day: "2-digit" } : {}),
    ...(tz === "UTC" ? { timeZone: "UTC" } : {}),
  };
  return d.toLocaleString(undefined, opts);
}

export function tzLabel(tz: TzMode): string {
  if (tz === "UTC") return "UTC";
  const off = -new Date().getTimezoneOffset() / 60;
  return `UTC${off >= 0 ? "+" : ""}${off}`;
}

export const num = (x: Any, d = 1) =>
  x === null || x === undefined || Number.isNaN(x) ? "–" : Number(x).toLocaleString(undefined, { minimumFractionDigits: d, maximumFractionDigits: d });

export const usd = (x: Any, d = 2) => (x === null || x === undefined ? "–" : `${x < 0 ? "-" : ""}$${num(Math.abs(x), d)}`);

export const pct = (x: Any, d = 2) => (x === null || x === undefined ? "–" : `${(x * 100).toFixed(d)}%`);

export const cls = (x: number | null | undefined) => (x === null || x === undefined ? "" : x > 0 ? "pos" : x < 0 ? "neg" : "");
