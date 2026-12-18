# n8n REST API Patterns — Client Reference

## Installing the official n8n skills into a Hermes profile

The official pack (`github.com/n8n-io/skills`) installs through the generic `skills` CLI,
which **detects Hermes automatically** and writes to a project-relative `./.hermes/skills/`.
Because Hermes reads a PROFILE's `skills/` dir, move them afterwards:

```bash
cd ~/.hermes/profiles/<profile>
npx --yes skills@latest add n8n-io/skills --copy -y -s '*'
# -> creates ./.hermes/skills/<name>/, ./.claude/skills/, ./.agents/skills/
mkdir -p skills/business
for d in .hermes/skills/*/; do mv "$d" "skills/business/$(basename "$d")"; done
rm -rf .hermes .agents .claude skills-lock.json
```

Flags: `--copy` (copy instead of symlinking a temp clone), `-y` (skip prompts), `-s '*'`
(all skills), `-l` (list only), `-a <agent>` (target specific agents).

Verify with `skills_list` — every skill should appear with its full description.

**Reconciling with existing skills:** the official pack may contradict hand-written ones.
The official pack is the n8n team's current position, so it wins on conventions. Two
conflicts seen with `n8n-builder`:
- it recommended `$json` over `$('NodeName')` — the official pack says the opposite
  (node-name references, plus a NoOp convergence node at merges)
- it recommended a `CONFIG` Set node at the workflow start — the official pack calls a
  single-consumer Set node an antipattern

Patch the local skill to defer to the official one, and say so in the file, so the two
packs don't fight.

## Connecting to a Client Instance
- **Auth header:** `X-N8N-API-KEY: <key>`
- **Key location:** `N8N_API_KEY` + `N8N_BASE_URL` in this profile's `.env` (mirrored in Bitwarden)
- **Sanity probe:** `curl -H "X-N8N-API-KEY: $N8N_API_KEY" $N8N_BASE_URL/api/v1/workflows?limit=100` → expect HTTP 200
- HTTP 401 = key revoked in n8n UI → client must regenerate (Settings → n8n API → Create API key), then update `.env` AND Bitwarden

## Discovering a Client's Instance

When connecting to a new client instance for the first time:
1. `GET /workflows?limit=100` — list all workflows, note IDs, names, active status
2. Inspect workflows that already work: `GET /workflows/{id}` — read credential IDs, node configs, account IDs
3. Build a client-specific inventory: workflow IDs, credential IDs, sheet IDs, account IDs
4. Store this inventory in a client-specific file (e.g. `~/clients/{client-name}/n8n-inventory.md`)

## Finding Credential IDs

Credential IDs are instance-specific. To find them:
1. Find a workflow that already uses the credential you need
2. `GET /workflows/{id}` → inspect the `credentials` object on the relevant node
3. The credential entry looks like: `"credentials": {"ollamaApi": {"id": "abc123", "name": "Ollama Cloud"}}`
4. Use the `id` value when building new nodes that need the same credential

## Trigger-Swap Test Recipe (fire an inactive workflow once)
1. GET live workflow → backup to client-specific backups directory
2. Replace schedule trigger node (keep id/position) with:
```json
{"parameters": {"httpMethod": "GET", "path": "test-fire", "responseMode": "lastNode", "options": {}}, "type": "n8n-nodes-base.webhook", "typeVersion": 2, "webhookId": "test-fire"}
```
3. Rewire: webhook → first data node (preserve all other connections)
4. PUT, then `POST /workflows/{id}/activate`
5. `curl -m 240 $N8N_BASE_URL/webhook/test-fire` — capture HTTP code, time, and body
6. **Deactivate immediately regardless of outcome** (`POST /workflows/{id}/deactivate`)
7. Pull latest execution: `GET /executions?workflowId={id}&limit=3` → `GET /executions/{id}?includeData=true`
8. Restore schedule version from backup when testing is done

## Helper Workflow Recipe (use n8n-held OAuth credentials)
For a one-off API call using a credential that lives inside n8n:
1. POST /workflows with: webhook node → HTTP Request node with `authentication: predefinedCredentialType` + the credential id → target URL
2. Activate, `curl` the webhook, deactivate
3. Keep as a permanent "Utility: …" workflow for future lookups

