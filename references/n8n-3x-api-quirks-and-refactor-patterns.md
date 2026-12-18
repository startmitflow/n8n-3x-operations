# n8n 3.x REST API quirks and refactor patterns

Hard-won facts from operating a live n8n 3.7.2 instance (2026-12-17). Each was
verified against the running instance or the 3.7.2 source in the container —
none are assumed.

---

## 1. Workflow API quirks that will waste your time

| quirk | what actually happens | what to do |
|---|---|---|
| `active` on create | **read-only** — `POST /workflows` with `"active": false` fails with `request/body/active is read-only` | omit it; n8n 3.x creates the workflow and you control activation afterwards |
| deactivation | `PATCH /workflows/<id>` with `{"active": false}` returns **200 and changes nothing** | use `POST /workflows/<id>/deactivate` — this is the only thing that works |
| `settings.errorWorkflow` | must be a **plain string** (the workflow id), not `{"value": ...}` | `{"value": ...}` is rejected: `Invalid input: expected string, received object` |
| referencing a sub-workflow | a parent may only point at a workflow with a **published** version | `POST /workflows/<id>/publish` first; otherwise the PUT fails with `references workflow X which is not published` |
| `workflowInputs.mappingMode` | `"none"` is **invalid** | use `"autoMapInputData"` (or omit `workflowInputs` entirely) |
| triggering a workflow | `POST /workflows/<id>/run` → **`Forbidden`**** with an API key | use a **webhook trigger** and POST to the webhook URL instead |
| single-node workflow | invalid unless the node is a webhook | add a trigger node first |

### Triggering a workflow for a test fire

```bash
# API key cannot trigger; POST to the webhook instead
curl -s -X POST https://n8n.example.com/webhook/<path> \
     -H 'content-type: application/json' -d '{}'
```

A webhook workflow with `responseMode: "onReceived"` returns HTTP 200 immediately
and the execution continues in the background — poll
`GET /executions?workflowId=<id>` for the result.

### Proving an error workflow fires

The reliable recipe (proven live):

1. Create a throwaway workflow: `webhook` → `code` node that `throw`s.
2. Set `settings.errorWorkflow` to the handler's id (plain string).
3. `POST /workflows/<id>/publish`, then POST to the webhook.
4. Poll `GET /executions?workflowId=<handlerId>` — the handler should appear.
5. Read the handler's execution with `includeData=true` and confirm the
   Telegram node's output contains `"ok": true` and a `message_id`.
6. Deactivate + DELETE the probe.

The webhook body is nested under `.body`, so an expression reading a webhook
field is `{{ $json.body.<field> }}` — not `{{ $json.<field> }}`. Getting this
wrong yields `null` and a misleading `Sheet with ID null not found`.

---

## 2. Error handling: what is actually wired

`errorWorkflow` lives in the **target** workflow's settings. There is no
"global" error mode — a handler fires only for workflows that name it.

- A handler must **not** point at itself (error loop).
- Two handlers wired to the same workflow both fire.

### `onError` and the silent-success trap

| value | meaning |
|---|---|
| `continueRegularOutput` | on error, continue with **empty data** and the execution still reports **success** |
| `continueErrorOutput` | on error, route to the node's error output (index 1) and continue |
| `stopWorkflow` | the execution fails — and *now* the error workflow fires |

**`continueRegularOutput` nodes cannot trigger an error workflow**, because
they never propagate an error. This is the root cause of "green execution, no
post published".

### Which nodes to flip

Do **not** flip them blindly. Classify by node purpose:

- **Terminal side-effects** (Telegram notifications, final sheet writes) —
  flipping is free: the workflow is over anyway.
- **Chain reads** that feed the next step — flipping is correct: the chain is
  already broken, so fail loudly.
- **Nodes that already have a wired error branch** — leave them alone.
  Flipping them to `stopWorkflow` leaves the error branch as dead wiring and
  removes a purpose-built alert.

Read-path nodes (multiple RSS feeds, parallel HTTP calls) are usually
**deliberately** `continue*`: one feed failing should not kill a workflow with
four other feeds.

---

## 3. De-duplicating workflows into shared sub-workflows

### Detecting duplicates

Compare two candidates on **structure** (node names + types + connection
topology) and then on **node parameters**. Two workflows can be structurally
identical yet differ in one resource locator — that is the common case, and it
is the best case to refactor.

```python
def sig(w):
    nodes = sorted((n.get("name"), n.get("type")) for n in w.get("nodes", []))
    conns = sorted((src, e.get("node"), ct)
                   for src, c in (w.get("connections") or {}).items()
                   for ct, brs in c.items() for br in brs for e in br)
    return hashlib.sha256(json.dumps([nodes, conns], sort_keys=True).encode()).hexdigest()
```

Sticky notes (`n8n-nodes-base.stickyNote`) are documentation only — exclude
them from the comparison and drop them from the shared workflow.

### Parameterising a Google Sheets tab

The `googleSheets` node's `sheetName` is a resource locator. In 3.x it is
resolved with `extractValue: true`, so an **expression works**:

```json
"sheetName": { "__rl": true, "value": "={{ $json.sheet_gid }}", "mode": "list" }
```

`Google/Sheet/v2/actions/router.js` calls
`spreadsheetGetSheet(node, mode, value)`, which resolves the tab with
`getSheetId(value)`:

```js
function getSheetId(value) { if (value === 'gid=0') return 0; return parseInt(value); }
```

So one expression serves **both** `'gid=0'` (the first tab) and a numeric gid.
Keep `"mode": "list"` — `mode: 'name'` would match on the tab *title* instead.

### Passing the parameter down

