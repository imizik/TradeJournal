import type { IChartApi, IPriceLine, ISeriesApi, SeriesType, Time } from "lightweight-charts";
import { DRAG_START, MOUSE_SLOP, TOUCH_SLOP } from "./drawings";

/**
 * Dragging the desk chart's plan lines and price alerts straight on the chart, as in TradingView (docs/copilot-lab.md
 * § The desk). A mouse grabs a line within ``MOUSE_SLOP`` and drags it; a finger holds the line for ``HOLD_MS`` first
 * (so a swipe across it still pans), then drags. Held and lifted without moving, ``onHold`` opens the line's menu.
 * The line follows the pointer on the chart only; the drop hands the new price to ``onDrop``, which saves it (or says
 * why not and puts it back). Escape, a second finger or a cancelled touch puts it back unsaved.
 *
 * A press on a line never reaches the library (capture phase, stopped), so the chart does not pan under it, the same
 * way ``drawingGestures`` keeps a drawn line's drag off the chart.
 */
export type DragLine = {
  kind: "alert" | "entry" | "invalidation" | "target";
  /** The alert's id, or the plan level's (``target:<capture>`` for a target). */
  id: string;
  price: number;
  /** The line's word, shown with the price while it moves ("Invalidation", "Alert"). */
  word: string;
  line: IPriceLine;
  width: number;
};

export const HOLD_MS = 450;
const cents = (value: number) => Math.round(value * 100) / 100;

type Grab = { item: DragLine; touch: number | null; from: number; fromX: number; offset: number; to: number; moved: boolean; armed: boolean; timer: number | null };

export type LineDrag = ReturnType<typeof lineDrag>;

