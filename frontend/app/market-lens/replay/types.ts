export type Candle = [number, number, number, number];
export type Prompt = { id: number; prior: Candle[]; spy: Candle[] | null; bars: (Candle | null)[] };
export type Scene = Prompt & { day: string; symbol: string; prevDay: string };
export type Direction = 1 | -1;
export type Choice = {
  id: number;
  kind: "trade" | "pass" | "known";
  side: Direction | null;
  level: number | null;
  note: string;
  locked: string;
};
export type Plan = { side: Direction; level: number; cross: Direction };
export type Leg = {
  plan: Plan | null;
  status: "Pass" | "Recognized" | "No trigger" | "Missing" | "Filled";
  confirm?: number;
  entry?: number;
  exit?: number;
  from?: number;
  to?: number;
  gross?: number;
  best?: number;
  worst?: number;
  net: number | null;
  stress: number | null;
};
export type Row = {
  d: Scene;
  t: Choice;
  a: Leg;
  b: Leg;
  parts: { pass: number; level: number; bias: number } | null;
  delta: number | null;
  delta6: number | null;
};
export type Summary = {
  finished: boolean;
  n: number;
  weeks: number;
  trades: number;
  wins: number;
  ci: [[number, number], [number, number]] | null;
  enough: boolean;
  qualifies: boolean;
  dd: number;
  passes: number;
  known: number;
  unpriced: number;
  baselineFills: number;
  stress: number | null;
  stressDiff: number | null;
  first: number | null;
  second: number | null;
  trimmed: number | null;
  own: number | null;
  diff: number | null;
  base: number | null;
  pass: number | null;
  level: number | null;
  bias: number | null;
};
export type Study = { current: Prompt | null; rows: Row[]; summary: Summary };

export function facts(d: Prompt) {
  const bars = d.bars.slice(0, 15) as Candle[];
  const hi = Math.max(...bars.map((b) => b[1]));
  const lo = Math.min(...bars.map((b) => b[2]));
  const last = bars[14][3];
  return {
    bars,
    hi,
    lo,
    last,
    prevHigh: Math.max(...d.prior.map((b) => b[1])),
    prevLow: Math.min(...d.prior.map((b) => b[2])),
    prevClose: d.prior[12][3],
  };
}

export function crossing(d: Prompt, level: number): Direction | null {
  if (!Number.isFinite(level) || level <= 0 || level > 1e7) return null;
  const { last, hi, lo } = facts(d);
  if (level > last) return 1;
  if (level < last) return -1;
  if (hi === lo) return null;
  return level === hi ? 1 : level === lo ? -1 : null;
}
