import { notFound } from "next/navigation";
import { requireAccess } from "@/lib/accessServer";
import Replay from "./Replay";

export const dynamic = "force-dynamic";
export const metadata = { title: "Blind replay · Market Lens · Trade Journal" };

export default async function Page() {
  if (!(await requireAccess()).owner) notFound();
  return <Replay />;
}
