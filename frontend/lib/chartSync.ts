import { useAppAccess } from "@/components/AccessProvider";
import { useCallback, useEffect, useRef, useState } from "react";
import type { SetStateAction } from "react";
import { apiUrl } from "@/lib/api";
import { DEFAULT_SETTINGS, LAYER_GROUPS, MAX_KEPT_LAYOUTS, STORAGE_KEY, cleanFillLabels, cleanIndicatorColors, cleanLayoutProportions, cleanOptionsLayer, cleanPanelStudies, cleanProportions, layoutKeys, sanitizeSettings, uniqueLayoutNames, validSymbol } from "@/lib/charts";
import type { ChartSettings, Indicators } from "@/lib/charts";
import { cleanDrawings, cleanToolStyles, DRAWING_KINDS, MAX_DRAWINGS } from "@/lib/drawings";

/**
 * Chart settings saved on the server, so the phone and the desktop share
 * levels, watchlist, intervals, indicators, layout, saved layouts and the
 * chart grid's proportions (C7.4; the dock's width stays on each device).
 *
 * The symbol on screen and the recent symbols stay per device: switching
 * symbols is constant and must never race another device's save. Browser
 * storage keeps a full copy, used when the server cannot be reached, plus the
 * revision and server copy it was based on. The server refuses a save based on
 * an older revision (HTTP 409); this device then re-applies its own changes on
 * top of the newer copy and saves again, so edits from both devices survive.
 */
export type SharedSettings = Omit<ChartSettings, "symbol" | "recent">;
export type SyncState = "loading" | "saving" | "saved" | "offline";
/** Another part of the page saved the settings (a copilot card drew a level): every copy reads them again now. */
export const CHART_SETTINGS_SAVED = "tradejournal:chart-settings-saved";
type ServerCopy = { revision: number; data: unknown };
type Meta = { revision: number; base: SharedSettings };

const META_KEY = "tradejournal.charts.sync.v1";
const REFRESH_MS = 30_000;
const json = (value: unknown) => JSON.stringify(value);

/** The shared part of the settings in a canonical key order, so equal settings compare equal. */
export function shared(settings: ChartSettings): SharedSettings {
  const { intervals, panelSymbols, watchlist, session, layout, indicators, indicatorColors, levels, drawings, toolStyles, magnet, hiddenGroups, studiesHidden, autoLevelsHidden, optionsLayer, rangeBandsHidden, vwapBandsHidden, newsHidden, fillLabels, newsOnSmall, volumeCandles, panelStudies, linkRange, smallSize, immersiveWatchlist, layouts, proportions, layoutProportions } = settings;
  const kept = layouts.map(({ id, name, ...arrangement }) => ({ id, name, ...layoutKeys(arrangement) }));
  const sizes = cleanLayoutProportions(layoutProportions, kept);
  return { intervals, panelSymbols, watchlist, session, layout, indicators, linkRange, smallSize, immersiveWatchlist,
    layouts: kept,
    // Top-level fields, which a tab on an older build leaves out of its saves and the server therefore keeps.
    proportions: cleanProportions(proportions), layoutProportions: Object.fromEntries(Object.keys(sizes).sort().map((id) => [id, sizes[id]])),
    levels: Object.fromEntries(Object.keys(levels).sort().filter((symbol) => levels[symbol].length).map((symbol) => [symbol, levels[symbol]])),
    // Always sent, even empty: the server keeps a field a save leaves out, so omitting it could never clear it.
    drawings: cleanDrawings(Object.fromEntries(Object.keys(drawings).sort().map((symbol) => [symbol, drawings[symbol]])), validSymbol),
    toolStyles: cleanToolStyles(toolStyles), magnet, hiddenGroups: { levels: hiddenGroups.levels, drawings: hiddenGroups.drawings }, studiesHidden, autoLevelsHidden,
    // A top-level field too: a tab on a build before C4.4 leaves it out of its saves, so the server keeps it.
    optionsLayer: cleanOptionsLayer(optionsLayer),
    // Likewise for C2.7's range bands.
    rangeBandsHidden,
    vwapBandsHidden,
    // And for T3.5's news markers.
    newsHidden,
    // And for the fill labels and the small charts' news.
    fillLabels: cleanFillLabels(fillLabels), newsOnSmall, volumeCandles,
    // And for each smaller chart's own studies.
    panelStudies: cleanPanelStudies(panelStudies),
    // Always sent, even empty, so resetting the colors clears what the server kept.
    indicatorColors: cleanIndicatorColors(indicatorColors) };
}
const same = (a: SharedSettings, b: SharedSettings) => json(a) === json(b);
const fromServer = (data: unknown) => shared(sanitizeSettings(data ?? {}));