## WordPress REST: an empty id silently becomes the COLLECTION endpoint (exec 2460, 2026-11-02)

`'/wp-json/wp/v2/posts/' + emptyString + '?_fields=id,status'` == `GET /posts/` - the LIST endpoint,
which returns the 10 newest posts WITH NO ERROR (status 200). Downstream, `.first()` of that list is
a DIFFERENT post, and a status guard then reports a wrong post's status as the target's. Worse: the
same URL with method POST is the CREATE-post endpoint, and a partial body fails with
*"Content, title, and excerpt are empty"* - the message names the body, never the missing id.

Before a write, assert the read-back: `String(post.id) === expectedId` and `post.status` present.
And guard the id itself BEFORE any spend in the chain (credits/uploads happen before the final write).

WordPress media on this site: only `GET` + `POST` routes exist on `/wp/v2/media`. **There is no
DELETE route** - `DELETE /media/{id}/?force=true` returns 404 `rest_no_route`. Deleting media needs
the admin UI (Media -> Delete permanently). Test the verb with `GET /wp-json/` -> `routes[path].methods`.

## Execution Log Analysis
- `GET /executions/{id}?includeData=true` → `data.resultData.runData` maps node name → attempts
- Per attempt: `data.main` is an array by output index — `main[0]` = success path items, `main[1]` = error-path items
- **Error items look like:** `main[1][0].json = {"error": "Forbidden - perhaps check your credentials?"}` — the top-level `resultData.error` is often empty for soft-failures; ALWAYS check `main[1]`
- `resultData.lastNodeExecuted` names where the chain stopped (hard failures)
- ExpressionError `"Node X hasn't been executed"` = a node's expression references a sibling branch node that didn't run — use sequential chain pattern

## Chain Continuity Audit (run BEFORE every push)
Build `edges = {src: set(targets)}` from the connections object, then assert:
1. The full happy path, hop by hop
2. Every IF node's FALSE branch routes somewhere (skip path)
3. Every publish/AI node's error output → error notification
4. No connection references a non-existent node

## Patch Discipline
A patch built from a stale local file can silently no-op and then OVERWRITE newer server fixes when pushed. Always: GET fresh → patch → assert each change landed in the payload string → push → assert on the PUT response. If an assertion fails, re-GET and redo — never assume.

## MCP validation of large workflows (stdio JSON-RPC)

`validate_workflow` takes the ENTIRE workflow object inline in the tool call — unworkable for 50–150 KB exports. Drive the same MCP server Hermes uses directly over stdio:

1. The profile's server command is `/home/start/.hermes/bin/n8n-mcp-wrapper.sh` (sources `/home/start/.hermes/.env`, then `exec npx -y n8n-mcp`). Replicate it: spawn `npx -y n8n-mcp` with the environment parsed from that file (KEY=VALUE lines, strip surrounding quotes; never print values).
2. Newline-delimited JSON-RPC on stdin/stdout. Handshake: `initialize` (`protocolVersion: "2024-11-05"`, clientInfo) → `notifications/initialized` → `tools/call` with `{"name": "validate_workflow", "arguments": {"workflow": <the file-loaded {name, nodes, connections, settings}>, "options": {"profile": "runtime"}}}`.
4. Read via a background-thread queue; the first `npx` run is slow, so allow ~180 s for `initialize`. Skip non-JSON log lines. The verdict is the JSON in `result.content[].text` — `valid`, `errors`, `warnings`, `suggestions`.
5. `suggestions` are style notes (alwaysOutputData, onError wiring) and usually describe PRE-EXISTING style, not regressions from your change — treat `errors`/`warnings` as the gate and do not expand scope mid-change to chase suggestions.

## Sheet-tab wipe recovery from execution run-data

A Google Sheet tab can be wiped or have its header clobbered by any writer, tooling, or
human sharing the spreadsheet — the Sheets API has no point-in-time view, so the only
snapshot lineage is the n8n execution history of workflows that READ the intact tab.

