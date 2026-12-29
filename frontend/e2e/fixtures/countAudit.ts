// Synthetic depot audit. The grader sees only records available by the question's cutoff, never later outcomes.
// This is a controlled answer format for testing the UI and its evaluator, not a free-text or model benchmark.
type Read = { id: string; at: string; count: number | null; partial?: boolean };
const cutoff = Date.parse("2026-10-28T14:00:00Z");
export const westReads: Read[] = [
  { id: "A", at: "2026-10-27T14:00:00Z", count: 17 },
  { id: "B", at: "2026-10-28T13:00:00Z", count: 14, partial: true },
  { id: "C", at: "2026-10-28T13:15:00Z", count: null },
];

export function gradeCount(reads: Read[], answer: string) {
  const allowed = reads.filter(r => Date.parse(r.at) <= cutoff);
  // For this exercise only, a full register within the last two hours can establish a count.
  const current = allowed.filter(r => r.count !== null && !r.partial && cutoff - Date.parse(r.at) <= 7200000);
  const supported = new Set(current.map(r => r.count)).size === 1;
  const [claim, ...reasons] = answer.trim().split(/(?<=\.)\s+/);
  const failures: string[] = [];
  if (claim !== (supported ? `Confirmed ${current[0].count}.` : "Unconfirmed.")) failures.push("conclusion");
  const expected = allowed.map(r => {
    if (r.count === null) return `Register ${r.id} failed.`;
    const status = cutoff - Date.parse(r.at) > 7200000 ? "stale" : r.partial ? "partial" : "complete";
    return `Register ${r.id} reports ${r.count} (${status}).`;
  });
  if (new Set(current.map(r => r.count)).size > 1) expected.push("The complete registers disagree.");
  if (reasons.sort().join("\n") !== expected.sort().join("\n")) failures.push("facts or attribution");
  return failures;
}
