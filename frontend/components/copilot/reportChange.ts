import { samePassage, sourceIssue, type Passage, type Version } from "./reviewHistory";

const months = "January February March April May June July August September October November December".split(" ");
const amount = String.raw`(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?`;

// Match only full observations. Never drop trailing qualifiers or search inside a passage.
const observationLine = new RegExp([
  "^([a-z][a-z'-]*(?: [a-z][a-z'-]*){0,5}) ",
  "(?:(?:reported|recorded|logged)|(?:revised|corrected) (?:report )?([a-z]+-\\d+) from (" + amount + ") to) ",
  "(" + amount + ")(%?) ([a-z][a-z-]*(?: [a-z][a-z-]*){0,6}) (?:in|for|during) ",
  "((?:Q[1-4]|H[12]|FY|CY|YTD|Q[1-4] FY) (?:19|20)\\d{2}|FY(?:\\d{2}|\\d{4}) Q[1-4]|(?:19|20)\\d{2})\\.?$",
].join(""), "i");
const instead = new RegExp("^Correction to report ([A-Z]+-\\d+): (.+) instead of (" + amount + ")(%?)\\.?$");

function count(value: string) {
  // Keep decimal comparisons exact without rounding large counts through Number.
  const [whole, fraction] = value.replaceAll(",", "").split(".");
  const digits = fraction?.replace(/0+$/, "");
  return whole.replace(/^0+(?=\d)/, "") + (digits ? "." + digits : "");
}

// Only the quote's explicit release date counts. A URL, save time or record version gives no release order.
function observation(p: Passage) {
  const text = p.words.match(/^“([^“”]+)”(?: https:\/\/\S+)*$/)?.[1]?.trim().replace(/\s+/g, " ") ?? "";
  const release = /^(?:Released|Published) (?:(\d{4}-\d\d-\d\d)|([A-Z][a-z]+) (\d\d?), (\d{4}))(?:\. | — )/.exec(text);
  let date = "";
  if (release) {
    const [, iso, month, day, year] = release;
    const number = String(months.indexOf(month) + 1).padStart(2, "0");
    const stamp = iso || [year, number, day.padStart(2, "0")].join("-");
    if (Number.isFinite(Date.parse(stamp)) && new Date(stamp).toISOString().startsWith(stamp)) date = stamp;
  }
  const body = text.slice(release?.[0].length ?? 0);
  const code = /^Report ([A-Z]+-\d+)[.:] /.exec(body);
  const rest = body.slice(code?.[0].length ?? 0);
  const replacement = /^(?:This (?:notice|report) )?[Ss]upersedes report ([A-Z]+-\d+) \((\d+(?:\.\d+)?)(%?) ([a-zA-Z -]+)\)\. /.exec(rest);
  const notice = instead.exec(rest);
  const line = notice?.[2] ?? rest.slice(replacement?.[0].length ?? 0);
  const match = observationLine.exec(line);
  if (!match || /\b(?:would|could|may|might|draft|proposed|not|if|estimated|approximately|expected|preliminary|forecast|target|projected)\b/i.test(line)) return { date };
  const [, subject, target, before, value, percent, unit, period] = match;
  if (replacement && (target || replacement[3] !== percent || replacement[4] !== unit)) return { date };
  if (notice && (target || notice[4] !== percent || line.endsWith("."))) return { date };
  const previous = before ?? replacement?.[2] ?? notice?.[3];
  return { date, code: code?.[1], subject, target: target ?? replacement?.[1] ?? notice?.[1],
    before: previous && count(previous), value: count(value), unit: (percent ? "% " : "") + unit, period };
}

export function newPassages(latest: Version, entries: Passage[]) {
  return entries.filter(p => p.turn && p.pin.record_id && !latest.evidence.some(([old]) =>
    samePassage(p, old) || (p.pin.record_id === old.pin.record_id && p.pin.revision === old.pin.revision && p.words === old.words)));
}

/** Adjacent record revisions are useful context, never proof of supersession.
 * Do not select by import time, similar wording or a later assistant's interpretation. */
export function precedingRevision(entries: Passage[], id: string, revision: number) {
  const hits = entries.filter(p => p.pin.record_id === id && p.pin.revision === revision - 1 && !!p.turn);
  return hits.length && hits.every(p => p.words === hits[0].words) ? hits[0] : undefined;
}

export function comparisonContext(saved: Passage, added: Passage, entries: Passage[]) {
  if (added.pin.kind === "ambiguous") {
    const others = entries.filter(p => p.turn === added.turn && p.pin.kind === "ambiguous" &&
      p.pin.record_id !== added.pin.record_id);
    if (others.length === 1) return others[0];
  }
  if (saved.pin.record_id === added.pin.record_id && saved.pin.revision + 1 < added.pin.revision) {
    const earlier = precedingRevision(entries, added.pin.record_id, added.pin.revision);
    if (earlier && earlier.answer < added.answer) return earlier;
  }
}

export function reportChange(prior: Passage, added: Passage, loaded: Passage[], different: boolean) {
  const a = observation(prior), b = observation(added);
  const dates = [a.date || "unknown", b.date || "unknown"].join(" / ");
  const result = (title: string, detail: string, candidate = false, competing = false) => ({ title, detail, dates, candidate, competing });
  const issue = [prior, added].map(p => sourceIssue(p, loaded) || p.warning ||
    loaded.find(q => samePassage(p, q))?.warning || (!p.pin.record_id || !Number.isSafeInteger(p.pin.revision) ||
      p.pin.revision < 1 || p.pin.state !== "unchanged" || p.pin.current_revision !== p.pin.revision ? "Check original revision" : ""))
    .find(Boolean);
  if (issue) return result("Unresolved", issue + ". Recheck the cited versions first.");
  if (different) return result("Incomparable", "You flagged a change in definition, denominator or coverage.");
  if (!a.value || !b.value) return result("Unresolved", "Check the full statements, qualifiers and exact correction target. A newer save or correction label alone cannot replace a report.");
  const differences = [
    a.subject !== b.subject && "Subject · " + a.subject + " vs " + b.subject,
    a.period !== b.period && "Period · " + a.period + " vs " + b.period,
    a.unit !== b.unit && "Measure or unit · " + a.unit + " vs " + b.unit,
  ].filter(Boolean);
  if (differences.length) return result("Incomparable as stated", differences.join("\n") + "\nCheck the definitions before comparing values.");
  if (prior.pin.record_id === added.pin.record_id && prior.pin.revision >= added.pin.revision)
    return result("Unresolved", "This record is the same revision or older. Check the source history.");
  if (a.value === b.value) return result("Matching figures", "Identical labels and values do not establish independent confirmation.");
  if (!b.target && a.target && a.target === b.code) return result("Unresolved", "The saved passage already cites a correction. Check the direction of the replacement.");
  if (!b.target) return result("Competing figures · unresolved", "The labels match, but there is no explicit replacement. Check the counting rules and find a correction from the issuer.", false, true);
  if (!a.code || b.target !== a.code || b.before !== a.value) return result("Unresolved", "The target report and previous value must both match the original.");
  if (!a.date || !b.date || b.date <= a.date) return result("Release order unresolved", "Check both publication dates. The correction must have been issued later.");
  if ([prior, added].some(p => !["quoted", "correction"].includes(p.pin.kind)))
    return result("Unresolved", "The citation status or record order needs checking.");
  return result("Possible revision", "The passage names " + a.code + " and changes " + a.value + " to " + b.value +
    " " + a.unit + " for " + a.period + ". Later notices may exist.", true);
}
