"use client";

import { useCallback, useEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent, type ReactNode } from "react";
import {
  CandlestickSeries, ColorType, CrosshairMode, HistogramSeries, LineSeries, LineStyle, TickMarkType, createChart, createSeriesMarkers,
  type AutoscaleInfo, type IChartApi, type IPriceLine, type IPrimitivePaneRenderer, type IPrimitivePaneView, type ISeriesApi, type ISeriesMarkersPluginApi,
  type ISeriesPrimitive, type LineData, type Logical, type SeriesAttachedParameter, type SeriesMarker, type SeriesMarkerShape, type Time, type UTCTimestamp, type WhitespaceData,
} from "lightweight-charts";
import { SessionShade } from "@/lib/sessionShade";
import type { ChartBar, Interval } from "@/lib/charts";
import { alertText, createAlert, rearmAlert, removeAlert, type AlertsPayload } from "@/lib/alerts";
import { DrawingLayer, MOUSE_SLOP, Timeline, TOUCH_SLOP, type Drawing } from "@/lib/drawings";
import { drawingGestures, type DrawingGestures, type GestureActions } from "@/lib/drawingGestures";
import { drawnPlan, pairLevels, planMessage, planSource } from "@/lib/drawPlan";
import { lineDrag, type DragLine, type LineDrag } from "@/lib/deskLineDrag";
import { putTarget } from "@/lib/deskPosition";
import { DESK_CHANGED_EVENT } from "@/lib/deskAction";
import type { PriceLevel } from "@/lib/charts";
import { DrawBar, PencilButton, calmShapes, itemName, useDeskDrawings, useDrawKeys, type DeskTool } from "@/components/copilot/DeskDraw";
import { AlertList, AlertsButton } from "@/components/copilot/DeskAlerts";
import { CONTEXT_MAX, copilotLabHref, type DrawnPlan } from "@/lib/copilot";
import { ChartEventMarks, chartEvents, earningsHeader, eventLogical, nyDayOf } from "@/components/copilot/ChartEvents";
import { ChartNewsMarks, newsWhen, useChartNews } from "@/components/copilot/ChartNews";
import { cn } from "@/lib/utils";
import { clock, dayFmt, nyWhen, price } from "@/components/copilot/DeskReading";
import { drawableWalls, useDeskWalls, type DeskWalls } from "@/lib/deskWalls";
import { everyDeskMinute } from "@/lib/deskMinute";
import { bandAt, bandMarks, bandSteps, useMomentumToday, type BandStep } from "@/lib/deskMomentumBand";
import type { ChartTools } from "@/components/copilot/DeskChartHead";
import { useDeskMode } from "@/components/copilot/DeskMode";
import { DESK_TIMEFRAMES, getDeskChart, signedPct, type DeskChartAlert, type DeskChartData, type DeskChartNews, type DeskChartMark, type DeskStudySeries, type DeskTimeframe } from "@/lib/desk";
import { readChartSettings } from "@/lib/chartSync";

/*
 * The cockpit centre's chart (docs/copilot-lab.md § The desk): the selected symbol's candles from the desk's chart read
 * (`GET /copilot/desk/{id}/chart`) on the library the Charts workspace uses, with the plan's entry and invalidation as
 * labelled lines, the owner's fills (real ones solid arrows, paper ones violet squares lettered P), today's phone pings, Radar hits and his TradingView alerts as marks, and a time stop still ahead as a
 * dashed vertical line. Crosshair, wheel or pinch zoom, drag to pan, Reset. It reads again each minute while bars can
 * still change; no stream.
 *
 * Studies come with the read (computed on the server with the workspace's math, warmed on earlier candles): VWAP,
 * EMA 9/21, the previous close and pre-market high/low on 2m and 15m, EMA 21 and SMA 50/200 on 1D, and volume in its
 * own pane with RVol. Each has a toggle in the legend row, which shows its value at the crosshair; the choices are kept
 * per timeframe in this browser. The symbol's other armed alerts are thin dotted lines with a chip to remove one (and
 * undo). A tap on the price scale, a long-press or a right-click on the candles opens the level menu: an alert when
 * price crosses there, a plan from there (the copilot's plan form, prefilled, nothing saved), or a question to the
 * copilot about it.
 *
 * His Charts levels and drawings show too (the shared chart settings, drawn with Charts' drawing layer). The pencil in
 * the header opens a small draw bar (``DeskDraw``): a horizontal line, a trend line or a zone, select to move or delete,
 * undo; on a phone the line and Delete. A right-click or long-press on a drawn line opens the level menu at the line's
 * price (a trend line's where it is at the last candle): an alert there, a plan from it, a question, or delete it. The
 * bell in the header opens the symbol's armed alerts, to move or remove one (``DeskAlerts``).
 * ``guides`` (a Feed Scanner row's trigger, stop and target) are thin lines named in the header; the level menu opened
 * on one snaps to its price.
 *
 * Walls (off by default, in the studies row, one choice for every timeframe): the Charts strike ladder's put wall, call
 * wall, gamma flip and max pain for the nearest expiry as thin labelled lines, and its expected move as a faint band
 * (``lib/deskWalls.ts``). Hovering one says what it is in plain words and that the dealer side is assumed; the level
 * menu snaps to a wall pressed near it. A stale or missing read draws nothing.
 *
 * Momentum band (QQQ on 2m and 15m only, one choice for both): the QQQ intraday momentum paper book's noise band today
 * as two thin lines stepping at each hourly check (the hours still ahead faint and dashed) and its paper entries and
 * exits as violet marks lettered M (``lib/deskMomentumBand.ts``). Its chip shows only when the book is on and has checked
 * today; a failed read or another day's draws nothing.
 */

const ET = "America/New_York";
const COLOR = { fill: "#e9a23b", paper: "#c4b5fd", momentum: "#a78bfa", ping: "#d4d4d8", radar: "#60a5fa", tradingview: "#f0abfc", entry: "#7db3f0", invalidation: "#fca5a5", target: "#86efac", stop: "#a1a1aa",
  alert: "#f4c66bb0", reference: "#9a9aa3a0", pick: "#e4e4e7", guide: "#5eead4c0" };

/** The studies each timeframe offers, in the legend's order; ``levels`` is the previous close and the pre-market high
 * and low; ``news`` the symbol's headlines at their candles (``ChartNews``). All on by default. */
export type StudyKey = "vwap" | "ema9" | "ema21" | "sma50" | "sma200" | "volume" | "rsi" | "levels" | "news" | "walls" | "momentum" | "drawings";
const LINES = ["vwap", "ema9", "ema21", "sma50", "sma200"] as const;
type LineKey = typeof LINES[number];
export const STUDIES: Record<DeskTimeframe, StudyKey[]> = {
  "2m": ["vwap", "ema9", "ema21", "volume", "rsi", "levels", "news", "walls", "momentum", "drawings"], "15m": ["vwap", "ema9", "ema21", "volume", "rsi", "levels", "news", "walls", "momentum", "drawings"],
  "1D": ["ema21", "sma50", "sma200", "volume", "rsi", "walls", "drawings"],
};
/** Studies that start hidden until he turns them on. The paper momentum band is a lab piece: it starts on only while
 * Practice and lab is on (thesis v2, Dec 2026: off the front until Proof shows it helps). */
const OFF_BY_DEFAULT = new Set<StudyKey>(["walls", "rsi"]);  // RSI: off until he turns it on here
const labOn = () => { try { return window.localStorage.getItem("desk.lab.v1") === "true"; } catch { return false; } };
/** The Charts workspace's study colours (EMA 21 takes its EMA 20's, the SMAs its EMA 50's and 200's), thin and faded so
 * the plan's lines stay the boldest thing after price. */
const STUDY: Record<StudyKey, { name: string; color: string }> = {
  vwap: { name: "VWAP", color: "#f5e6a1" }, ema9: { name: "EMA 9", color: "#67d5eb" }, ema21: { name: "EMA 21", color: "#f4c66b" },
  sma50: { name: "SMA 50", color: "#b494f5" }, sma200: { name: "SMA 200", color: "#ee86bd" }, volume: { name: "Vol", color: "#8d8d96" }, rsi: { name: "RSI 14", color: "#b494f5" },
  levels: { name: "Prev close · PM high/low", color: "#9a9aa3" }, news: { name: "News", color: "#7dd3fc" },
  walls: { name: "Walls", color: "#cbd5e1" }, momentum: { name: "Momentum band · paper", color: "#a78bfa" },
  drawings: { name: "Your drawings", color: "#659ef0" },
};
/** The ladder's colours (``OptionsLadder``), thin and a little faded: context, never louder than the plan. */
const WALL_COLOR: Record<DeskWalls["levels"][number]["kind"], string> = { put_wall: "#fb7185cc", call_wall: "#34d399cc", gamma_flip: "#e4e4e7b0", max_pain: "#fcd34db0" };
const WALL_TITLE: Record<DeskWalls["levels"][number]["kind"], string> = { put_wall: "Put wall", call_wall: "Call wall", gamma_flip: "Flip (model)", max_pain: "Max pain" };
const FADE = "99";
const STUDY_STORE = "desk.chart.studies.v1";
type Shown = Partial<Record<StudyKey, boolean>>;
/** Choices per timeframe; ``all`` holds the ones kept across timeframes (Walls: strikes mean the same on any candles). */
type Choices = Partial<Record<DeskTimeframe | "all", Shown>>;
const SHARED = new Set<StudyKey>(["walls", "momentum", "drawings"]);
const slot = (timeframe: DeskTimeframe, key: StudyKey): DeskTimeframe | "all" => SHARED.has(key) ? "all" : timeframe;
const readChoices = (): Choices => {
  try { const saved = JSON.parse(window.localStorage.getItem(STUDY_STORE) ?? "{}"); return saved && typeof saved === "object" ? saved : {}; } catch { return {}; }
};
const saveChoices = (choices: Choices) => { try { window.localStorage.setItem(STUDY_STORE, JSON.stringify(choices)); } catch { /* this visit only */ } };
const isOn = (choices: Choices, timeframe: DeskTimeframe, key: StudyKey) => choices[slot(timeframe, key)]?.[key] ?? !OFF_BY_DEFAULT.has(key);
const REFERENCE_TITLE = { prev_close: "Prev close", pm_high: "PM high", pm_low: "PM low" } as const;
const compact = new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 });
const KIND_WORD: Record<DeskChartMark["kind"], string> = { fill: "Fill", paper: "Paper", momentum: "Momentum book", ping: "Ping", radar: "Radar", tradingview: "TradingView" };
/** A plan line further than this from the last price does not stretch the price scale; the row above still names it. */
const LEVEL_REACH = 0.1;
const NO_GUIDES: DeskGuide[] = [];
/** Candles of room kept past the last one; more when the time stop is ahead (up to ``STOP_ROOM``). */
const RIGHT_ROOM = 4;
const STOP_ROOM = 120;
/** Daily candles of room for a report ahead (about two weeks of sessions). */
const REPORT_ROOM = 10;
/** Pixels from a mark within which the pointer shows what it was. */
const HOVER_PX = 10;
/** The chart's height: the candles take the room. A phone keeps the first candle on the first screen; a wide screen
 * takes the desk's share of the centre over its dock (``--desk-candles``, CopilotLab.module.css), else fills the
 * column's height under the header. */
const CHART_HEIGHT = "h-[clamp(280px,calc(100svh_-_430px),420px)] sm:h-[420px] lg:h-[var(--desk-candles,clamp(420px,calc(100dvh_-_270px),760px))]";
/** The narrowest window that offers the side chart: the desk's centre is about 590 px wide at 1440 and 480 at 1280,
 * where two charts would be too thin to read and the Split button would crowd the header row. */
const SPLIT_MIN_PX = 1400;
const NEXT_TIMEFRAME: Partial<Record<DeskTimeframe, DeskTimeframe>> = { "2m": "15m", "15m": "1D" };
const CANDLE_WORD: Record<DeskTimeframe, string> = { "2m": "2-minute", "15m": "15-minute", "1D": "daily" };
const nyWeekday = new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", weekday: "short" });
/** What an empty timeframe says, in words, claiming no more than the read: the reason under it says why (no bars yet, a
 * failed source, a slow read). Only a weekend is named as the market being closed: holidays are not known here. */
export function emptyTitle(timeframe: DeskTimeframe, now = Date.now()): string {
  const none = `No ${CANDLE_WORD[timeframe]} candles to show`;
  if (timeframe !== "2m") return none;
  const day = nyWeekday.formatToParts(now).find(p => p.type === "weekday")?.value;
  return day === "Sat" || day === "Sun" ? `Market closed · ${none.charAt(0).toLowerCase()}${none.slice(1)}` : none;
}
const Key = ({ color, glyph, children }: { color: string; glyph: string; children: ReactNode }) => (
  <span><span aria-hidden style={{ color }}>{glyph}</span> {children}</span>
);

const tickFormats = {
  [TickMarkType.Year]: new Intl.DateTimeFormat("en-US", { timeZone: ET, year: "numeric" }),
  [TickMarkType.Month]: new Intl.DateTimeFormat("en-US", { timeZone: ET, month: "short" }),
  [TickMarkType.DayOfMonth]: dayFmt,
};
/** "3:30 PM" today, "Nov 12 3:30 PM" another day. */
const stopWhen = (seconds: number) => nyWhen(seconds).replace(/ ET$/, "");

type Bar = DeskChartData["bars"][number];

/** The candle holding ``at`` (its start at or before, within one step), or undefined. */
function candleOf(bars: Bar[], step: number, at: number): Bar | undefined {
  let low = 0, high = bars.length;
  while (low < high) { const mid = (low + high) >>> 1; if (bars[mid].time <= at) low = mid + 1; else high = mid; }
  const bar = bars[low - 1];
  return bar && at < bar.time + step ? bar : undefined;
}

/** The candle a mark sits on: the one holding its time, else the nearest one (a thin pre-market minute with no
 * trade, an extended-hours fill on the regular-session 15m candles, a pre-market fill on a daily candle stamped at the
 * open, a fill in the minute still forming). A mark before or after the candles shown by more than a step is left off. */