A sub-workflow started by `executeWorkflowTrigger` with
`"inputSource": "passthrough"` receives the parent's item unchanged. That is
the cheapest way to parameterise: the parent adds the field to the item it
already passes.

```js
// parent's Code node - add the parameter to the object it returns
return [{ json: { ...existing, sheet_gid: 'gid=0' } }];
```

In the sub-workflow the trigger must **declare** the input:

```json
{ "inputSource": "passthrough",
  "inputSchema": { "type": "object",
                   "properties": { "sheet_gid": { "type": "string" } },
                   "required": ["sheet_gid"] } }
```

**Verify the expression resolves before trusting it.** A read-only probe
proves it without writing anything:

```
sheet_gid='gid=0'      -> row_number, date, title, description, outline...
sheet_gid='1380788247' -> row_number, digest_date, source, title, link, summary...
```

Different tabs → different columns → correct resolution.

### Execute Workflow always waits in 3.x

`waitTillFinished` was removed as an option. Execute Workflow always waits, so
a parent receives the sub-workflow's output and can `Merge` several results.
Do not add `waitTillFinished` to the options — it does not exist.

### Safe refactor order

1. Back up every affected workflow (full JSON) **before** touching anything.
2. Create the shared workflows (they auto-activate — check and deactivate if
   they must not run yet).
3. `POST /publish` each one — a parent cannot reference an unpublished one.
4. MCP-validate each shared workflow.
5. Repoint the parent's Execute Workflow nodes; re-read and verify the targets.
6. **Only then** deactivate the superseded workflows. Deactivate, never delete —
   reverting is re-pointing the 4 Execute Workflow nodes back.

---

## 4. Execution retention and reclaiming space

n8n 3.x prunes on two schedules:

- `system:execution-pruning-soft-delete` — **hourly** (on the hour)
- `system:execution-pruning-hard-delete` — **every minute**

Setting `EXECUTIONS_DATA_MAX_AGE` does **not** trigger an immediate prune, so
the next soft-delete pass may be up to an hour away.

`execution_data` has `ON DELETE CASCADE` from `execution_entity`, so deleting
old `execution_entity` rows removes their payloads automatically.

To prune immediately with n8n's own semantics:

```sql
UPDATE execution_entity SET "deletedAt" = now()
 WHERE "startedAt" < now() - interval '3 days' AND "deletedAt" IS NULL;

DELETE FROM execution_entity
 WHERE "startedAt" < now() - interval '3 days' AND "deletedAt" IS NOT NULL;
```

**The space is not returned until you VACUUM.** The rows are gone but the file
stays at its old size (dead tuples):

```sql
VACUUM FULL ANALYZE execution_data;   -- heap 184 kB out of 139 MB
```

`VACUUM FULL` takes an exclusive lock — on a small table it is instant, but
schedule it accordingly on a large one. Check `n_dead_tup` in
`pg_stat_user_tables` to see the bloat before you vacuum.

---

## 5. PG17 moved the stats views

`pg_stat_bgwriter` no longer has `checkpoints_timed` / `checkpoints_req`.
They moved to **`pg_stat_checkpointer`** (`num_timed`, `num_requested`).
Also `pg_stat_database` lost `blks_read_time` / `blks_write_time`, and
`pg_stat_io` has no `read_bytes` / `write_bytes` columns.

Any monitoring query written for PG16 **fails at runtime** on PG17 — and if
it feeds a dashboard, the dashboard breaks silently. Audit monitoring queries
when you upgrade the major version.

---

## 6. Source control is Enterprise-only

n8n's source-control modules all live under `modules/source-control.ee/` —
the `.ee` suffix means Enterprise Edition. On a Community Edition there is
**no source-control DB table**, so the feature cannot be enabled by
configuration.

The licence-free substitute for workflow version control: a nightly loop that
exports every workflow via the API into a **git repo** on the host. Make it
**verify the count** and exit non-zero on a partial export — a backup that
silently exports 14 of 63 workflows is worse than no backup, because it looks
like it is working.

```bash
exported=$(ls -1 "$dir"/*.json | wc -l)
expected=$(<workflow_list> | jq '.data | length')
[ "$exported" -eq "$expected" ] || { log "INCOMPLETE EXPORT"; exit 1; }
```

---

## 7. Reading n8n's own source in the container

The container layout moved between versions — `n8n-nodes-base` is under
`.pnpm/`, and the Google nodes are in `Google/Sheet/` (**singular**), not
`Google/Sheets/`. Find paths by content, not by guessing:

```bash
docker exec <n8n-container> sh -c \
  'grep -rl "spreadsheetGetSheet" /usr/local/lib/node_modules/n8n/node_modules/n8n-nodes-base/dist/nodes/Google/ | grep -v "\.map"'
```

The `.pnpm` path contains `+` and `@` characters that need no escaping in
`find`/`grep`, but they do confuse naive string handling.

### Decrypting a credential outside n8n (one-off checks)

Do not hand-roll the cipher — n8n's format is
`RANDOM_BYTES(8) + salt(8) + aes-256-cbc(derivedKey, iv)` base64, and a
plain `sha256(key)` guess fails with `bad decrypt`. Use n8n's own class:

```js
const { CipherAes256CBC } = require('<abs path>/n8n-core/dist/encryption/aes-256-cbc.js');
const plain = new CipherAes256CBC().decrypt(row.data, cfg.encryptionKey);
```

The credential's field name is often not what you expect (`accessToken`, not
`token`). Resolve n8n's `config` from `/home/node/.n8n/config` for the
`encryptionKey`.

Only do this for a legitimate diagnostic, and never print the secret.
