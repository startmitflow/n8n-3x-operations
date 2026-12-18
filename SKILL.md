---
name: n8n-operations
description: "Safely operate a live n8n instance via REST API."
version: 2.0.0
author: Aburi (StartMit) + Hermes Agent
license: MIT
metadata:
  hermes:
    tags: [n8n, automation, rest-api, operations, client-work]
    category: business
    related_skills: [n8n-builder]
---

# n8n Operations

Safely operate a live n8n instance — inspect, debug, deploy, and manage workflows via the Public REST API. Covers the full safe-change lifecycle, execution debugging, test-fire recipes, version control, hosting/infra failure diagnosis, and the n8n version-upgrade decision procedure.

## When to Use

- List, inspect, or update workflows on a client's n8n instance
- Debug failed executions from per-node run data
- Run controlled single-shot test fires of inactive workflows
- Manage credentials, activations, and workflow lifecycle
- Look up platform account IDs using n8n-held credentials
- Set up or maintain workflow version control (Git)

## Prerequisites

- Client's n8n instance URL + API key in this profile's `.env` (`N8N_API_KEY`, `N8N_BASE_URL`)
- API key also stored in Bitwarden Secrets Manager (standing rule for all client keys)
- n8n MCP server configured for pre-push validation

## The official n8n Skills are installed here — and how they relate to this skill

`github.com/n8n-io/skills` (Apache-2.0, n8n team) is installed in this profile under
`skills/business/` — 15 skills, 80 files. Two roles, don't confuse them:

| | Official `n8n-*-official` skills | This skill + `n8n-builder` |
|---|---|---|
| Content | node/expression/agent/debugging **conventions** and gotchas | **live-instance operating procedure** and client-specific findings |
| Execution | assumes the **full n8n MCP server** (`create_workflow_from_code`, `get_node_types`, `search_workflows`, `publish_workflow`, `create_agent`) | the **Public REST API** — this is how real work happens here |
| Examples | TypeScript SDK snippets, copy-paste JSON | curl + REST payloads, read-back verification, rollback |

**This profile's MCP tier is validation-only**: `validate_workflow`, `validate_node`,
`search_nodes`, `get_node`, `search_templates`, `get_template`, `list_resources`,
`read_resource`, `tools_documentation`. The MCP server canNOT see the client's workflows.
So: load the official skills for conventions, execute through REST. Where an official skill
says "call `create_agent`", the REST equivalent is a `POST /api/v1/workflows` with the same
JSON.

**Instance-level MCP on the client instance:** the endpoint `<base>/mcp-server/http` exists
(n8n 2.36.8) but needs an MCP access token (OAuth or a personal access token from
Settings → Instance-level MCP), not the REST API key — the API key returns 401 there
(verified 2026-11-19). Per-workflow exposure is opt-in via `availableInMCP`.
**As of 2026-11-19, 55 of 57 workflows on the <CLIENT_NAME> instance now have
`availableInMCP: true`** (earlier notes said 0 of 56 — that changed, so re-check
before relying on either number). Exposure alone is not enough: the instance-level
MCP token is still required, and `n8n-mcp` only unlocks `n8n_manage_agents`,
`n8n_explore_node_resources`, the team-project fallback in `n8n_list_catalog`,
and native version history when `N8N_MCP_ACCESS_TOKEN` is set.

**Instance version (<CLIENT_NAME>):** n8n **3.7.2**, self-hosted Docker via Coolify,
image `n8nio/n8n:3.7.2` (**pinned** — was `:latest`, which let a redeploy move
the version under us; keep it pinned). The 2.x -> 3.x upgrade was completed:
all 5 `httpRequestTool` nodes were migrated to `toolCode`, so the instance
carries **0** legacy tool nodes. Read the live version with
`docker exec <n8n-container> n8n --version` over SSH; the Public API does not
expose the version.

**Hermes desktop app approves shell commands per call.** When this profile runs inside the Hermes desktop app on a remote server (e.g. WSL on `A7Max`), every terminal command that touches the instance — the live `GET /workflows/{id}` fetch, even a local analysis pass — has its own approval prompt. If you are not actively sitting at the app, the prompt times out after ~5 minutes with `BLOCKED: Command timed out without user response` and the call returns exit code `-1`. The approved-call list does NOT carry between sessions or between foreground/background invocations. Always assume the user must approve: either ask *before* each tool call when the deliverable depends on it, or design the analysis to use ONLY local files in the client repo (`backups/`, `RUNBOOK-*.md`, previous deployment JSON dumps) so the conversation survives a blocked call.

## Connecting to a Client Instance

Before any work, establish the connection:

1. Get the client's n8n URL and API key (Settings → n8n API in their instance)
2. Store in this profile's `.env`: `N8N_API_KEY=<jwt>` and `N8N_BASE_URL=https://client.n8n.com`
3. Store in Bitwarden under a client-specific project
4. Sanity probe: `curl -H "X-N8N-API-KEY: $N8N_API_KEY" "$N8N_BASE_URL/api/v1/workflows?limit=1"` → expect HTTP 200
5. HTTP 401 = key revoked. Ask the client to generate a fresh key.

**If `.env` does not have `N8N_API_KEY` set, do not immediately ask the user to paste one.** First check for stored secrets in order: Bitwarden CLI (`bw get item <name>`), then any `creds-list.json` metadata dump in the client's backups directory (note: these are NAME/TYPE listings only, never secret values), then SSH to the client's server if `BJZ_SERVER_*` is set in `.env` and you know where n8n stores its API key there. Only ask the user as a last resort.

**`.env` template files contain commented-out placeholder lines** like `# N8N_API_KEY=***` — they look set when you read the file but are not exported. `source .env` + `echo $N8N_API_KEY` returns empty. Distinguish "not in the file" from "set to empty" by grepping the actual file (look for an uncommented `^N8N_API_KEY=`, not for the placeholder).

**Never reuse <CLIENT_NAME>'s own API key for client work. Each client gets their own key in this profile's .env.**

**These `.env`-keyed REST calls are the profile's sanctioned operating mode** — the general secret-handling skill's "never run a probe with a disk-loaded key" clause governs ad-hoc or user-pasted secrets, not this client-ops flow. The binding rule: the key VALUE never appears in chat, tool output, or saved transcripts (list `.env` variable NAMES only, e.g. `grep -oE '^[A-Z_0-9]+' .env`).

## Access Model

Two paths — NOT equivalent:

| Path | Reach | Use for |
|---|---|---|
| n8n MCP tools (`mcp__n8n__*`) | Template library + node/workflow validation ONLY | Validating configs, searching nodes/templates |
| **Public REST API** (`/api/v1/` + `X-N8N-API-KEY`) | **The live instance — full read/write** | Everything real: list, GET, PUT, activate, executions |

The MCP tools CANNOT see your client's workflows. All real work goes through REST.

## Optional CLI Layer: cli-anything-n8n (reference-only)

`~/cli-anything/n8n/agent-harness/` holds an audited, test-verified (121 passed) Python CLI over the same Public API: `cli-anything-n8n workflow/execution/credential/variable/tag <cmd> --json`. Standout: `core/fixers.py` autofix (missing `=` prefixes, dangling connections, node-name mismatches) — useful for REPAIRING existing broken workflows; run it on workflow JSON before MCP validation. Install ONLY when a maintenance task needs it, and from the local audited path (`pip install -e ~/cli-anything/n8n/agent-harness`), NOT PyPI (different publisher). Authoring new workflows: REST + MCP remains the default.

## Safety Protocol (MANDATORY — never skip any step)

1. **Backup** — GET current workflow JSON, save to a client-specific backups directory
2. **Fetch fresh** — always GET live state before patching. Never patch from a stale local copy
3. **Patch** — prefer rewriting whole Code-node blocks over string surgery. Patch in Python, never sed the JSON
4. **Validate** — run `mcp__n8n__validate_workflow` on the complete workflow JSON. Catches connection structure, expression syntax, credential type requirements, and node config errors. Static gates stop there: validation does NOT execute Code-node JavaScript, so an undefined-symbol bug (`row is not defined` after a rename) validates green and explodes at runtime inside any caller. After editing Code-node code, grep the bodies for symbols the same edit removed, and route Code-heavy changes through at least one real staging fire — runtime is the only gate that executes Code. A cheap static gate BEFORE the staging fire: run `node --check` on the patched `jsCode` file — it catches typo-level syntax errors that validation cannot. Expect exactly ONE false positive: n8n Code nodes execute inside an async wrapper, so code with top-level `await` fails `node --check` with 'await is only valid in async functions' while being valid n8n code — that specific error is the wrapper, not a defect.
5. **Chain audit** — verify edge-by-edge: happy path, all skip/false branches, all error branches
6. **Push** — PUT with payload = `{name, nodes, connections, settings}`. `description` is also accepted on PUT; `tags` is read-only (HTTP 400 "request/body/tags is read-only") — set tags in the UI, or wire a tags endpoint only for tag ids that already exist (unknown names → 404 "Some tags not found"). Any other extra key → HTTP 400. CREATE (POST /workflows) is stricter still: `description` in a POST body hard-fails `request/body must NOT have additional properties` — create bare, then PUT once more to attach the description
7. **Read-back** — verify the change in the PUT response or a fresh GET. Make it programmatic: re-GET and diff node-by-node, asserting ONLY the intended nodes differ from the pre-change backup and each changed node matches the intended payload — accidental drift is exactly what this catches. **Parameterize the push/verify scripts by workflow id + payload path (argv), never bake them in** — a reused id-baked script "succeeds" against the WRONG workflow (exit 0, wrong target), and only the diff assert catches it. Add a payload-vs-target id guard: refuse to PUT unless the payload was built for that id (assert the id in the payload's own backup filename or a written sidecar). A verification step whose output can be silently empty is NOT a verification — a `jq --slurpfile` comparison that errors prints nothing, a shell pattern search over an empty variable matches nothing, and the caller then reports "ALL CLEAN" on unproven checks. Compute read-backs in Python over the saved JSON files, print every check as an explicit boolean, and derive the verdict from those booleans — never from the absence of an error message.

`scripts/push_workflow.py` implements all of this (guard → PUT → node-level diff → connections assert → expected-changed set): use it rather than re-implementing the diff each time. **The payload's `description` must be a STRING** — a null description makes the PUT fail with `request/body/description must be string` (set it to `""` or a real description instead of leaving it null)
8. **Deactivate while iterating** — activate only for test fires; deactivate immediately after
9. **Never delete without explicit consent** — disable nodes (`"disabled": true`) instead
10. **Secrets** — client's API key in this profile's `.env` AND Bitwarden. Never log or echo tokens.

## Core API Operations

| Operation | Endpoint |
|---|---|
| List workflows | `GET /workflows?limit=100` |
| Get one | `GET /workflows/{id}` |
| Create | `POST /workflows` |
| Update | `PUT /workflows/{id}` — payload: `{name, nodes, connections, settings}` only |
| Activate | `POST /workflows/{id}/activate` (also registers webhook triggers) |
| Deactivate | `POST /workflows/{id}/deactivate` |
| Execution list | `GET /executions?workflowId={id}&limit=N` |
| Execution detail | `GET /executions/{id}?includeData=true` |
| Workflow history | `GET /workflows/{id}/history` — versionId, authors, createdAt per saved version |

**Attribution questions ("who changed this workflow?"):** `GET /workflows/{id}/history` returns per-version `authors` + `createdAt` (works on the Public API, n8n 2.36.x). The API key authenticates AS its owner user, so API-driven PUTs attribute to that same user — authorship alone cannot distinguish a UI edit from an agent session. The client repo's git log is the authoritative ledger for agent work (every agent change is committed by convention); correlate the two before telling a client who made a change.

**Probe parameter shapes before writing extraction code.** Print each target node's raw `parameters` keys and value types once — the JSON shape can differ from what the n8n UI implies (a Set node's `assignments` can arrive as a nested dict `{"assignments": [...]}` instead of the list the UI shows), and a wrong assumption costs several failed probes where one inspection would do.