export function markCandle(bars: Bar[], step: number, at: number): Bar | undefined {
  if (!bars.length || at < bars[0].time - step || at >= bars[bars.length - 1].time + 2 * step) return undefined;
  const holding = candleOf(bars, step, at);
  if (holding) return holding;
  let low = 0, high = bars.length;
  while (low < high) { const mid = (low + high) >>> 1; if (bars[mid].time <= at) low = mid + 1; else high = mid; }
  const before = bars[low - 1], after = bars[low];
  if (!before) return after;
  if (!after) return before;
  return at - (before.time + step) <= after.time - at ? before : after;
}

/** Each mark on its candle, keyed by the candle's time. A mark off the candles shown is left out. */
export function marksByCandle(data: DeskChartData, extra: DeskChartMark[] = []): Map<number, DeskChartMark[]> {
  const out = new Map<number, DeskChartMark[]>();
  for (const mark of [...data.marks, ...extra]) {
    const bar = markCandle(data.bars, data.step, mark.at);
    if (!bar) continue;
    out.set(bar.time, [...(out.get(bar.time) ?? []), mark]);
  }
  return out;
}

/** A mark's shape, so real and paper are told apart by shape, not colour alone: his real fills are solid arrows (up bought,
 * down sold; a circle when the side is unknown); a paper fill is a square lettered P (the momentum paper book's M), below
 * the candle when bought and above it when sold (the library draws no hollow marks). Pings and TradingView alerts are
 * circles, Radar hits blue squares above the candle with no letter. */
function markShape(mark: DeskChartMark): SeriesMarkerShape {
  if (mark.kind === "paper" || mark.kind === "momentum") return "square";
  if (mark.kind === "fill") return mark.side === null ? "circle" : mark.side === "sell" ? "arrowDown" : "arrowUp";
  return mark.kind === "radar" ? "square" : "circle";
}

/** On daily candles a held name's many fills (adds, trims, averaging down) stack into a wall of arrows; there each
 * candle draws at most one small, faded buy arrow under it and one sell arrow over it, clear of the candle bodies. The hover still lists every fill. */
function dailyFills(marks: DeskChartMark[]): DeskChartMark[] {
  const real = marks.filter(m => m.kind === "fill" && m.side !== null);
  const firstBuy = real.find(m => m.side !== "sell"), firstSell = real.find(m => m.side === "sell");
  return marks.filter(m => !real.includes(m) || m === firstBuy || m === firstSell);
}

function seriesMarkers(byCandle: Map<number, DeskChartMark[]>, daily = false): SeriesMarker<Time>[] {
  const out: SeriesMarker<Time>[] = [];
  for (const [time, all] of [...byCandle.entries()].sort((a, b) => a[0] - b[0])) {
    const marks = daily ? dailyFills(all) : all;
    marks.forEach((mark, i) => {
      const at = time as UTCTimestamp;
      const id = `${mark.kind}:${mark.at}:${i}`;
      if (mark.kind === "fill" || mark.kind === "paper" || mark.kind === "momentum") {
        // A paper fill is a violet square lettered "P" (the momentum book's "M"); his real fills are solid arrows.
        const buy = mark.side !== "sell";
        const shape = markShape(mark);
        const look = mark.kind === "paper" ? { color: COLOR.paper, text: "P", size: 0.7 }
          : mark.kind === "momentum" ? { color: COLOR.momentum, text: "M", size: 0.7 } : { color: COLOR.fill };
        if (mark.side === null) { out.push({ id, time: at, position: "belowBar", shape, size: 0.8, ...look }); return; }
        if (daily && mark.kind === "fill") { out.push({ id, time: at, position: buy ? "belowBar" : "aboveBar", shape, size: 0.5, color: `${COLOR.fill}${FADE}` }); return; }
        out.push(mark.price != null
          ? { id, time: at, position: "atPriceMiddle", price: mark.price, shape, ...look }
          : { id, time: at, position: buy ? "belowBar" : "aboveBar", shape, ...look });
      } else {
        out.push({ id, time: at, position: "aboveBar", shape: markShape(mark), color: COLOR[mark.kind], size: 0.8 });
      }
    });
  }
  // atPrice and bar positions both sort by time; the library wants them in order.
  return out.sort((a, b) => (a.time as number) - (b.time as number));
}

type Target = Parameters<IPrimitivePaneRenderer["draw"]>[0];

/** The plan's time stop still ahead: a dashed vertical line at its time past the last candle, labelled; past the right
 * edge, the label sits at the edge with an arrow. Outside the price scale's fit. */
class TimeStopLine implements ISeriesPrimitive<Time> {
  private chart: IChartApi | null = null;
  private requestUpdate: (() => void) | null = null;
  private x: number | null = null;
  private stop: { at: number; text: string } | null = null;
  private readonly renderer: IPrimitivePaneRenderer = { draw: (target) => this.draw(target) };
  private readonly views: readonly IPrimitivePaneView[] = [{ zOrder: () => "top", renderer: () => this.renderer }];

  constructor(private readonly bars: () => Bar[], private readonly step: () => number) {}

  attached({ chart, requestUpdate }: SeriesAttachedParameter<Time>) { this.chart = chart; this.requestUpdate = requestUpdate; }
  detached() { this.chart = null; this.requestUpdate = null; }
  set(stop: { at: number; text: string } | null) { this.stop = stop; this.requestUpdate?.(); }

  updateAllViews() {
    this.x = null;
    const bars = this.bars();
    const scale = this.chart?.timeScale();
    if (!this.stop || !scale || !bars.length) return;
    const last = bars[bars.length - 1];
    const logical = (bars.length - 1) + (this.stop.at - last.time) / this.step();
    this.x = scale.logicalToCoordinate(logical as Logical);
  }

  paneViews() { return this.views; }

  private draw(target: Target) {
    const { x, stop } = this;
    if (x === null || !stop) return;
    target.useMediaCoordinateSpace(({ context, mediaSize }) => {
      const label = `Time stop ${stopWhen(stop.at)}`;
      context.font = "11px ui-sans-serif, system-ui, -apple-system, sans-serif";
      context.fillStyle = COLOR.stop;
      if (x > mediaSize.width) {
        context.textAlign = "right";
        context.fillText(`${label} →`, mediaSize.width - 4, 14);
        return;
      }
      context.strokeStyle = COLOR.stop;
      context.setLineDash([4, 4]);
      context.lineWidth = 1;
      context.beginPath();
      context.moveTo(Math.round(x) + 0.5, 0);
      context.lineTo(Math.round(x) + 0.5, mediaSize.height);
      context.stroke();
      context.setLineDash([]);
      const room = context.measureText(label).width + 8;
      context.textAlign = x + room > mediaSize.width ? "right" : "left";
      context.fillText(label, x + (context.textAlign === "right" ? -4 : 4), 14);
    });
  }
}

/** The walls' labels and expected move: each wall's name at the left end of its line, and the expected move as a faint
 * band across the pane between its two prices, its size at the top edge on the right. Outside the price scale's fit. */
type WallLabel = { price: number; text: string; color: string };
const LABEL_ROW = 12;  // pixels: labels nearer than this share a row
class ExpectedBand implements ISeriesPrimitive<Time> {
  private series: SeriesAttachedParameter<Time>["series"] | null = null;
  private requestUpdate: (() => void) | null = null;
  private band: { low: number; high: number; label: string } | null = null;
  private labels: WallLabel[] = [];
  private ys: [number, number] | null = null;
  private placed: { y: number; text: string; color: string }[] = [];
  private readonly renderer: IPrimitivePaneRenderer = { draw: (target) => this.draw(target) };
  private readonly views: readonly IPrimitivePaneView[] = [{ zOrder: () => "bottom", renderer: () => this.renderer }];

  attached({ series, requestUpdate }: SeriesAttachedParameter<Time>) { this.series = series; this.requestUpdate = requestUpdate; }
  detached() { this.series = null; this.requestUpdate = null; }
  set(band: { low: number; high: number; label: string } | null, labels: WallLabel[] = []) { this.band = band; this.labels = labels; this.requestUpdate?.(); }

  updateAllViews() {
    this.ys = null;
    this.placed = [];
    if (!this.series) return;
    for (const label of this.labels) {
      const y = this.series.priceToCoordinate(label.price);
      if (y !== null) this.placed.push({ y, text: label.text, color: label.color });
    }
    if (!this.band) return;
    const top = this.series.priceToCoordinate(this.band.high), bottom = this.series.priceToCoordinate(this.band.low);
    if (top !== null && bottom !== null) this.ys = [top, bottom];
  }

  paneViews() { return this.views; }

  private draw(target: Target) {
    const { ys, band, placed } = this;
    target.useMediaCoordinateSpace(({ context, mediaSize }) => {
      context.font = "10px ui-sans-serif, system-ui, -apple-system, sans-serif";
      context.textAlign = "left";
      // Labels closer than a line of text share one row (top first), each in its own colour, so none overprints.
      const rows: { y: number; items: typeof placed }[] = [];
      for (const label of [...placed].sort((a, b) => a.y - b.y)) {
        if (label.y < 10 || label.y > mediaSize.height) continue;
        const row = rows[rows.length - 1];
        if (row && label.y - row.y < LABEL_ROW) row.items.push(label); else rows.push({ y: label.y, items: [label] });
      }
      for (const row of rows) {
        let x = 4;
        row.items.forEach((label, i) => {
          if (i) { context.fillStyle = "#77777f"; context.fillText(" · ", x, row.y - 3); x += context.measureText(" · ").width; }
          context.fillStyle = label.color;
          context.fillText(label.text, x, row.y - 3);
          x += context.measureText(label.text).width;
        });
      }
      if (!ys || !band) return;
      const y0 = Math.max(0, Math.min(...ys)), y1 = Math.min(mediaSize.height, Math.max(...ys));
      if (y1 <= y0) return;
      context.fillStyle = "rgba(203, 213, 225, 0.06)";
      context.fillRect(0, y0, mediaSize.width, y1 - y0);
      context.strokeStyle = "rgba(203, 213, 225, 0.25)";
      context.setLineDash([2, 4]);
      context.lineWidth = 1;
      for (const y of ys) {
        if (y < 0 || y > mediaSize.height) continue;
        context.beginPath();
        context.moveTo(0, Math.round(y) + 0.5);
        context.lineTo(mediaSize.width, Math.round(y) + 0.5);
        context.stroke();
      }
      context.setLineDash([]);
      context.fillStyle = "rgba(203, 213, 225, 0.7)";
      context.textAlign = "right";
      // Inside the band when it has room, else just above it.
      if (Math.min(...ys) >= 0) context.fillText(band.label, mediaSize.width - 4, y1 - y0 >= 16 ? y0 + 11 : y0 - 3);
    });
  }
}

/** Where a time falls on the candles as a logical index: inside a candle by its share of the step, past the last one by
 * steps (a check still ahead), null before the first. */
export function logicalAt(bars: Bar[], step: number, at: number): number | null {
  if (!bars.length || at < bars[0].time) return null;
  let low = 0, high = bars.length;
  while (low < high) { const mid = (low + high) >>> 1; if (bars[mid].time <= at) low = mid + 1; else high = mid; }
  const i = low - 1, into = (at - bars[i].time) / step;
  return i + (i === bars.length - 1 ? into : Math.min(1, into));
}

/** The momentum paper book's band: two thin lines stepping at each check, the hours ahead faint and dashed. Outside the
 * price scale's fit, under the candles. */
class MomentumBand implements ISeriesPrimitive<Time> {
  private chart: IChartApi | null = null;
  private series: SeriesAttachedParameter<Time>["series"] | null = null;
  private requestUpdate: (() => void) | null = null;
  private steps: BandStep[] = [];
  private drawn: { x0: number; x1: number; up: number; low: number; ahead: boolean }[] = [];
  private readonly renderer: IPrimitivePaneRenderer = { draw: (target) => this.draw(target) };
  private readonly views: readonly IPrimitivePaneView[] = [{ zOrder: () => "bottom", renderer: () => this.renderer }];

  constructor(private readonly bars: () => Bar[], private readonly step: () => number) {}

  attached({ chart, series, requestUpdate }: SeriesAttachedParameter<Time>) { this.chart = chart; this.series = series; this.requestUpdate = requestUpdate; }
  detached() { this.chart = null; this.series = null; this.requestUpdate = null; }
  set(steps: BandStep[]) { this.steps = steps; this.requestUpdate?.(); }

  updateAllViews() {
    this.drawn = [];
    const scale = this.chart?.timeScale(), series = this.series, bars = this.bars();
    if (!scale || !series || !bars.length) return;
    for (const s of this.steps) {
      const a = logicalAt(bars, this.step(), s.from), b = logicalAt(bars, this.step(), s.to);
      const x0 = a === null ? null : scale.logicalToCoordinate(a as Logical), x1 = b === null ? null : scale.logicalToCoordinate(b as Logical);
      const up = series.priceToCoordinate(s.upper), low = series.priceToCoordinate(s.lower);
      if (x0 !== null && x1 !== null && up !== null && low !== null && x1 > x0) this.drawn.push({ x0, x1, up, low, ahead: s.ahead });
    }
  }

  paneViews() { return this.views; }

  private draw(target: Target) {
    const { drawn } = this;
    if (!drawn.length) return;
    target.useMediaCoordinateSpace(({ context }) => {
      context.lineWidth = 1;
      drawn.forEach((d, i) => {
        context.strokeStyle = d.ahead ? "rgba(167, 139, 250, 0.3)" : "rgba(167, 139, 250, 0.75)";
        context.setLineDash(d.ahead ? [3, 4] : []);
        const prev = drawn[i - 1];
        for (const key of ["up", "low"] as const) {
          context.beginPath();
          // A step from the previous check's value when the two meet.
          if (prev && Math.abs(prev.x1 - d.x0) < 1) context.moveTo(Math.round(d.x0) + 0.5, Math.round(prev[key]) + 0.5);
          else context.moveTo(Math.round(d.x0) + 0.5, Math.round(d[key]) + 0.5);
          context.lineTo(Math.round(d.x0) + 0.5, Math.round(d[key]) + 0.5);
          context.lineTo(Math.round(d.x1) + 0.5, Math.round(d[key]) + 0.5);
          context.stroke();
        }
      });
      context.setLineDash([]);
    });
  }
}

