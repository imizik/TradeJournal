# Private research registry

Use this for new owner-directed TradeJournal hypothesis studies. The registry
is a cross-study index. Existing protocols, data permissions, pauses, embargoes
and authoritative ledgers still govern. Do not send protected outcomes to
proposers or include raw data, credentials, positions, private identifiers,
metrics under embargo or unpublished results in any registry field.

## Set up once from the owner's Mac

Use the verified private SSH destination and the existing private lookup
directory. Run the local lookup first to refresh the catalog. Set
TJ_RESEARCH_SSH to that SSH destination and TJ_RESEARCH_INDEX to the absolute
path of its index.sqlite. From the checkout run
`python3 scripts/research_registry.py sync "$TJ_RESEARCH_INDEX"`.
The SSH client requires a pinned host key, existing login and Python 3 with
SQLite FTS5 on the host. No daemon, new port, sudo or app database.
The remote owner account stores ~/.tradejournal-research/registry.sqlite.
An unchanged catalog sends only its fingerprint with the request. A changed
catalog is uploaded and verified by readback. Refresh from the same Mac
before a new study. Only the authoritative Mac should set TJ_RESEARCH_INDEX.
Other clients set just TJ_RESEARCH_SSH and use the last synchronized snapshot.
Sync replaces derived catalog rows only, preserving run history. Back up the
private registry separately before moving hosts.

## For each new study

1. Run `python3 scripts/research_registry.py check "question"`. The preview shows
   up to three matches in fewer than 200 UTF-8 bytes. Fetch one record with
   `python3 scripts/research_registry.py detail "question" RECEIPT 1` using
   the printed receipt and match number. Check again if the receipt is stale.
   Read nearby evidence and compare data, clocks, decision and baseline. Empty matches
   require manual review. Check the private plan for current restrictions.
   Reuse existing work where possible. A receipt proves a query, never approval.
2. For an authorized, distinct command-line study use
   `python3 scripts/research_registry.py run "question" RECEIPT "material difference" -- python3 study.py`.
   The wrapper checks the receipt and open duplicates in one transaction before
   launching. The study writes a single JSON object to the unique file named by
   TJ_RESEARCH_RESULT. Example for a synthetic test only
   `{"state":"completed","result":"Fixture matched","source":"fixture/report.md"}`.
   Use completed, blocked or inconclusive. Keep fields printable, under 501
   characters each. The wrapper never copies arbitrary stdout or reports.
   A missing result is inconclusive, a failed command is failed. Use an adapter
   for scripts without that output contract, or use the manual sequence below.
3. For human, asynchronous or multi-step work use
   `python3 scripts/research_registry.py begin "question" RECEIPT "material difference"`
   before starting. Keep the returned ID. At the authorized conclusion use
   `python3 scripts/research_registry.py finish ID completed "safe summary" "evidence locator"`.
   Use failed, blocked or inconclusive where appropriate. Keep prospective runs
   open through the checkpoint. Preserve the actual report and original ledger.
4. If delivery fails use `python3 scripts/research_registry.py retry ID` for
   wrapper runs. It resends the pending metadata without repeating research.
   Manual finishes are idempotent with identical fields. If a process was killed
   before writing a pending file, inspect the open record and verify its evidence
   before closing it manually. Never rerun a study simply to repair reporting.

The check is enforced inside the wrapper. Agent instructions cover new ad hoc
work. Independent raw scripts, app routes and existing scheduled jobs do not
automatically pass through this wrapper. Do not retrofit a locked protocol.