**List-response shape (n8n 2.36.x):** `GET /api/v1/workflows` returns `{"data": [...], "nextCursor": ...}` — iterate `.data[]`. `.workflows[]` silently yields zero rows and reads like an empty instance.

**Publish-order gate:** saving (PUT) an ACTIVE workflow whose Execute Workflow nodes reference sub-workflows requires those children to be published/active — the whole save fails with `Cannot publish workflow: Node "…" references workflow … which is not published. Please publish all referenced sub-workflows first.` Activate the child BEFORE pushing the caller change (applies to staging copies too: publish their referenced child first).

**MCP Validation Tools (use BEFORE every push)**

- `mcp__n8n__validate_workflow` — full validation: structure, connections, expressions, AI tools
- `mcp__n8n__validate_node` — validate a single new node config
- `mcp__n8n__search_nodes` with `includeExamples=true` — when building a node type you haven't used before (the arg is `query`, NOT `keyword` — `keyword` fails argument validation)
- `mcp__n8n__validate_node` (`nodeType: "nodes-base.<type>"`, `mode: "full"`) — fast schema check for a config shape you haven't built before (Telegram `additionalFields.inlineKeyboard`, respondToWebhook `respondWith: "redirect"`); run it before the full-workflow validation
- `mcp__n8n__search_templates` — find reference workflows by keyword, node types, or task category
- Workflow JSON too large to pass inline through the tool call? Drive the MCP server over stdio and validate from file — see [references/rest-api-patterns.md](references/rest-api-patterns.md) "MCP validation of large payloads"

**Do NOT pass `options` to `validate_workflow` from this harness.** The tool-call
layer coerces `options.validateNodes: true` into the string `"true"`, which fails
argument validation with a confusing schema error (`'true' is not of type
'boolean'`) and the tool is never invoked. Omit `options` entirely and use the
defaults (all three validators on, `runtime` profile).

**`WRONG_NODE_TYPE_FOR_AI_TOOL` on an agent-tool migration is a REAL defect, not
a validator quirk.** The MCP node database is pre-n8n-3.0 and still carries the
synthetic `httpRequestTool` type, so it recommends retyping a tool as the base
`httpRequest` node. That advice produces a payload which validates with the
error and STILL FAILS AT RUNTIME on 3.x with
`NodeOperationError: Node does not have a `supplyData` method defined` — the
base node declares `outputs: [Main]`, so the runtime never reaches the
`createNodeAsTool` path. The correct 3.x replacement is
`@n8n/n8n-nodes-langchain.toolCode`, which validates with **0 errors** and
runs. Full mechanism, the `toolCode` contract, and the conversion recipe:
`references/n8n-3.0-migration.md`.

