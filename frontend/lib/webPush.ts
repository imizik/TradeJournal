import { apiUrl } from "@/lib/api";

/** The app's own phone notifications (backend/app/engine/web_push.py, public/sw.js). */
export type Category = "guards" | "reviews" | "other";
export const CATEGORY_LABELS: Record<Category, string> = { guards: "Guards", reviews: "Reviews", other: "Other" };
export type WebPushState = { enabled: boolean; public_key: string | null; categories: Category[];
  devices: { endpoint: string; label: string; added_at: number | null; categories: Category[] }[] };

export type DeviceStatus =
  | "unsupported" // this browser has no Web Push
  | "install" // iPhone/iPad Safari: only the home-screen app can get notifications
  | "blocked" // the owner said no; only the phone's Settings can undo it
  | "off" // can be turned on here
  | "on"; // this device's subscription is saved on the server

const isIos = () => /iPad|iPhone|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
const standalone = () => window.matchMedia("(display-mode: standalone)").matches || (navigator as Navigator & { standalone?: boolean }).standalone === true;

function keyBytes(base64url: string) {
  const raw = atob((base64url + "=".repeat((4 - (base64url.length % 4)) % 4)).replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from(raw, (c) => c.charCodeAt(0));
}

async function json<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(apiUrl(path), { ...init, headers: { "Content-Type": "application/json", ...init?.headers } });
  if (!response.ok) {
    const detail = await response.json().then((b) => b?.detail).catch(() => null);
    throw new Error(typeof detail === "string" ? detail : `Request failed (${response.status})`);
  }
  return response.json();
}

export const serverState = () => json<WebPushState>("/copilot/web-push");

/** Keeps the worker current; it is what shows a ping and opens its card. Safe to call on every page. */
export async function registerWorker() {
  if (!("serviceWorker" in navigator)) return null;
  return navigator.serviceWorker.register("/sw.js", { scope: "/" });
}

export async function deviceStatus(server: WebPushState | null): Promise<DeviceStatus> {
  if (!("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window)) return isIos() && !standalone() ? "install" : "unsupported";
  if (Notification.permission === "denied") return "blocked";
  const registration = await navigator.serviceWorker.getRegistration("/");
  const subscription = await registration?.pushManager.getSubscription();
  if (!subscription || !server?.devices.some((d) => d.endpoint === subscription.endpoint)) return "off";
  // After a server key change the old subscription can no longer take pushes: offer to sign up again (turnOn renews it).
  const current = subscription.options.applicationServerKey;
  return server.public_key && current && new Uint8Array(current).join() !== keyBytes(server.public_key).join() ? "off" : "on";
}

/** Asks for permission (must run from a tap on iPhone), subscribes and saves this device on the server. */
export async function turnOn(publicKey: string): Promise<WebPushState> {
  const permission = await Notification.requestPermission();
  if (permission !== "granted") throw new Error(permission === "denied" ? "Notifications are blocked for this app in Settings." : "Not turned on.");
  const registration = (await registerWorker())!;
  await navigator.serviceWorker.ready;
  let subscription = await registration.pushManager.getSubscription();
  const key = keyBytes(publicKey);
  const current = subscription?.options.applicationServerKey;
  if (subscription && current && new Uint8Array(current).join() !== key.join()) { await subscription.unsubscribe(); subscription = null; }
  subscription ??= await registration.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key });
  const label = isIos() ? (/iPad/.test(navigator.userAgent) ? "iPad" : "iPhone") : /Android/.test(navigator.userAgent) ? "Android" : "Computer";
  return json<WebPushState>("/copilot/web-push/devices", { method: "POST", body: JSON.stringify({ ...subscription.toJSON(), label }) });
}

export async function turnOff(): Promise<WebPushState> {
  const registration = await navigator.serviceWorker.getRegistration("/");
  const subscription = await registration?.pushManager.getSubscription();
  if (!subscription) return serverState();
  const endpoint = subscription.endpoint;
  await subscription.unsubscribe().catch(() => false);
  return json<WebPushState>("/copilot/web-push/devices/remove", { method: "POST", body: JSON.stringify({ endpoint }) });
}

/** This device's subscription endpoint, when it has one. */
export async function thisEndpoint() {
  const registration = await navigator.serviceWorker.getRegistration("/");
  return (await registration?.pushManager.getSubscription())?.endpoint ?? null;
}

/** Which groups of pings buzz this device (Guards: cut, deep red, size, expiry, no exit order; Reviews; Other). */
export async function chooseCategories(categories: Category[]): Promise<WebPushState> {
  const endpoint = await thisEndpoint();
  if (!endpoint) return serverState();
  return json<WebPushState>("/copilot/web-push/devices/categories", { method: "POST", body: JSON.stringify({ endpoint, categories }) });
}

export const sendTest = () => json<{ sent: number }>("/copilot/web-push/test", { method: "POST" });
