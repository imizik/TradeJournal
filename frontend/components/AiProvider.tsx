"use client";

import { useEffect, useState } from "react";
import { Check } from "lucide-react";
import { apiUrl } from "@/lib/api";
import { type Backend, type ProviderStatus, invalidateCopilotStatus } from "@/lib/copilot";
import { cn } from "@/lib/utils";

const choices = [
  { id: "openai", label: "Codex", api: "OpenAI Responses API", key: "OPENAI_API_KEY" },
  { id: "anthropic", label: "Claude", api: "Anthropic Messages API", key: "ANTHROPIC_API_KEY" },
] as const;

export default function AiProvider({ initial }: { initial?: ProviderStatus }) {
  const [loaded, setStatus] = useState<ProviderStatus>();
  const status = initial ?? loaded;
  const [saving, setSaving] = useState<Backend | null>(null);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    if (initial) return;
    const controller = new AbortController();
    fetch(apiUrl("/copilot/provider"), { cache: "no-store", signal: controller.signal }).then(async response => {
      if (!response.ok) throw new Error();
      const result: ProviderStatus = await response.json();
      if (!controller.signal.aborted) setStatus(result);
    }).catch(() => { if (!controller.signal.aborted) setError("Couldn’t load the AI provider. Refresh to retry."); });
    return () => controller.abort();
  }, [initial]);

  async function choose(provider: Backend) {
    if (saving || !status?.configured[provider] || provider === status.provider) return;
    setSaving(provider);
    setError("");
    setNotice("");
    try {
      const response = await fetch(apiUrl("/copilot/provider"), {
        method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ provider }),
      });
      if (!response.ok) throw new Error();
      const updated: ProviderStatus = await response.json();
      setStatus(updated);
      invalidateCopilotStatus();
      setNotice(`${updated.provider === "openai" ? "Codex" : "Claude"} selected for all devices and jobs.`);
    } catch {
      setError("Couldn’t confirm the change. Check the server key and refresh.");
    } finally { setSaving(null); }
  }

  if (!status) return error ? <p role="alert">{error}</p> : <p role="status">Checking server keys…</p>;
  const message = <>
    {error && <span role="alert" className="text-rose-300">{error}</span>}
    {notice && <span role="status" className="text-emerald-300">{notice}</span>}
  </>;
  if (initial) return <>
    <label className="inline-flex items-center gap-1">All AI
      <select aria-label="AI provider for all devices and jobs" disabled={!!saving}
        value={status.provider ?? ""} onChange={event => void choose(event.target.value as Backend)}
        className="min-h-11 rounded border bg-background px-1.5 text-xs text-foreground sm:min-h-7">
        {!status.provider && <option value="">Select</option>}
        {choices.map(({ id, label }) => <option key={id} value={id} disabled={!status.configured[id]}>
          {label}{status.configured[id] ? "" : " (key missing)"}
        </option>)}
      </select>
    </label>
    {message}
  </>;
  return <section aria-label="Provider" className="space-y-3">
    {choices.map(({ id, label, api, key }) => {
      const active = id === status.provider;
      const ready = status.configured[id];
      return <button key={id} type="button" aria-pressed={active} disabled={!!saving || !ready}
        onClick={() => void choose(id)}
        className={cn("flex w-full items-start gap-3 rounded-xl border p-4 text-left transition-colors",
          active && ready ? "border-emerald-400/60 bg-emerald-400/5" : "bg-card enabled:hover:border-muted-foreground")}>
        <span className="min-w-0 flex-1">
          <span className="block font-semibold">{label}</span>
          <span className="block text-sm text-muted-foreground">{api}</span>
          {!ready && <span className="mt-2 block text-xs text-amber-300">Set <code className="break-all">{key}</code> on the private backend.</span>}
        </span>
        <span className={cn("flex items-center gap-1 pt-1 text-xs", active && ready ? "text-emerald-300" : "text-muted-foreground")}>
          {saving === id ? "Saving…" : active ? <><Check size={14} aria-hidden />Selected</> : ready ? "Select" : "No key"}
        </span>
      </button>;
    })}
    <div className="text-sm">{message}</div>
  </section>;
}
