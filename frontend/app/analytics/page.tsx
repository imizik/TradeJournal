import Link from "next/link";
import { api } from "@/lib/serverApi";
import { periodStart, type Period } from "@/lib/dashboardSummary";
import { newYorkToday } from "@/lib/format";
import JournalFilters from "@/components/JournalFilters";
import AnalyticsExplorer from "@/components/AnalyticsExplorer";

type Params = { start?: string; end?: string; account_id?: string; instrument_type?: string };

const RANGES: [Period, string][] = [["1W", "Week"], ["1M", "Month"], ["3M", "3 months"], ["YTD", "This year"], ["ALL", "All"]];

export default async function AnalyticsPage({ searchParams }: { searchParams: Promise<Params> }) {
  const params = await searchParams;
  const query = new URLSearchParams();
  for (const name of ["start", "end", "account_id", "instrument_type"] as const) {
    if (typeof params[name] === "string" && params[name]) query.set(name, params[name]);
  }
  const [accounts, result] = await Promise.allSettled([api.accounts(), api.analytics(query.toString())]);
  const accountOptions = accounts.status === "fulfilled" ? accounts.value : [];
  const invalidFilters = result.status === "rejected" && /-> (400|404|422)/.test(String(result.reason));

  const account = accountOptions.find(a => a.id === params.account_id);
  const scope = [
    params.account_id ? account ? `${account.name} · ${account.last4}` : "Account unavailable" : "All accounts",
    params.instrument_type === "stock" ? "Stocks" : params.instrument_type === "option" ? "Options" : "All instruments",
    params.start || params.end ? [params.start && `From ${params.start}`, params.end && `Through ${params.end}`, "ET"].filter(Boolean).join(" ") : "All dates",
  ].join(" · ");

  const today = newYorkToday();
  const ranges = RANGES.map(([period, label]) => {
    const start = periodStart(period, today);
    const target = new URLSearchParams(query);
    target.delete("start");
    target.delete("end");
    if (start) target.set("start", start);
    return { label, href: `/analytics${target.size ? `?${target}` : ""}`, active: (params.start || null) === start && !params.end };
  });

  const activeRange = ranges.find(({ active }) => active)?.label; // early January, "Week" can also be all of this year

  return (
    <div className="min-w-0 space-y-4">
      <JournalFilters key={query.toString()} scope={scope} invalid={invalidFilters} title={<h1 className="journal-title">Analytics</h1>}>
        <form action="/analytics" className="grid gap-3 min-[375px]:grid-cols-2 lg:grid-cols-4 xl:grid-cols-[repeat(4,minmax(0,1fr))_auto]">
          <label className="min-w-0 text-xs text-muted-foreground">
            Closed from
            <input aria-label="Closed from" name="start" type="date" defaultValue={params.start ?? ""}
              className="journal-control" />
          </label>
          <label className="min-w-0 text-xs text-muted-foreground">
            Closed through
            <input aria-label="Closed through" name="end" type="date" defaultValue={params.end ?? ""}
              className="journal-control" />
          </label>
          <label className="min-w-0 text-xs text-muted-foreground">
            Account
            <select aria-label="Account" name="account_id" defaultValue={params.account_id ?? ""}
              className="journal-control">
              <option value="">All accounts</option>
              {accountOptions.map((account) => <option key={account.id} value={account.id}>{account.name} · {account.last4}</option>)}
            </select>
          </label>
          <label className="min-w-0 text-xs text-muted-foreground">
            Instrument
            <select aria-label="Instrument" name="instrument_type" defaultValue={params.instrument_type ?? ""}
              className="journal-control">
              <option value="">All instruments</option>
              <option value="stock">Stocks</option>
              <option value="option">Options</option>
            </select>
          </label>
          <div className="col-span-full flex items-end gap-4 xl:col-span-1">
            <button type="submit" className="inline-flex min-h-11 items-center whitespace-nowrap rounded-lg bg-primary px-4 text-sm font-semibold text-primary-foreground hover:bg-primary/90 md:min-h-10">Apply filters</button>
            <Link href="/analytics" className="inline-flex min-h-11 items-center text-sm text-muted-foreground hover:text-foreground sm:min-h-9">Reset</Link>
          </div>
        </form>
      </JournalFilters>
      <nav aria-label="Date range" className="flex flex-wrap gap-1">
        {ranges.map(({ label, href }) => (
          <Link key={label} href={href} prefetch={false} aria-current={label === activeRange ? "true" : undefined}
            className="inline-flex min-h-11 items-center rounded-lg px-3 text-[13px] font-medium text-muted-foreground hover:bg-card hover:text-foreground aria-[current=true]:bg-secondary aria-[current=true]:text-foreground md:min-h-9">
            {label}
          </Link>
        ))}
      </nav>
      {result.status === "fulfilled" ? (
        <AnalyticsExplorer key={query.toString()} data={result.value} accounts={accountOptions} scope={query.toString()} />
      ) : (
        <p role="alert" className="rounded-lg border bg-card p-4 text-sm">
          {invalidFilters
            ? "Check your filters: use valid dates with the start on or before the end, and select an available account and instrument."
            : "Analytics could not load. Try again in a moment."}
        </p>
      )}
    </div>
  );
}
