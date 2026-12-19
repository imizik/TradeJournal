"use client";

import { SlidersHorizontal } from "lucide-react";
import { useId, useState, type ReactNode } from "react";

/** Keep the applied scope visible on phones, and one set of controls across rotations. */
export default function JournalFilters({ title, children, scope, invalid = false, action }: {
  title: ReactNode; children: ReactNode; scope: string; invalid?: boolean; action?: ReactNode;
}) {
  const [open, setOpen] = useState(invalid);
  const id = useId();
  return <header className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 gap-y-1 md:gap-y-3">
    {title}
    <button type="button" className="journal-action justify-self-end md:hidden" aria-expanded={open}
      aria-controls={id} onClick={() => setOpen(!open)}>
      <SlidersHorizontal size={16} aria-hidden />Filters
    </button>
    <p className={`min-w-0 break-words text-sm text-muted-foreground md:hidden ${action ? "" : "col-span-full"}`}>
      {invalid ? "Check your filter selection" : scope}
    </p>
    {action}
    <div id={id} className={open ? "col-span-full" : "col-span-full hidden md:block"}>{children}</div>
  </header>;
}
