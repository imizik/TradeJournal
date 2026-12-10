import { notFound } from "next/navigation";
import ProofView from "@/components/ProofView";
import { requireAccess } from "@/lib/accessServer";

export const dynamic = "force-dynamic";

export default async function ProofPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  if (!(await requireAccess()).owner) notFound();
  const { week } = await searchParams;  // the Sunday leak bill's tap: that week's breakdown first
  return (
    <div className="mx-auto max-w-3xl space-y-4">
      <div>
        <h1 className="text-xl font-semibold text-foreground">Proof</h1>
        <p className="mt-1 text-sm text-muted-foreground">Did I act on my cut pings, and what did holding cost?</p>
      </div>
      <ProofView week={typeof week === "string" ? week : null} />
    </div>
  );
}