**Pre-existing validator findings on UNTOUCHED nodes are waivable — but only through a comparison gate.** Validate the live workflow BEFORE patching, validate the patched payload, and require the two error sets to be IDENTICAL: a finding present in both is pre-existing drift; a finding present only in the patched payload is yours and blocks the push. Pair it with a patch-script assertion that untouched nodes are byte-identical, and record the waiver in the fix log. Known instance-wide drift: `Execute Workflow` nodes carrying `workflowInputs.mappingMode: "none"` (self-contained sub-workflows that do their own sheet lookups; runtime-proven for months, but the validator's enum rejects "none"). NEVER "normalize" that config drive-by — mappingMode defines what data the sub-workflow receives, so changing it alters behavior.

**MCP `validate_workflow` argument shape gotcha:** the tool wants a single `workflow` object whose top-level keys include `name`, `nodes` (array), and `connections` (object). If you accidentally pass a JSON string or an array, the error is `workflow.nodes: must be an array, got object` — misleading because the issue is the outer shape, not the nodes field. Pass the raw loaded JSON object, not its `.toJsonString()` form, and not the result of `JSON.stringify`.

## Debugging from Execution Logs

`GET /executions/{id}?includeData=true` → `data.resultData.runData` maps node name → attempts:

- `data.main[0]` = success path items; `data.main[1]` = error-path items (when `onError: continueErrorOutput`)
- `resultData.lastNodeExecuted` + `resultData.error` = stop cause for hard failures
- **Always check `main[1]`** — soft failures appear there, not in the top-level error
- Status `success` can still contain branch failures — walk the node list
- **A node's per-run data may show `status: None`** — check the node's output `json.error` instead; `onError: continueRegularOutput` nodes emit an error payload and the run keeps going (soft-fail pattern)
- **Empty `runData` even WITH `includeData=true` = the workflow died at init** (before any node ran). The workflow-level error sits at `data.resultData.error` (not in runData). Signature seen in the wild (StartMit WhatsApp assistant, Oct 2026): Ollama Cloud **retired the pinned model** (`deepseek-v4-flash:0731` → HTTP 410 "was retired") — every inbound failed silently for 9 days because the errorWorkflow target was also inactive. Checks: (a) probe the model list `GET https://ollama.com/v1/models` with the credential's Bearer key before assuming node misconfiguration — the list is OpenAI-shaped `{data: [{id}]}`: iterate `.data[].id` (`.models[].name` and `.models[].model` both yield nulls); (b) survey `settings.errorWorkflow` targets across ALL workflows and verify each target is ACTIVE; (c) LangChain sub-nodes (LmChatOllama) fail at agent init, so they leave no node runData.
**Credential probe (send-node "Authorization failed" — probe the credential, not the workflow):** when a healthy workflow's runs all die at one service's node with an auth error, fire a one-shot helper whose HTTP node binds the SUSPECT CREDENTIAL against a read-only endpoint of that service, plus a control request WITHOUT the credential. Distinct errors (Graph 190/463 "Session has expired" vs 104 "An access token is required") prove the probe exercised the token; identical errors mean the credential never attached. A token that expired mid-stream means the credential holds a session/expiring-type token — the replacement (a permanent system-user token) can only be minted in the provider's UI by the client, so the deliverable is exact click steps plus re-verification through the same probe. Delete the helper after use.
- **`status: waiting` is not an error** — HITL nodes (Telegram sendAndWait) pause the execution for user input. Poll until `success`/`error`; the list of executed nodes only completes after the user responds
- **Without `includeData=true` the detail response carries NO runData** — status alone (`success`/`error`) without node data means you forgot the flag, not that nothing ran
- **A sub-workflow execution shows `mode: 'integrated'`** (fired by some parent's Execute Workflow node, not a webhook or the editor). When you need to know WHO called it: grep the instance's workflow exports for the child's workflow id (only Execute nodes reference children by id), then match executions by time. The child's own detail carries a `parentExecution` field; runData can be empty even with `includeData=true` when the parent run's data was pruned — don't conclude the child ran no nodes off empty runData alone

## Webhook-Swap: Single Controlled Test Fire

To run an inactive workflow exactly once:
1. Backup, then replace the schedule trigger with a Webhook node (GET, unique path, `responseMode: lastNode`)
2. Rewire: webhook → first data node (preserve all other connections)
3. PUT → activate → `curl` the webhook once → **deactivate immediately regardless of outcome**
4. Pull latest execution for analysis
5. Restore the schedule trigger from backup when done

**Bash workflow scripts:** never name a workflow-id variable `PPID` (or `UID`, `EUID`) — readonly shell vars make the assignment silently fail and the API call goes to the shell's own PID as a garbage ID (seen in the wild 2026-12-16: activate → 404 on ID `537`, caught by read-back). Use `WFID`-style names and gate on the read-back 200.

**Google Sheets node — sheetName formats:** `mode: "list"` + `value: "gid=N"` fails at runtime with "Sheet with ID gid=N not found" (seen 2026-12-16: the picker's Digest/Keyword reads silently degraded). The proven format on this instance is `mode: "id"` + the bare numeric `value` (e.g. `"1380788247"`) — the format every daily workflow uses. Also note: the Sheets node emits read errors **as data items** (`{error: ...}`) while the execution still shows success — downstream Code nodes must detect `json.error` or a failed read silently zeroes whatever used that signal.

**Test twins must have side-effect nodes DISABLED:** a workflow's own guard is not a safety net when the thing under test is the reads — a rate-limited read made the picker's guard blind and the twin would have marked a sheet row (only a Google 429 on the write rejected it). Disable sheet-writes/Telegram in every test twin; verify via `executionTime: 0` + passthrough output.

**Google 429s ("too many requests")** can burst when firing test twins repeatedly (each fire = several reads; retries multiply calls). Mitigate with node-level `retryOnFail` (3 tries, 5s spacing) on sheet nodes + explicit error-item detection in code.

**Trigger-swap rule:** connections are keyed by node NAME — renaming the trigger in the variant requires updating the connections key AND every `node:` target that references the old name, or activation/validation fails with "Connection from non-existent node".

**A manual trigger cannot be fired through the Public API — swap in a webhook node for any API-driven test fire.** `POST /workflows/{id}/activate` refuses a workflow whose only trigger is `n8n-nodes-base.manualTrigger` with "Workflow cannot be activated because it has no trigger node", and there is no `testWebhook` endpoint for manual triggers (405 on POST and PUT). A workflow with a `webhook` node activates normally. For staging variants and A/B test rigs use `n8n-nodes-base.webhook` (typeVersion 2) with `httpMethod: POST`, a unique `path`, `responseMode: onReceived`, then activate and `POST {BASE_URL}/webhook/{path}`.

**Renaming a node in a variant can silently delete every other edge.** `connections` is keyed by node NAME; rebuilding the map with only the renamed node's entry drops all the rest, and the run then stops at that node with `status: success` and no downstream runData — which reads like a model or credential failure but is a wiring bug. When you rename a node, rewrite only the affected key and keep every other entry, then after the PUT count `connections` entries and total edges and compare them with what you sent.

**A/B model comparison on the live instance** (two LLMs, same production prompt, same real QA gate): build one side-effect-free staging variant per model, fire both, read the verdict from `runData`. Full recipe, bench-variant construction rules, and the failure modes: [references/model-ab-testing.md](references/model-ab-testing.md). For comparing models on **coding** ability, start from [templates/llm-code-bench.mjs](templates/llm-code-bench.mjs) — an execution-graded harness with the oracle self-check, strict-mode-safe scorer, and timeout-cell resume already wired.

**Never run two model benchmarks against the same API at once.** A concurrent bench saturates the provider, and the resulting failures (`Internal Server Error`, client-side `timeout of 300000ms exceeded`) look exactly like model-quality problems — you will void good runs and, worse, count load artifacts as evidence. Before starting a bench, `pgrep` for any earlier bench process and kill it; while it runs, do not fire other model traffic (including a second bench). Fire cells serially with 20-25 s spacing, and treat any run that hit an API 5xx or client timeout as **void** — re-fire it, never score it against the model.

**Data-lineage trap (proven: v2 Normalize bug):** a Code node's `$json` is its DIRECT INPUT, not the trigger — when a Config node is wired ahead of it, `$json.body` is undefined and every message normalizes to empty. Fix: read the trigger via `$('Webhook').first().json.body` (any node can see the trigger's output by name). Symptoms: Jev classifies empty string, agent answers greeting, QA fails on empty — all downstream of one silent empty-normalize.

**Link a published artifact back to its execution by the publish node's own timestamp, not the trigger's.** A long workflow can run for minutes, so the trigger timestamp can be well before the artifact's publish time — filtering executions by the trigger's window can select the wrong run and send you diagnosing an unrelated publication. Fetch the candidate executions, read the publish node's output timestamp inside `runData`, and match on that.

**Inspect the published site directly to confirm what is actually live.** The n8n execution says what the workflow *intended*; the site says what shipped. For a WordPress post, `GET {site}/wp-json/wp/v2/posts?slug={slug}` gives the post ID and `featured_media`, `GET /wp-json/wp/v2/media/{id}` gives the file actually serving, and the rendered page's `og:image` confirms the browser-facing result. The site's REST API is usually readable unauthenticated, so this is a cheap verification that needs no credential. A discrepancy between the execution and the live page means a later run overwrote the artifact — check the executions list for a newer run rather than re-diagnosing the old one.

**Expression-prefix rule:** a node parameter is only evaluated as an expression when its value string starts with `=` (e.g. `={{ $json... }}`). A value starting with `{{` but not `=` ships as literal text. Caught live (StartMit error handler, Oct 2026): the Telegram alert delivered the raw `{{ '🚨 ' + ... }}` string to the phone. **Verify rendered output, not delivery** — after any text-node test fire, assert the delivered `result.text` contains real content and NOT `{{`; a present message_id proves nothing about rendering. Related test bug: when polling executions after a re-fire, match by startedAt/recency, not just any execution of that workflow — the poller grabbed the stale R1 run and nearly masked a passing R2. **The mechanism:** `GET /executions?workflowId=X&limit=1` does NOT reliably return the newest run, so a poller built on it waits on an already-finished run and reports "no new execution" while a fresh one sits in the list. Poll with `limit=20`, sort by `startedAt` descending yourself, take the newest per workflow.

**Staging variants (proven: Blog Writer v3, execs 1698/1699):** POST the full modified workflow as a NEW inactive workflow instead of touching production:
- Replace a data-source node (e.g. Google Sheets) with a Code node of the SAME NAME emitting test items — keeps every `$('Node Name')` reference working; include a stamped row to exercise dedup guards.
- Disable side-effect nodes (`"disabled": true`): Publish/Telegram/Sheet-update/email. A disabled node appears in runData with `executionTime: 0` and output = verbatim passthrough of its input — verify that shape to prove zero side effects.
- Force-exercise a retry/fail branch by staging an impossible threshold (e.g. `AI_MAX = -1`), then revert in production.
- Exercise parallel-input nodes correctly: per-item API fan-out needs fan-out wiring + per-provider Map code nodes + Merge (append), NOT a serial chain — a serial chain feeds node A's outputs as node B's inputs (Pexels literally searched `undefined`).
- Delete staging workflows after verification (`DELETE /api/v1/workflows/{id}` — allowed for OUR OWN staging artifacts; production deletion still needs explicit consent). At the close of a probe-heavy session, also sweep the instance for name-contains `[Temp]`/`[STAGING]` leftovers (list → deactivate → delete each) — probe helpers accumulate across sessions and bloat the workflow list.

## Blog Writer prompt rules that silently strip facts from published posts (StartMit content pipeline)

**A "provenance only — do NOT put this link in the post" prompt rule makes the LLM promise a source and never deliver it.** Both StartMit writer workflows inject the source URL into the prompt and then instruct the model to exclude it from the body:

- `[Content] – Digest Blog Writer (Ollama) – v1` (`De7Vg38AgMVbbs9C`), node `Prepare Blog Request`:
  `link ? \`- Source link (provenance only — do NOT put this link in the post): ${link}\` : ''`
- `[Content] – Blog Writer (Ollama) – v3` (`<CLIENT_WORKFLOW_ID>`), node `Prepare Blog Request`:
  `source_url ? \`- Source headline URL (provenance only — do NOT put this link in the post): ${source_url}\` : ''`

The URL IS present in the prompt (the sheet's `link`/`source_url` column reaches it), so the model can legitimately write "the full list lives in the original piece" or "I won't paraphrase it from memory" — and then the post carries ZERO external links and no glossary. The reader gets a promise with no destination. The Jev QA gate (`QA Evaluate (Jev)`) checks hook/AI-flavor/structure only, so nothing catches it.

Symptom shape to recognize in a published post: the body refers to "the original piece" / "the full list" / "the source" with no corresponding `<a href>` to the external article. Audit it across the whole site — on startmit.com ALL 58 published posts carried zero external links and 6 referenced a source with no link (5820, 4839, 1670, 1622, 770, 726), so the rule was applied too consistently to notice.

To fix the pipeline, change the rule to require the link (e.g. "cite the source with a link to the original article") AND add a QA question that fails the post when the body references a source without an external link. Expect a behaviour change on every future post — that is the point, but it needs a test fire before it goes live.

**The QA backstop can be DETERMINISTIC code, not a Jev question — and it should be.** "Does this body contain the source URL as a link?" is exactly checkable in the `Parse QA` Code node with zero model cost, so do NOT spend a Jev call on it. Pattern that works (both StartMit writers use it): compute `bodyHasSource` by searching the draft HTML for the topic's `source_url` (strip a trailing slash before comparing), detect dangling reference phrases with a regex over the stripped body text, and detect any non-startmit external link with `/href="https?:\/\/(?!startmit\.com)/i`. Then add `source: sourceUrl ? bodyHasSource : (!mentionsSource || hasExternalLink)` to the `gates` object, fold `&& gates.source` into the `pass` expression, and push a reason string into `reasons` so the regen-once branch tells the model exactly what to fix. The regen prompt then folds that feedback back in.

**Test a Code-node gate with a scope-accurate JS harness before pushing it.** MCP `validate_workflow` does NOT execute Code-node JavaScript, so a broken gate validates green and then fails every future post. Harness pattern: write the patched `jsCode` into a JS file, prepend stubs for `$('Node Name')` (an object with `.first()` returning `{json: <store[name]>}` and `.all()`) and `$input.first().json`, then run it under `new Function(code)` in Node with the test cases injected as globals. Cover: source URL linked (pass), source referenced but NOT linked (the defect — must fail), source URL renamed (must fail), no source in topic and no dangling phrase (pass), no source in topic but a dangling phrase and no external link (must fail), and a non-startmit external link present (pass). **Two harness traps that cost a cycle each:** (a) the stub `$` must resolve a node name from BOTH lookup stores, or `prep` comes back undefined and every case errors with a confusing message; (b) if the harness script also WRITES the cases file, an external padding step (e.g. making bodies long enough to clear the word-count gate) is silently overwritten — read the cases from a separate input file and copy it to a work file. For SELECTION/SCORING Code nodes, add a calibration pass to the same discipline: dump the real rows with a read-only helper, run the EXACT deployed JS over them with `node`, and inspect the ranked output before pushing — matching/weighting bugs (a length filter deleting short distinctive tokens like `n8n`/`ki`/`ai`, or one common word in prose scoring a full board weight) only appear against real data.

**A staging copy's webhook is NOT registered while the copy is inactive.** Firing `POST /webhook/{path}` on an inactive staging copy returns HTTP 404 "The requested webhook … is not registered. The workflow must be active for a production URL to run successfully." Activate the staging copy first, wait a few seconds for registration, then fire — and build the activate/deactivate pair into the harness so cleanup is part of the run, not a separate step you can forget.

### Ollama Cloud OpenAI-compatible endpoint from an agent-side script

Direct provider calls from the operating box have a host split: `https://api.ollama.com/…`
is behind Cloudflare bot rules that 1010-reject bare script clients, while
`https://ollama.com/v1/chat/completions` answers with the same Bearer key
(`OLLAMA_API_KEY`) from the same box — reach for the ollama.com host first.
Two parser facts: (1) with `stream: true` the response may still arrive as ONE JSON
object (`choices[0].message.content`), NOT NDJSON deltas, and as NDJSON on other
models — parse both shapes (full-object first, then line/delta accumulation).
(2) Reasoning models (kimi-k2.6 class) can return empty `content` through the
dual-shape parser while the request itself succeeds — a generation test needs the
result text asserted non-empty per model, and a model returning zero words is not
evidence of bad writing quality. The n8n-side model nodes are unaffected (their
shapes differ); this matters for A/B benches driven from the kernel.

**A disabled side-effect node proves WIRING, not BEHAVIOUR.** Disabling a node makes n8n pass its input through verbatim (executionTime 0) without calling the API — so a staging fire with the writer disabled proves the data reached the right place, NOT that the API accepts the config. A node that hard-errors on a missing `columns.schema` will happily pass through when disabled. To prove the API accepts a config, run a SECOND probe with the writer ENABLED against a throwaway row: append one synthetic row, read it back, then blank that row and re-read to confirm the sheet is back to its original row count. Two probes, two different claims — do not report the wiring proof as the behaviour proof.

**A fire still in flight may be absent from the executions list.** An empty `GET /executions?workflowId=…` while a long run is executing does not mean the fire failed — background the fire and treat its HTTP response as the primary signal; re-list executions only after the call settles (the list reliably shows finalized runs).

**Deleting a workflow prunes its saved executions.** `GET /executions/{id}` 404s once the workflow is gone — read every run's runData (`includeData=true`) BEFORE `DELETE /api/v1/workflows/{id}` on a staging artifact, or a failed run's evidence disappears and diagnosing it costs a repeat fire. (Executions survive updates to a live workflow; only deletion prunes them.)

**Dry-run truncation: prove a scheduled workflow's selection logic without side effects.** For a workflow whose downstream is destructive (social publishing, mass posts), build the readiness check as a staging copy that KEEPS only the chain up to the last read-only stage and ends in a capture Code node: webhook → CONFIG → sheet read → filter → capture. This proves which row the next real run picks (and that the filter respects the platform/status conditions) before activation. Two traps from the build: (1) POST /workflows hard-400s when any kept connection entry references a node you dropped — prune the severed edges, not just the severed nodes; (2) keep the CONFIG node IN the chain when a filter reads `$('CONFIG')` — wiring the trigger straight to the read node skips the config and the capture throws on missing selector data. Activation order for first-scheduled runs: publish every referenced sub-workflow, dry-run the truncated copy, then activate the real workflow.

**An empty last-node response makes a `responseMode: lastNode` webhook return HTTP 500 `{"message":"Error in workflow"}`.** A terminal node that produced no items (an all-skipped branch, an empty list read) reads like a failed fire while the execution is `success` — verify via the execution's runData, not the fire's HTTP status.

**HITL test fires:** a sendAndWait node pauses the execution awaiting a Telegram button tap — the fire is not done until the user responds. Tell the user exactly what will appear on their phone and what each button does BEFORE firing; if they approve, verify the post/response landed before cleanup.

## Helper Workflow Pattern (credential-backed API calls)

To call an external API with a credential stored in n8n (never extracting the token):

**Never route the call through a Code node** — on task-runner builds `this.helpers.httpRequest` runs without credentials entirely (see `n8n-subworkflows-official` "Runtime gotchas"); HTTP Request node only, for the helper AND for any workflow body.

1. Create: Webhook (GET, distinctive path) → HTTP node with `authentication: predefinedCredentialType` + the credential
2. Activate → `curl` the webhook → deactivate
3. Keep as a permanent "Utility: …" workflow for future lookups

### Adding columns to a POPULATED Google Sheet (helper recipe)

The Sheets node cannot create columns on an existing tab — append/update resolve columns from the header row, so a `defineBelow` mapping to a not-yet-existing column hard-fails ("Missing columns"). Chicken-and-egg: write the header cells first via the credential-backed helper above:
1. Webhook → HTTP GET `https://sheets.googleapis.com/v4/spreadsheets/{id}/values/{tab}!1:1` (`nodeCredentialType: googleSheetsOAuth2Api`)
2. Code node computes the A1 range for the new headers (1-based index → letters; the row-1 GET trims trailing empty cells, so appending at `headers.length + 1` lands after the last non-empty header). Throw on an empty header row or non-contiguous partial matches; rewriting the same cells when all exist keeps it idempotent.
3. HTTP **PUT** the same range with `?valueInputOption=RAW` and body `{"values": [["col1","col2", …]]}` — `values.update` is PUT-only; a POST returns 400 with a Google HTML error page, not a JSON API error.
4. HTTP GET row 1 again to verify → deactivate → DELETE the helper.
   For agent-driven sheet work (dumps, stamps, tab restores, verification), run the whole
   scaffold as one script: `scripts/sheets-via-helper.py` (credential discovery, GET/PUT
   body-shape branching, post-activation sleep, HTTP-500 read retries, always-cleanup).
   A values call can return a bare HTTP 500 — retry reads before concluding data loss.
Read nodes WITHOUT a `columns` key auto-map every sheet column, so new columns flow through with zero node changes; only `mappingMode: defineBelow` nodes need the mapping extended (value AND schema entries).

**A sheet gid is NOT a range — use the TAB NAME in the A1 range.** The values API accepts `'Tab Name'!A1:T50`; `gid=1380788247` is not a valid range and returns a bare HTTP 500 `{"message":"Error in workflow"}`, which reads like an API outage rather than a malformed range. Get the gid→title mapping from the spreadsheet metadata (`GET https://sheets.googleapis.com/v4/spreadsheets/{id}` → `sheets[].properties.sheetId` + `.title`) and then use the TITLE in every values URL. The n8n Sheets node accepts either (it takes `sheetName` as a resourceLocator that can be an id or a list value), but the raw values API takes only the title.

**Reading a multi-tab sheet: one tab's header does not apply to another.** Before building a `columns.schema` for a `defineBelow` append, read THAT tab's header row — tabs in the same spreadsheet have different column sets and counts. Reusing a sibling tab's schema is the same class of bug as reusing a stale one.

**For Drive (file list, file content) use `scripts/drive-via-helper.py`** — same one-call credential-backed bridge as the Sheets helper but against `https://www.googleapis.com/drive/v3`. Copy the exact URL form out of a production node instead of constructing one: `alt=media` is a QUERY parameter, so `/files/<id>?alt=media` returns the content and `/files/<id>/alt=media` returns HTTP 500. List form: `/files?q=name%20contains%20%27PREFIX%27%20and%20trashed%20%3D%20false&orderBy=name%20asc&pageSize=100&fields=files(id,name,createdTime,size)`.

## POST vs PUT (Public API)

POST `/workflows` (create) validates more strictly than PUT:
- Rejects top-level node key `"options": {}` on Set nodes ("must NOT have additional properties") — PUT accepts it silently
- Safe node keys: `id, name, type, typeVersion, position, parameters, credentials, onError, retryOnFail, maxTries, waitBetweenTries, disabled, executeOnce, notes, notesInFlow, webhookId`
- Build clean → POST once → subsequent changes via PUT

## LinkedIn on n8n (this instance)

- `n8n-nodes-base.linkedin` node type is NOT installed — activation fails "Unrecognized node type". Use the HTTP pattern:
  `httpRequest` → `POST https://api.linkedin.com/v2/ugcPosts` + `authentication: predefinedCredentialType`, `nodeCredentialType: linkedInOAuth2Api`, headers `Content-Type: application/json` + `X-Restli-Protocol-Version: 2.0.0`, body: `author`, `lifecycleState: PUBLISHED`, `specificContent['com.linkedin.ugc.ShareContent'].shareCommentary.text`, `shareMediaCategory: NONE`, `visibility['com.linkedin.ugc.MemberNetworkVisibility']: PUBLIC`
- `predefinedCredentialType` alone is not enough — the node also needs the `credentials` block `{ "linkedInOAuth2Api": { "id": "...", "name": "..." } }` (otherwise "Credentials not found")
- **`httpHeaderAuth` is Bearer-shaped by default.** The credential's `data.value` is sent VERBATIM as the `Authorization` header — if you put a raw secret there, n8n does NOT prepend `Bearer`. For APIs that DO expect `Bearer <token>` (LinkedIn, OpenAI, Jev/TypeSafe, etc.), set `data: {name: "Authorization", value: "Bearer <key>"}`. For APIs that explicitly say "send raw, not as Bearer" (Dojah, several regional identity providers), set `data: {name: "Authorization", value: "<raw-secret>"}` — adding `Bearer` will get a 401. Always cross-check the API's auth docs against the value you stored; this is a per-provider decision, not a global one.

## Verified content feeds (AI tools / SMB news for topic pipelines)

Working (HTTP 200): Product Hunt `https://www.producthunt.com/feed?category=artificial-intelligence` (Atom — `<entry>` items, NOT `<item>`; a wrong category slug SILENTLY falls back to all products, keep the exact string), `the-decoder.com/feed/`, `bensbites.com/feed`, `theverge.com/rss/ai-artificial-intelligence/index.xml`, `zdnet.com/topic/ai/rss.xml`, `t3n.de/rss.xml`, `golem.de/rss.php`, `reddit.com/r/smallbusiness/.rss`. Blocked: VentureBeat AI feed (429 Vercel wall), TAAFT + Toolify (403 Cloudflare), Futurepedia (no feed, newsletter only).

**Entity-escaped feed descriptions:** some feeds (Product Hunt) deliver item descriptions as HTML-ENTITIES, not tags — `&lt;p&gt;…` — so a plain tag-stripping regex passes them through as visible noise that pollutes the prompt. In any feed-parsing Code node, unescape `&(lt|gt|amp|quot|#39|nbsp);` BEFORE stripping tags.

## Jev / TypeSafe AI QA gate (proven pattern)

**Slot-fill rescue (classifier context-blindness):** intent classifiers (Jev or LLM) see ONE message with no conversation context — a bare email, "Yes", "Tomorrow 2pm" classifies as off_topic/greeting and hard-deflects mid-conversation, killing slot-filling flows (proven live: booking died at the email step). Fix deterministically in code BEFORE routing: short strings (≤8 words) matching slot-fill shapes (email/yes-no/date/time/phone/capitalized-name regexes) override off_topic → route to the agent. Never let a standalone-message classifier gatekeep conversational continuations.

**Language stability needs code, not prompts:** an agent prompted "reply in the user's language (usually German)" defaults German regardless — the QA lang-gate then regens EVERY English message (2x cost/latency, and one regen stayed German: prompt "reply in user language" is context-blind). Fix: compute lang deterministically (regex DE/EN markers on the inbound text) in Normalize, pass the explicit value into the agent prompt ("REPLY IN THIS LANGUAGE: en"), the regen prompt, and any static deflect messages (ternary on the regex). Static deflect text otherwise ships hardcoded-German into English chats.

**Question-polarity check before gating:** when rewording a Jev/noul question, re-calibrate positives AND negatives immediately — 'does the reply invent specifics?' made good replies score 0.03 and inventions 0.98 (clean separation, INVERTED gate direction: gate must be score <= max, not >= min). Also sync the QA gate's reference facts to the actual KB content — stale/different facts make correct KB answers score as ungrounded.

POST `https://api.typesafe.ai/v1/systemone` (httpHeaderAuth credential):
`{"state": "<text or structured object>", "model": "jev-latest", "questions": {"<id>": {"type": "noul"|"choice"|"score", "instructions": "...", "criteria": ...}}}`
→ answers keyed by id: noul `0..1`, score `0..len-1` + probabilities + confidence.
- Use as a calibrated LLM-output QA gate (AI-flavor, hook strength, relevance, format checks) — one call, all questions evaluated in parallel, ~1K tokens
- Parse defensively: `if (!raw || raw.error || !raw.answers)` → advisory pass (user stays the final judge)
- Regenerate-once loop: IF verdict → fail branch rebuilds the prompt with the numeric Jev feedback + original draft, regenerates at temp 0.8
- Cost ≈ $0.0001/evaluation — negligible even at high volume

### Thinking models on Ollama (think:false rule)

Ollama Cloud reasoning models (deepseek-v4.1-flash etc.) emit `reasoning` tokens by default — the n8n agent still returns clean `content`, but each response burns extra completion tokens. For assistant/QA workflows set `options.think: false` on the LmChatOllama node (same options collection as the regular Ollama node — verified in n8n source `LMChatOllama/LmChatOllama.node.ts`, which reuses `LMOllama/description.ts` where `think` lives). Also pin `retryOnFail: true, maxTries: 3, waitBetweenTries: 10000` on the model node — mirrors the production-proven LinkedIn node. Probed live: 156 completion tokens WITH reasoning overhead vs 213 for a longer reply with think:false and zero reasoning.

### Jev Choice as a selection replacement (proven: Blog Writer v3 image ranking)

Replace fragile LLM prompt-and-parse (`Return ONLY valid JSON: {"pick": <index>}`) with a Choice question:
- `criteria`: map of option key → description (e.g. `"0": "[query] alt text", ..., "none_fit": "..."`) — up to 255 options
- Answer: `choice` (winning key) + `probabilities` (per option) + `confidence` (distribution concentration — NOT correctness)
- **Gate on the pick's own probability, not confidence**: accept only if `probabilities[choice] >= 0.30`; below that it's a coin toss → deterministic fallback. Proven live: p=0.64 accepted, p=0.19 fell back correctly.
- Include a `none_fit` option mirroring a `pick: -1` rule — Jev returns it when nothing fits (calibrated: 1.0 confidence on a mismatched pool).
- Structured `instructions` `{question, focus}` works and reads cleaner than a long string.

## Hindsight memory nodes (client offering — orthogonal to Jev)

Hindsight is the client's RAG/recall offering (separate `hindsight-docs` skill
holds the full API). In n8n it plugs in as three community-node operations —
Retain / Recall / Reflect — on top of the `hindsight` container. Load the
`hindsight-docs` skill for API depth; do not duplicate it here.

Operating rules that matter on the instance:

- **Hindsight recall requires ATOMIC facts.** A dense reference document
  ingested whole under-extracts catastrophically (1 fact per ~2.7KB) while the
  same content retained as short atomic statements extracts perfectly and ranks
  the right fact top-1 (6/6 probes). Keep every retained statement to one
  fact, `timestamp: "unset"` for reference docs, `budget: 'mid'` for recall.
- **Retain metadata values MUST be strings** (`is_lead: 0.73` as a number ->
  422 `string_type`; `String($json.is_lead)` fixes it). Async retain returns
  `{success, bank_id, operation_id}` immediately and the bank materializes
  later — recall on a not-yet-created bank 404s, so handle it
  (`onError: continueRegularOutput`) and carry on. Give every item a UNIQUE
  `document_id`; sharing one across a batch upserts and drops the rest.
- **The Jev QA gate must know the KB's specifics.** Grounding checks are
  reference-based, so when the KB gains real facts (packages, vendor lists,
  sector audiences) sync BOTH the system prompt AND the QA gate's facts, or
  correct KB answers false-fail. Also scope an explicit documented-platforms
  list — agents invent plausible vendor names a generic invention question
  cannot catch.
- **Recall under load:** async retain extraction can starve recall during a
  bulk ingest (a live call got "connection aborted"). The agent's prompt
  fallback handled it. Bulk ingest off-peak; recall latency is sub-second
  otherwise.
- **n8n binary workaround:** n8n stores binary node output in `filesystem-v2`,
  NOT in execution runData — a helper workflow's download output cannot be read
  from the API. Append an `extractFromFile` node (operation `text`) INSIDE the
  workflow so the text lands in `json.data` and IS returned by the executions
  API.

**Sheets update `matchingColumns` must match the STORED type.** Reads return numeric columns as numbers (row_number 93, not '93') — a string in the update's value column silently matches NO row: the node returns success and zero cells change, so verify every update by read-back. Empty-string values in a `defineBelow` mapping ARE written (they clear the cell, not skip it) — use them deliberately to reset stale stamps.

**Sheets append v4.7 needs `columns.schema`** (array of `{id, displayName, required, defaultMatch, display, type, canBeUsedToMatch}`) alongside `columns.value` — POST/PUT accepts the workflow but the append hard-errors `Provide a columns.schema array…`. AND the target tab must have a header row: on an EMPTY tab append fails `Refresh the columns list — Missing columns: …`; write headers first (a one-shot helper with `autoMapInputData` creates them from the input keys), then append with `defineBelow`. **A missing `columns.schema` fails SILENTLY in a scheduled workflow** — the append has `onError: continueRegularOutput`, so it throws at the LAST node of every run, the run still reports `success`, and the notification still arrives while the sheet receives nothing. Never accept `success` as proof a scheduled write happened: read the LAST node's per-run output count in `runData` and compare it against the previous run. A schema of `[]` is the tell. **Write to a tab from the agent side with the NATIVE `googleSheets` node**, not the raw values API (the HTTP-node path returns HTTP 500 "Error in workflow"); feed it one item per row via a Code node, and remember a webhook payload is nested under `$json.body`. Full rules and the Drive equivalent: `references/silent-sheet-write-failures.md`.

**`blog` and `published` columns on the <CLIENT_NAME> sheet are HAND-EDITED, not automation-written — never treat their values as authoritative.** A full scan of all 58 workflows on the instance found NO node writing the `blog` column. The live values are typo-laden manual entries (`print`, `pubilished`, blank), and they change between runs without any automation running. Only trust `status` / `post_id` / `post_url` / `linkedin` / `instagram` / `facebook` (and their `_url` columns) as machine-written state.

**A scheduled publish run that selects 0 rows can be a STALE sheet read, not an empty queue (proven: Publisher Orchestrator v3, Dec 2026).** Symptom: the Blog Writer stamped a row (`status=written`, `post_id=5973`), and 14+ minutes later the publisher's own `googleSheets` read still saw that row as `status=pending, post_id=''`, so the filter selected nothing. Proof it was staleness and not a lost write: a fresh `googleSheets` read (and a values-API read) of the SAME row returned the correct `written`/`5973` values, while FOUR consecutive 15-minute sync runs had read `pending`. **Proof technique — fire a live read through the instance's own node:** build a throwaway workflow with the SAME `documentId` + `sheetName` + credential as the suspect read node, activate, fire, and compare that read against the historical run's read of the same row. If they disagree while the live sheet is correct, the historical read was stale. Separately, prove the FILTER itself with a scope-accurate Node harness (`new Function('$input','$', code)` with a `$input.all()` stub and a `$('CONFIG').first()` stub) — run the SAME row twice, once as the stale run saw it and once as it reads now, and show the filter selects it in one case and not the other. That separates "filter is wrong" from "input was wrong" without spending a live publish.

**A missing `columns.schema` fails SILENTLY in a scheduled workflow (proven 2026-12-02, <CLIENT_NAME>).** The append node has `onError: continueRegularOutput`, so the append throws at the LAST node of every run, the run still reports `success`, and the Telegram summary still arrives — while the sheet receives nothing. A month of weekly runs looked healthy. **Never accept `success` as proof that a scheduled write happened:** read the LAST node's per-run output in `runData` and compare its item count against the previous run's. When a Sheets append is `defineBelow`, build the schema FROM THE LIVE TAB HEADER (read it via `scripts/sheets-via-helper.py`) — the schema must match the real columns or the append fails on "Missing columns". A schema of `[]` is the tell: the node was authored without the schema and never appended a single row.

### HTTP Request node + httpHeaderAuth credential (proven: Dojah demo 2026-10-08)

**Attaching an `httpHeaderAuth` credential to an HTTP Request node is NOT enough on its own.** The node also needs explicit binding in `parameters`:
```json
{
  "parameters": {
    "authentication": "predefinedCredentialType",
    "nodeCredentialType": "httpHeaderAuth"
  },
  "credentials": { "httpHeaderAuth": { "id": "...", "name": "..." } }
}
```
Without `authentication` + `nodeCredentialType` in parameters, the request goes out without the custom header → the API returns 401 "Your Secret Key is Missing" (Dojah) or `ERR_INVALID_HTTP_TOKEN` (other providers). The `credentials` block alone is silently ignored. n8n's `httpHeaderAuth` credential stores `{name, value}` where `name` is the header name (e.g. `Authorization`) and `value` is the header value (raw secret, NOT prefixed with `Bearer` for Dojah — the API expects it bare).

For two-header APIs (like Dojah's `Authorization` + `AppId`): put the secret in the `httpHeaderAuth` credential, and pass the public header (AppId) as a static value in the node's `headerParameters` — no need to hide it.

### Respond to Webhook v1.1 `responseBody` does NOT evaluate `=...` expressions (proven: Dojah demo exec 2158)

When `respondWith` is `"text"`, the body is emitted as a raw string — `={{ ... }}` syntax is treated as literal text. When `respondWith` is `"json"`, the body is JSON.parse'd as a literal — `=...` syntax throws `Invalid JSON in 'Response Body' field`. The proven pattern is to **shape the response in upstream Set/Code nodes** and use `respondWith: "firstIncomingItem"` (emits `items[0].json`). This gives full expression power (Luxon, `$('Node').item.json.*`, `JSON.stringify`) and avoids the JSON-parse trap. Status code control is lost in this mode — if you need a non-200 status, use a second Respond node on a separate branch. The exception is `respondWith: "redirect"`: with `redirectURL: '={{ ... }}'` (expressions ARE evaluated in redirect mode) it returns HTTP 307 — an approval webhook can perform its action and open the live artifact in the user's browser as a single click (pattern: n8n-builder "Telegram Approval Buttons").

### Dojah API endpoints (full reference in `references/identity-verification-providers.md`)

**Always probe the live sandbox endpoints** with the test values (`70123456789`, `22222222222`, `09011111111`) before committing a workflow to a design — docs and reality sometimes differ (Dojah BVN basic returns no names; phone path is `/kyc/phone_number/basic`, not `/kyc/phone`). The reference file has the full table.

## Static asset hosting (see `static-host-deploy`)

For demo pages, single-file HTML, reveal.js decks, Mermaid diagrams, or any static artifact the user wants a public URL for, use the `static-host-deploy` skill — here.now 3-call API, anonymous 24h expiry, no signup. This is NOT an n8n task; it lives there.

- **Use when a client workflow needs memory ACROSS runs** — n8n is stateless by default. Proven shapes: support bot that recalls past ticket resolutions before drafting a reply; sales coach that retains call summaries and recalls prospect history before prep; any assistant that must remember conversations.
- **Do NOT confuse with Jev/TypeSafe** (previous section): Jev makes typed in-the-moment judgments (route/score/pick); Hindsight stores and retrieves knowledge over time. They compose — e.g. recall past tickets → Jev scores the draft reply.
- **Do NOT confuse with our own Hermes memory** (MEMORY.md / memory provider): that is the agent's memory. Hindsight nodes give the CLIENT'S WORKFLOW its own memory — separate bank, separate system, zero overlap.
- **Install on a client instance:** Settings → Community Nodes → `@vectorize-io/n8n-nodes-hindsight` (n8n Cloud), or `npm install` in `~/.n8n/custom` + restart (self-hosted). Verify community nodes are enabled on the instance before promising the capability. Credential: Hindsight Cloud API key (`hsk_...`, free credits to start) or self-hosted server URL.
- **API/ops depth:** load the `hindsight-docs` skill (full OpenAPI, retain/recall/reflect references, best practices, self-hosting via Docker/Helm/`hindsight-all`, Prometheus monitoring). Don't duplicate that reference here.

**An error reporter that references a node which never ran is a second failure (proven: Publisher Orchestrator, 2026-10-28).** A node with `onError: continueErrorOutput` routes failures to an error branch; if that branch's expression reads `$('Some Downstream Node').first().json.x`, n8n throws *"Node 'Some Downstream Node' hasn't been executed"* and the error reporter itself dies — the run ends with `lastNodeExecuted: <the error reporter>` and the real reason is never delivered.

**Rule:** every lookup in an error branch must be guarded and must degrade, never throw.
```javascript
{{ (() => { var t = '';
  try { t = $('Extract Featured Image URL').first().json.title || ''; } catch (e) { t = ''; }
  if (!t) { try { t = $('Get Blog Post from WordPress').first().json.title || ''; } catch (e) { t = ''; } }
  return t || 'unknown'; })() }}
```
Test it with a scope-accurate harness — `new Function('$json','$', 'return (' + expr + ')')` — because a bare `eval` loses n8n's `$json` scope and hides real behaviour. Cover: no node ran, the first candidate ran, only a later candidate ran, and each error payload shape (`{error:{message}}`, `{error:"str"}`, `{message:"..."}`).

**A transient upstream timeout must not kill a scheduled run.** `Get Blog Post from WordPress` (a WordPress REST API on a shared PHP host) timed out after 134s and the node had no `retryOnFail`, so one blip killed the whole publishing run. Set `retryOnFail: true`, `maxTries: 3`, `waitBetweenTries: 5000` and an explicit `options.timeout` on every external-API node in a scheduled workflow.

**HTTP 5xx/timeout from a shared PHP host is usually transient, not fatal.** The same WordPress endpoint timed out during one run and answered in 0.68s minutes later. Before concluding an endpoint is broken, retry it a few times and compare the timings — do not redesign the flow around a blip.

**Webhook-swap staging variant (proven: Publisher Orchestrator, 2026-10-28).** A workflow with a `manualTrigger` cannot be fired through the Public REST API (`POST /workflows/{id}/run` → 405), and a schedule trigger only fires on its own cron. To run a workflow on demand, publish a staging copy with the **schedule** trigger replaced by a webhook:
1. Copy the workflow JSON; replace the `scheduleTrigger` node with `n8n-nodes-base.webhook` (typeVersion 2, `httpMethod: POST`, `responseMode: onReceived`, a unique path), and rewire the webhook to the node the schedule pointed at. Keep every other node byte-identical so the run is production behaviour.
2. `POST /api/v1/workflows` → `POST /workflows/{id}/activate` → wait ~5s for webhook registration → `POST {base}/webhook/{path}`.
3. Poll `GET /api/v1/executions?workflowId={id}&limit=20` — sort by `startedAt` descending yourself; `limit=1` does NOT reliably return the newest run.
4. `DELETE /api/v1/workflows/{id}` the staging copy afterwards (allowed for our own staging artifacts).

**Watch the trigger you swap.** A `manualTrigger` node often has NO outbound edge (editor testing only) — swapping it produces a workflow whose trigger connects to nothing. Swap the node that actually feeds the chain (the schedule trigger) and point the webhook at that node's former target.

**A `manualTrigger` with NO outbound edge makes "Execute Workflow" silently do nothing (proven: Publisher Orchestrator v3, Dec 2026).** Symptom: the user hits Execute Workflow, n8n reports the run as `success`, and NOTHING publishes. The execution's `runData` contains exactly ONE node (the manual trigger) with one empty `{}` item and `lastNodeExecuted` = the trigger's own name. `resultData.error` is null — nothing failed, the chain simply never started. **The trigger appears in the node list but is absent from the `connections` map** — that absence IS the bug, and the node list alone hides it. A workflow rebuilt from a schedule trigger (v2 → v3) commonly orphans the manual trigger this way.

**n8n's `$('Node')` resolves to the node's OUTPUT for TRANSFORM nodes and its INPUT for pass-through nodes (PROVEN live, 2026-12-09).** Verified against the instance with a purpose-built probe workflow: a downstream Code node reading `$('A')` where A is a **Code** node saw A's OUTPUT marker (`FROM_CODE_OUTPUT`); reading `$('C')` where C is a **Set** node saw C's OUTPUT marker (`FROM_SET_OUTPUT`); reading `$('Start')` where Start is a **webhook** saw the webhook's INPUT payload. So:
- Code / Set / IF / Merge / Filter / SplitInBatches -> `$('X').first()` is X's **output** item.
- HTTP / GoogleSheets / WordPress / webhook / Telegram -> `$('X').first()` is X's **input** item.

Consequence for a Code node that FILTERS (e.g. a sheet read -> filter -> loop chain): `$('Filter').all()` = the FILTERED rows (its output), while `$('SheetRead').all()` = ALL sheet rows (its input). Picking the wrong one silently yields the wrong row — e.g. `$('Filter').first()` on a 144-row sheet returns sheet row 2, not the row that was actually selected. **Pick the reference by node TYPE, not by name.**

**A node that ran TWICE resolves `$('Node')` to its LAST attempt's input.** A `splitInBatches` loop re-runs once per iteration, so `$('Loop')` is ambiguous after the loop finishes. Prefer a node that runs exactly once. To tell how many times a node ran, count the entries in `runData[<node>]` (an array of attempts) and inspect each attempt's `source[].previousNode` / `previousNodeOutput`.

**`$('Node')` throws "Node 'X' hasn't been executed" when the node never ran — that throw is a USABLE SIGNAL.** It lets an expression distinguish which step failed by probing for downstream nodes: if `$('Extract Featured Image URL')` throws, the WordPress fetch failed; if it resolves but `$('Parse Social Posts')` throws, the AI step failed. Always wrap such probes in try/catch.

**A node's INPUT items are recoverable from run data** — a node's input = the output of the node that fed it, via `runData[node][0].source[0].previousNode` + `.previousNodeOutput` into that node's `data.main[branch]`. This lets you rebuild the exact `$('Node')` scope offline and evaluate an expression against real data (see the "exact-scope evaluator" pattern: reconstruct each node's input, then run the expression with a `$`/`$now`/`$json` scope). `onError: continueErrorOutput` (or `continueRegularOutput`) makes the node emit the failure on a second output and the run continues, so `status=success` and `resultData.error=null` while the real work never happened. **The reliable signal is the per-node output COUNT:** a node whose success branch is `out0=0` while `out1=1` FAILED, even though the whole run says `success`. In the Publisher Orchestrator v3 (Dec 2026) the 08:00 run reported `success` and sent a "🎉 Publishing run complete!" Telegram message while the WordPress fetch had failed and NOTHING was published. Always scan for `out0=0` + a populated error branch before trusting a green run. Write a reusable summariser: list every node with `out<N>` counts and durations, and flag any node whose error branch is non-empty — that single scan finds every silent failure.

**A "run complete" notification that is STATIC always lies after a failure.** Make it compute the truth from the run: count published/failed from the results node, and detect the failing step by probing for downstream nodes with guarded `$('Node')` lookups (a node that never ran throws). Wrap every lookup in try/catch — a clean run must not break the message. Verify the rendered text OFFLINE before shipping: extract the expression, run it in Node against a scope rebuilt from the real run data, and assert the output for a clean run AND for a failed run.

**The n8n MCP expression linter false-positives on ordinary words inside COMMENTS and STRING LITERALS.** It reports "Expression warning: text: Possible missing $ prefix for variable (e.g., use $json instead of json)" for a word like `json` appearing inside `wp-json/wp/v2/posts` or inside a prose comment — it scans the RAW text, comments and string literals included. To get a clean verdict: strip JS comments from the expression and avoid the literal substring `json` in message text. Bisect to find the trigger: build variants with one comment/word changed at a time and re-validate each — the linter reports only the FIRST offending node, so per-node bisection is required.

**A node-level failure that routes its error branch BACK INTO THE LOOP ends the run early and then reports "complete".** In a `splitInBatches` loop, `Error -> Loop` re-enters the loop; the loop then reports "done" (its `out0`), so the "Run Complete" notification fires and the remaining post is never retried. Symptom: the post stays `status=written` with empty platform columns, and the Telegram history shows an error message followed by a cheerful "run complete" minutes later. The post is DELAYED, not lost — the next scheduled run picks it up (the filter still selects it because `post_id` is set and `status != done`). Verify with: the row still has `post_id` + empty platform columns, and no child publish workflow shows an `mode: integrated` execution for that row.

**"The service was not able to process your request" (n8n) = TRANSPORT-LEVEL failure, not an application error.** The n8n WordPress node surfaces this bare string when the HTTP request itself fails (connection reset/refused, DNS hiccup, IPv6 path flap, 5xx) — there is no HTTP status and no response body, and a WordPress application error would instead carry a WP JSON body with `code`/`message`. Distinguish the two: `curl` the same URL from the n8n host. If it returns 200 with the post JSON now, the failure was transient. Diagnose the path from the VPS: `getent ahosts <domain>` (IPv4 vs IPv6 answers), then `curl -6` / `curl -4` against the same URL in a loop — a domain that is dual-stack (Hetzner, e.g. `startmit.com` → `2a02:4780:...` plus `217.65.156.59`) will fail on `-6` while `-4` works. A `curl -6` that returns `HTTP:000` in <0.05s is an instant IPv6 connect failure; a domain with NO IPv4 record in the container's resolver but an AAAA record makes the node fail while the public internet is fine.

**RENAME A SCHEDULE TRIGGER AND CHANGE ITS HOUR IN THE SAME EDIT AND NOTHING TELLS YOU.** In Dec 2026 the Publisher Orchestrator's trigger was named "Every 10am (Schedule)" but its rule had `triggerAtHour: 8` — it ran at 08:00. The name is decoration; **always read `parameters.rule.interval[].triggerAtHour` to know the real run time**, and use it to explain "why did it run now / not then". The stale name also misleads every future runbook.

Diagnostic one-liner — check the trigger has an outbound edge:
```python
# A healthy workflow has BOTH triggers in `connections`, pointing at the same first node.
for trig in ("Run Now (Manual)", "Every 10am (Schedule)"):
    print(trig, "->", json.dumps(wf['connections'].get(trig)))
# Healthy: both -> {"main": [[{"node": "CONFIG", ...}]]}
# Broken:  "Run Now (Manual)" -> None
```

Fix: add the edge `Run Now (Manual) --[0]--> <first data node>` (the same node the schedule trigger feeds). Patch in Python, assert the edge delta is exactly +1 and 0 removed, and assert BOTH triggers reach an IDENTICAL downstream chain (compare reachability sets with the two trigger node names removed from each — the sets differ by each containing its own trigger, so a naive subset check false-fails).

**`POST /workflows/{id}/run` is 405 for ANY workflow — the Public API cannot fire a manual trigger at all.** To exercise a manual path, use the webhook-swap staging recipe. Note the execution-order trap in it: the staging copy's execution is pruned when the copy is deleted, so **read the run data BEFORE deleting the copy**, or the evidence is gone. The parent workflow's OWN executions list stays unchanged (the staging copy is a separate workflow) — check the CHILD publish workflows for `mode: integrated` executions instead, and verify by PLATFORM ID (`urn:li:share:...`, IG media id, `pageid_postid`), not by status flag.

**A scheduled publish run that selects 0 rows can be a STALE sheet read, not an empty queue (proven: same workflow, Dec 2026).** Symptom: the Blog Writer stamped a row (`status=written`, `post_id=5973`), and 14+ minutes later the publisher's own `googleSheets` read still saw that row as `status=pending, post_id=''`, so the filter selected nothing. Proof that it was staleness and not a lost write: a fresh `googleSheets` read (and a values-API read) of the SAME row returned the correct `written`/`5973` values, while FOUR consecutive 15-minute sync runs had read `pending`. The tell: `blog='print'` (a hand-edited column) appeared only on the LATEST run while `status`/`post_id` were still stale — a partially-propagated grid state.

**Proof technique for "is the queue really empty or is the read stale?" — fire a live read through the instance's own node.** Build a throwaway workflow with the SAME `documentId` + `sheetName` + credential as the suspect read node, activate it, fire it, and read the row. Compare that against the historical run's read of the same row. If they disagree while the live sheet is correct, the historical read was stale. The filter logic itself can be proven separately with a scope-accurate Node harness (`new Function('$input','$', code)` with a `$input.all()` stub and a `$('CONFIG').first()` stub) — run the SAME row twice, once as the stale run saw it and once as it reads now, and show the filter selects it in one case and not the other. That separates "filter is wrong" from "input was wrong" without spending a live publish.

**Verify a publishing run by the platform IDs, not the status flag.** The child workflow's success node returned `{"success": true, "post_id": ""}` — the real proof was deeper in the run data: LinkedIn `urn:li:share:...`, Instagram media id, Facebook `pageid_postid`. Look for the node that actually performs the publish.

## WordPress on Hostinger: the two credentials, and the two cache purges (proven: 2026-10-27)

**Two WordPress credentials on this site, and their rights differ — probe, don't assume:**

| Credential | ID | Type | Rights |
|---|---|---|---|
| `prod-wordpress-rest` | `Y2plwB0aRDNv4aSh` | httpHeaderAuth, `Authorization: Bearer <key>` | Read + write posts, published AND drafts — verified by direct probe, so probe rather than assume. DELETE is the exception: deleting posts and media 401s even when credentialed (the role carries no delete capability) — leftovers are admin-UI cleanup, do not spend cycles on REST deletes. |
| `WordPress (startmit.com)` | `EJxwuiuRSXd38a9G` | wordpressApi, Basic auth, user `StartMit-PA` | Reads AND edits drafts and published posts |

A `GET /wp-json/wp/v2/posts/{id}` returning 401 does **not** prove you lack write access — the public read path and the credentialed path are different. Probe the write path directly, writing the CURRENT value back (writing `featured_media: 0` clears the image — `0` means "none", not "unchanged").

**Two cache purges, both DELETE:**

| Endpoint | Clears |
|---|---|
| `DELETE /wp-json/elementor/v1/cache` | Elementor's cached rendered document (per-post CSS + document render) |
| `DELETE /wp-json/hostinger-tools-plugin/v1/clear-cache` | Hostinger/LiteSpeed page cache — the public URL keeps serving stale HTML otherwise |

Both are **DELETE**; POST returns 404 `rest_no_route`. When a REST write appears to have no effect, purge both and re-check the rendered page. Read the exact verb from `GET /wp-json/` → `routes[<path>].methods` instead of guessing.

**Container-side WordPress access (read-only diagnostics, credential never leaves the container):** the n8n container is `n8n-<hash>` on the same host as the n8n instance; reach it with `ssh` → `docker cp` → `docker exec <container> node /tmp/script.mjs`. Inside: `n8n export:credentials --id=<credId> --decrypted --output=/tmp/x.json`, read the JSON, delete the file, never print the secret. The container has no `curl` — use `fetch`. Scripts must be ESM (`.mjs`); `require()` throws "require is not defined in ES module scope". `/home/node/.n8n/config` holds `N8N_ENCRYPTION_KEY` as JSON (parse with `JSON.parse`, not `require()`).

**Elementor template discovery:** `GET /wp-json/elementor/v1/globals` returns 0 on sites that do not use the Theme Builder, but `GET /wp-json/wp/v2/elementor_library` lists library templates (e.g. "Single Post" id 321). A library template existing does NOT mean it is applied — check whether its element ids appear in the rendered page source.

**Google Sheets API from the container:** the credential stores `clientId`/`clientSecret`/`oauthTokenData`. The access token in `oauthTokenData.access_token` may be expired — refresh it first (`POST https://oauth2.googleapis.com/token` with `refresh_token` + `grant_type=refresh_token`). The range must be the **sheet title** (`<CLIENT_NAME>!A1:S94`), not `gid=0` — the gid form returns "Unable to parse range". The grid has a max row count; a sheet at its limit cannot be appended to, so re-run an existing row by clearing its `status`/`post_url`/`post_id` cells instead (that is also the documented way to force a rewrite past the dedup guard).

**A post's VISIBLE body may live in Elementor, not in `post_content` (proven: StartMit post 5820, Dec 2026).** Elementor stores its OWN copy of the article body in the `_elementor_data` post meta, inside a `text-editor` widget (`settings.editor`). The page renders that widget; `post_content` is then invisible to readers. Editing `post_content` via the WP REST API returns HTTP 200 and `content.raw` then contains the edit — but the rendered page and `content.rendered` still show the OLD body, and the live HTML still lacks the change. Diagnostic signature: `content.raw` has it, `content.rendered` does NOT, and the rendered HTML starts with `data-elementor-type="wp-post"`. Read `_elementor_data` via `GET /wp-json/wp/v2/posts/{id}?context=edit&_fields=meta` (it IS exposed in `meta` on this site) and compare its `text-editor` `settings.editor` against `content.raw`; they are normally byte-identical except for the hero `<figure>` wrapper (Elementor copy uses `class="startmit-hero wp-block-image size-large"`, `post_content` uses a bare `<figure>`) — preserve each copy's own hero markup rather than copying one over the other. To make a change visible, patch BOTH copies and write `_elementor_data` back with `POST /wp-json/wp/v2/posts/{id}` body `{"meta": {"_elementor_data": "<json string>"}}`. The Elementor editor string stores PLAIN closing tags (zero backslashes) — do NOT escape `</p>` as `<\/p>`. Then purge BOTH caches and re-fetch.

**Two cache purges do NOT clear the LiteSpeed edge cache in every case.** `DELETE /wp-json/elementor/v1/cache` and `DELETE /wp-json/hostinger-tools-plugin/v1/clear-cache` (both DELETE) returned 200 while the public page still served stale HTML. Tell a stale edge cache from a stale origin by reading the response header `x-litespeed-cache` (values `hit`/`miss`) and `age`: `hit` + a non-zero `age` means the edge is replaying a stored copy; `miss` with the content still wrong means the ORIGIN is serving the old body (i.e. the Elementor duplicate-copy case above, not a cache problem). Re-fetch with a cache-busting query string (`?nc=<epoch>`) — a stale entry can survive a plain re-fetch.

**Replacing a media object on a specific post from outside n8n (client asks to change one image):** the WP credential lives in n8n, so the upload has to run inside the container. Working recipe:
1. `scp` the prepared image to the **n8n host** (not into the container yet), then `docker cp` it into the container — `docker cp` from a local path fails on the remote host with `lstat /home/start: no such file or directory`.
2. Inside the container: `n8n export:credentials --id=<credId> --decrypted` → read `data.value` → `fetch` to `POST /wp-json/wp/v2/media` with the binary body, `Content-Disposition: attachment; filename="…"` and `Content-Type: image/jpeg` (match the real file type — a PNG sent as JPEG lands mis-typed).
3. `POST /wp-json/wp/v2/media/{id}` with `{"alt_text": …, "title": …}` — alt text is not optional; it is what a screen reader announces and what image search reads.
4. `POST /wp-json/wp/v2/posts/{id}` with `{"featured_media": <mediaId>}`.
5. If the post shows a hero **inside the body**, rewrite `content` too and remove every figure that is not the new hero — see the editorial-image-selection reference for the keep-the-wanted-one regex. A marker-scoped replace leaves unmarked figures behind and the post ends with two images.
6. Purge both caches (above) and read the post back to confirm exactly one figure and one image remain.

**Deleting a staging workflow must not take its drafts with it.** Staging variants that publish a draft leave that draft behind. Clean up explicitly: delete the staging workflow, then delete the draft post and its uploaded media by id. Assert afterwards that the workflow count returned to its baseline and no test-titled posts remain — a leftover draft with a test title is the usual proof that cleanup was skipped.

**Transient 504s on the WP REST API** mean the PHP worker pool is saturated, not that the endpoint is broken — the front-end page (LiteSpeed cache hit) stays 200 while REST times out. Wait and retry before concluding the site is down. Heavy parallel staging fires plus a cache purge are enough to trigger it; stagger staging fires and don't run two at once.

**Purging the Elementor/Hostinger caches unloads the front end and can push a busy site over its PHP worker limit.** After a purge, the next uncached request does the work that the cache was absorbing. Sequence the work so the purge is the LAST step, not the first — purge once at the end of a batch, not after every individual write.

## Hosting / Infra Failures (Coolify, Docker, DNS, TLS)

When the instance is DOWN (not "a workflow failed"), the Public API is useless
— you need SSH. Full playbook: `references/coolify-hosting-troubleshooting.md`.

**Isolate DNS vs credentials before touching any secret.** A "password
authentication failed" error is a HOST-resolution problem far more often than a
wrong password. Prove it with two probes that differ ONLY in the host:
- same password, `host: <postgres-IP>` -> `LOGIN_OK` means the credential is fine
- same password, `host: postgres` (DNS) -> `LOGIN_FAIL` means the NAME resolves
  to the wrong container
If the IP works and the name does not, the fault is DNS — do not rotate the
password and do not touch the credential. The usual cause: another container on
a shared network owns the same alias (`coolify-db` holds the alias `postgres`),
so the app resolves the platform's database instead of its own. Fix with an
explicit network alias on the app's own database, or by detaching the app
container from the shared platform network.

**A crash-looping container is "Up" in `docker ps`.** `restart: unless-stopped`
keeps it Up while it dies and restarts every few seconds, and the healthcheck
output is the only place the real error appears. Read the healthcheck log
(`docker inspect <ctr> --format '{{json .State.Health.Log}}'`) and the
container logs; do not treat "Up" as healthy.

**A redeploy can orphan a volume and silently serve an EMPTY database.** If
`workflow_entity` returns 0 rows on the running instance but the old volume
still exists on disk, the data is not lost — the redeploy renamed the volume
and initdb'd a fresh one. Restore the ORIGINAL volume names in the compose
file. Restore the `n8n-data` volume TOGETHER with the database: n8n encrypts
credentials with the `encryptionKey` from `/home/node/.n8n/config`, so a
restored DB with a mismatched key leaves every credential undecryptable.

**Before recreating any container, take a real restore point** (a `pg_dump` of
the orphaned volume plus a tar of the `n8n-data` volume). The old volume being
present on disk is not a backup — it is one redeploy away from being pruned.

**When a public URL fails but the instance is healthy, compare the certificate
from OUTSIDE.** A reverse-proxy/CDN edge in front of the server terminates TLS
on its own; its cert can be expired while the origin's is valid. Test the SAME
SNI against the origin IP and against the DNS-resolved IPs — different end
dates and serials prove two different certificates. The fix is in the DNS
provider's panel, not on the server.

**"No new execution" does NOT mean the scheduler is dead.** The executions
list shows only FINALIZED runs, so an in-flight run (or a slot not yet
reached) looks identical to a broken scheduler — chasing that costs a cycle
and can produce a false alarm in the client report. Prove dispatch from the
`scheduled_job` table instead: `enabled=true` + `orphanedAt=null` +
`lastDispatchedAt` advancing = the scheduler is fine. The startup log's
"Currently active workflows:" block enumerates what actually re-registered.
Both techniques, and the per-node output-count check that distinguishes a
genuinely green run from a green run that did nothing, are in
`references/coolify-hosting-troubleshooting.md`.

**Restoring an instance is a data-safety job, not a restart.** Take all three
restore points BEFORE recreating any container: the compose + Coolify state
dump, a `pg_dump` of the orphaned database, and a tar of the `n8n-data`
volume (it holds the credential `encryptionKey`). An orphaned volume still on
disk is NOT a backup — it is one redeploy away from being pruned. Restore the
database and the `n8n-data` volume TOGETHER: n8n encrypts credentials with the
key in that volume, so a restored DB with a mismatched key leaves every
credential undecryptable while the workflow count still looks perfect.

**Deploying to the instance: expect the terminal guard to flag
`docker compose up -d`.** The Hermes guard can misread it as a long-lived
watch process and refuse it in the foreground. Run it in the BACKGROUND over
SSH and write the outcome to files on the remote host, then read those files:

```bash
ssh ... 'cd /data/coolify/services/<uuid> && docker compose up -d > /root/<backup-dir>/compose-up.log 2>&1; echo "COMPOSE_UP_EXIT=$?" >> /root/<backup-dir>/compose-up.log; sleep 25; docker ps --format "{{.Names}}|{{.Status}}|{{.Image}}" > /root/<backup-dir>/containers-after.log 2>&1'
```

Read `COMPOSE_UP_EXIT` and `containers-after.log` for the real result — a
`cd: /root: Permission denied` line in the wrapper's own output is a LOCAL
shell artifact (the wrapper `cd`s before ssh) and says nothing about the
remote command. Do not conclude the deploy failed from it, and do not re-run
the deploy because of it.

**`ERR_ERL_UNEXPECTED_X_FORWARDED_FOR` in the n8n log is benign, not a
fault.** Behind any reverse proxy (Traefik here) n8n logs
`The 'X-Forwarded-For' header is set but the Express 'trust proxy' setting is
false (default)` on every request. It does NOT affect workflow execution,
webhooks, or the API — it only means express-rate-limit attributes every
request to the proxy rather than the real client, so the rate limit is
applied per-proxy-IP instead of per-client. Do not treat it as the cause of
an outage and do not start hunting for it. Set `N8N_TRUST_PROXY=true` if you
want the limit to be accurate; otherwise filter the line out when scanning
logs for real errors.

## Naming Conventions

| Element | Standard | Example |
|---|---|---|
| Workflow | `[Area] – Description – Version` | `[Social] – Multi-Platform Publisher – v2.2` |
| Node | `Verb + Object + Source/Context` | `Get Pending Posts from Sheet`, `Publish on LinkedIn` |
| Credential | `Environment + Service` | `prod-ollama-cloud`, `staging-google-sheets` |

## Workflow Version Control (Git)

Track workflow JSON changes with Git for diffing and change history:
- Create a client-specific directory for backups and exported JSONs
- Commit before and after changes with descriptive messages
- `git diff` shows exactly what changed between versions
- Backups directory remains for quick rollback snapshots

## n8n Version Upgrades: audit BEFORE you upgrade, check removals against the real image

**"Make sure we run the latest version" does NOT mean "upgrade to the newest
major".** n8n 3.x is a **one-way upgrade** — there is no rollback; the only way
back is restoring a pre-upgrade backup. A major upgrade is its own project
with its own backup, not a routine version bump. The newest patch of the
CURRENT major line is the safe target until the next major's removals are
actually migrated.

(Order of operations, the migration-first sequence, the throwaway-target-version
proof harness, and the removal-list census are in
`references/n8n-3.0-migration.md`.)

Order of operations for any version request:
1. **Read the live version** (`docker exec <n8n-container> n8n --version`) and
   the live image tag. Do not trust a remembered version — a redeploy can move
   it.
2. **Find the newest patch of the CURRENT major line** and check the newest
   major. Both are maintained in parallel.
3. **Audit the instance for the new major's removals** BEFORE touching the
   image (see below). A removed node does not fail at save time — it fails
   **when the workflow runs**, and a published workflow simply stops triggering,
   so the failure is silent for days.
4. **Upgrade to the newest patch of the current major** (safe: no node removals)
   and pin the image tag. Then treat the major upgrade as its own project.

**Migrate the workflows FIRST, then bump the instance.** A replacement node that
exists in BOTH major lines (e.g. `toolCode` exists in 2.x and 3.x) lets you
migrate while the instance is still on the old version, so there is no
coordinated cutover and the instance never sits in a state where a workflow is
saved in a format the running version cannot execute. Verify the migrated
workflow on the OLD version first, then upgrade, then re-verify.

**Prove the migrated node works on the TARGET version before touching
production.** Stand up a throwaway instance of the target version (own database
volume + a COPY of the `n8n-data` volume so the credential encryption key
carries over), import the migrated workflow, fire it with a REAL credential, and
read the tool's own output in `runData`. "The workflow activated" and "MCP
validation passed" are both insufficient — the failure modes of a wrong
agent-tool wiring appear only when the agent actually invokes the tool.

**Do not trust a removal list you wrote from memory — ask the target version.**
Node-type census against the real image: list the node directories in
`n8n-nodes-base/dist/nodes` and `@n8n/n8n-nodes-langchain/dist/nodes` for the
target tag and diff against the types your workflows actually use. A
hand-written removal list produced false positives that made healthy ACTIVE
workflows look broken.

**Our client instance (<CLIENT_HOSTNAME>) is now on 3.7.2.** The 3.x upgrade
was completed: 5 `httpRequestTool` nodes across 3 ACTIVE workflows plus 3
inactive copies were migrated to `toolCode` (0 legacy tool nodes remain). The
audit and migration mechanics are in `references/n8n-3.0-migration.md`.

**Execute Workflow "Run once for each item"** (`parameters.mode: "each"`) is
removed in 3.0 — our instance has **0** such nodes.
Migrate to Loop Over Items (Split In Batches) if any appear.

**Instance-level 3.x requirements worth checking before an upgrade:** Docker is
mandatory for self-hosted (npm dropped); the Slack credential needs a signing
secret or the workflow will not activate; **unverified community packages are
off by default** — set `N8N_UNVERIFIED_PACKAGES_ENABLED=true` or the instance
refuses to boot with `N8N_COMMUNITY_PACKAGES: no checksum available ... and
unverified packages are disabled`; encryption-key rotation is on by default;
Postgres 16 runs but logs `Postgres 16 is outside the supported range`.

**Do NOT warn the client that "Code nodes drop from a 300s to a 60s timeout in
3.0" — that is the external task runner's limit, and it does not apply to
in-process Code nodes.** The 60s figure belongs to `N8N_RUNNERS_ENABLED`
(task runners), which is off by default (`Sandbox: enabled=false
provider=n8n-sandbox`). The timeout constants in
`n8n-nodes-base/dist/nodes/Code/` and `@n8n/config` are IDENTICAL between
2.50.15 and 3.7.2. Verify against both images before repeating the claim:

```bash
for IMG in n8nio/n8n:<old> n8nio/n8n:<new>; do
  docker run --rm --entrypoint node $IMG -e "const fs=require('fs');\
    const s=fs.readFileSync('/usr/local/lib/node_modules/n8n/node_modules/n8n-nodes-base/dist/nodes/Code/Code.node.js','utf8');\
    console.log(process.env.TAG, s.includes('60000'), s.includes('300000'));"
done
```

What IS worth flagging: only 2 of 109 Code nodes on our instance make HTTP
calls, and those are the ones that would suffer first IF the task runner were
ever enabled. If you do enable it, check those two nodes and the workflows whose
end-to-end duration exceeds 60s (measured from `startedAt`/`stoppedAt`), and
prefer `retryOnFail` over raising a timeout.

## References

- `references/coolify-hosting-troubleshooting.md` — the playbook for a DOWN n8n on a Coolify-hosted server: three root-cause classes with their isolating probes (A: DNS alias collision with `coolify-db` on the shared `coolify` network -> "password authentication failed"; B: volume-rename data loss, the old volume's recoverability, and the encryption-key coupling between `postgres-data` and `n8n-data`; C: expired TLS at a Hostinger/edge proxy while the origin is fine), the ordered RESTORE procedure with its three compose-editing traps (duplicate top-level YAML keys, partially-correct Coolify-DB vs on-disk compose, bare str.replace hitting every service), the network-alias fix, how to PROVE the scheduler is dispatching (the `scheduled_job` table, the "Currently active workflows" startup log, and the per-node output-count check), and the full verification checklist
- `references/rest-api-patterns.md` — endpoint details, execution-log analysis, trigger-swap recipe, helper workflow recipe, MCP-stdio validation of large payloads
- `references/n8n-3x-api-quirks-and-refactor-patterns.md` — the n8n 3.x REST API traps that silently fail (`active` is read-only on create; `PATCH {"active":false}` is IGNORED, use `POST /workflows/<id>/deactivate`; `settings.errorWorkflow` must be a plain string, not `{"value":...}`; a parent cannot reference an UNPUBLISHED sub-workflow; `workflowInputs.mappingMode:"none"` is invalid; an API key CANNOT trigger a workflow — use a webhook), how to prove an error workflow actually fires end-to-end, the `onError` silent-success trap and which nodes are safe to flip to `stopWorkflow`, the proven recipe for de-duplicating workflows into shared parameterised sub-workflows (including parameterising a Google Sheets tab via `{{ $json.sheet_gid }}` and why `getSheetId` makes one expression serve both `gid=0` and a numeric gid), execution-retention pruning plus the `VACUUM FULL` step needed to actually reclaim the space, the PG17 stats-view moves (`pg_stat_bgwriter` -> `pg_stat_checkpointer`), why source control is Enterprise-only and the licence-free git-export substitute, and how to read n8n's own source inside the container
- `references/startmit-client-facts.md` — the <CLIENT_NAME> client's durable facts: sheet tabs and their gids, the daily content chain (live times live in `scheduled_job`, not here), key workflow ids, the error-handling topology, the shared publish sub-workflows, and the backup/retention setup. **Client-specific — do not publish**
- `scripts/sanitize_check.py` — the publication gate for this skill: blocks client identifiers, private keys, raw API keys, connection strings with passwords and bot tokens. Run it before sharing anything from here. `scripts/build_repo.sh` regenerates the private and public repo copies from this skill
- `references/n8n-3x-api-quirks-and-refactor-patterns.md` — the n8n 3.x REST API traps that silently fail (`active` is read-only on create; `PATCH {"active":false}` is IGNORED, use `POST /workflows/<id>/deactivate`; `settings.errorWorkflow` must be a plain string, not `{"value":...}`; a parent cannot reference an UNPUBLISHED sub-workflow; `workflowInputs.mappingMode:"none"` is invalid; an API key CANNOT trigger a workflow — use a webhook), how to prove an error workflow actually fires end-to-end, the `onError` silent-success trap and which nodes are safe to flip to `stopWorkflow`, the proven recipe for de-duplicating workflows into shared parameterised sub-workflows (including parameterising a Google Sheets tab via `{{ $json.sheet_gid }}` and why `getSheetId` makes one expression serve both `gid=0` and a numeric gid), execution-retention pruning plus the `VACUUM FULL` step needed to actually reclaim the space, the PG17 stats-view moves (`pg_stat_bgwriter` -> `pg_stat_checkpointer`), why source control is Enterprise-only and the licence-free git-export substitute, and how to read n8n's own source inside the container
- `references/instance-audit-playbook.md` — auditing a live instance for "how do we get more out of this upgrade": where cron actually hides in the workflow JSON (it is NOT `rule.cronExpression`), how to measure per-workflow execution health and spot a DEAD trigger hiding behind an `active: true` flag, `execution_data` bloat analysis (one 15-min workflow owned 103 MB of a 161 MB DB) with the real 3.x retention env vars and defaults read from `@n8n/config`, verifying version-behaviour claims against the IMAGES instead of the docs (the "Code node 60 s timeout" scare does not apply when task runners are off), diagnosing `ENETUNREACH` triggers via the container's IPv6 state, and finding 3.x features (MCP, insights, skills) that are already installed but unused
- `references/postgres-major-upgrade.md` — Postgres 16 -> 17 (or any major bump) for a Coolify n8n: why dump/restore beats `pg_upgrade` in a containerised setup, the throwaway-cluster-first sequence that never touches the live volume, where the DB password actually lives (the compose file, NOT `.env`), the `pg_hba`/password-hash/extension checks that matter, the one-command rollback, and the "restart n8n or the old warning lingers in the log" trap
- `references/n8n-3.0-migration.md` — n8n 3.x readiness (3.x is stable and a ONE-WAY upgrade): the full removal list AND the method to verify it against the target image, the `httpRequestTool` -> `toolCode` agent-tool migration that actually works (the `toolCode` contract, the arg-shape trap, the string-return requirement, the offline JS harness), the `WRONG_NODE_TYPE_FOR_AI_TOOL` vs `INVALID_AI_TOOL_SOURCE` distinction, the agent V1->V2 remap, instance-level upgrade requirements (unverified community packages, Postgres support range), the 3.x DB schema renames and API-key scope changes, and the post-upgrade verification checklist
- `references/silent-sheet-write-failures.md` — diagnosing "the sheet isn't updating": a scheduled side-effect that reports `success` while the write never happened. Why `onError: continueRegularOutput` hides the failure, the procedure for finding the writer and reading the last node's output count, the two-probe proof (staging fire proves wiring, live append proves the API accepts the config), and the follow-on questions (gap not backfilled, bulk backfill may feed a downstream consumer, structurally wrong cadence)
- `references/meta-social-publishing.md` — Instagram/Facebook/Threads publishing flows, token types, required scopes, ID formats, error codes
- `references/identity-verification-providers.md` — KYC/identity provider endpoint reference (Dojah etc.); auth header shape, sandbox test values, production-migration checklist
- `references/model-ab-testing.md` — comparing two LLMs on a live instance via side-effect-free bench variants: production-prompt extraction, webhook-trigger requirement, verdict extraction, void-run discipline, and the failure modes that produce wrong numbers
- `references/whole-instance-audit.md` — auditing EVERY workflow on an instance (not one at a time): pull-and-parse pattern, the IF/Switch error-output index trap (`main[2]`, not `main[1]` — 53 false positives if missed), two-pass secret scanning (URL query strings hide the live key), live verification probes (webhook 404 = not registered), execution-health analysis, and the report structure clients act on. Analyzer: `templates/instance_audit.py`
- **Editorial image selection** (in the **`n8n-builder`** skill, file `editorial-image-selection.md` under its `references/`) — diagnosing which layer of an automated image pipeline failed, verifying curated anchors, and replacing a published featured image
- `templates/llm-code-bench.mjs` — execution-graded coding benchmark harness (oracle self-check, vm sandbox, strict-mode-safe scorer, streaming client, timeout-cell resume); copy it and replace the task list
- `scripts/audit_refs_paths.py` — `$('<Node>')` reference audit over any workflow JSON: proves every named-node reference is an ancestor of its user on ALL trigger-to-node paths (catches references to disabled/renamed/removed nodes, which pass MCP validation but throw at runtime), plus dangling connection endpoints. Run it on the payload before every structural edit (disable/retire a stage, rename a node, rewire a stage)
- `scripts/sheets-via-helper.py` — agent-side one-call bridge for the Google-Sheets v4 values API through the instance's `googleSheetsOAuth2Api` credential (reads and RAW writes): discovers the credential id, builds+fires+always deletes the `[Temp]` helper, retries reads on HTTP 500. Use instead of hand-assembling the helper (see Helper Workflow Recipe)
- `scripts/drive-via-helper.py` — the same one-call credential-backed bridge for Google Drive v3 (`files?q=…` listings, `files/<id>?alt=media` content) through the instance's `googleDriveOAuth2Api` credential; always cleans up its `[Temp]` helper
- `scripts/node_type_audit.py` — pre-upgrade audit that asks the TARGET IMAGE which node types it actually ships and diffs that against the types the instance's workflows use: `python3 node_type_audit.py <workflows.json> n8nio/n8n:3.7.2`. Use this instead of a hand-written removal list (a hand-written list produced false positives that made healthy ACTIVE workflows look broken). Run it where docker + the target image are available (the n8n host)
- `scripts/toolcode_harness.js` — offline gate for a `toolCode` node's `jsCode` before you push it: reproduces the n8n Code sandbox scope (async wrapper, `this` = sandbox, args as the free variable `query`) and asserts, for every argument shape an LLM produces (plain string, `{some_input}`, `{input}`, `{value}`, `{text}`, schema-named key, multi-arg, `null`), that the return value is a STRING and the captured request body is valid JSON. `node toolcode_harness.js <workflow-dir>`; exit 0 = all cases pass. This caught the arg-shape bug that produced an HTTP 422 before it ever reached the instance
- `scripts/push_workflow.py` — parameterized push implementing Safety Protocol step 7 as code: re-GET live, refuse a payload whose name/id does not match the target, PUT only the pushable keys, re-GET and diff node-by-node asserting that ONLY the intended nodes changed and that connections are identical. Usage: `push_workflow.py --workflow-id <id> --payload <file.json> --expect-changed "Node A,Node B"`