/** The wall (or expected-move edge) within ``slop`` pixels of ``y``, nearest first; null when none is drawn there. */
type WallSpot = { key: string; name: string; price: number; hint: string; color: string; y: number };
function wallNear(series: ISeriesApi<"Candlestick">, walls: DeskWalls | null, y: number, slop: number): WallSpot | null {
  if (!walls) return null;
  const move = walls.expected_move;
  const spots = [
    ...walls.levels.map(level => ({ key: level.kind, name: level.name, price: level.price, hint: level.hint, color: WALL_COLOR[level.kind] })),
    ...(move ? [{ key: "em_high", name: "Expected move high", price: move.high, hint: move.hint, color: "#cbd5e1" },
      { key: "em_low", name: "Expected move low", price: move.low, hint: move.hint, color: "#cbd5e1" }] : []),
  ];
  let best: (WallSpot & { gap: number }) | null = null;
  for (const spot of spots) {
    const at = series.priceToCoordinate(spot.price);
    const gap = at === null ? Infinity : Math.abs(at - y);
    if (gap <= slop && (!best || gap < best.gap)) best = { ...spot, y: at!, gap };
  }
  return best;
}

type Parts = {
  chart: IChartApi; candles: ISeriesApi<"Candlestick">; volume: ISeriesApi<"Histogram"> | null; rsi: ISeriesApi<"Line"> | null; lower: string; markers: ISeriesMarkersPluginApi<Time>;
  shade: SessionShade; stop: TimeStopLine; lines: IPriceLine[]; studies: Record<LineKey, ISeriesApi<"Line">>;
  layer: DrawingLayer; timeline: Timeline; gestures: DrawingGestures; band: ExpectedBand; wallLines: IPriceLine[]; momentum: MomentumBand;
  /** The side chart: its lines keep their price tags but not their names (the main chart beside it names them). */
  quiet: boolean;
  drag: LineDrag;
};
type Hover = { bar: Bar; marks: DeskChartMark[]; x: number; width: number };

/** Pixels kept clear at each end of the default view: more than half a time label ("10:00 AM"), so the first and last
 * labels on the axis draw whole at any width instead of being cut at the edge. */
const EDGE_PX = 30;
/** The thinnest candle by default: a whole 2m day fits a desktop; zoom in for candles. */
const MIN_BAR_SPACING = 0.5;

/** The default view: every candle, plus room on the right for a time stop still ahead, and ``EDGE_PX`` clear at both
 * ends. Reports where the first and last candles sit (``data-edges``) for the browser test. */
/** Daily candles on show when the 1D chart opens (about four months). */
const DAILY_VIEW = 85;

function defaultRange(parts: Parts, data: DeskChartData, host: HTMLElement | null) {
  const last = data.bars.length - 1;
  // Daily candles go back two years; the chart opens on the newest DAILY_VIEW of them and scrolls back for the rest.
  // Intraday candles before ``data.first`` are earlier sessions: the chart opens on the ones from there on.
  const first = data.timeframe === "1D" ? Math.max(0, last - (DAILY_VIEW - 1)) : Math.min(Math.max(0, data.first ?? 0), last);
  const count = last - first + 1;
  const ahead = data.time_stop && data.timeframe !== "1D" ? Math.ceil((data.time_stop.at - data.bars[last].time) / data.step) : 0;
  // On daily candles a report in the next couple of weeks is kept in view, so its chip sits on the axis.
  const report = data.timeframe === "1D" && data.events?.earnings?.next ? eventLogical(data, data.events.earnings.next.date) : null;
  const toReport = report !== null && report - last <= REPORT_ROOM ? report - last + 2 : 0;
  const room = Math.max(ahead > 0 ? Math.min(ahead, STOP_ROOM) + RIGHT_ROOM : RIGHT_ROOM, toReport);
  parts.chart.priceScale("right").applyOptions({ autoScale: true });
  const scale = parts.chart.timeScale();
  const width = scale.width();
  // Set while the chart had no width (a phone's Book or Feed view was on show): it is set again once it has room.
  if (host) { if (width > 0) delete host.dataset.unfit; else host.dataset.unfit = "1"; }
  // Bars that make EDGE_PX at the spacing the whole view will have (a little more than needed, never less). A whole
  // 2m day on a phone needs candles thinner than the usual minimum to fit between the margins: allow just that.
  const edge = width > 4 * EDGE_PX ? EDGE_PX * (count + room) / (width - 2 * EDGE_PX) : 1;
  if (width > 4 * EDGE_PX)
    parts.chart.applyOptions({ timeScale: { minBarSpacing: Math.max(0.1, Math.min(MIN_BAR_SPACING, (width - 2 * EDGE_PX) / (count + room + 2 * edge))) } });
  // With earlier sessions before it, an intraday chart opens flush on its first candle: a margin would show yesterday's last ones.
  const lead = data.timeframe !== "1D" && first > 0 ? 0.5 : Math.max(1, edge);
  scale.setVisibleLogicalRange({ from: first - lead, to: last + Math.max(room, edge) });
  if (host) requestAnimationFrame(() => { // once the chart has applied the range
    const left = scale.logicalToCoordinate(first as Logical), end = scale.logicalToCoordinate(last as Logical);
    if (left !== null && end !== null) host.dataset.edges = `${Math.round(left)},${Math.round(scale.width() - end)}`;
  });
}

/** ``at``: when the read was asked for (ms), so a local alert change made after it is not undone by its answer. */
type Read = { key: string; at?: number; data: DeskChartData } | { key: string; at?: number; error: string };
const good = (read: Read) => "data" in read && read.data.state === "ok" && read.data.bars.length > 0;
/** What the chart shows now, for the crosshair and the primitives; ``applied`` is the key last painted. */
/** ``drag``: the lines that move by dragging them (the plan's entry, invalidation and target, and his own alerts). */
type Painted = { shown: DeskChartData | null; byCandle: Map<number, DeskChartMark[]>; applied: string | null; timeline: ChartBar[]; guides: DeskGuide[]; drag: DragLine[] };
/** A thin reference line handed in by the desk (a Scanner row's levels): drawn under the plan's lines, never saved. */
export type DeskGuide = { price: number; label: string };

/** One study's points: a gap where it has no value, and none drawn across a session's end (VWAP starts again each day). */
function studyPoints(bars: Bar[], values: (number | null)[] | undefined, key: LineKey): (LineData<Time> | WhitespaceData<Time>)[] {
  const day = (time: number) => Math.floor((time - 4 * 3600) / 86400);  // a New York date for any time 04:00–20:00 ET
  return bars.map((bar, i) => {
    const value = values?.[i];
    if (value == null) return { time: bar.time as UTCTimestamp };
    const next = bars[i + 1];
    const cut = key === "vwap" && next && (values?.[i + 1] == null || day(next.time) !== day(bar.time));
    return { time: bar.time as UTCTimestamp, value, ...(cut ? { color: "transparent" } : {}) };
  });
}

/** Wilder's RSI over ``period`` closes, null until there are enough (the Charts workspace's RSI 14). */
export function rsi(closes: number[], period = 14): (number | null)[] {
  const out: (number | null)[] = closes.map(() => null);
  if (closes.length <= period) return out;
  let gain = 0, loss = 0;
  for (let i = 1; i <= period; i++) { const d = closes[i] - closes[i - 1]; if (d > 0) gain += d; else loss -= d; }
  gain /= period; loss /= period;
  const value = () => loss === 0 ? (gain === 0 ? 50 : 100) : 100 - 100 / (1 + gain / loss);
  out[period] = value();
  for (let i = period + 1; i < closes.length; i++) {
    const d = closes[i] - closes[i - 1];
    gain = (gain * (period - 1) + Math.max(d, 0)) / period;
    loss = (loss * (period - 1) + Math.max(-d, 0)) / period;
    out[i] = value();
  }
  return out;
}

/** Volume sits inside the price pane, along its bottom fifth on a scale of its own (the owner's pick, Dec 8, 2026: the
 * price keeps the height); RSI has its own pane under the price. Each is made when shown and removed when not; a change
 * of which are shown rebuilds both, so a pane never holds the wrong series. */
function setLower(current: Parts, data: DeskChartData | null, volumeOn: boolean, rsiOn: boolean) {
  const want = `${volumeOn && !!data ? "v" : ""}${rsiOn && !!data ? "r" : ""}`;
  if (want !== current.lower) {
    if (current.volume) { current.chart.removeSeries(current.volume); current.volume = null; }
    if (current.rsi) { current.chart.removeSeries(current.rsi); current.rsi = null; }
    while (current.chart.panes().length > 1) current.chart.removePane(current.chart.panes().length - 1);
    const pane = 1;
    if (want.includes("v")) {
      current.volume = current.chart.addSeries(HistogramSeries, { priceFormat: { type: "volume" }, priceLineVisible: false, lastValueVisible: false, priceScaleId: "volume" }, 0);
      current.volume.priceScale().applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
    }
    if (want.includes("r")) {
      current.rsi = current.chart.addSeries(LineSeries, { color: STUDY.rsi.color, lineWidth: 1, priceLineVisible: false, lastValueVisible: true,
        crosshairMarkerVisible: false, autoscaleInfoProvider: () => ({ priceRange: { minValue: 0, maxValue: 100 } }) }, pane);
      for (const price of [70, 30]) current.rsi.createPriceLine({ price, color: "#8d8d9680", lineWidth: 1, lineStyle: LineStyle.Dotted, axisLabelVisible: false, title: "" });
    }
    // The candles stop above the volume bars, so a bar never hides a wick.
    current.candles.priceScale().applyOptions({ scaleMargins: { top: 0.1, bottom: want.includes("v") ? 0.2 : 0.08 } });
    const panes = current.chart.panes();
    panes[0].setStretchFactor(4);
    for (const extra of panes.slice(1)) extra.setStretchFactor(1);
    current.lower = want;
  }
  if (!data) return;
  current.volume?.setData(data.bars.map(b => ({ time: b.time as UTCTimestamp, value: b.volume, color: b.close >= b.open ? "#2bc9a466" : "#ee617a66" })));
  if (current.rsi) {
    const values = rsi(data.bars.map(b => b.close));
    current.rsi.setData(data.bars.map((b, i) => values[i] == null ? { time: b.time as UTCTimestamp } : { time: b.time as UTCTimestamp, value: values[i]! }));
  }
}

/** The read's candles, lines and marks onto the chart, with the studies ``shown``; the view resets only for a new symbol
 * or timeframe. ``alerts`` (the symbol's other armed alerts) and ``pick`` (the level menu's price) are thin lines. */
function paint(current: Parts, read: Read, state: Painted, host: HTMLElement | null, shown: (key: StudyKey) => boolean,
  alerts: DeskChartAlert[], pick: number | null, guides: DeskGuide[] = [], extra: DeskChartMark[] = []) {
  const fresh = read.key !== state.applied;
  const next = "data" in read && read.data.state === "ok" && read.data.bars.length ? read.data : null;
  state.shown = next;
  state.byCandle = next ? marksByCandle(next, extra) : new Map();
  // The drawings' time axis: each candle from its start to the next step (Charts' ``Timeline``).
  state.timeline = next ? next.bars.map(b => ({ ...b, end_time: b.time + next.step }) as unknown as ChartBar) : [];
  state.applied = next ? read.key : null;  // after an empty read, the next good one opens on the default view
  state.guides = guides;
  for (const line of current.lines) current.candles.removePriceLine(line);
  current.lines = [];
  state.drag = [];
  const offers = (key: StudyKey) => !!next && STUDIES[next.timeframe].includes(key) && shown(key);
  for (const key of LINES) {
    current.studies[key].setData(next && offers(key) ? studyPoints(next.bars, next.studies?.[key as DeskStudySeries], key) : []);
  }
  setLower(current, next, offers("volume"), offers("rsi"));
  if (!next) {
    current.candles.setData([]);
    current.markers.setMarkers([]);
    current.stop.set(null);
    return;
  }
  current.candles.setData(next.bars.map(b => ({ time: b.time as UTCTimestamp, open: b.open, high: b.high, low: b.low, close: b.close })));
  // Faint context first, then the alerts, then the plan's lines on top: the boldest thing on the chart after price.
  if (offers("levels")) {
    current.lines.push(...(next.reference ?? []).map(line => current.candles.createPriceLine({
      price: line.price, color: COLOR.reference, lineWidth: 1, lineStyle: LineStyle.Dotted, axisLabelVisible: !current.quiet, title: current.quiet ? "" : REFERENCE_TITLE[line.key],  // the library draws a title only with its axis label
    })));
  }
  for (const alert of alerts) {
    const line = current.candles.createPriceLine({
      price: alert.price, color: COLOR.alert, lineWidth: 1, lineStyle: LineStyle.SparseDotted, axisLabelVisible: false, title: current.quiet ? "" : "Alert",
    });
    current.lines.push(line);
    // Another plan's own alert is moved from that plan, not dragged here.
    if (alert.removable) state.drag.push({ kind: "alert", id: alert.id, price: alert.price, word: "Alert", line, width: 1 });
  }
  current.lines.push(...guides.map(guide => current.candles.createPriceLine({
    price: guide.price, color: COLOR.guide, lineWidth: 1, lineStyle: LineStyle.LargeDashed, axisLabelVisible: true, title: current.quiet ? "" : guide.label,
  })));
  for (const level of next.levels) {
    const line = current.candles.createPriceLine({
      price: level.price, color: COLOR[level.role], lineWidth: 2, lineStyle: LineStyle.Dashed, axisLabelVisible: true, title: current.quiet ? "" : level.label,
    });
    current.lines.push(line);
    if (level.id && next.plan) state.drag.push({ kind: level.role, id: level.id, price: level.price, word: level.label.replace(/\s[\d,.]+$/, ""), line, width: 2 });
  }
  if (pick !== null) {
    current.lines.push(current.candles.createPriceLine({ price: pick, color: COLOR.pick, lineWidth: 1, lineStyle: LineStyle.Dashed, axisLabelVisible: true, title: "" }));
  }
  current.markers.setMarkers(seriesMarkers(state.byCandle, state.shown?.timeframe === "1D"));
  current.shade.update();
  current.stop.set(next.timeframe === "1D" ? null : next.time_stop);  // a clock time has no place on daily candles
  // Clock ticks on the intraday candles, dates on the daily ones.
  current.chart.applyOptions({ timeScale: { timeVisible: next.timeframe !== "1D" } });
  if (fresh) defaultRange(current, next, host);
}