/** `theirs` without what this device removed since `base`, plus what it added or changed. */
function mergeItems<T>(base: T[], mine: T[], theirs: T[], id: (item: T) => string): T[] {
  const before = new Map(base.map((item) => [id(item), json(item)]));
  const kept = new Set(mine.map(id));
  const changed = new Map(mine.filter((item) => before.get(id(item)) !== json(item)).map((item) => [id(item), item]));
  const out = theirs.filter((item) => kept.has(id(item)) || !before.has(id(item))).map((item) => changed.get(id(item)) ?? item);
  const present = new Set(out.map(id));
  return [...out, ...[...changed.values()].filter((item) => !present.has(id(item)))];
}

/** `theirs` with each key whose value this device changed since `base` (added, changed or removed) taken from `mine`. */
function mergeKeys<T>(base: Record<string, T>, mine: Record<string, T>, theirs: Record<string, T>): Record<string, T> {
  const out = { ...theirs };
  for (const key of new Set([...Object.keys(base), ...Object.keys(mine)])) {
    if (json(mine[key]) === json(base[key])) continue;
    if (key in mine) out[key] = mine[key];
    else delete out[key];
  }
  return out;
}

/**
 * Three-way merge: re-apply this device's edits since `base` to `theirs`, the
 * newer copy another device saved. Levels, drawings, the watchlist and saved
 * layouts merge item by item (a layout or a drawing is one item: saved, changed
 * or deleted whole, so hiding or locking one is a change to it), and a saved
 * layout's proportions with it, by its id; indicators, tool styles and hidden
 * groups merge key by key, and each panel's studies panel by panel; any other setting this device changed keeps this
 * device's value (the grid's proportions are one value).
 */
export function rebase(base: SharedSettings, mine: SharedSettings, theirs: SharedSettings): SharedSettings {
  const out: SharedSettings = { ...theirs, indicators: { ...theirs.indicators } };
  const scalars = ["intervals", "panelSymbols", "session", "layout", "linkRange", "smallSize", "immersiveWatchlist", "magnet", "studiesHidden", "autoLevelsHidden", "optionsLayer", "rangeBandsHidden", "vwapBandsHidden", "newsHidden", "fillLabels", "newsOnSmall", "volumeCandles", "proportions"] as const;
  for (const key of scalars) if (json(mine[key]) !== json(base[key])) Object.assign(out, { [key]: mine[key] });
  for (const key of Object.keys(mine.indicators) as (keyof Indicators)[])
    if (mine.indicators[key] !== base.indicators[key]) out.indicators[key] = mine.indicators[key];
  out.indicatorColors = mergeKeys<string>(base.indicatorColors as Record<string, string>, mine.indicatorColors as Record<string, string>, theirs.indicatorColors as Record<string, string>);
  // Each panel's studies on their own: two devices changing different panels both keep their change.
  out.panelStudies = theirs.panelStudies.map((own, i) => json(mine.panelStudies[i]) !== json(base.panelStudies[i]) ? mine.panelStudies[i] : own);
  out.hiddenGroups = { ...theirs.hiddenGroups };
  for (const group of LAYER_GROUPS) if (mine.hiddenGroups[group] !== base.hiddenGroups[group]) out.hiddenGroups[group] = mine.hiddenGroups[group];
  out.toolStyles = { ...theirs.toolStyles };
  for (const kind of DRAWING_KINDS) if (json(mine.toolStyles[kind]) !== json(base.toolStyles[kind])) out.toolStyles[kind] = mine.toolStyles[kind];
  out.watchlist = mergeItems(base.watchlist, mine.watchlist, theirs.watchlist, (symbol) => symbol).slice(0, 30);
  out.layouts = uniqueLayoutNames(mergeItems(base.layouts, mine.layouts, theirs.layouts, (layout) => layout.id).slice(0, MAX_KEPT_LAYOUTS));
  out.layoutProportions = mergeKeys(base.layoutProportions, mine.layoutProportions, theirs.layoutProportions); // shared() drops those of deleted layouts
  const levels = { ...theirs.levels };
  for (const symbol of new Set([...Object.keys(base.levels), ...Object.keys(mine.levels)])) {
    const merged = mergeItems(base.levels[symbol] ?? [], mine.levels[symbol] ?? [], theirs.levels[symbol] ?? [], (level) => level.id).slice(0, 30);
    if (merged.length) levels[symbol] = merged;
    else delete levels[symbol];
  }
  const drawings = { ...theirs.drawings };
  for (const symbol of new Set([...Object.keys(base.drawings), ...Object.keys(mine.drawings)])) {
    const merged = mergeItems(base.drawings[symbol] ?? [], mine.drawings[symbol] ?? [], theirs.drawings[symbol] ?? [], (drawing) => drawing.id).slice(0, MAX_DRAWINGS);
    if (merged.length) drawings[symbol] = merged;
    else delete drawings[symbol];
  }
  return shared({ ...DEFAULT_SETTINGS, ...out, levels, drawings });
}

