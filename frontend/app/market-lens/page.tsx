import { notFound } from "next/navigation";
import { requireAccess } from "@/lib/accessServer";
import MarketLens from "./MarketLens";

export const dynamic = "force-dynamic";
export const metadata = { title: "Market Lens · Trade Journal" };

export default async function Page() {
  if (!(await requireAccess()).owner) notFound();
  return <MarketLens />;
}
