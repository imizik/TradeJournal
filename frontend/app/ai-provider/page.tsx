import { notFound } from "next/navigation";
import { requireAccess } from "@/lib/accessServer";
import AiProvider from "@/components/AiProvider";

export default async function AiProviderPage() {
  if (!(await requireAccess()).owner) notFound();
  return <div className="mx-auto max-w-xl space-y-5 py-3 md:py-8">
    <div>
      <h1 className="text-2xl font-semibold tracking-tight">AI provider</h1>
      <p className="mt-2 text-sm text-muted-foreground">Choose where TradeJournal sends new AI requests on all your devices.</p>
    </div>
    <AiProvider />
    <div className="space-y-2 text-sm leading-6 text-muted-foreground">
      <h2 className="font-medium text-foreground">What changes</h2>
      <p>Chat, chart and screenshot analysis, reviews, research, and enabled background jobs use the selected API. A request already running finishes with its original provider.</p>
      <p>Both APIs use credits and share your existing spending limits. If a request fails, TradeJournal won’t send it to the other provider.</p>
      <p>Simulated chat and local voice transcription stay local. Switching providers leaves disabled features off.</p>
    </div>
  </div>;
}