class Conflict extends Error {
  constructor(readonly current: ServerCopy) { super("revision_conflict"); }
}

async function fetchSettings(): Promise<ServerCopy> {
  const response = await fetch(apiUrl("/charts/settings"), { cache: "no-store", signal: AbortSignal.timeout(5000) });
  // A refused read is read to its end too, so the connection is free again.
  if (!response.ok) { await response.text().catch(() => ""); throw new Error("Chart settings are unavailable."); }
  return response.json();
}

/** The server's chart settings as the workspace would read them, for a page that only shows the levels and drawings
 * (the desk's Grid); null when they cannot be read. Nothing is saved. */
export async function readChartSettings(): Promise<SharedSettings | null> {
  try { const server = await fetchSettings(); return server.data ? fromServer(server.data) : shared(DEFAULT_SETTINGS); } catch { return null; }
}

async function saveSettings(baseRevision: number, data: SharedSettings): Promise<ServerCopy> {
  const response = await fetch(apiUrl("/charts/settings"), {
    method: "PUT", headers: { "Content-Type": "application/json" }, signal: AbortSignal.timeout(10_000),
    body: JSON.stringify({ base_revision: baseRevision, data }),
  });
  const body = await response.json().catch(() => null);
  if (response.status === 409 && body?.detail?.current) throw new Conflict(body.detail.current);
  if (!response.ok) throw new Error("Chart settings could not be saved.");
  return body;
}

function readLocal(): { settings: ChartSettings | null; meta: Meta | null } {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    const meta = JSON.parse(localStorage.getItem(META_KEY) ?? "null");
    return {
      settings: raw ? sanitizeSettings(JSON.parse(raw)) : null,
      meta: meta && Number.isInteger(meta.revision) && meta.revision >= 0 && meta.base
        ? { revision: meta.revision, base: fromServer(meta.base) } : null,
    };
  } catch { return { settings: null, meta: null }; }
}

function writeLocal(settings: ChartSettings, meta: Meta): boolean {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(settings));
    localStorage.setItem(META_KEY, JSON.stringify(meta));
    return true;
  } catch { return false; }
}

/**
 * The workspace's settings: loaded from the server (merging in anything this
 * browser changed that the server has not seen, including settings saved
 * before the server kept them), saved there shortly after each change, and
 * refreshed when the page regains focus or every 30 seconds while visible.
 */
