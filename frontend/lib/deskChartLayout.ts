import { DESK_TIMEFRAMES, type DeskTimeframe } from "@/lib/desk";

/*
 * The desk chart's layout per ticker (docs/copilot-lab.md § The desk): the timeframe he last used on a ticker and the
 * side chart beside it (another timeframe of the same ticker, on a wide screen), kept in this browser. A ticker with no
 * layout yet keeps whatever the chart shows now, so moving between new names never jumps.
 */

export type DeskChartLayout = { timeframe: DeskTimeframe; side: DeskTimeframe | null };

export const DESK_LAYOUTS_KEY = "desk.chart.layouts.v1";
/** Enough for every name he trades; the oldest is dropped past it. */
const MAX_LAYOUTS = 60;

const isTimeframe = (value: unknown): value is DeskTimeframe => (DESK_TIMEFRAMES as readonly unknown[]).includes(value);

export function readLayouts(): Record<string, DeskChartLayout> {
  try {
    const raw = JSON.parse(window.localStorage.getItem(DESK_LAYOUTS_KEY) ?? "{}");
    if (!raw || typeof raw !== "object") return {};
    const out: Record<string, DeskChartLayout> = {};
    for (const [symbol, value] of Object.entries(raw as Record<string, Partial<DeskChartLayout>>)) {
      if (!value || !isTimeframe(value.timeframe)) continue;
      const side = isTimeframe(value.side) && value.side !== value.timeframe ? value.side : null;
      out[symbol] = { timeframe: value.timeframe, side };
    }
    return out;
  } catch { return {}; }
}

export function readLayout(symbol: string): DeskChartLayout | null {
  return readLayouts()[symbol] ?? null;
}

export function saveLayout(symbol: string, layout: DeskChartLayout) {
  try {
    const all = readLayouts();
    delete all[symbol];  // re-added last: the newest stays when old ones are dropped
    all[symbol] = layout;
    const names = Object.keys(all);
    for (const old of names.slice(0, Math.max(0, names.length - MAX_LAYOUTS))) delete all[old];
    window.localStorage.setItem(DESK_LAYOUTS_KEY, JSON.stringify(all));
  } catch { /* private mode: the layout lasts this view */ }
}