export function lineDrag({ element, chart, candles, lines, enabled, onDrop, onHold, onArm }: {
  element: HTMLElement; chart: IChartApi; candles: ISeriesApi<SeriesType, Time>;
  /** The draggable lines drawn now. */
  lines(): DragLine[];
  /** False while something else owns the press (drawing, a menu, no read). */
  enabled(): boolean;
  onDrop(item: DragLine, to: number): void;
  onHold(item: DragLine): void;
  /** A finger's hold armed a drag (the chart's own long-press menu must not open). */
  onArm?(): void;
}) {
  let grab: Grab | null = null;
  const local = (clientY: number) => clientY - element.getBoundingClientRect().top;
  const localX = (clientX: number) => clientX - element.getBoundingClientRect().left;
  const pane = () => chart.panes()[0]?.getHeight() ?? 0;

  /** The line nearest ``y`` within ``slop`` px, on the candles (not the price scale). */
  const near = (x: number, y: number, slop: number): DragLine | null => {
    if (!enabled() || x < 0 || x > chart.timeScale().width() || y < 0 || y > pane()) return null;
    let best: { item: DragLine; gap: number } | null = null;
    for (const item of lines()) {
      const at = candles.priceToCoordinate(item.price);
      const gap = at === null ? Infinity : Math.abs(at - y);
      if (gap <= slop && (!best || gap < best.gap)) best = { item, gap };
    }
    return best?.item ?? null;
  };
  const show = (item: DragLine, value: number, bold: boolean) =>
    item.line.applyOptions({ price: value, title: `${item.word} ${value.toFixed(2)}`, lineWidth: (bold ? Math.max(3, item.width + 1) : item.width) as 1 | 2 | 3 | 4 });
  const follow = (y: number) => {
    if (!grab) return;
    if (!grab.moved && Math.abs(y - grab.from) < DRAG_START) return;
    const value = candles.coordinateToPrice(Math.max(0, Math.min(pane(), y + grab.offset)));
    if (value === null || !Number.isFinite(value) || cents(value) <= 0) return;
    grab.moved = true;
    grab.to = cents(value);
    show(grab.item, grab.to, true);
  };
  const stopListening = () => {
    window.removeEventListener("mousemove", onMouseMove);
    window.removeEventListener("mouseup", onMouseUp);
    window.removeEventListener("keydown", onEscape, true);
  };
  /** Ends the grab: a moved line is dropped (saved by ``onDrop``) or put back. */
  const finish = (commit: boolean) => {
    const done = grab;
    grab = null;
    stopListening();
    if (!done) return;
    if (done.timer) window.clearTimeout(done.timer);
    const moved = done.moved && Math.abs(done.to - done.item.price) >= 0.005;
    if (commit && moved) { show(done.item, done.to, false); onDrop(done.item, done.to); return; }
    show(done.item, done.item.price, false);
    if (commit && done.armed && !done.moved) onHold(done.item);
  };
  const onEscape = (event: KeyboardEvent) => { if (event.key === "Escape" && grab) { event.preventDefault(); event.stopPropagation(); finish(false); } };
  const onMouseMove = (event: MouseEvent) => follow(local(event.clientY));
  const onMouseUp = () => finish(true);
  const start = (item: DragLine, x: number, y: number, touch: number | null, armed: boolean): Grab => {
    const at = candles.priceToCoordinate(item.price) ?? y;
    return { item, touch, from: y, fromX: x, offset: at - y, to: item.price, moved: false, armed, timer: null };
  };

  return {
    dragging: () => !!grab?.armed,
    /** Is there a line to grab at this point (a finger's wider band)? The chart's own long-press menu waits for it. */
    near: (clientX: number, clientY: number, touch: boolean) => !!near(localX(clientX), local(clientY), touch ? TOUCH_SLOP : MOUSE_SLOP),
    cancel: () => finish(false),
    /** The cursor over the chart: a resize arrow on a line it can drag. */
    hover(event: MouseEvent) {
      if (grab) return;
      const over = near(localX(event.clientX), local(event.clientY), MOUSE_SLOP);
      element.style.cursor = over ? "ns-resize" : "";
    },
    /** A mousedown in the capture phase: grabs a line (and the chart never sees the press). */
    mouseDown(event: MouseEvent): boolean {
      if (event.button !== 0 || grab) return false;
      const x = localX(event.clientX), y = local(event.clientY);
      const item = near(x, y, MOUSE_SLOP);
      if (!item) return false;
      event.stopPropagation();
      event.preventDefault();
      grab = start(item, x, y, null, true);
      window.addEventListener("mousemove", onMouseMove);
      window.addEventListener("mouseup", onMouseUp);
      window.addEventListener("keydown", onEscape, true);
      return true;
    },
    /** One finger down on a line: held still for ``HOLD_MS`` it arms the drag. The chart still sees the touch, so a
     * finger that moves first pans as before. */
    touchStart(touch: Touch) {
      if (grab) { finish(false); return; }
      const x = localX(touch.clientX), y = local(touch.clientY);
      const item = near(x, y, TOUCH_SLOP);
      if (!item) return;
      const held = start(item, x, y, touch.identifier, false);
      held.timer = window.setTimeout(() => {
        if (grab !== held) return;
        held.timer = null;
        held.armed = true;
        show(item, item.price, true);
        onArm?.();
        try { navigator.vibrate?.(10); } catch { /* not every phone */ }
      }, HOLD_MS);
      grab = held;
      window.addEventListener("keydown", onEscape, true);
    },
    /** A finger moving: before the hold it is a pan (the grab is dropped); after it, the line follows and the page and
     * chart stay put. True when it was the dragging finger. */
    touchMove(event: TouchEvent): boolean {
      if (!grab || grab.touch === null) return false;
      if (event.touches.length > 1) { finish(false); return false; }
      const touch = [...event.changedTouches].find(t => t.identifier === grab!.touch);
      if (!touch) return false;
      const y = local(touch.clientY);
      if (!grab.armed) {
        if (Math.abs(y - grab.from) > 8 || Math.abs(localX(touch.clientX) - grab.fromX) > 8) finish(false);
        return false;
      }
      event.preventDefault();
      event.stopPropagation();
      follow(y);
      return true;
    },
    touchEnd(event: TouchEvent): boolean {
      if (!grab || grab.touch === null) return false;
      const touch = [...event.changedTouches].find(t => t.identifier === grab!.touch);
      if (!touch) return false;
      const armed = grab.armed;
      // The library saw this finger go down, so it must see it lift too (or it keeps the touch and ignores the next pan).
      finish(event.type === "touchend" && armed);
      return armed;
    },
  };
}