export function useChartSettings(initialSymbol?: string, { borrowed = false }: {
  /** Another page (the desk) shows and edits the shared settings: it keeps the symbol and recent list this browser
   * stored for Charts, so Charts opens where it was left. */
  borrowed?: boolean;
} = {}) {
  const { owner, grants } = useAppAccess();
  const localOnly = !owner;
  const allowedSymbols = (grants.symbols ?? []).join(",");
  const [settings, setSettings] = useState<ChartSettings>(() => ({ ...DEFAULT_SETTINGS, ...(initialSymbol && validSymbol(initialSymbol) ? { symbol: initialSymbol } : {}) }));
  const [ready, setReady] = useState(false);
  // This browser's copy is on screen while the server's loads: charts may read with it.
  // Saving still waits for `ready`, so nothing is written against an unknown revision.
  const [localReady, setLocalReady] = useState(false);
  const [previousSymbol, setPreviousSymbol] = useState(DEFAULT_SETTINGS.symbol);
  const [sync, setSync] = useState<SyncState>("loading");
  const [stored, setStored] = useState(true);
  // Set when a save was refused and merged; cleared by this device's next change.
  const [merged, setMerged] = useState(false);
  const latest = useRef(settings);
  const revision = useRef(0);
  const confirmed = useRef(shared(DEFAULT_SETTINGS)); // the server's copy at `revision`
  // Copies sent whose answer never came: the server may hold one of them, and then its newer revision is this device's own.
  const unanswered = useRef<SharedSettings[]>([]);
  const saving = useRef(false);
  const edits = useRef(0);
  const pending = useRef<number | undefined>(undefined);
  const own = useCallback((next: ChartSettings): ChartSettings => {
    if (!borrowed) return next;
    const kept = readLocal().settings;
    return kept ? { ...next, symbol: kept.symbol, recent: kept.recent } : next;
  }, [borrowed]);

  const push = useCallback(async function push() {
    if (localOnly) return;
    const sending = shared(latest.current);
    if (saving.current || same(sending, confirmed.current)) return;
    saving.current = true;
    setSync("saving");
    let saved: SyncState = "saved";
    let acknowledged = false;
    try {
      const saved = await saveSettings(revision.current, sending);
      revision.current = saved.revision;
      confirmed.current = sending;
      unanswered.current = [];
      acknowledged = true;
    } catch (err) {
      if (err instanceof Conflict) {
        // Another device saved first: keep its changes and put this device's on top. An unanswered save of this
        // device's own is the base itself, so what was changed or undone since then stands.
        const theirs = fromServer(err.current.data);
        const mine = unanswered.current.some((sent) => same(sent, theirs));
        const merged = rebase(mine ? theirs : confirmed.current, shared(latest.current), theirs);
        unanswered.current = [];
        revision.current = err.current.revision;
        confirmed.current = theirs;
        setSettings((prior) => ({ ...merged, symbol: prior.symbol, recent: prior.recent })); // saved again next
        setMerged(!mine);
      } else {
        if (!unanswered.current.some((sent) => same(sent, sending))) unanswered.current.push(sending);
        saved = "offline";
      }
    }
    saving.current = false;
    setStored(writeLocal(own(latest.current), { revision: revision.current, base: confirmed.current }));
    const stillDirty = acknowledged && !same(shared(latest.current), confirmed.current);
    setSync(stillDirty ? "saving" : saved);
    // Undo may have returned to the old confirmed copy while this save was in
    // flight. Its effect then needed no save, but this ACK changed the base.
    // Conflict merges wait for their settings effect; failed writes stay offline.
    if (stillDirty) {
      window.clearTimeout(pending.current);
      pending.current = window.setTimeout(() => void push(), 400);
    }
  }, [localOnly, own]);

  useEffect(() => {
    let alive = true;
    const local = readLocal();
    if (localOnly) {
      const allowed = allowedSymbols.split(",").filter(Boolean);
      const saved = local.settings ?? DEFAULT_SETTINGS;
      const safe = { ...saved, watchlist: allowed, symbol: allowed.includes(saved.symbol) ? saved.symbol : allowed[0] ?? "SPY", recent: [], levels: {}, drawings: {} };
      queueMicrotask(() => { if (alive) { setPreviousSymbol(safe.symbol); setSettings(safe); setReady(true); setSync("saved"); } });
      return () => { alive = false; };
    }
    const base = local.meta?.base ?? shared(DEFAULT_SETTINGS);
    // This browser's copy shows while the server's loads (read after hydration,
    // so the server render matches). Anything changed meanwhile is part of this
    // device's changes, merged in below.
    queueMicrotask(() => { if (alive && local.settings) {
      setPreviousSymbol(local.settings.symbol);
      setSettings({ ...local.settings, ...(initialSymbol && validSymbol(initialSymbol) ? { symbol: initialSymbol } : {}) });
      setLocalReady(true);
    } });
    fetchSettings().then((server) => {
      if (!alive) return;
      const theirs = server.data ? fromServer(server.data) : shared(DEFAULT_SETTINGS);
      revision.current = server.revision;
      confirmed.current = theirs;
      // A first visit after the server started keeping settings has no base:
      // everything saved in this browser merges in as this device's changes.
      setSettings((current) => {
        const mine = shared(current);
        return { ...(same(mine, base) ? theirs : rebase(base, mine, theirs)), symbol: current.symbol, recent: current.recent };
      });
      setSync("saved");
    }, () => {
      if (!alive) return;
      revision.current = local.meta?.revision ?? 0;
      confirmed.current = base;
      setSync("offline");
    }).finally(() => { if (alive) setReady(true); });
    return () => { alive = false; };
  }, [localOnly, allowedSymbols, initialSymbol]);

  useEffect(() => {
    latest.current = settings;
    if (!ready) return;
    edits.current += 1;
    setStored(writeLocal(own(settings), { revision: revision.current, base: confirmed.current }));
    window.clearTimeout(pending.current);
    if (localOnly || same(shared(settings), confirmed.current)) return;
    setSync((state) => state === "saved" ? "saving" : state);
    // A change made while a save is in flight waits for it, then saves on top.
    const attempt = () => { if (saving.current) pending.current = window.setTimeout(attempt, 250); else void push(); };
    pending.current = window.setTimeout(attempt, 400);
  }, [settings, ready, push, localOnly, own]);

  useEffect(() => {
    if (!ready || localOnly) return;
    const refresh = async () => {
      if (document.hidden || saving.current) return;
      // Unsaved changes (made offline, or while a save failed) go first; a conflict merges them.
      if (!same(shared(latest.current), confirmed.current)) { void push(); return; }
      const before = edits.current;
      try {
        const server = await fetchSettings();
        setSync((state) => state === "offline" ? "saved" : state);
        // A change made during the request is newer than this copy; its save will merge.
        if (edits.current !== before || saving.current || server.revision === revision.current) return;
        const theirs = server.data ? fromServer(server.data) : shared(DEFAULT_SETTINGS);
        const mine = unanswered.current.some((sent) => same(sent, theirs));
        unanswered.current = [];
        revision.current = server.revision;
        confirmed.current = theirs;
        if (mine) { void push(); return; } // this device's own save, then changed back: what is on screen is newer
        setSettings((prior) => ({ ...theirs, symbol: prior.symbol, recent: prior.recent }));
      } catch { setSync("offline"); }
    };
    const onVisible = () => { if (!document.hidden) void refresh(); };
    const timer = window.setInterval(() => void refresh(), REFRESH_MS);
    document.addEventListener("visibilitychange", onVisible);
    window.addEventListener("focus", onVisible);
    window.addEventListener(CHART_SETTINGS_SAVED, onVisible);
    return () => { window.clearInterval(timer); document.removeEventListener("visibilitychange", onVisible); window.removeEventListener("focus", onVisible); window.removeEventListener(CHART_SETTINGS_SAVED, onVisible); };
  }, [ready, push, localOnly]);

  useEffect(() => () => window.clearTimeout(pending.current), []);

  const update = useCallback((action: SetStateAction<ChartSettings>) => { setMerged(false); setSettings(action); }, []);
  return { settings, setSettings: update, ready, localReady, sync, merged, stored, previousSymbol };
}