/** What the level menu's Plan and Ask hand to the desk: a desk link to follow in place (the plan form, prefilled), and
 * a question's context line for the copilot, scoped to the symbol (its own conversation when it has one). */
export type DeskChartActions = { go(href: string): void; ask(symbol: string, text: string): void };

/** ``item``: the drawn line the menu was opened on, if any (its price is the line's). */
type Menu = { price: number; x: number; y: number; plan: boolean; item?: { id: string; name: string; at: string }; wall?: { name: string } };
type Status = { text: string; tone: "ok" | "error"; undo?: () => void } | null;
type Press = { x: number; y: number; price: number; axis: boolean; touch: boolean; clientX: number; clientY: number; at: number; timer: number | null };

const cents = (value: number) => Math.round(value * 100) / 100;
/** A dragged plan line's name in what the desk says ("Stop moved to 412.50"). */
const LEVEL_WORD: Record<"entry" | "invalidation" | "target", string> = { entry: "Entry", invalidation: "Stop", target: "Target" };
const MENU_W = 240;
const LONG_PRESS_MS = 500;
const SLOP_PX = 8;
const DESK_LABEL = "From the desk";

/** The alerts in an alerts listing that this chart draws: the symbol's armed ones other than the plan's own lines. */
export function chartAlerts(listing: AlertsPayload, symbol: string, planIds: Set<string>): DeskChartAlert[] {
  return listing.alerts.filter(a => a.symbol === symbol && a.state === "active" && !planIds.has(a.id))
    .sort((a, b) => a.price - b.price)
    .map(a => ({ id: a.id, price: a.price, text: alertText(a, a.price), label: a.label || null, removable: !a.plan_role,
      condition: a.condition, interval: a.interval, session: a.session }));
}

const lastText = (last: number | null) => last === null ? "" : `, last ${last.toFixed(2)}`;

/** "Plan from here": the copilot's plan form for ``symbol`` with ``level`` as the entry trigger or the invalidation,
 * the owner's choice, in its unsent message (and, for an invalidation, as the drawn plan the card compares with, a
 * long below the price and a short above it). Nothing is saved or sent. */
export function planFromHere(symbol: string, timeframe: DeskTimeframe, last: number | null, level: number, role: "entry" | "invalidation"): string {
  const head = `Plan a trade: ${symbol} from the desk's ${timeframe} chart${lastText(last)}.`;
  if (role === "entry") {
    const text = `${head} Entry trigger ${level.toFixed(2)} (a level I picked on the chart). Draft the invalidation, a target if there is an honest one, and the plan around it; argue if it is wrong.`;
    return copilotLabHref(symbol, text.slice(0, CONTEXT_MAX), { kind: "chart", ref: null });
  }
  const side: DrawnPlan["side"] = last !== null && level > last ? "short" : "long";
  const text = `${head} Invalidation ${level.toFixed(2)} (a level I picked on the chart), a ${side}. Draft the entry trigger, a target if there is an honest one, and the plan around it; argue if it is wrong.`;
  return copilotLabHref(symbol, text.slice(0, CONTEXT_MAX), { kind: "chart", ref: null }, { side, trigger: null, invalidation: cents(level) });
}

/** The context line for "Ask the copilot about this level": the level, where price is against it and when. */
export function askAboutLevel(symbol: string, timeframe: DeskTimeframe, level: number, data: DeskChartData | null): string {
  const reading = data?.reading;
  const where = reading ? ` Last ${reading.last.toFixed(2)} at ${nyWhen(reading.at, reading.daily)}, ${Math.abs((reading.last - level) / level * 100).toFixed(1)}% ${reading.last >= level ? "above" : "below"} it.` : "";
  return `${symbol} ${level.toFixed(2)}, a level I picked on the desk's ${timeframe} chart.${where}`.slice(0, CONTEXT_MAX);
}

/** The News toggle's tooltip: why there are none, or from when the markers are complete. */
/** An expiry for the walls: "0DTE" on the chart's own day, else "Nov 14". */
const expiryWord = (iso: string, asOf?: number) => asOf !== undefined && nyDayOf(asOf) === iso ? "0DTE"
  : new Date(`${iso}T12:00:00Z`).toLocaleDateString("en-US", { timeZone: "UTC", month: "short", day: "numeric" });
/** The Walls toggle's tooltip: what it draws, where it comes from, and the assumption it rests on. */
const wallsTitle = (on: boolean, walls: DeskWalls | null, failed: string | null): string => {
  const what = "Put wall, call wall, gamma flip and max pain for the nearest expiry, with its expected move (the Charts strike ladder's read). Dealer side assumed: long calls, short puts.";
  if (!on) return `Show Walls: ${what}`;
  if (failed) return `Hide Walls. Not drawn: ${failed}`;
  if (walls && walls.state !== "ready") return `Hide Walls. Not drawn: ${walls.message ?? (walls.state === "stale" ? "the read is not current." : "no read yet.")}`;
  return `Hide Walls. ${what} Hover a line for what it is.`;
};
const newsTitle = (news: DeskChartNews): string =>
  news.state !== "ok" ? news.reason ?? "Hide News"
    : news.complete_from ? `Hide News. Only the newest headlines were read: any before ${newsWhen(news.complete_from, news.as_of)} are not marked.` : "Hide News";

/** Where a drawn line is, for the level menu: a level's or ray's price, a zone's edge nearest the last price (as Charts'
 * "Plan this" reads it), a trend line's value at the last candle (null when it is vertical or an anchor is off the
 * candles shown: the menu then works at the price pressed). */
export function linePrice(item: PriceLevel | Drawing, timeline: Timeline, last: number | null): { price: number; at: string } | null {
  if (!("kind" in item)) return { price: item.price, at: "" };
  if (item.kind === "ray" || item.kind === "note") return { price: item.points[0].price, at: "" };
  if (item.kind === "zone") {
    const source = planSource(item, last);
    return source ? { price: source.price, at: `${source.edge} edge` } : null;
  }
  const [a, b] = item.points;
  // Only between the candles shown: before the first one the axis counts clock time as candles (nights, weekends),
  // so a line drawn on an earlier day would read a price Charts never draws.
  const first = timeline.bar(0), last_bar = timeline.bar(timeline.count - 1);
  if (!first || !last_bar || [a.time, b.time].some(t => t < first.time || t > last_bar.end_time)) return null;
  const [la, lb] = [timeline.toLogical(a.time), timeline.toLogical(b.time)];
  if (la === null || lb === null || la === lb) return null;
  const value = a.price + (timeline.count - 1 - la) / (lb - la) * (b.price - a.price);
  return value > 0 ? { price: cents(value), at: "at the last candle" } : null;
}

/** The chart for ``id`` (a thread, ``symbol:X`` or ``market``) on ``timeframe``. ``refreshKey`` reads it again. ``onRead``
 * hears each read shown (the reading line); ``actions`` lets the level menu's Plan and Ask reach the desk. */