1. **Find snapshots.** `GET /executions?workflowId={id}&limit=20` for every workflow that
   touches the tab — its consumer (writer) AND its producer (generator). A producer's
   "get existing" node reads the WHOLE tab; a writer's filtered read (`blog=print` etc.)
   returns only matched rows and is a weaker source. Pick the LATEST run whose read
   happened before the damage, preferring full-tab reads.
2. **Extract.** `GET /executions/{id}?includeData=true` → `runData[<read node>][-1]` →
   walk ALL `data.main[*]` outputs (filter runs may publish via main[1]) and collect every
   item whose json carries the tab's natural key column. Items with a `row_number` key are
   in-place grid rows; items WITHOUT one are appends (ordered last, in original sequence).
3. **Rebuild.** Header = union of item keys in first-seen order, EXCLUDING `row_number` —
   it is the sheet's grid position, and writing it back creates a spurious column. Rows
   sorted by row_number ascending, keyless appends after, missing keys as empty strings.
4. **Reconcile interrupted chains BEFORE the final write.** Scan the same executions for
   runs that errored or stopped AFTER the publish node but BEFORE the stamp node (test
   runData node presence, not execution status — a run can hard-error with the post
   already published). Pull each orphaned draft's id/link from the publish node's own
   output and bake the intended status/post_url/post_id into those recovered rows.
5. **Write.** `PUT /values/{tab}!A1:{lastCol}{lastRow}?valueInputOption=RAW`, body
   `{"values": rows}` (values.update is PUT-only; a few thousand cells fit one call).
6. **Verify.** `values.get` the same range and compare row count + the title/key column
   sequence item-for-item against the snapshot — a mid-range mismatch means an ordering or
   key-union bug in the rebuild, not Google flakiness. Only then re-read the header row
   and continue any workflow-node work against the restored schema.

Pitfalls: the values read can 500 transiently on the Google side — retry with spacing,
the retry pattern is the fix. The snapshot is only as fresh as the last full read; rows
written to the tab after the snapshot run are unrecoverable from run-data — also pull the
producer's latest append node output and merge it before writing, so the recovery lands
at today's state rather than last week's.

## Execution retention: run-data you may need goes stale FAST

Execution records age out (instance retention pruning) — `GET /executions/{id}` on an old id
returns 404 even though the workflow still exists. Anything worth returning to later
(generated article/blog titles, publish-node post ids, full sheet snapshots) must be EXTRACTED
AND SAVED to cache/scratch in the same session as the run; never plan to "look it up later"
from an execution id recorded in notes. If the run data is gone, re-derive from the ARTIFACTS
it produced (WP post title via REST, the sheet row's stamps) instead of the vanished execution.

## One-off credentialled mutations through a temp helper workflow

For agent-driven one-off reads/writes against systems whose credentials live inside n8n
(Google Sheets values API, WordPress REST): build a tiny helper workflow — webhook
(`responseMode: lastNode`) → Code node building `{url, method, body}` → HTTP Request node with
`authentication: predefinedCredentialType` and the credential reference COPIED VERBATIM from an
existing node that already uses it (any `GET /workflows/{id}` shows the shape) → activate → fire
the webhook → **deactivate + DELETE the helper even on failure**. Two structural traps that
cost real 500s: after any HTTP node whose response consumes the item (binary
`responseFormat: file` especially) the NEXT node's `$json` no longer carries the webhook
payload — read query params via `$('Get').first().json.query.…`, never bare `$json.query`;
and webhook GET query params live at `$json.query.<name>` on the trigger item only.

## WP media route surface (startmit.com)

`/wp/v2/media` exposes only GET (list/read) and POST (multipart upload with
`Content-Disposition` filename + `Content-Type` headers, `contentType: binaryData` body,
`inputDataFieldName` for the binary). There is NO DELETE route (404 `rest_no_route` even with
`?force=true`) — superseded featured images cannot be removed from a workflow; that needs the
admin UI. Public URLs follow `/wp-content/uploads/<yyyy>/<mm>/<filename>`; re-uploads under an
existing filename get a `-1` dedupe suffix (bump the filename deliberately:
`og-<postId>-v3.png`).
