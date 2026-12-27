import { notFound } from "next/navigation";
import { requireAccess } from "@/lib/accessServer";
import Step from "./Step";
export const dynamic = "force-dynamic";
export const metadata = { title: "Step replay · Market Lens" };
export default async function Page() {
  if (!(await requireAccess()).owner) notFound();
  return <Step />;
}