export function DeskChart({ id, symbol, timeframe, refreshKey = 0, label, onRead, actions, live: now = null, guides = NO_GUIDES, head, reading, under, onTimeframe, split, side = false, sharedChoices, nudge = 0, onChanged }: {
  id: string; symbol: string; timeframe: DeskTimeframe; refreshKey?: number; label: string; onRead?(data: DeskChartData | null): void; actions?: DeskChartActions;
  /** The side chart beside this one on a wide screen: the same ticker on another timeframe (``null``: closed). The header's
   * Split menu opens, changes and closes it. */
  split?: { timeframe: DeskTimeframe | null; onPick(next: DeskTimeframe | null): void };
  /** This is the side chart: no header, legend or list of its own (the main chart's carry them), its timeframe in its
   * corner. Its candles, lines, drawings, menu and drags work as on the main chart. */
  side?: boolean;
  /** The main chart's study choices, so a toggle there reaches the side chart at once. */
  sharedChoices?: Choices;
  /** The side chart reads again when this changes (a line or alert the main chart moved). */
  nudge?: number;
  /** The side chart moved a line or alert: the main chart reads again. */
  onChanged?(): void;
  /** The one header row above the chart (``DeskChartHead``): the chart hands it its tools. */
  head?(tools: ChartTools): ReactNode;
  /** The reading's quiet facts (VWAP, invalidation, volume, as of), on the facts line under the header. */
  reading?: ReactNode;
  /** Under the header row, above the chart (the Tape). */
  under?: ReactNode;
  /** An empty timeframe offers the next one. */
  onTimeframe?(next: DeskTimeframe): void;
  /** Thin reference lines for this symbol (a Feed Scanner row's levels). */
  guides?: DeskGuide[];
  /** The desk's live price: it moves the last candle (and the price line) between the minute reads. */
  live?: { last: number; at: number; stale: boolean } | null;
}) {
  const host = useRef<HTMLDivElement>(null);
  const parts = useRef<Parts | null>(null);
  const painted = useRef<Painted>({ shown: null, byCandle: new Map(), applied: null, timeline: [], guides: [], drag: [] });
  // The line drag's hands into the component's state (set each render; the chart's listeners are made once).
  const dropRef = useRef<(item: DragLine, to: number) => void>(() => {});
  const holdRef = useRef<(item: DragLine) => void>(() => {});
  const armRef = useRef<() => void>(() => {});
  const referenceRef = useRef<number | null>(null);  // the price a drop or its Undo judges sides from: live when fresh
  const latest = useRef<Read | null>(null);
  const [rawRead, setRead] = useState<Read | null>(null);
  const [tick, setTick] = useState(0);
  // With the side chart open, a line or alert moved on one chart makes the other read again (each keeps its own read).
  const [sideNudge, setSideNudge] = useState(0);
  const peerRef = useRef<() => void>(() => {});
  useEffect(() => { peerRef.current = side ? () => onChanged?.() : () => setSideNudge(n => n + 1); });
  const [hover, setHover] = useState<Hover | null>(null);
  const deskMode = useDeskMode(); // Paper mode keeps the chart's key in view
  // The REAL desk shows his real fills only: paper fills stay on the PAPER desk (his live desk had both on one chart).
  const read = useMemo<Read | null>(() => deskMode === "real" && rawRead && "data" in rawRead && rawRead.data.marks?.some(m => m.kind === "paper")
    ? { ...rawRead, data: { ...rawRead.data, marks: rawRead.data.marks.filter(m => m.kind !== "paper") } } : rawRead, [rawRead, deskMode]);
  const [chartApi, setChartApi] = useState<IChartApi | null>(null);  // for the event chips over the chart
  const [ownChoices, setChoices] = useState<Choices>({});
  const choices = sharedChoices ?? ownChoices;
  const [menu, setMenu] = useState<Menu | null>(null);
  const [status, setStatus] = useState<Status>(null);
  const [listed, setListed] = useState<{ key: string; at: number; alerts: DeskChartAlert[] } | null>(null);
  const press = useRef<Press | null>(null);
  const menuBox = useRef<HTMLDivElement>(null);
  const wallsRef = useRef<DeskWalls | null>(null);  // the walls drawn now, for the crosshair and the level menu
  const [wallTip, setWallTip] = useState<WallSpot | null>(null);
  const key = `${id}|${timeframe}`;
  // Drawing: off until the pencil; the armed tool, the selected line, a two-point tool's first point down.
  const [drawOn, setDrawOn] = useState(false);
  const [tool, setTool] = useState<DeskTool | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [second, setSecond] = useState(false);
  const [alertsOpen, setAlertsOpen] = useState(false);
  const [narrow, setNarrow] = useState(false);
  const [wide, setWide] = useState(false);  // room for a side chart (a laptop or wider)
  const drawActions = useRef<GestureActions>({ tool: null, pending: true, selected: null, magnet: false });
  const touched = useRef(false);  // the last press was a finger: a wider band selects a line
  useEffect(() => {
    const query = window.matchMedia("(max-width: 767px)");
    const roomy = window.matchMedia(`(min-width: ${SPLIT_MIN_PX}px)`);
    const apply = () => { setNarrow(query.matches); setWide(roomy.matches); };
    apply();
    query.addEventListener("change", apply);
    roomy.addEventListener("change", apply);
    return () => { query.removeEventListener("change", apply); roomy.removeEventListener("change", apply); };
  }, []);
  useEffect(() => {
    const stored = readChoices();
    const saved: Choices = stored.all?.momentum === undefined && !labOn() ? { ...stored, all: { ...stored.all, momentum: false } } : stored;
    setChoices(saved); // eslint-disable-line react-hooks/set-state-in-effect -- the store is read after hydration
    // Never chosen here: start from the lines his Charts workspace shows (VWAP, volume and the moving averages he keeps
    // on there), so the desk chart reads like the one he trades from. Held in state, not saved: until he picks here,
    // a change on Charts still carries over.
    if (Object.keys(stored).length) return;
    let live = true;
    void readChartSettings().then(settings => {
      const ind = settings?.indicators as Partial<Record<string, boolean>> | undefined;
      if (!live || !ind) return;
      const intraday: Shown = { vwap: ind.vwap ?? true, ema9: ind.ema9 ?? true, ema21: ind.ema20 ?? true, volume: ind.volume ?? true, rsi: false };  // RSI stays off here until he turns it on in Studies
      setChoices(now => now["2m"] || now["15m"] || now["1D"] ? now : { ...now,
        "2m": intraday, "15m": intraday,
        "1D": { ema21: ind.ema20 ?? true, sma50: ind.ema50 ?? true, sma200: ind.ema200 ?? true, volume: ind.volume ?? true, rsi: false },
      });
    });
    return () => { live = false; };
  }, []);

  // One chart for the component's life; a new symbol or timeframe swaps the data in place, so switching never blanks.
  useEffect(() => {
    const element = host.current;
    if (!element) return;
    const chart = createChart(element, {
      autoSize: true,
      // No logo over the candles: the header's ⓘ links TradingView and the library's notice on this page, as its licence asks.
      layout: { background: { type: ColorType.Solid, color: "#0e0e10" }, textColor: "#8d8d96", fontSize: 10, attributionLogo: false, panes: { separatorColor: "#27272a", separatorHoverColor: "#3a3a40" } },
      grid: { vertLines: { color: "#1b1b1e" }, horzLines: { color: "#1b1b1e" } },
      crosshair: { mode: CrosshairMode.Normal, vertLine: { color: "#77777f", labelBackgroundColor: "#3a3a40" }, horzLine: { color: "#77777f", labelBackgroundColor: "#3a3a40" } },
      rightPriceScale: { borderColor: "#27272a", scaleMargins: { top: 0.1, bottom: 0.08 }, entireTextOnly: true },
      timeScale: { borderColor: "#27272a", secondsVisible: false, rightOffset: RIGHT_ROOM, minBarSpacing: MIN_BAR_SPACING,
        tickMarkFormatter: (time: Time, kind: TickMarkType) => typeof time !== "number" ? null
          : kind <= TickMarkType.DayOfMonth ? tickFormats[kind as keyof typeof tickFormats].format(time * 1000) : clock.format(time * 1000) },
      localization: { timeFormatter: (time: Time) => typeof time === "number" ? nyWhen(time, painted.current.shown?.timeframe === "1D") : "" },
      // Drag and horizontal swipes pan, the wheel and a pinch zoom; a vertical swipe on a phone still scrolls the page.
      handleScroll: { mouseWheel: true, pressedMouseMove: true, horzTouchDrag: true, vertTouchDrag: false },
      handleScale: { mouseWheel: true, pinch: true, axisPressedMouseMove: true, axisDoubleClickReset: true },
      kineticScroll: { mouse: false, touch: false },
    });
    const candles = chart.addSeries(CandlestickSeries, {
      upColor: "#2bc9a4", downColor: "#ee617a", wickUpColor: "#2bc9a4", wickDownColor: "#ee617a", borderVisible: false,
      // A plan line near the price stays in view; one far off is named in the row above instead of crushing the candles.
      autoscaleInfoProvider: (original: () => AutoscaleInfo | null) => {
        const found = original();
        const data = painted.current.shown;
        if (!found?.priceRange || !data?.bars.length) return found;
        const last = data.bars[data.bars.length - 1].close;
        const near = [...data.levels.map(l => l.price), ...painted.current.guides.map(g => g.price)].filter(p => Math.abs(p - last) / last <= LEVEL_REACH);
        if (!near.length) return found;
        return { ...found, priceRange: { minValue: Math.min(found.priceRange.minValue, ...near), maxValue: Math.max(found.priceRange.maxValue, ...near) } };
      },
    });
    // Thin, faded and outside the price scale's fit: a far-off average never squeezes the candles.
    const studies = Object.fromEntries(LINES.map(name => [name, chart.addSeries(LineSeries, {
      color: STUDY[name].color + FADE, lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false,
      autoscaleInfoProvider: () => null,
    })])) as Record<LineKey, ISeriesApi<"Line">>;
    const markers = createSeriesMarkers(candles, []);
    const shade = new SessionShade(() => (painted.current.shown?.bars ?? []) as unknown as ChartBar[]);
    candles.attachPrimitive(shade);
    const stop = new TimeStopLine(() => painted.current.shown?.bars ?? [], () => painted.current.shown?.step ?? 60);
    candles.attachPrimitive(stop);
    const band = new ExpectedBand();
    candles.attachPrimitive(band);
    const momentum = new MomentumBand(() => painted.current.shown?.bars ?? [], () => painted.current.shown?.step ?? 60);
    candles.attachPrimitive(momentum);
    // His Charts levels and drawings, on Charts' drawing layer and gestures.
    const timeline = new Timeline(() => painted.current.timeline, () => painted.current.shown?.step ?? 60);
    const layer = new DrawingLayer(timeline);
    candles.attachPrimitive(layer);
    layer.setInteractive(false);
    const probes = (window as typeof window & { __tjDrawings?: Map<string, DrawingLayer> }).__tjDrawings;  // browser tests find lines by it
    probes?.set(side ? "desk-side" : "desk", layer);
    // Browser tests find a plan line or alert's height by it (``e2e/copilot-desk-line-drag.spec.ts``).
    const lineProbe = (window as typeof window & { __tjDeskLineY?: Map<string, (value: number) => number | null> }).__tjDeskLineY;
    lineProbe?.set(side ? "desk-side" : "desk", (value) => candles.priceToCoordinate(value));
    const gestures = drawingGestures({ element, chart, candles, layer, timeline, actions: () => drawActions.current, onSecond: setSecond });
    // The plan's lines and his alerts drag only while not drawing (the pencil's gestures own the press then).
    const drag = lineDrag({ element, chart, candles, lines: () => painted.current.drag,
      enabled: () => !!painted.current.shown && drawActions.current.pending && !drawActions.current.tool,
      onDrop: (item, to) => dropRef.current(item, to), onHold: (item) => holdRef.current(item), onArm: () => armRef.current() });
    const onMouseDown = (event: MouseEvent) => {
      gestures.mouseDown(event);
      if (!gestures.dragging()) drag.mouseDown(event);
    };
    const onHover = (event: MouseEvent) => drag.hover(event);
    const onTouchStart = (event: TouchEvent) => {
      if (gestures.dragging() || event.touches.length !== 1) { gestures.cancel(); drag.cancel(); return; }
      if (gestures.touchStart(event.touches[0])) { event.stopPropagation(); return; }
      drag.touchStart(event.touches[0]);
    };
    const onTouchMove = (event: TouchEvent) => { if (!drag.touchMove(event)) gestures.touchMove(event); };
    const onTouchEnd = (event: TouchEvent) => { if (!drag.touchEnd(event)) gestures.touchEnd(event); };
    element.addEventListener("mousedown", onMouseDown, true);
    element.addEventListener("mousemove", onHover);
    element.addEventListener("touchstart", onTouchStart, { capture: true, passive: true });
    element.addEventListener("touchmove", onTouchMove, { capture: true, passive: false });
    element.addEventListener("touchend", onTouchEnd, true);
    element.addEventListener("touchcancel", onTouchEnd, true);
    // While drawing, a click or tap on a line selects it; anywhere else drops the selection.
    chart.subscribeClick((event) => {
      const now = drawActions.current;
      if (now.pending || now.tool) return;
      const hit = event.point && (event.paneIndex ?? 0) === 0 ? layer.hit(event.point.x, event.point.y, touched.current ? TOUCH_SLOP : MOUSE_SLOP) : null;
      now.onSelect?.(hit?.id ?? null);
    });
    parts.current = { chart, candles, volume: null, rsi: null, lower: "", markers, shade, stop, lines: [], studies, layer, timeline, gestures, band, wallLines: [], momentum, drag, quiet: side };
    setChartApi(chart);
    painted.current.applied = null;  // a new chart starts from the default view
    if (latest.current) paint(parts.current, latest.current, painted.current, host.current, () => true, [], null, painted.current.guides);
    chart.subscribeCrosshairMove((event) => {
      if (drawActions.current.tool) gestures.hover(event.point && (event.paneIndex ?? 0) === 0 ? event.point : null, false);
      const wall = event.point && (event.paneIndex ?? 0) === 0 ? wallNear(candles, wallsRef.current, event.point.y, touched.current ? TOUCH_SLOP : MOUSE_SLOP) : null;
      setWallTip(prev => prev?.key === wall?.key ? prev : wall);
      const data = painted.current.shown;
      if (!data || !event.point || typeof event.time !== "number") { setHover(null); return; }
      const bar = candleOf(data.bars, data.step, event.time);
      if (!bar) { setHover(null); return; }
      // A full day of 2m candles is a pixel or two apart: the mark nearest the pointer, within ``HOVER_PX``, answers.
      let near: { time: number; gap: number } | null = null;
      for (const time of painted.current.byCandle.keys()) {
        const x = chart.timeScale().timeToCoordinate(time as UTCTimestamp);
        const gap = x === null ? Infinity : Math.abs(x - event.point.x);
        if (gap <= HOVER_PX && (!near || gap < near.gap)) near = { time, gap };
      }
      setHover({ bar, marks: near ? painted.current.byCandle.get(near.time) ?? [] : [], x: event.point.x, width: element.clientWidth });
    });
    return () => {
      gestures.detach();
      drag.cancel();
      element.removeEventListener("mousedown", onMouseDown, true);
      element.removeEventListener("mousemove", onHover);
      element.removeEventListener("touchstart", onTouchStart, true);
      element.removeEventListener("touchmove", onTouchMove, true);
      element.removeEventListener("touchend", onTouchEnd, true);
      element.removeEventListener("touchcancel", onTouchEnd, true);
      probes?.delete(side ? "desk-side" : "desk");
      lineProbe?.delete(side ? "desk-side" : "desk");
      parts.current = null; setChartApi(null); chart.remove();
    };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps -- one chart for the component's life; ``side`` never changes on it

  useEffect(() => {
    const controller = new AbortController();
    // A refresh that fails or comes back empty keeps the chart already shown for this symbol and timeframe.
    const settle = (next: Read) => setRead(prev => !good(next) && prev && prev.key === next.key && good(prev) ? prev : next);
    const at = Date.now();
    getDeskChart(id, timeframe, controller.signal)
      .then(data => { if (!controller.signal.aborted) settle({ key, at, data }); })
      .catch(failure => { if (!controller.signal.aborted) settle({ key, at, error: failure instanceof Error ? failure.message : "Unavailable right now." }); });
    return () => controller.abort();
  }, [id, timeframe, key, refreshKey, tick, nudge]);

  const data = read && read.key === key && good(read) && "data" in read ? read.data : null;
  const live = !!data?.live;
  useEffect(() => {
    if (!live) return;
    return everyDeskMinute(() => setTick(n => n + 1)); // the shared minute: the chart's read joins the desk's one request
  }, [live, key]);
  useEffect(() => { onRead?.(data); }, [data, onRead]);
  // A new read is the server's word on the alerts; another symbol or timeframe closes the menu and its message.
  // (A read asked for before the change answers with the alerts as they were: the local list stands until a later one.)
  useEffect(() => { setListed(prev => prev && read?.at !== undefined && read.at < prev.at ? prev : null); }, [read]); // eslint-disable-line react-hooks/set-state-in-effect -- the read replaces the local list
  useEffect(() => { setMenu(null); setStatus(null); setSelected(null); setTool(null); }, [key]); // eslint-disable-line react-hooks/set-state-in-effect -- a new chart starts clean

  // His drawings for this symbol (the shared chart settings), the gestures' view of them, and the layer's.
  const draw = useDeskDrawings(data?.symbol ?? null, data?.bars.at(-1)?.close ?? null);
  const drawRef = useRef(draw);
  const editing = drawOn && draw.usable && !!data;
  useEffect(() => {
    drawRef.current = draw;
    const made = (id: string | null) => { setTool(null); setStatus(null); if (id) setSelected(id); };
    drawActions.current = {
      tool: editing ? tool : null, pending: !editing, selected, magnet: draw.magnet,
      toolStyle: tool && tool !== "level" ? draw.toolStyles[tool] : undefined,
      onSelect: setSelected,
      onMove: (lineId, value) => { setStatus(null); draw.moveLevel(lineId, value); },
      onEditDrawing: (lineId, patch) => { setStatus(null); draw.editDrawing(lineId, patch); },
      onDraw: (value) => made(draw.addLevel(value)),
      onPlace: (kind, points) => made(draw.place(kind, points)),
    };
  }, [draw, editing, tool, selected]);
  // Off editing: only what sits near the price, calm (``calmShapes``), and none while "Your drawings" is off. The pencil
  // shows every one at full strength.
  const drawingsOn = isOn(choices, timeframe, "drawings");
  const calm = useMemo(() => drawingsOn ? calmShapes(draw.nearShapes) : [], [drawingsOn, draw.nearShapes]);
  useEffect(() => { parts.current?.layer.set(editing ? draw.shapes : calm, editing ? selected : null, editing || !side); }, [draw.shapes, calm, selected, editing, chartApi, side]);
  useEffect(() => {
    const current = parts.current;
    if (!current) return;
    current.layer.setInteractive(editing && !tool);
    current.gestures.forget(editing ? tool : null);
  }, [tool, editing, chartApi]);
  useEffect(() => { if (narrow && tool && tool !== "level") setTool(null); }, [narrow, tool]); // eslint-disable-line react-hooks/set-state-in-effect -- a phone draws lines only
  const deleteLine = (lineId: string) => {
    const name = draw.remove(lineId);
    setSelected(null);
    setMenu(null);
    if (name) setStatus({ text: `Deleted ${name.startsWith("Level ") ? "the line" : name.toLowerCase()}.`, tone: "ok", undo: () => { drawRef.current.undo(); setStatus(null); } });
  };
  const stopDrawing = () => { setDrawOn(false); setTool(null); setSelected(null); };
  useDrawKeys(editing && !menu, {
    remove: () => { if (selected) deleteLine(selected); },
    undo: () => { setStatus(null); draw.undo(); },
    redo: () => { setStatus(null); draw.redo(); },
    escape: () => { if (tool) setTool(null); else if (selected) setSelected(null); else stopDrawing(); },
  });

  const alerts = useMemo(() => listed && listed.key === key ? listed.alerts : data?.alerts ?? [], [listed, key, data]);
  const shownKey = STUDIES[timeframe].map(k => isOn(choices, timeframe, k) ? 1 : 0).join("");
  const pick = menu?.price ?? null;
  const news = useChartNews(id, timeframe, data, isOn(choices, timeframe, "news"));
  const headlines = news?.state === "ok" ? news.groups.reduce((n, g) => n + g.count, 0) : 0;
  // Walls: read only while shown, drawn only while current (a stale or failing read draws nothing).
  const wallsOn = STUDIES[timeframe].includes("walls") && isOn(choices, timeframe, "walls");
  const wallsRead = useDeskWalls(wallsOn && data ? data.symbol : null);
  const shownWalls = wallsOn && data && wallsRead.data?.symbol === data.symbol ? drawableWalls(wallsRead.data, wallsRead.failed) : null;
  useEffect(() => {
    wallsRef.current = shownWalls;
    const current = parts.current;
    if (!current) return;
    for (const line of current.wallLines) current.candles.removePriceLine(line);
    current.wallLines = (shownWalls?.levels ?? []).map(level => current.candles.createPriceLine({
      price: level.price, color: WALL_COLOR[level.kind], lineWidth: 1, lineStyle: LineStyle.LargeDashed, axisLabelVisible: false, title: "",
    }));
    const move = shownWalls?.expected_move;
    current.band.set(move ? { low: move.low, high: move.high, label: `Expected move ±${move.move.toFixed(2)}` } : null,
      (shownWalls?.levels ?? []).map(level => ({ price: level.price, text: `${WALL_TITLE[level.kind]} ${price(level.price)}`, color: WALL_COLOR[level.kind] })));
  }, [shownWalls, chartApi]);
  // The momentum paper book's band and marks: QQQ intraday only, today's records only (the chart's latest day).
  const momentumRead = useMomentumToday(data?.symbol === "QQQ" && data.timeframe !== "1D");
  const momentum = momentumRead && data && momentumRead.day === nyDayOf(data.bars[data.bars.length - 1].time) ? momentumRead : null;
  const momentumOn = !!momentum && isOn(choices, timeframe, "momentum");
  const bandShown = useMemo(() => momentumOn && momentum ? bandSteps(momentum) : [], [momentumOn, momentum]);
  const bookMarks = useMemo(() => momentumOn && momentum ? bandMarks(momentum) : [], [momentumOn, momentum]);
  useEffect(() => { parts.current?.momentum.set(bandShown); }, [bandShown, chartApi]);
  // The read onto the chart (and onto a chart built again, e.g. after a hot reload, from the last read), with the
  // studies chosen for its timeframe, the alerts and the level the menu is open on.
  useEffect(() => {
    latest.current = read;
    const tf = read && "data" in read ? read.data.timeframe : timeframe;
    // A new ticker's guides wait for its own read: never drawn on the previous ticker's candles.
    if (parts.current && read) paint(parts.current, read, painted.current, host.current, k => isOn(choices, tf, k), alerts, pick, read.key === key ? guides : NO_GUIDES,
      read.key === key ? bookMarks : []);
  }, [read, choices, alerts, pick, shownKey, timeframe, guides, key, bookMarks]);

  // The live price onto the candle still forming: its close, and its high or low when it goes past them. A price after
  // that candle waits for the next read (a new candle needs its volume and studies); a stale one is left off.
  const forming = useRef<{ key: string; time: number; high: number; low: number } | null>(null);
  useEffect(() => {
    const current = parts.current, shown = read && read.key === key && "data" in read ? read.data : null;
    if (!current || !shown || !now || now.stale || shown.timeframe === "1D" || !shown.bars.length) return;
    const bar = shown.bars[shown.bars.length - 1];
    if (now.at < bar.time || now.at >= bar.time + shown.step) return;
    const held = forming.current && forming.current.key === key && forming.current.time === bar.time ? forming.current : { key, time: bar.time, high: bar.high, low: bar.low };
    forming.current = { ...held, high: Math.max(held.high, bar.high, now.last), low: Math.min(held.low, bar.low, now.last) };
    current.candles.update({ time: bar.time as UTCTimestamp, open: bar.open, high: forming.current.high, low: forming.current.low, close: now.last });
  }, [now, read, key, choices, alerts, pick]);

  const toggle = (study: StudyKey) => setChoices(prev => {
    const at = slot(timeframe, study);
    const next = { ...prev, [at]: { ...prev[at], [study]: !isOn(prev, timeframe, study) } };
    saveChoices(next);
    return next;
  });

  // ---- the level menu: a tap on the price scale, a long-press or a right-click on the candles
  const at = useCallback((clientX: number, clientY: number, touch = false): Omit<Press, "clientX" | "clientY" | "at" | "timer"> | null => {
    const current = parts.current, element = host.current;
    if (!current || !element || !painted.current.shown) return null;
    const box = element.getBoundingClientRect();
    const x = clientX - box.left, y = clientY - box.top;
    const main = current.chart.panes()[0]?.getHeight() ?? 0;
    if (y < 0 || y > main || x < 0) return null;
    const value = current.candles.coordinateToPrice(y);
    if (value === null || !Number.isFinite(value) || value <= 0) return null;
    return { x, y, price: cents(value), axis: x > current.chart.timeScale().width(), touch };
  }, []);
  const openMenu = useCallback((spot: { x: number; y: number; price: number; axis: boolean; touch: boolean }) => {
    // On a drawn line, the menu is the line's, at its price.
    const current = parts.current, shown = painted.current.shown;
    const hit = current && !spot.axis ? current.layer.hit(spot.x, spot.y, spot.touch ? TOUCH_SLOP : MOUSE_SLOP) : null;
    const line = hit ? drawRef.current.find(hit.id) : null;
    const last = shown ? shown.reading?.last ?? shown.bars[shown.bars.length - 1]?.close ?? null : null;
    const where = line && current ? linePrice(line, current.timeline, last) : null;
    // Not on a drawn line but on a guide (a Scanner level): the menu opens at the guide's price.
    const slop = spot.touch ? TOUCH_SLOP : MOUSE_SLOP;
    const guide = !line && current ? painted.current.guides.find(g => {
      const y = current.candles.priceToCoordinate(g.price);
      return y !== null && Math.abs(y - spot.y) <= slop;
    }) : undefined;
    const item = line ? { id: line.id, name: itemName(line), at: where ? where.at : "where you pressed" } : undefined;
    // Near a wall (or the expected move's edge): the menu is that line's, at its price.
    const wall = !line && !guide && current ? wallNear(current.candles, wallsRef.current, spot.y, spot.touch ? TOUCH_SLOP : MOUSE_SLOP) : null;
    const width = host.current?.clientWidth ?? 360;
    const pane = parts.current?.chart.timeScale().width() ?? width;
    const x = spot.axis ? pane - MENU_W - 6 : spot.x > width / 2 ? spot.x - MENU_W - 12 : spot.x + 12;
    const height = host.current?.clientHeight ?? 320;
    setMenu({ price: where ? where.price : guide ? guide.price : wall ? wall.price : spot.price, x: Math.max(4, Math.min(width - MENU_W - 4, x)), y: Math.max(4, Math.min(spot.y - 20, height - 220)), plan: false, item,
      wall: wall ? { name: wall.name } : undefined });
    setStatus(null);
  }, []);
  const clearPress = () => { if (press.current?.timer) window.clearTimeout(press.current.timer); press.current = null; };
  const onPointerDown = (event: ReactPointerEvent) => {
    clearPress();
    // Only a first finger or the mouse: a second finger is a pinch.
    if (!event.isPrimary || event.button !== 0 || (menuBox.current && menuBox.current.contains(event.target as Node))) return;
    touched.current = event.pointerType === "touch";
    if (drawActions.current.tool) return;  // an armed tool places with this press
    if ((event.target as HTMLElement).closest?.('[data-testid="desk-chart-event"], [data-desk-news]')) return;  // an event chip or a headline: its own tooltip
    const spot = at(event.clientX, event.clientY, event.pointerType === "touch");
    if (!spot) return;
    // On a line that drags, the hold is the drag's (held still and lifted, it opens this menu itself).
    if (!spot.axis && parts.current?.drag.near(event.clientX, event.clientY, event.pointerType === "touch")) return;
    press.current = { ...spot, clientX: event.clientX, clientY: event.clientY, at: Date.now(),
      // A line held still for its menu does not drag on under it (as in Charts): the grab is dropped, unsaved.
      timer: spot.axis ? null : window.setTimeout(() => { press.current = null; parts.current?.gestures.cancel(); openMenu(spot); }, LONG_PRESS_MS) };
  };
  const onPointerMove = (event: ReactPointerEvent) => {
    const held = press.current;
    if (held && Math.hypot(event.clientX - held.clientX, event.clientY - held.clientY) > SLOP_PX) clearPress();
  };
  const onPointerUp = () => {
    const held = press.current;
    if (held?.axis && Date.now() - held.at < 600) openMenu(held);
    clearPress();
  };
  useEffect(() => {
    if (!menu) return;
    const away = (event: PointerEvent) => { if (menuBox.current && !menuBox.current.contains(event.target as Node)) setMenu(null); };
    const escape = (event: KeyboardEvent) => { if (event.key === "Escape") setMenu(null); };
    document.addEventListener("pointerdown", away);
    document.addEventListener("keydown", escape);
    return () => { document.removeEventListener("pointerdown", away); document.removeEventListener("keydown", escape); };
  }, [menu]);
  useEffect(() => () => clearPress(), []);

  const planIds = useMemo(() => new Set((data?.levels ?? []).map(level => level.id).filter((x): x is string => !!x)), [data]);
  const lastPrice = data ? data.reading?.last ?? data.bars[data.bars.length - 1].close : null;
  const show = useCallback((listing: AlertsPayload, symbol: string) => {
    setListed({ key, at: Date.now(), alerts: chartAlerts(listing, symbol, planIds) });
    peerRef.current();
  }, [key, planIds]);
  const fail = (failure: unknown) => setStatus({ text: failure instanceof Error ? failure.message : "That did not work. Try again.", tone: "error" });
  const undoCreate = (symbol: string, alertId: string) => {
    setStatus({ text: "Removing the alert…", tone: "ok" });
    removeAlert(alertId).then(listing => { show(listing, symbol); setStatus({ text: "Alert removed.", tone: "ok" }); }).catch(fail);
  };
  const alertHere = (level: number, item?: Menu["item"], wall?: Menu["wall"]) => {
    if (!data || lastPrice === null) return;
    const symbol = data.symbol;
    // From a drawn line: tied to it as Charts ties one (a level's own kind, any drawing's as a drawing), so Charts' menu on that line lists it.
    const line = item ? draw.find(item.id) : null;
    const source = line ? { source_kind: "kind" in line ? "drawing" as const : "level" as const, source_id: line.id,
      label: "kind" in line ? `${item!.name}${item!.at ? ` (${item!.at})` : ""}` : line.label } : { source_kind: "level" as const, source_id: "desk", label: wall ? `${wall.name}, from the desk` : DESK_LABEL };
    setMenu(null);
    setStatus({ text: "Setting the alert…", tone: "ok" });
    createAlert({ symbol, price: level, reference: lastPrice, condition: "crosses", interval: null, session: "regular", ...source })
      .then(listing => {
        show(listing, symbol);
        const made = listing.alerts.filter(a => a.symbol === symbol && a.state === "active" && a.source_id === source.source_id && Math.abs(a.price - level) < 1e-6)
          .sort((a, b) => b.armed_at - a.armed_at)[0];
        const what = made ? alertText(made, made.price).toLowerCase() : `crosses ${level.toFixed(2)}`;
        setStatus({ text: `Alert set: ${symbol} ${what}, regular hours.${listing.phone ? "" : " Phone alerts are not set up on this server."}`, tone: "ok",
          undo: made ? () => undoCreate(symbol, made.id) : undefined });
      }).catch(fail);
  };
  const removeOne = (alert: DeskChartAlert) => {
    if (!data || lastPrice === null) return;
    const symbol = data.symbol, reference = lastPrice;
    setStatus({ text: "Removing the alert…", tone: "ok" });
    removeAlert(alert.id).then(listing => {
      show(listing, symbol);
      setStatus({ text: `Alert removed: ${alert.text}.`, tone: "ok", undo: () => {
        setStatus({ text: "Setting it again…", tone: "ok" });
        createAlert({ symbol, price: alert.price, reference, condition: alert.condition, interval: alert.condition === "closes_beyond" ? alert.interval as Interval : null,
          session: alert.session, source_kind: "level", source_id: "desk", label: alert.label ?? DESK_LABEL })
          .then(again => {
            show(again, symbol);
            // Which side it waits on is judged again from the price now: say what was armed, not what was removed.
            const made = again.alerts.filter(a => a.symbol === symbol && a.state === "active" && Math.abs(a.price - alert.price) < 1e-6)
              .sort((a, b) => b.armed_at - a.armed_at)[0];
            setStatus({ text: `Alert set again: ${made ? alertText(made, made.price) : alert.text}.`, tone: "ok" });
          }).catch(fail);
      } });
    }).catch(fail);
  };
  const moveOne = (alert: DeskChartAlert, to: number, at?: number) => {
    if (!data || lastPrice === null) return;
    const symbol = data.symbol, reference = at ?? lastPrice, from = alert.price;
    setStatus({ text: "Moving the alert…", tone: "ok" });
    rearmAlert(alert.id, to, reference).then(listing => {
      show(listing, symbol);
      const moved = listing.alerts.find(a => a.id === alert.id);
      setStatus({ text: `Alert moved: ${moved ? alertText(moved, moved.price) : to.toFixed(2)} · re-armed.`, tone: "ok", undo: () => {
        setStatus({ text: "Moving it back…", tone: "ok" });
        rearmAlert(alert.id, from, reference).then(again => { show(again, symbol); setStatus({ text: `Alert back at ${from.toFixed(2)}.`, tone: "ok" }); }).catch(fail);
      } });
    }).catch(failure => { setTick(n => n + 1); fail(failure); });  // a dragged line goes back where it was
  };
  // ---- a plan line or an alert dragged on the chart (``lib/deskLineDrag.ts``): saved on the drop, with Undo
  const reread = () => { setTick(n => n + 1); peerRef.current(); window.dispatchEvent(new CustomEvent(DESK_CHANGED_EVENT, { detail: {} })); };
  /** Moves a plan's entry or stop (its alert, armed again from ``reference``) or its target (a line) to ``to``. */
  const movePlanLine = async (item: DragLine, to: number, reference: number, planId: string) => {
    if (item.kind === "target") await putTarget(planId, to);
    else await rearmAlert(item.id, to, reference);
  };
  /** Why a plan's stop can't go to ``to`` with the price at ``reference``: through the price it would fire the moment it
   * is armed, and past the plan's target it would leave the target on the losing side. Null when it can. */
  const stopProblem = (to: number, reference: number): string | null => {
    const direction = data?.plan?.direction;
    if (!direction) return null;
    const long = direction === "long";
    if (long ? to >= reference : to <= reference) return `A ${direction}'s stop goes ${long ? "below" : "above"} the price (${price(reference)} now), so ${price(to)} was not saved.`;
    const target = data?.levels.find(l => l.role === "target")?.price;
    if (target !== undefined && (long ? to >= target : to <= target)) return `A ${direction}'s stop stays ${long ? "below" : "above"} its target ${price(target)}, so ${price(to)} was not saved.`;
    return null;
  };
  const dropLine = (item: DragLine, to: number) => {
    if (!data || lastPrice === null) return;
    // The live price when it is fresh (the alert's side is judged from it), else the chart's last.
    const reference = referenceRef.current ?? lastPrice;
    if (item.kind === "alert") {
      const alert = alerts.find(a => a.id === item.id);
      if (alert) moveOne(alert, to, reference);
      return;
    }
    const plan = data.plan;
    if (!plan) return;
    const from = item.price, word = LEVEL_WORD[item.kind];
    const problem = item.kind === "invalidation" ? stopProblem(to, reference) : null;
    if (problem) { setStatus({ text: problem, tone: "error" }); reread(); return; }  // refused: the line goes back
    setStatus({ text: `Moving the ${word.toLowerCase()}…`, tone: "ok" });
    movePlanLine(item, to, reference, plan.id).then(() => {
      reread();
      const rearmed = item.kind === "target" ? "" : " · alert re-armed";
      setStatus({ text: `${word} moved to ${price(to)}${rearmed}.`, tone: "ok", undo: () => {
        // Judged again from the price now: the old stop may be through it by the time Undo is pressed.
        const now_ = referenceRef.current ?? reference;
        const again = item.kind === "invalidation" ? stopProblem(from, now_) : null;
        if (again) { setStatus({ text: again.replace("was not saved", "was not put back"), tone: "error" }); return; }
        setStatus({ text: `Moving the ${word.toLowerCase()} back…`, tone: "ok" });
        movePlanLine(item, from, now_, plan.id)
          .then(() => { reread(); setStatus({ text: `${word} back at ${price(from)}${rearmed}.`, tone: "ok" }); })
          .catch(fail);
      } });
    }).catch(failure => { reread(); fail(failure); });
  };
  const holdLine = (item: DragLine) => {  // held still and lifted: the line's menu, at its price
    const current = parts.current;
    const y = current?.candles.priceToCoordinate(item.price);
    if (!current || y === null || y === undefined) return;
    openMenu({ x: current.chart.timeScale().width() / 2, y, price: item.price, axis: false, touch: true });
  };
  useEffect(() => {  // the chart's listeners are made once: they reach this render's handlers through refs
    dropRef.current = dropLine;
    holdRef.current = holdLine;
    armRef.current = () => { clearPress(); setMenu(null); };
    referenceRef.current = now && !now.stale ? now.last : lastPrice;
  });
  const planHere = (level: number, role: "entry" | "invalidation") => {
    if (!data) return;
    const line = menu?.item ? draw.find(menu.item.id) : null;
    setMenu(null);
    // A drawn level, ray or zone as the invalidation: Charts' "Plan this" message and drawn plan (``lib/drawPlan.ts``).
    const source = line && role === "invalidation" ? planSource(line, lastPrice) : null;
    const pair = source ? pairLevels({ ...source, price: level }, null, lastPrice) : null;
    if (pair) { actions?.go(copilotLabHref(data.symbol, planMessage(data.symbol, data.timeframe, lastPrice, pair), { kind: "chart", ref: null }, drawnPlan(pair))); return; }
    actions?.go(planFromHere(data.symbol, data.timeframe, lastPrice, level, role));
  };
  const askHere = (level: number) => {
    if (!data) return;
    setMenu(null);
    actions?.ask(data.symbol, askAboutLevel(data.symbol, data.timeframe, level, data));
  };

  const reset = () => { if (parts.current && painted.current.shown) defaultRange(parts.current, painted.current.shown, host.current); };
  // A chart whose default view was set while it was hidden gets it again when it is laid out; a view he set holds.
  useEffect(() => {
    const element = host.current;
    if (!element || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => requestAnimationFrame(() => {
      if (element.dataset.unfit && element.clientWidth > 0 && parts.current && painted.current.shown) defaultRange(parts.current, painted.current.shown, element);
    }));
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  const switching = !!read && read.key !== key;
  // Another timeframe of the same ticker stays on show, dimmed, while the new one is read; another ticker's candles never do.
  const other = switching && "data" in read && read.data.symbol !== symbol;
  // The side chart: on a wide screen, another timeframe than this one's.
  const sideShown = split && wide && !side && split.timeframe && split.timeframe !== timeframe ? split.timeframe : null;
  const unavailable = read && read.key === key ? ("error" in read ? read.error : read.data.state !== "ok" || !read.data.bars.length ? (read.data.reason ?? "No bars came back.") : null) : null;
  const daily = data?.timeframe === "1D";
  const byCandle = useMemo(() => data ? marksByCandle(data, bookMarks) : new Map<number, DeskChartMark[]>(), [data, bookMarks]);
  const allMarks = useMemo(() => [...byCandle.values()].flat(), [byCandle]);
  const index = useMemo(() => new Map((data?.bars ?? []).map((bar, i) => [bar.time, i])), [data]);
  const lastBar = data ? data.bars[data.bars.length - 1] : null;
  const rsiValues = useMemo(() => rsi((data?.bars ?? []).map(b => b.close)), [data]);  // as its pane draws it
  const readout = hover?.bar ?? lastBar;
  const at_i = readout ? index.get(readout.time) ?? null : null;
  const offScale = useMemo(() => {
    if (!data || !lastBar) return new Set<string>();
    return new Set(data.levels.filter(l => Math.abs(l.price - lastBar.close) / lastBar.close > LEVEL_REACH).map(l => l.role));
  }, [data, lastBar]);
  const wallsWord = !wallsOn ? "" : shownWalls ? (shownWalls.expiration ? expiryWord(shownWalls.expiration, data?.as_of) : "")
    : wallsRead.failed || wallsRead.data?.state === "stale" ? "stale" : !wallsRead.data || wallsRead.data.state === "loading" ? "…" : "none";
  const value = (study: StudyKey): string => {
    if (study === "walls") return wallsWord;
    if (study === "momentum") {
      // At the crosshair's candle; without one, the band in force now (the last one checked).
      const step = hover ? bandAt(bandShown, hover.bar.time) : bandShown.filter(s => !s.ahead).at(-1);
      return step ? `${price(step.lower)}–${price(step.upper)}` : "";
    }
    if (!data || at_i === null) return "";
    if (study === "levels") return "";
    if (study === "drawings") return draw.nearShapes.length ? String(draw.nearShapes.length) : "";
    if (study === "news") return headlines ? String(headlines) : "";
    if (study === "volume") {
      const rvol = data.studies?.rvol?.[at_i];
      const vol = compact.format(data.bars[at_i].volume);
      return rvol == null ? vol : `${vol} · ${rvol.toFixed(1)}×${daily ? " 30d" : ""}`;
    }
    const found = study === "rsi" ? rsiValues[at_i] : data.studies?.[study as DeskStudySeries]?.[at_i];
    return found == null ? "—" : price(found);
  };
  const drawn = data ? LINES.filter(k => STUDIES[data.timeframe].includes(k) && isOn(choices, data.timeframe, k) && data.studies?.[k]?.some(v => v != null)) : [];

  // "Your drawings" only when this symbol has some.
  const offered = STUDIES[timeframe].filter(study => (study !== "momentum" || momentum) && (study !== "drawings" || draw.shapes.length > 0));
  const studyButtons = (list: boolean) => (
    <div role="group" aria-label="Studies" data-testid="desk-chart-studies" data-use="chart.studies" className="flex flex-col text-xs tabular-nums">
      {offered.map(study => {
        const on = isOn(choices, timeframe, study);
        return (
          <button key={study} type="button" aria-pressed={on} onClick={() => toggle(study)} data-testid={`desk-study-${study}`}
            title={study === "news" && on && news ? newsTitle(news) : study === "walls" ? wallsTitle(on, wallsRead.data, wallsRead.failed) : `${on ? "Hide" : "Show"} ${STUDY[study].name}`}
            className={cn("min-h-11 shrink-0 rounded px-2 text-left hover:bg-secondary", list ? "" : "sm:min-h-8", on ? "" : "text-muted-foreground/60 line-through")}
            style={on ? { color: STUDY[study].color } : undefined}>
            {STUDY[study].name}{on && value(study) ? <span className="text-foreground/80"> {value(study)}</span> : null}
          </button>
        );
      })}
    </div>
  );
  const tools: ChartTools = {
    studies: studyButtons(false), studyList: studyButtons(true),
    studiesOn: offered.filter(study => isOn(choices, timeframe, study)).length,
    alerts: data ? <AlertsButton count={alerts.length} open={alertsOpen} onToggle={() => setAlertsOpen(open => !open)} /> : null,
    draw: <PencilButton on={drawOn} disabled={!data || !draw.usable} count={draw.shapes.length} onToggle={() => drawOn ? stopDrawing() : setDrawOn(true)} />,
    drawing: { on: drawOn, disabled: !data || !draw.usable, toggle: () => drawOn ? stopDrawing() : setDrawOn(true) },
    reset, ready: !!data, narrow, info: null,
    split: split && wide && !side ? { side: sideShown, offered: DESK_TIMEFRAMES.filter(t => t !== timeframe), pick: split.onPick } : null,
  };
  // The read-out over the chart's top-left corner: the candle under the pointer (else the last), each study's value there.
  const values = data ? offered.filter(study => study !== "levels" && study !== "news" && study !== "drawings" && isOn(choices, timeframe, study) && value(study)) : [];
  const paperDrawn = allMarks.some(mark => mark.kind === "paper");
  const momentumDrawn = allMarks.some(mark => mark.kind === "momentum");
  const kinds = new Set(allMarks.map(mark => mark.kind));
  const nextTimeframe = NEXT_TIMEFRAME[timeframe];
  // The chart's facts: the plan's lines (or "no plan lines saved"), the guides, a time stop, a report, then the reading's
  // as-of and facts. Since the calm pass they live behind the header's ⓘ, so the default view is the candles.
  const facts = (
    <div data-testid="desk-chart-facts" className="flex flex-col gap-y-1 text-[11px] leading-4 tabular-nums text-muted-foreground">
        <span data-testid="desk-chart-lines" className="flex min-w-0 flex-wrap items-center gap-x-3 empty:hidden">
          {data?.levels.map(level => (
            <span key={level.role} style={{ color: COLOR[level.role] }}>{level.label}{offScale.has(level.role) ? " (off the chart)" : ""}</span>
          ))}
          {data && !data.levels.length && id !== "market" && !guides.length && <span>no plan lines saved</span>}
          {data && guides.length > 0 && <span data-testid="desk-chart-guides" style={{ color: COLOR.guide }}>{guides.map(g => `${g.label} ${price(g.price)}${lastBar && Math.abs(g.price - lastBar.close) / lastBar.close > LEVEL_REACH ? " (off the chart)" : ""}`).join(" · ")}</span>}
          {data?.time_stop && <span style={{ color: COLOR.stop }}>Time stop {stopWhen(data.time_stop.at)}</span>}
          {data && earningsHeader(data.events, data.as_of) && <span data-testid="desk-chart-earnings" className="text-sky-200">{earningsHeader(data.events, data.as_of)}</span>}
        </span>
        <span className="min-w-0">{reading}</span>
      </div>
  );
  // Every kind of mark drawn has its key. Under the chart only while it says something a glance needs: paper or the
  // momentum book's marks drawn, or the desk in Paper mode; otherwise it waits in the ⓘ.
  const legend = (
    <p aria-label="Legend" data-testid="desk-chart-legend" className="flex flex-wrap gap-x-3 gap-y-1 text-xs text-muted-foreground">
      <Key color={COLOR.fill} glyph="▲▼">your fills</Key>
      {paperDrawn && <Key color={COLOR.paper} glyph="■P">paper</Key>}
      {momentumDrawn && <Key color={COLOR.momentum} glyph="■M">momentum paper book</Key>}
      <Key color={COLOR.ping} glyph="●">pings</Key>
      {(id !== "market" || kinds.has("radar")) && <Key color={COLOR.radar} glyph="■">Radar</Key>}
      {kinds.has("tradingview") && <Key color={COLOR.tradingview} glyph="●">TradingView</Key>}
    </p>
  );
  const legendShown = paperDrawn || momentumDrawn || deskMode === "paper";
  tools.info = (
    <>
      {facts}
      {!legendShown && <div className="border-t pt-1.5"><p className="pb-0.5 text-[11px] font-medium uppercase tracking-wide text-muted-foreground">Key</p>{legend}</div>}
      {/* The library's licence asks for its notice and a link to TradingView on the page; this replaces the chart's logo. */}
      <p data-testid="desk-chart-attribution" className="border-t pt-1.5 text-[11px] text-muted-foreground">
        Charts: <a href="https://www.tradingview.com/" target="_blank" rel="noreferrer" className="underline-offset-2 hover:text-foreground hover:underline">TradingView Lightweight Charts™</a>{" "}
        <a href="/lightweight-charts-NOTICE.txt" className="underline-offset-2 hover:text-foreground hover:underline">notice</a>
      </p>
    </>
  );

  return (
    <div className="space-y-1.5">
      {head?.(tools)}
      {under}
      {editing && <DrawBar narrow={narrow} tool={tool} selected={selected} canUndo={draw.canUndo} undoName={draw.undoName} second={second}
        onTool={(next) => { setTool(current => current === next ? null : next); setSelected(null); draw.setError(""); }}
        onDelete={() => { if (selected) deleteLine(selected); }} onUndo={() => { setStatus(null); draw.undo(); }} />}
      {/* On a phone the pencil waits in More: the way out of drawing sits by the bar. */}
      {editing && narrow && (
        <button type="button" onClick={stopDrawing} data-testid="desk-draw-done"
          className="inline-flex min-h-11 items-center rounded-md border px-3 text-xs text-foreground hover:bg-secondary">Done drawing</button>
      )}
      {draw.error && <p role="alert" className="text-xs text-rose-300">{draw.error}</p>}
      {data && alertsOpen && <AlertList alerts={alerts} last={lastPrice} onMove={moveOne} onRemove={removeOne} />}
      {status && (
        <p role="status" data-testid="desk-chart-status" className={`flex flex-wrap items-center gap-x-2 text-xs ${status.tone === "error" ? "text-rose-300" : "text-foreground"}`}>
          <span>{status.text}</span>
          {status.undo && <button type="button" onClick={status.undo} className="min-h-11 rounded px-1 text-xs text-muted-foreground underline hover:text-foreground sm:min-h-0">Undo</button>}
        </p>
      )}
      <div className={sideShown ? "flex gap-1.5" : undefined}>
      <div className={cn("relative", sideShown && "min-w-0 flex-[3]")} onPointerDownCapture={onPointerDown} onPointerMoveCapture={onPointerMove} onPointerUpCapture={onPointerUp}
        onPointerCancelCapture={clearPress} onContextMenu={(event) => {
          if (menuBox.current?.contains(event.target as Node)) { event.preventDefault(); return; }
          if ((event.target as HTMLElement).closest?.("[data-desk-news]")) return;  // a headline keeps the browser's menu (copy link)
          if (drawActions.current.tool) { event.preventDefault(); return; }  // an armed tool: no menu
          if (parts.current?.drag.dragging()) { event.preventDefault(); return; }  // a phone's long-press while a line is held
          const spot = at(event.clientX, event.clientY, touched.current);
          if (!spot) return;  // the volume pane and the time axis keep the browser's own menu
          event.preventDefault();
          clearPress();
          parts.current?.gestures.cancel();
          openMenu(spot);
        }}>
        <div ref={host} role="img" aria-label={label} data-testid={side ? "desk-side-canvas" : "desk-chart-canvas"} data-timeframe={data?.timeframe ?? ""}
          data-bars={data?.bars.length ?? 0} data-marks={allMarks.length} data-mark-shapes={allMarks.map(m => `${m.kind}:${markShape(m)}`).join(",")} data-studies={drawn.join(",")}
          data-volume={data && STUDIES[data.timeframe].includes("volume") && isOn(choices, data.timeframe, "volume") ? "on" : "off"}
          data-rsi={data && STUDIES[data.timeframe].includes("rsi") && isOn(choices, data.timeframe, "rsi") ? "on" : "off"}
          data-reference={data && isOn(choices, data.timeframe, "levels") && STUDIES[data.timeframe].includes("levels") ? (data.reference ?? []).length : 0}
          data-alerts={alerts.length} data-drawings={draw.shapes.length} data-drawings-shown={editing ? draw.shapes.length : calm.length} data-selected={editing && selected ? selected : undefined} data-tool={editing && tool ? tool : undefined}
          data-news={!isOn(choices, timeframe, "news") ? "off" : news?.state === "ok" ? news.groups.length : news?.state ?? "loading"}
          data-walls={!wallsOn ? "off" : shownWalls ? shownWalls.levels.length : wallsRead.failed ? "failed" : wallsRead.data?.state ?? "loading"}
          data-momentum={!momentum ? "none" : momentumOn ? bandShown.length : "off"}
          style={{ WebkitTouchCallout: "none", WebkitUserSelect: "none", userSelect: "none" }}
          className={cn(CHART_HEIGHT, "w-full overflow-hidden rounded border", editing && tool && "cursor-crosshair")} />
        {!unavailable && !switching && <ChartEventMarks chart={chartApi} data={data} />}
        {!unavailable && !switching && data && <ChartNewsMarks chart={chartApi} news={news} symbol={data.symbol} timeframe={data.timeframe}
          onAsk={actions ? (text) => actions.ask(data.symbol, text) : undefined} />}
        {/* The read-out in the chart's top-left corner, under the headline dots: the candle under the crosshair and the
            studies' values there, only while the pointer is on the chart (the price is the header's otherwise); and a chip
            whenever paper fills are drawn. Never takes the pointer. */}
        {!unavailable && !switching && readout && (
          <div data-testid="desk-chart-overlay" className="pointer-events-none absolute left-1.5 top-6 z-[3] max-w-[calc(100%-4.5rem)] text-[11px] leading-4 tabular-nums [text-shadow:0_0_3px_#0e0e10,0_0_2px_#0e0e10]">
            <p className={cn("truncate text-muted-foreground", !hover?.bar && "invisible")} data-testid="desk-chart-readout">
              {nyWhen(readout.time, daily)} · O {price(readout.open)} H {price(readout.high)} L {price(readout.low)} C <span className="text-foreground">{price(readout.close)}</span>
              {readout.extended && <> · {readout.time < (data?.bars.find(b => !b.extended && nyDayOf(b.time) === nyDayOf(readout.time))?.time ?? Infinity) ? "pre-market" : "after hours"}</>}
            </p>
            {values.length > 0 && (
              <p data-testid="desk-chart-values" className={cn("truncate", !hover?.bar && "invisible")}>
                {values.map((study, i) => <span key={study} style={{ color: STUDY[study].color }}>{i ? " · " : ""}{STUDY[study].name} <span className="text-foreground/80">{value(study)}</span></span>)}
              </p>
            )}
            {(paperDrawn || momentumDrawn) && (
              <p className="pt-0.5"><span data-testid="desk-chart-paper" className="rounded border border-violet-200/40 bg-background/80 px-1 text-[10px] font-medium tracking-wide text-violet-100 [text-shadow:none]">PAPER fills shown</span></p>
            )}
          </div>
        )}
        {hover && hover.marks.length > 0 && !menu && (
          <div role="tooltip" data-testid="desk-chart-tip"
            className="pointer-events-none absolute top-2 z-10 max-w-[min(20rem,85%)] rounded border bg-popover/95 px-2 py-1.5 text-xs shadow"
            style={hover.x > hover.width / 2 ? { right: `${Math.max(8, hover.width - hover.x + 12)}px` } : { left: `${hover.x + 12}px` }}>
            {hover.marks.map((mark, i) => (
              <p key={i} className="leading-snug">
                <span style={{ color: COLOR[mark.kind] }}>{KIND_WORD[mark.kind]}</span>
                <span className="text-foreground"> · {mark.text}</span>
                <span className="text-muted-foreground"> · {nyWhen(mark.at)}</span>
              </p>
            ))}
          </div>
        )}
        {wallTip && shownWalls && !menu && !(hover && hover.marks.length > 0) && (
          <div role="tooltip" data-testid="desk-walls-tip"
            className="pointer-events-none absolute left-2 z-10 max-w-[min(22rem,85%)] rounded border bg-popover/95 px-2 py-1.5 text-xs leading-snug shadow"
            style={{ top: `${Math.max(4, wallTip.y + 10)}px` }}>
            <p><span style={{ color: wallTip.color }}>{wallTip.name}</span> <span className="tabular-nums text-foreground">{price(wallTip.price)}</span></p>
            <p className="text-foreground/90">{wallTip.hint}</p>
            <p className="text-muted-foreground">{shownWalls.expiration ? `${expiryWord(shownWalls.expiration, data?.as_of)} expiry · ` : ""}dealer side assumed (long calls, short puts), not known</p>
          </div>
        )}
        {/* Above the chart library's own pane divider (its row-resize handle sits at z-index 50), which otherwise takes
            the click on an item the menu lays over the volume pane's top edge. */}
        {menu && data && (
          <div ref={menuBox} role="menu" aria-label={`At ${price(menu.price)}`} data-testid="desk-level-menu"
            className="absolute z-[51] rounded-md border bg-popover/95 p-1 text-xs shadow-lg"
            style={{ left: menu.x, top: menu.y, width: MENU_W }}>
            <p className="flex items-center justify-between px-2 py-1 tabular-nums text-muted-foreground">
              <span>{menu.item ? <span data-testid="desk-level-menu-line" className="text-foreground">{menu.item.name}{menu.item.at ? ` (${menu.item.at})` : ""} · </span>
                : menu.wall ? <span data-testid="desk-level-menu-wall" className="text-foreground">{data.symbol} {menu.wall.name} · </span> : `${data.symbol} `}<span className="text-foreground">{price(menu.price)}</span>{lastPrice !== null ? ` · ${signedPct((menu.price / lastPrice - 1) * 100, 1)} from last` : ""}</span>
              <button type="button" aria-label="Close" onClick={() => setMenu(null)} className="min-h-11 min-w-11 rounded text-muted-foreground hover:text-foreground sm:min-h-6 sm:min-w-6">×</button>
            </p>
            {!menu.plan ? <>
              <button type="button" role="menuitem" onClick={() => alertHere(menu.price, menu.item, menu.wall)}
                className="block min-h-11 w-full rounded px-2 text-left hover:bg-secondary sm:min-h-8">Alert when price crosses here</button>
              {actions && <button type="button" role="menuitem" onClick={() => setMenu({ ...menu, plan: true })}
                className="block min-h-11 w-full rounded px-2 text-left hover:bg-secondary sm:min-h-8">Plan from here…</button>}
              {actions && <button type="button" role="menuitem" onClick={() => askHere(menu.price)}
                className="block min-h-11 w-full rounded px-2 text-left hover:bg-secondary sm:min-h-8">Ask the copilot about this level</button>}
              {menu.item && <button type="button" role="menuitem" onClick={() => deleteLine(menu.item!.id)}
                className="block min-h-11 w-full rounded px-2 text-left text-rose-300 hover:bg-secondary sm:min-h-8">Delete this {menu.item.name.startsWith("Level ") ? "line" : menu.item.name.toLowerCase()}</button>}
            </> : <>
              <p className="px-2 pb-1 text-muted-foreground">Plan from {price(menu.price)} as the… (nothing is saved)</p>
              <button type="button" role="menuitem" onClick={() => planHere(menu.price, "entry")}
                className="block min-h-11 w-full rounded px-2 text-left hover:bg-secondary sm:min-h-8">Entry trigger</button>
              <button type="button" role="menuitem" onClick={() => planHere(menu.price, "invalidation")}
                className="block min-h-11 w-full rounded px-2 text-left hover:bg-secondary sm:min-h-8">Invalidation</button>
            </>}
          </div>
        )}
        {side && (
          <p data-testid="desk-side-timeframe" className="pointer-events-none absolute left-1.5 top-1 z-[3] text-[11px] font-medium tabular-nums text-muted-foreground [text-shadow:0_0_3px_#0e0e10]">{timeframe}</p>
        )}
        {data?.delayed && !unavailable && !switching && (
          <p data-testid="desk-chart-delayed" title="The regular chart feed is down, so today's candles come from the Alpaca SIP backup."
            className="pointer-events-none absolute left-2 top-1 z-10 rounded bg-background/80 px-1.5 text-[11px] text-muted-foreground">Alpaca backup · about 15 min delayed</p>
        )}
        {(!read || switching) && !unavailable && (
          <div data-testid="desk-chart-reading" className={cn("absolute inset-0 z-10 flex items-center justify-center rounded text-sm text-muted-foreground", other ? "bg-background" : "bg-background/60")}>Reading the chart…</div>
        )}
        {unavailable && (
          // Above the library's canvases (they stack at z-index 2), so an empty timeframe is never a blank box.
          <div data-testid="desk-chart-empty" className="absolute inset-0 z-10 flex flex-col items-center justify-center gap-1.5 rounded border bg-background px-4 text-center">
            <p className="text-sm text-foreground">{read && "error" in read ? "Chart unavailable" : emptyTitle(timeframe)}</p>
            <p className="text-xs text-muted-foreground">{unavailable}</p>
            {nextTimeframe && onTimeframe && (
              <button type="button" data-testid="desk-chart-empty-next" onClick={() => onTimeframe(nextTimeframe)}
                className="mt-1 inline-flex min-h-11 items-center rounded-md border px-3 text-xs text-foreground hover:bg-secondary sm:min-h-8">
                Show {nextTimeframe}: {nextTimeframe === "15m" ? "earlier sessions" : "the last few months"}
              </button>
            )}
          </div>
        )}
      </div>
      {sideShown && (
        <div data-testid="desk-side-chart" className="min-w-0 flex-[2]">
          <DeskChart id={id} symbol={symbol} timeframe={sideShown} refreshKey={refreshKey} label={`${label} · side chart, ${sideShown}`} actions={actions} live={now} guides={guides}
            side sharedChoices={choices} nudge={sideNudge} onChanged={() => setTick(n => n + 1)} />
        </div>
      )}
      </div>
      {legendShown && !side && legend}
      {data && !side && (
        <ul aria-label="On the chart" className="sr-only" data-testid="desk-chart-marks">
          {data.levels.map(level => <li key={level.role}>{level.label}</li>)}
          {(data.reference ?? []).map(line => <li key={line.key}>{line.label}</li>)}
          {guides.map(g => <li key={g.label}>{g.label} {price(g.price)}</li>)}
          {alerts.map(alert => <li key={alert.id}>Alert · {alert.text}</li>)}
          {allMarks.map((mark, i) => <li key={i}>{KIND_WORD[mark.kind]} · {mark.text} · {nyWhen(mark.at)}</li>)}
          {data.time_stop && <li>Time stop {stopWhen(data.time_stop.at)} · {data.time_stop.text}</li>}
          {shownWalls?.levels.map(level => <li key={level.kind}>{level.name} {price(level.price)} · {level.hint}</li>)}
          {shownWalls?.expected_move && <li>Expected move {price(shownWalls.expected_move.low)} to {price(shownWalls.expected_move.high)} · {shownWalls.expected_move.hint}</li>}
          {shownWalls && <li>{shownWalls.assumption}</li>}
          {bandShown.map(s => <li key={s.from}>Momentum band{s.ahead ? " (ahead)" : ""} from {nyWhen(s.from)}: {price(s.lower)} to {price(s.upper)}</li>)}
          {chartEvents(data.events, nyDayOf(data.as_of)).map(e => <li key={e.key}>{e.lines.join(" ")}</li>)}
          {news?.state === "ok" && news.groups.flatMap(g => g.items.map(item => <li key={item.url}>Headline · {item.source} · {newsWhen(item.at, news.as_of)} · {item.headline}</li>))}
        </ul>
      )}
    </div>
  );
}
