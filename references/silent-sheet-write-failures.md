# Diagnosing "the sheet isn't updating" — a scheduled side-effect that reports success

Recipe for the class of report "the [Sheet] isn't updating / the tab is empty /
the rows stopped appearing". The trap: the run status says `success`, the
notification arrives, and the client's data destination is still empty. This
file is the procedure; the general debugging skill covers node-level faults.

## Why the run status lies

`onError: continueRegularOutput` on a side-effect node (Sheets append, publish,
DB write) converts a hard failure into a **silent** one:

- the failing node throws,
- n8n records it in that node's attempt and continues,
- the workflow ends `success`,
- the downstream notification branch fires, so the client sees a healthy-looking
  message while the write never happened.

A schedule-triggered workflow can therefore fail on EVERY run for weeks with
nothing but the stale destination to show for it. Corollary rule:
**`success` is not evidence that the side effect happened.** The evidence is in
the side-effect node's own output count.

## Procedure

1. **Find the writer.** List workflows and find the one whose name/description
   points at the destination (`GET /api/v1/workflows?limit=100`). Then find the
   node inside it that writes (Sheets node with `operation: append`, an HTTP
   node with a write verb, a Telegram send, a DB insert). If several workflows
   touch the same sheet, the writer is the one whose LAST node is the append.

2. **Read the destination's own state, not the run status.** GET the sheet tab
   directly through the credential-backed helper (`scripts/sheets-via-helper.py`)
   and note the newest row's date/timestamp. That is the ground truth for
   "when did this last work". Use the TAB NAME in the range - a gid is not a
   valid range (see SKILL.md).

3. **Compare that against the trigger's cadence.** A weekly writer whose sheet
   is empty for 3 weeks points at the weekly schedule, not at a specific run.

4. **Pull the executions of the writer workflow and read the LAST one.**
   `GET /api/v1/executions?workflowId={id}&limit=20`, sort by `startedAt`
   descending yourself (`limit=1` does not reliably return the newest run).
   Then `GET /api/v1/executions/{id}?includeData=true` and read
   `data.resultData.runData` node by node:
   - the failing node's attempt carries `error.message` - that is usually the
     whole answer;
   - `resultData.lastNodeExecuted` + `resultData.error` give the stop cause for
     hard failures;
   - a soft failure shows as `status: None` plus an `error` payload in the
     node's output `json.error`, with the run still `success`.

5. **Read the LAST node's output count in the failing run.** For a Sheets
   append the node's output is the items it appended. Zero items across many
   runs = the writer never wrote. Compare against the previous successful run's
   count to see WHEN it stopped, not just that it is stopped.

6. **Diff the failing node against a working sibling in the same workflow.** A
   common shape: one branch's writer is misconfigured and the other branch's
   writer is fine, so only one branch is silently dead. Print both nodes'
   `parameters` side by side - the difference IS the bug (e.g. one has
   `columns.schema` populated, the sibling has `[]`).

7. **Check for a second, silent defect in the same run.** A node whose
   `parameters` carry an UNKNOWN key (a parameter name that is not real for that
   node type) is ignored by n8n and the node runs with its default - no error
   anywhere. Compare each producer's output count against the consumer's input
   count in the same run: a consumer receiving fewer items than its producers
   produced means a connection was silently dropped. Verify the real parameter
   names with `get_node(nodeType)` (the MCP validator's warning only fires when
   the key is truly absent, so a WRONG-KEY node can pass validation).

## Fixing

- Rebuild the writer's config from the LIVE destination schema (header row),
  not from a sibling node's config and not from memory.
- Validate the whole payload with `mcp__n8n__validate_workflow` before pushing.
- Prove the fix with TWO probes, because they prove different things:
  1. a side-effect-free staging fire (writer disabled) proves the WIRING and the
     data shape reaching the writer;
  2. a live-append probe (writer enabled, one synthetic row) proves the API
     ACCEPTS the config. Read the row back, then blank it and re-read to
     confirm the destination is back to its original row count.
  A disabled writer proves neither - it passes its input through untouched.

## The Google Sheets append schema rules (the recurring cause)

**Sheets append v4.7 needs `columns.schema`** (array of `{id, displayName,
required, defaultMatch, display, type, canBeUsedToMatch}`) alongside
`columns.value` — POST/PUT accepts the workflow but the append hard-errors
`Provide a columns.schema array…`. AND the target tab must have a header row:
on an EMPTY tab append fails `Refresh the columns list — Missing columns: …`;
write headers first (a one-shot helper with `autoMapInputData` creates them
from the input keys), then append with `defineBelow`.

**A missing `columns.schema` fails SILENTLY in a scheduled workflow.** The
append node has `onError: continueRegularOutput`, so the append throws at the
LAST node of every run, the run still reports `success`, and the notification
still arrives — while the sheet receives nothing. A month of weekly runs looks
healthy. **Never accept `success` as proof that a scheduled write happened:**
read the LAST node's per-run output in `runData` and compare its item count
against the previous run's. Build the schema FROM THE LIVE TAB HEADER (read it
via `scripts/sheets-via-helper.py`) — a schema of `[]` is the tell: the node
was authored without the schema and never appended a single row.

**Write to a Sheets tab from the agent side: use the NATIVE `googleSheets`
node, not the raw values API.** The agent holds no Google OAuth token; the n8n
instance does. Driving the values API through an HTTP node (`POST
.../values/Range?valueInputOption=RAW` with `jsonBody: {{ JSON.stringify($json.body) }}`)
returns **HTTP 500 "Error in workflow"** — proven with the identical body shape
that works via `sheets-via-helper.py`'s PUT. Two gotchas with the native node:

- It emits **one item per input row**, so feed it with a Code node returning
  `rows.map(r => ({ json: { row: r } }))` — not a `Split In Batches` loop (with
  `responseMode: lastNode` the loop's appended rows are swallowed and the
  verification reads zero).
- A webhook trigger's payload is nested under **`$json.body`**, not `$json`, so
  `$json.rows` is undefined and the run still reports `success`.

Same pattern works for Drive: a throwaway helper with an `httpRequest` node
bound to `googleDriveOAuth2Api`, `responseFormat: text`, and a LITERAL URL (an
expression containing `?`/`&` inside a URL makes n8n's expression parser throw
HTTP 500).

## The follow-on questions worth raising

Once the writer is fixed, two things are usually true and both need the
client's decision:

- **The gap is not backfilled by the fix.** Re-running the workflow re-appends
  the CURRENT period, not the missing ones. Recovering the gap needs either the
  source artifacts (if the producer still writes them, e.g. per-day files) or
  the writers' execution history (see `references/rest-api-patterns.md`,
  "Sheet-tab wipe recovery from execution run-data"). Check what the source
  artifacts still contain BEFORE promising a backfill.
- **A bulk backfill may feed a downstream consumer.** If another workflow reads
  the same sheet to publish or act, backfilled rows with a normal status
  (e.g. `new`) will be picked up and acted on. Backfilled rows need a distinct
  status, or the backfill must be scoped.
- **The cadence may be structurally wrong.** If the producer writes one artifact
  per DAY and the consumer runs WEEKLY and reads only the newest artifact, the
  destination can only ever hold one day's snapshot per week. That is a design
  question for the client, not a bug to patch silently.
