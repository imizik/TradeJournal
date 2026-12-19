import type { ReactNode } from "react";

/** The secondary columns of a review table, in reading order below the phone row. */
export default function ReviewRowDetails({ label, fields }: { label: string; fields: Record<string, ReactNode> }) {
  return <td className="col-span-2 px-3 lg:hidden">
    <details>
      <summary className="cursor-pointer py-3 text-xs font-medium text-muted-foreground hover:text-foreground">{label}</summary>
      <dl className="space-y-2 border-t py-3 text-sm">
        {Object.entries(fields).map(([name, value]) => <div key={name} className="flex justify-between gap-3">
          <dt className="text-muted-foreground">{name}</dt>
          <dd className="text-right tabular-nums">{value}</dd>
        </div>)}
      </dl>
    </details>
  </td>;
}
