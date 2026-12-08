"use client";

import { useEffect, useState } from "react";
import { Bell, BellOff } from "lucide-react";
import { CATEGORY_LABELS, chooseCategories, deviceStatus, registerWorker, sendTest, serverState, thisEndpoint, turnOff, turnOn,
  type Category, type DeviceStatus, type WebPushState } from "@/lib/webPush";

/** The menu's one line for the app's own phone notifications (lib/webPush.ts): turn them on for this device, send a
 * test, or the one step that stands in the way (add to Home Screen on iPhone, unblock in Settings). */
export default function PhoneNotifications() {
  const [server, setServer] = useState<WebPushState | null>(null);
  const [status, setStatus] = useState<DeviceStatus | null>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [endpoint, setEndpoint] = useState<string | null>(null);

  useEffect(() => { if (status === "on") void thisEndpoint().then(setEndpoint).catch(() => null); }, [status]);

  useEffect(() => {
    let live = true;
    serverState().then(async (state) => { if (live) { setServer(state); setStatus(await deviceStatus(state)); } })
      .catch(async () => { if (live) setStatus(await deviceStatus(null)); });
    return () => { live = false; };
  }, []);

  if (!status || status === "unsupported" || (server && !server.public_key && status !== "install")) return null;

  const run = (work: () => Promise<string | null>) => async () => {
    setBusy(true); setNote(null);
    try { setNote(await work()); } catch (error) {
      setNote(error instanceof Error ? error.message : "That did not work.");
      // A device the push service forgot is dropped on the server: show this one as off again.
      await serverState().then(async (state) => { setServer(state); setStatus(await deviceStatus(state)); }).catch(() => null);
    } finally { setBusy(false); }
  };
  const on = run(async () => {
    // The first read can fail (signed out, offline): read again here so the tap says why instead of crashing.
    const current = server ?? await serverState();
    if (!current.public_key) throw new Error("App notifications are not set up on the server yet.");
    const state = await turnOn(current.public_key);
    setServer(state); setStatus(await deviceStatus(state));
    const { sent } = await sendTest();
    return sent ? "On. A test ping is on its way." : null;
  });
  const off = run(async () => { const state = await turnOff(); setServer(state); setStatus(await deviceStatus(state)); return "Off on this device."; });
  const chosen = server?.devices.find((d) => d.endpoint === endpoint)?.categories ?? [];
  const toggle = (category: Category) => run(async () => {
    const next = chosen.includes(category) ? chosen.filter((c) => c !== category) : [...chosen, category];
    setServer(await chooseCategories(next));
    return null;
  });
  const test = run(async () => { const { sent } = await sendTest(); return `Test sent to ${sent} device${sent === 1 ? "" : "s"}.`; });

  const button = "flex min-h-11 items-center gap-1.5 rounded-md px-2 text-xs hover:bg-secondary hover:text-foreground md:min-h-8";
  return (
    <div className="mt-4 border-t pt-3 text-xs text-muted-foreground" data-testid="phone-notifications">
      {status === "install" && <p className="px-2 leading-relaxed">For pings from this app: tap Share, then <span className="text-foreground">Add to Home Screen</span>, open it from there and turn them on here.</p>}
      {status === "blocked" && <p className="px-2 leading-relaxed"><BellOff className="mr-1 inline h-3.5 w-3.5" aria-hidden />Notifications are off for this app. Turn them on in Settings › Notifications › Trade Journal.</p>}
      {status === "off" && <button disabled={busy} onClick={on} className={`${button} text-foreground`}><Bell className="h-3.5 w-3.5" aria-hidden />Get pings on this device</button>}
      {status === "on" && <div className="flex flex-wrap items-center gap-x-1">
        <span className="flex items-center gap-1.5 px-2 text-foreground"><Bell className="h-3.5 w-3.5 text-emerald-400" aria-hidden />Pings on{server && !server.enabled ? " (server switch off)" : ""}</span>
        <button disabled={busy} onClick={test} className={button}>Send a test</button>
        <button disabled={busy} onClick={off} className={button}>Turn off</button>
      </div>}
      {status === "on" && endpoint && <div role="group" aria-label="Which pings buzz this device" className="mt-1 flex flex-wrap gap-1.5 px-2">
        {(server?.categories ?? []).map((category) => {
          const picked = chosen.includes(category);
          return <button key={category} disabled={busy} aria-pressed={picked} onClick={toggle(category)}
            className={`min-h-9 rounded-full border px-3 text-xs md:min-h-7 ${picked ? "border-primary/60 bg-primary/15 text-foreground" : "border-border text-muted-foreground"}`}>{CATEGORY_LABELS[category]}</button>;
        })}
      </div>}
      {note && <p role="status" className="mt-1 px-2">{note}</p>}
    </div>
  );
}

/** Keeps the worker current once this device has said yes, so a tap on a ping always opens the app. */
export function useNotificationWorker(enabled: boolean) {
  useEffect(() => {
    if (enabled && typeof Notification !== "undefined" && Notification.permission === "granted") void registerWorker().catch(() => null);
  }, [enabled]);
}
