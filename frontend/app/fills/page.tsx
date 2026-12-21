import { api } from "@/lib/serverApi";
import type { Account, Fill } from "@/lib/api";
import { AddManualFill } from "@/components/ManualFillForm";
import { RobinhoodReconciliation } from "@/components/RobinhoodReconciliation";
import { accountLabel } from "@/lib/tradeFilters";
import { cn } from "@/lib/utils";
import { contractName, sideLabel, wallClockET } from "@/lib/format";

function sourceLabel(fill: Fill) {
  if (fill.raw_email_id.startsWith("manual:")) return "Manual";
  if (fill.raw_email_id.startsWith("robinhood:")) return "Robinhood";
  return "Email";
}

function fmtDateTime(value: string) {
  return wallClockET(value, { year: true, seconds: true });
}

// Phones drop the year and seconds so the price column still fits; the time and "ET" wrap as one piece.
function fmtDateTimeShort(value: string) {
  return wallClockET(value).replace(/ (AM|PM) ET$/, " $1 ET");
}

function fmtPrice(fill: Fill) {
  return `$${fill.price.toFixed(2)}`;
}

function fmtQty(fill: Fill) {
  const rounded = Number(fill.contracts.toFixed(6));
  return String(rounded);
}

function detailLabel(fill: Fill) {
  return fill.instrument_type === "stock" ? "Stock" : contractName(fill);
}

export default async function FillsPage() {
  const [fills, accounts, reconciliation] = await Promise.all([
    api.fills(),
    api.accounts(),
    api.robinhoodReconciliation().catch(() => null), // the fills page never depends on it
  ]);
  const showReconciliation = reconciliation && (reconciliation.mode !== "off" || reconciliation.rows.length > 0);
  const accountMap = Object.fromEntries(accounts.map((account: Account) => [account.id, account]));

  return (
    <div className="space-y-4">
      <AddManualFill accounts={accounts}>
        <div className="flex items-baseline gap-2">
          <h1 className="journal-title">Fills</h1>
          <span className="text-sm tabular-nums text-muted-foreground">{fills.length} recorded</span>
        </div>
      </AddManualFill>
      <p className="max-w-3xl text-sm text-muted-foreground">
        Broker emails import automatically when connected. Add a manual fill for missing cost basis, transfers or older lots.
      </p>

      {showReconciliation ? <RobinhoodReconciliation data={reconciliation} /> : null}

      <section className="overflow-hidden rounded-lg border bg-card">
        <div className="border-b px-3.5 py-2.5">
          <h2 className="text-base font-semibold tracking-tight">
            Fill History
          </h2>
        </div>

        {fills.length === 0 ? (
          <div className="p-4 text-sm text-muted-foreground">
            No fills yet. Import email fills or add a manual fill.
          </div>
        ) : (
          <div className="scroll-shadow-x overflow-x-auto">
            <table className="w-full text-sm max-sm:table-fixed sm:min-w-[990px]">
              <thead className="border-b bg-secondary/60 text-xs font-medium text-muted-foreground max-sm:hidden">
                <tr>
                  <Th>Executed</Th>
                  <Th wide>Account</Th>
                  <Th>Ticker</Th>
                  <Th wide>Instrument</Th>
                  <Th>Side</Th>
                  <Th>Qty</Th>
                  <Th>Price</Th>
                  <Th wide>Underlying</Th>
                  <Th wide>IV</Th>
                  <Th wide>Delta</Th>
                  <Th wide>RSI</Th>
                  <Th wide>Source</Th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {fills.map((fill) => {
                  const href = `/fills/${fill.id}?returnTo=${encodeURIComponent("/fills")}`;
                  return (
                    <tr key={fill.id} className="relative hover:bg-muted/50 focus-within:bg-muted/50 max-sm:grid max-sm:grid-cols-[minmax(0,1.1fr)_minmax(0,1fr)] max-sm:gap-x-2 max-sm:gap-y-0.5 max-sm:p-3">
                      <Td num className="max-sm:col-span-2 max-sm:row-start-3 max-sm:mt-1 max-sm:text-xs max-sm:text-muted-foreground">
                        <a href={href} className="absolute inset-0" aria-label={`View fill ${fill.id}`} />
                        <span className="sm:hidden">{fmtDateTimeShort(fill.executed_at)}</span>
                        <span className="hidden sm:inline">{fmtDateTime(fill.executed_at)}</span>
                      </Td>
                      <Td wide>{accountLabel(accountMap[fill.account_id], accounts)}</Td>
                      <Td className="max-sm:row-span-2 max-sm:row-start-1 max-sm:break-words">
                        <div className="flex flex-col gap-0.5">
                          <span className="text-base font-semibold">{fill.ticker}</span>
                          <span className="text-xs text-muted-foreground">{detailLabel(fill)}</span>
                          <span className="text-xs text-muted-foreground sm:hidden">{accountLabel(accountMap[fill.account_id], accounts)}</span>
                        </div>
                      </Td>
                      <Td wide>
                        <span className="capitalize">{fill.instrument_type}</span>
                      </Td>
                      <Td className="max-sm:col-start-2 max-sm:row-start-1 max-sm:text-right max-sm:font-semibold">{sideLabel(fill.side)}</Td>
                      <Td num wide>{fmtQty(fill)}</Td>
                      <Td num className="max-sm:col-start-2 max-sm:row-start-2 max-sm:text-right">
                        <span className="sm:hidden">{fmtQty(fill)} @ </span>{fmtPrice(fill)}
                      </Td>
                      <Td wide num>{fill.underlying_price_at_fill != null ? `$${fill.underlying_price_at_fill.toFixed(2)}` : "-"}</Td>
                      <Td wide num>{fill.iv_at_fill != null ? `${(fill.iv_at_fill * 100).toFixed(1)}%` : "-"}</Td>
                      <Td wide num>{fill.delta_at_fill != null ? fill.delta_at_fill.toFixed(2) : "-"}</Td>
                      <Td wide num>{fill.rsi_14_at_fill != null ? fill.rsi_14_at_fill.toFixed(1) : "-"}</Td>
                      <Td wide>
                        <span className="relative z-10 inline-flex h-[22px] items-center rounded-md bg-secondary px-2 text-[11.5px] font-medium text-muted-foreground">
                          {sourceLabel(fill)}
                        </span>
                      </Td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}

// On phones group the execution with its account and the complete quantity × price.
function Th({ children, wide }: { children: React.ReactNode; wide?: boolean }) {
  return <th className={cn("px-2 py-2.5 text-left font-medium", wide && "hidden sm:table-cell")}>{children}</th>;
}

function Td({ children, wide, num, className }: { children: React.ReactNode; wide?: boolean; num?: boolean; className?: string }) {
  return <td className={cn("min-w-0 break-words align-top sm:px-2 sm:py-3", wide && "hidden sm:table-cell", num && "tabular-nums", className)}>{children}</td>;
}
