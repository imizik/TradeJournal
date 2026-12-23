# Delegation

Optional notes for Codex and Claude Code. Work directly by default, with the
user's selected model. Delegate only independent, bounded work whose benefit
exceeds the cost of briefing and integrating it, not because a task is large or
a worker is available.

## The brief

State the outcome, owned files, constraints and focused checks in a few
sentences. Use one writer per file or module and at most one migration author at
a time. Workers preserve others' edits, do not spawn more workers, and do not
push. Do not duplicate a worker's exploration. The owner keeps product
decisions, integration, pushes and PRs.

A worker that hits a decision it cannot make, or fails twice on the same issue,
reports the evidence and a recommendation and continues unblocked work. The
owner handles small follow-up fixes directly.

## Choosing a worker

Use the cheapest worker whose output a check can verify, on whichever of the
user's plans (Claude, Codex, Gemini) has usage to spare.

- **Gemini** through Antigravity on the Mac: always sandboxed with no approval
  bypass. A builder edits only its own throwaway worktree with shell
  commands refused; the owner reads the
  full patch and reruns the checks before opening a PR. A reader runs in plan
  mode for surveys and second opinions, checked against the code before use and
  never counted as a required review.
- **Sonnet or Sol** for bounded features and UI work.
- **Opus or Astra** for design, integration and consequential work.

Never hand these to Gemini or a cheap worker: money/FIFO/fills, Robinhood access,
auth, secrets, deployment, migrations, CI or verification tooling, agent rules
or settings, test safeguards such as the database pin, copilot tool lists,
destructive data changes, or real data. Never paste secrets or real data into a
brief.

Delegation does not change the [review tier](pr-review.md) or add a review.
