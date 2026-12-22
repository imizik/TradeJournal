"use client";

/**
 * The book's tax line (docs/copilot-lab.md § The desk, the tax line): "2026 realized +$25,012 · set aside ~$3,600", one
 * grey row under his positions. A tap opens the sum: each account's part, which of them are taxed (an IRA's trades are
 * not), and the rate, which is his to change and is saved for every device. Nothing shows until something was realized,
 * or when the read fails.
 */

import { Fragment, useEffect, useRef, useState } from "react";
import { getDeskTax, money, saveTaxRate, type DeskTax, type DeskTaxYear } from "@/lib/desk";
import { tone } from "@/components/copilot/Cockpit";
import { cn } from "@/lib/utils";

const about = (value: number) => `~$${value.toLocaleString("en-US", { maximumFractionDigits: 0 })}`;
const aside = (y: DeskTaxYear) => y.accounts.some(a => a.taxed)
  ? <>set aside <span className="tabular-nums">{about(y.set_aside)}</span></> : "IRA, not taxed";

/** ``changed``: today's realized P&L and fill count; when a fill (a trim too) moves it, the year is read again. */
export default function TaxLine({ changed }: { changed: string }) {
  const [tax, setTax] = useState<DeskTax | null>(null);
  const [open, setOpen] = useState(false);
  const [typed, setTyped] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const saving = useRef(false); // Enter saves, and the blur after it must not save again
  useEffect(() => {
    let gone = false;
    getDeskTax().then(read => { if (!gone) setTax(read); }, () => { /* the line keeps its last read */ });
    return () => { gone = true; };
  }, [changed]);
  if (!tax?.years.length) return null;
  const save = () => {
    if (saving.current) return;
    const rate = Number(typed);
    if (typed === null || !typed.trim() || !(rate >= 0 && rate <= 100) || rate === tax.rate) { setTyped(null); return; }
    setFailed(false);
    saving.current = true;
    saveTaxRate(rate).then(saved => { setTax(saved); setTyped(null); }, () => setFailed(true)).finally(() => { saving.current = false; });
  };
  const [first] = tax.years;
  return (
    <div data-testid="tax-line" className="border-t text-xs text-muted-foreground">
      <button type="button" aria-expanded={open} onClick={() => setOpen(o => !o)}
        className="flex min-h-11 w-full flex-wrap items-center gap-x-1 px-3 text-left hover:bg-secondary hover:text-foreground sm:min-h-8">
        <span>{first.year} realized <span className={cn("tabular-nums", tone(first.realized))}>{money(first.realized)}</span></span>
        <span>· {aside(first)} {open ? "▴" : "▾"}</span>
      </button>
      {open && (
        <div className="space-y-2 px-3 pb-2.5">
          {tax.years.map((y, i) => (
            <Fragment key={y.year}>
              {i > 0 && <p>{y.year} realized <span className={cn("tabular-nums", tone(y.realized))}>{money(y.realized)}</span> · {aside(y)}</p>}
              <ul aria-label={`${y.year} by account`}>
                {y.accounts.map((a, n) => (
                  <li key={n} className="flex justify-between gap-2">
                    <span className="min-w-0 truncate">{a.label}{!a.taxed && " · not taxed"}</span>
                    <span className={cn("shrink-0 tabular-nums", tone(a.usd))}>{money(a.usd)}</span>
                  </li>
                ))}
              </ul>
            </Fragment>
          ))}
          <form onSubmit={e => { e.preventDefault(); save(); }}>
            <label className="flex items-center gap-1.5">Set aside
              <input type="number" inputMode="decimal" min={0} max={100} step="any" value={typed ?? String(tax.rate)} aria-label="Set-aside rate, percent"
                onChange={e => setTyped(e.target.value)} onBlur={save}
                className="h-11 w-16 rounded-md border bg-background px-2 text-right text-base tabular-nums text-foreground sm:h-7 sm:text-xs" />
              % of the taxed gain</label>
          </form>
          {failed && <p role="alert" className="text-rose-300">Rate not saved. Try again.</p>}
          <p className="text-[11px]">An estimate. It leaves out wash sales, losses carried from earlier years, fees and your other income. A rolled option counts when the new leg closes.</p>
        </div>
      )}
    </div>
  );
}
