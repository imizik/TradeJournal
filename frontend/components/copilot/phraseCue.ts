// Local cues only. Retain order except for explicitly parsed active/passive roles.
// In particular, don't strip small words, digits, signs, units or case from the rest of a claim.
const alternatives = [
  ["excludes", "does not include", "omits", "leaves out"],
  ["exclude", "do not include", "omit", "leave out"],
  ["excluded", "did not include", "omitted", "left out"],
  ["rose", "increased", "went up"],
  ["fell", "decreased", "went down"],
  ["at least", "no fewer than", "a minimum of"],
  ["at most", "no more than", "a maximum of"],
  ["before", "prior to"],
  ["due to", "because of"],
  ["remained unchanged", "stayed the same"],
];

// Work backwards from an explicit passive agent. A shared vocabulary alone cannot
// establish who performed the action, or on what. Retain common trailing qualifiers.
function voice(active: string, passive: string) {
  const match = /^(.+?) (was|were|is|are|must be|should be|can be|will be) ([a-z]{3,}ed|carried out) by (.+)$/.exec(passive);
  if (!match || /[,:()]|\b(?:not|only|never|and|or|if|unless|except|that|who|which)\b/i.test(passive)) return;
  const [, object, auxiliary, verb, agent] = match;
  const phrase = (s: string) => s.replace(/^(The|Each|Every|All|An|A) /, w => w.toLowerCase())
    .replace(/^(External|Outside|external|outside) /, "external ")
    .replace(/^[A-Z][a-z]{3,}(?:ed|ing) /, w => w.toLowerCase());
  const past = auxiliary === "was" || auxiliary === "were";
  const modal = auxiliary.endsWith(" be") ? auxiliary.slice(0, -2) : "";
  const stems = verb.endsWith("ied") ? [verb.slice(0, -3) + "y"] : [verb.slice(0, -2), verb.slice(0, -1)];
  const forms = past ? verb === "carried out" ? ["carried out", "conducted", "performed"] : [verb] :
    stems.flatMap(stem => modal ? [modal + stem] :
      [stem, /[^aeiou]y$/.test(stem) ? stem.slice(0, -1) + "ies" : stem + "s"]);
  for (const form of forms) {
    const parts = active.split(" " + form + " ");
    if (parts.length !== 2) continue;
    const [actor, target] = parts.map(phrase);
    const rest = phrase(agent).slice(actor.length);
    if (actor && phrase(agent).startsWith(actor) && (!rest || /^ (?:at|on|before|after|in|during|by) /.test(rest)) &&
        target === phrase(object) + rest)
      return "Matching actor and object · “" + form + "” and “" + auxiliary + " " + verb + " by”";
  }
}

// "No X are listed in Y" and "Y contains zero entries for X" retain both
// the counted population and its exact register. Don't collapse "not all" to zero.
function absence(text: string) {
  const a = /^No (.+) (?:is|are) (?:listed|recorded) in (.+)$/.exec(text);
  const b = /^(.+) (?:has|contains) (?:no|zero) (?:entries|records) for (.+)$/.exec(text);
  if (!a && !b) return;
  const place = (a ? a[2] : b![1]).replace(/^The /, "the ");
  return { place, population: a ? a[1] : b![2], passive: !!a };
}

function activeCount(text: string) {
  // Avoid general subject/object reordering. Accept only this narrow passive count construction.
  const passive = /^(Duplicates|Duplicate entries) are excluded from (the [\w ’'-]+(?:count|tally|total))$/.exec(text);
  return passive ? "T" + passive[2].slice(1) + " excludes " + passive[1].toLowerCase() : text;
}

export function phraseCue(first: string, second: string): string | undefined {
  const clean = (s: string) => s.trim().replace(/’/g, "'").replace(/\s+/g, " ").replace(/\.$/, "");
  const a = clean(first), b = clean(second);
  if (!a || !b || a === b || a.length > 600 || b.length > 600 || /[?!";]/.test(a + b)) return;
  const action = voice(a, b) || voice(b, a);
  if (action) return action;
  const x = absence(a), y = absence(b);
  if (x && y && x.passive !== y.passive && x.place === y.place && x.population === y.population)
    return "Both describe no entries for the same wording in the same register";
  const left = activeCount(a), right = activeCount(b);
  const passive = left !== a || right !== b;
  if (left === right && passive) return "Active and passive wording about excluding duplicates";
  for (const group of alternatives) {
    for (const term of group) {
      const pos = left.indexOf(" " + term + " ");
      const atEnd = left.endsWith(" " + term);
      if (pos === -1 && !atEnd) continue;
      const start = pos === -1 ? left.length - term.length : pos + 1;
      const before = left.slice(0, start), after = left.slice(start + term.length);
      if (!before.trim() || (!after && term !== "remained unchanged" && term !== "stayed the same")) continue;
      if (group[0].startsWith("at ") && !/^ (?:\d|(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|[a-z]+teen|[a-z]+ty|hundred|thousand|million)\b)/.test(after)) continue;
      for (const replacement of group) {
        if (term !== replacement && before + replacement + after === right)
          return (passive ? "Active and passive wording · " : "") + "“" + term + "” and “" + replacement + "”";
      }
    }
  }
}
