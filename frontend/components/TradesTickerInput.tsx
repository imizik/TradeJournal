"use client";

import { useEffect, useState } from "react";
import { Search } from "lucide-react";
import { useRouter } from "next/navigation";

/** The Trades ticker box: filters as you type, keeping the other filters in the URL so they survive a detail round trip. */
export default function TradesTickerInput({ initial }: { initial: string }) {
  const router = useRouter();
  const [value, setValue] = useState(initial);
  // A link to /trades with another ticker (or none) keeps this box mounted: follow the URL unless it is our own typing.
  const [shown, setShown] = useState(initial);
  if (initial !== shown) {
    setShown(initial);
    if (initial !== value.trim().toUpperCase()) setValue(initial);
  }
  useEffect(() => {
    const timer = setTimeout(() => {
      const sp = new URLSearchParams(window.location.search);
      const ticker = value.trim().toUpperCase();
      if (ticker === (sp.get("ticker") ?? "")) return;
      if (ticker) sp.set("ticker", ticker); else sp.delete("ticker");
      const s = sp.toString();
      router.replace(`/trades${s ? `?${s}` : ""}`, { scroll: false });
    }, 250);
    return () => clearTimeout(timer);
  }, [value, router]);
  return (
    <label className="relative flex min-w-0 items-center">
      <Search size={16} className="pointer-events-none absolute left-3 text-muted-foreground" aria-hidden />
      <span className="sr-only">Ticker</span>
      <input name="ticker" type="search" value={value} onChange={(e) => setValue(e.target.value)} placeholder="Find ticker" autoComplete="off"
        className="h-11 w-40 rounded-lg border bg-card pl-9 pr-2.5 text-base text-foreground placeholder:text-muted-foreground focus-visible:ring-1 focus-visible:ring-ring sm:h-10 sm:w-60 sm:text-sm" />
    </label>
  );
}
