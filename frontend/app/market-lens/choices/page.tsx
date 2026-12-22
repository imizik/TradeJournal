import { notFound } from "next/navigation";
import { requireAccess } from "@/lib/accessServer";
import Choices from "./Choices";

export const dynamic = "force-dynamic";
export const metadata = { title: "Stock choices · Market Lens" };

export default async function Page() {
  if (!(await requireAccess()).owner) notFound();
  return <Choices />;
}
