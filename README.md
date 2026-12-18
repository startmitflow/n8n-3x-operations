# n8n-3x-operations

Operational playbooks for running **n8n 3.x** in production — the API traps
that fail silently, the error-handling pitfalls, and the PostgreSQL upgrade
path.

Derived from running n8n 3.7.2 with PostgreSQL 17 in production. Everything
here is generic technical knowledge; no client data is included.

---

## Install as a Hermes skill

```bash
git clone https://github.com/startmitflow/n8n-3x-operations.git
cp -r n8n-3x-operations ~/.hermes/profiles/<profile>/skills/business/
```

The skill is picked up by the `n8n-builder` and `using-n8n-skills-official`
skills from the official n8n pack.

---

## What's inside

| file | covers |
|---|---|
| `references/n8n-3x-api-quirks-and-refactor-patterns.md` | the REST API traps that fail **silently** in 3.x, the `onError` silent-success trap, and de-duplicating workflows into shared parameterised sub-workflows |
| `references/n8n-3.0-migration.md` | migrating 2.x → 3.x: the removed `httpRequestTool` and its `toolCode` replacement |
| `references/postgres-major-upgrade.md` | PostgreSQL major-version upgrades for an n8n database — dump/restore vs `pg_upgrade`, retention, verification |
| `references/silent-sheet-write-failures.md` | why a Google Sheets write can fail while the execution reports **success** |
| `references/instance-audit-playbook.md` | auditing a live instance: where cron hides in the workflow JSON, spotting a dead trigger behind `active: true` |
| `references/rest-api-patterns.md` | endpoint details, execution-log analysis, trigger-swap recipe, MCP-stdio validation |
| `scripts/sanitize_check.py` | publication gate — blocks client identifiers, private keys, raw API keys, connection strings with passwords, bot tokens |

---

## The traps worth knowing before you touch anything

Every one of these returns **200 and changes nothing**.

| trap | symptom | correct call |
|---|---|---|
| `active` on create | `request/body/active is read-only` | omit it; activate afterwards |
| deactivation | `PATCH {"active": false}` → 200, **no change** | `POST /workflows/<id>/deactivate` |
| `settings.errorWorkflow` | `expected string, received object` | pass the workflow id as a plain string |
| referencing a sub-workflow | `references workflow X which is not published` | `POST /workflows/<id>/publish` first |
| `workflowInputs.mappingMode` | `Invalid mappingMode: none` | use `autoMapInputData`, or omit `workflowInputs` |
| triggering a workflow | `POST /workflows/<id>/run` → `Forbidden` | POST to a **webhook** trigger instead |

Each is proven against n8n 3.7.2, with the source paths that demonstrate it.

---

## The `onError` trap

`continueRegularOutput` means *"on error, continue with empty data and report
success"*. Such a node **cannot** trigger an error workflow, because it never
propagates an error — the root cause of "the execution was green but nothing
was published".

But don't flip them all. Read-path nodes are usually `continue*` **on
purpose** (one RSS feed failing must not kill a workflow with four others),
and a node that already has a wired error branch should keep it.

---

## Parameterising a Google Sheets tab

The `googleSheets` node's `sheetName` accepts an expression, and n8n's
`getSheetId()` makes one expression serve both the first tab and a numeric
gid:

```json
"sheetName": { "__rl": true, "value": "={{ $json.sheet_gid }}", "mode": "list" }
```

```js
// getSheetId(value) in n8n 3.x
if (value === 'gid=0') return 0;
return parseInt(value);
```

Pass the parameter down via an `executeWorkflowTrigger` with
`"inputSource": "passthrough"`, and declare it in the trigger's `inputSchema`.

---

## Sanitisation

If you fork this and add client specifics, keep the gate:

```bash
python3 scripts/sanitize_check.py --root .        # check (exit 1 = violations)
python3 scripts/sanitize_check.py --root . --fix   # redact in place
```

It fails on client identifiers, private keys, raw API keys, connection strings
with passwords and bot tokens. Extend `SECRETS` in the script rather than
eyeballing diffs — the literals there are assembled at runtime so the gate
does not trip over itself.

---

## Licence

MIT. See `LICENSE`.
