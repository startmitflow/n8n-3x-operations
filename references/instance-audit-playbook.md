# Auditing an n8n instance: what to measure, and what the numbers mean

Proven on the <CLIENT_NAME> instance (63 workflows, 30 active, n8n 3.7.2,
PostgreSQL 17.12, 2026-12-17). Use this when a client asks "how can we make
more of the upgrade?" or "is our instance healthy?".

The goal is a findings report backed by measurements, not a feature list.

## 1. Get the full inventory first

```bash
GET /api/v1/workflows?limit=200      -> .data[]   (NOT .workflows[])
GET /api/v1/workflows/{id}            -> full node params
GET /api/v1/executions?limit=250     -> paginate with ?cursor=  (1464 rows = 6 pages)
GET /rest/api-keys/scopes             -> valid scope names (needs a session cookie,
                                        NOT a public API key)
```

## 2. Schedules hide in an unexpected place

The Schedule Trigger node stores its cron as:

```json
{"rule": {"interval": [{"field": "cronExpression", "expression": "0 9 * * *"}]}}
```

`rule.cronExpression` is **null** in the workflow JSON — that form only exists
in the `scheduled_job` DB table. A naive read says "no schedule configured"
and looks like a bug. The runtime truth is the `scheduled_job` table:

```sql
select s."payload"->>'workflowId', w.name, s."cronExpression", s.timezone,
       s."lastFiredAt", s."nextRunAt"
from scheduled_job s left join workflow_entity w
  on w.id = s."payload"->>'workflowId';
```

Also read the instance timezone (`TZ` / `GENERIC_TIMEZONE` env, `date` inside
the container) before interpreting any "09:00" schedule.

## 3. Measure execution health per workflow

```python
stats = {wid: {"total":0,"success":0,"error":0,"last":None}}
for e in executions:
    s = stats[e["workflowId"]]; s["total"] += 1
    s[e["status"]] = s.get(e["status"],0) + 1
```

Then sort by error count. Two distinct signals matter:

- **never ran** — either event-driven (webhook/Drive trigger, expected) or
  **the trigger is dead**. Distinguish them: an execution with
  `startedAt = NULL` but a `stoppedAt` means the trigger never got a session
  (it died), while a normal run has both.
- **errors** — always read the failing node from `resultData.error.node` and
  the message, not just the status.

## 4. The `active` flag can lie

On <CLIENT_NAME>, two workflows showed `active: true` but had not polled since
9 December: their `googleDriveTrigger` hit a transient
`connect ENETUNREACH <google-ip>:443`, the polling loop died, and the
workflow silently stopped processing. **Active != running.**

Always cross-check "active" against `lastFiredAt` in `scheduled_job` and the
existence of recent executions. This is exactly the class of bug that hides
until a client notices missing output.

## 5. Database size analysis points at the culprit

```sql
select relname, pg_size_pretty(pg_total_relation_size(relid))
from pg_catalog.pg_statio_user_tables
order by pg_total_relation_size(relid) desc limit 8;

-- execution_data holds the real payloads; execution_entity is just metadata
select count(*), pg_size_pretty(pg_total_relation_size('execution_data'))
from execution_data;

-- which workflow owns the bloat?
select w.name, count(*), pg_size_pretty(sum(pg_column_size(e.*)))
from execution_data e
join execution_entity x on x.id = e."executionId"
join workflow_entity w on w.id = x."workflowId"
group by w.name order by count(*) desc limit 6;
```

On <CLIENT_NAME>: 161 MB DB, of which **138 MB was `execution_data`**, and **one
15-minute workflow (96 runs/day) owned 103 MB** of it.

### Execution-data retention (3.x)

Env vars live in `@n8n/config/dist/configs/executions.config.js`
(`ExecutionsConfig`) — read that file to get the real defaults, do not trust
a blog post:

| env var | default |
|---|---|
| `EXECUTIONS_DATA_PRUNE` | `true` |
| `EXECUTIONS_DATA_MAX_AGE` | `336` (hours = 14 days) |
| `EXECUTIONS_DATA_PRUNE_MAX_COUNT` | `10_000` (**global**, not per workflow) |
| `EXECUTIONS_DATA_SAVE_ON_SUCCESS` | `all` |
| `EXECUTIONS_DATA_SAVE_ON_ERROR` | `all` |
| `EXECUTIONS_DATA_SAVE_ON_PROGRESS` | `false` |
| `EXECUTIONS_DATA_PRUNE_HARD_DELETE_INTERVAL` | 15 (days) |
| `N8N_CONCURRENCY_PRODUCTION_LIMIT` | `-1` (unlimited) |

The pruner (`services/pruning/executions-pruning.service.js` ->
`retentionPolicyFromHours({enabled,maxAgeHours,maxCount})`) soft-deletes, then
hard-deletes. **If the oldest row is exactly `MAX_AGE` old, pruning is
working** — the volume is simply inside the intended retention window, and the
lever is `MAX_AGE`, not a bug fix.

Measure the effect before recommending:
```sql
select 'keep 14d', pg_size_pretty(sum(pg_column_size(e.*))) from execution_data e
  join execution_entity x on x.id=e."executionId" where x."startedAt" >= now() - interval '336 hours';
-- repeat for 168 / 72 / 24 hours
```

## 6. Verify version-behaviour claims against the IMAGES, not the docs

A doc said the Code-node timeout dropped 300 s -> 60 s in 3.0. Checked:

- `grep` for the timeout constants in `n8nio/n8n:2.50.15` and
  `n8nio/n8n:3.7.2` -> **identical**. The 60 s limit belongs to the
  **external task runner** (`N8N_RUNNERS_ENABLED`), which is off by default
  (`Sandbox: enabled=false provider=n8n-sandbox`).

So the "risk" did not exist. Always confirm, because a false risk wastes a
client's time and a false "safe" wastes their data.

Useful probes:
```bash
docker run --rm --entrypoint node n8nio/n8n:3.7.2 -e "<js>"
# node types that exist:
docker run --rm --entrypoint node n8nio/n8n:3.7.2 -e "fs.readdirSync('/usr/local/lib/node_modules/n8n/node_modules/n8n-nodes-base/dist/nodes')"
# config defaults:
docker run --rm --entrypoint node n8nio/n8n:3.7.2 -e "console.log(require('fs').readFileSync('/usr/local/lib/node_modules/n8n/node_modules/@n8n/config/dist/configs/executions.config.js','utf8'))"
```
Note the 3.7.2 image has **no shell** (`sh: not found`) — use
`--entrypoint node` for inspection.

## 7. Durations reveal where a timeout WOULD bite

```python
# from /executions: startedAt vs stoppedAt
d = (datetime.fromisoformat(stopped) - datetime.fromisoformat(started)).total_seconds()
```
Bucket them (>60 s / 30-60 / 10-30 / <10) and list the per-workflow max.
Then check whether those long runs are *Code* nodes or just long workflows
(end-to-end duration is not a Code-node duration).

## 8. Diagnose a failing trigger properly

`connect ENETUNREACH <ip>:443` is ambiguous. Distinguish:

```bash
# is the host reachable NOW?
docker exec <ctr> node -e "require('net').connect({host:'<ip>',port:443},()=>console.log('OK')).on('error',e=>console.log('FAIL',e.code))"
# does the container have IPv6 at all?
docker exec <ctr> sh -c 'ip -6 addr show; ip -6 route'
# what does Node prefer?
docker exec <ctr> node -e "console.log(require('dns').getDefaultResultOrder())"
# does forcing ipv4-first help?
docker exec <ctr> node -e "require('dns').setDefaultResultOrder('ipv4first'); fetch('https://<host>').then(r=>console.log(r.status))"
```

On <CLIENT_NAME> the container had **no IPv6 address and no IPv6 route**, while
Google publishes AAAA records and Node 26 uses `autoSelectFamily: verbatim`
(AAAA first). That produced `ENETUNREACH` instead of a clean IPv4 fallback and
killed the trigger's poll loop. `dns.setDefaultResultOrder('ipv4first')` is not
settable via `NODE_OPTIONS` on Node 26 — it needs a code change or
Docker-level IPv6.

## 9. Find 3.x capabilities that are ALREADY there but unused

Check the DB for the tables 3.x creates — if they exist and have rows, the
feature is live and you can use it immediately:

```sql
select tablename from pg_tables where schemaname='public'
  and (tablename like '%mcp%' or tablename like '%insight%'
       or tablename like '%agent%' or tablename like '%skill%') order by 1;
```
On <CLIENT_NAME> this returned 48 `agent_*` tables plus `mcp_server*`,
`insights_*`, `skill*` — i.e. the whole 3.x agent/MCP/insights surface was
already installed and populated (`insights_by_period` had 301 rows) and simply
unused by the workflows.

## 10. Endpoints: the public API key will not tell you everything

`/api/v1/skills` returning **Forbidden** (not "not found") means the route
exists but the key lacks the scope. "not found" means the route does not
exist. Also: in 3.x some routes are NOT under `/api/v1` — `/insights`,
`/skills`, `/mcp` are UI routes and return the SPA HTML, so a 200 there means
nothing. Probe `/api/v1/...` only, and treat "Forbidden" as "exists, needs a
scope".

## 11. Quantify the duplication

Count node NAMES across active workflows — the same name in two workflows is
usually copy-paste, and each copy is a place for the two to drift:

```python
from collections import defaultdict
byname = defaultdict(list)
for w in active:
    for n in w["nodes"]:
        byname[n["name"]].append(w["name"])
dupes = {k: v for k, v in byname.items() if len(v) > 1}
```
On <CLIENT_NAME>: 109 Code nodes, of which 6+ were near-identical copies across
the two Publisher Orchestrators and the two visual-note generators. That is a
concrete, quantifiable refactor target.

## 12. Audit the BACKUP, not just the backup script's existence

A cron entry and a script on disk prove nothing. A backup that fails SILENTLY
looks identical to one that works, from the outside.

Check four things:
1. **Is the cron actually installed and recent?** `crontab -l` plus the job's own log file — an empty log with a live cron means it has not run, or died before logging.
2. **Does the job still authenticate?** Test the credential the script uses, against the live endpoint. An expired API key returns 401 and the script may swallow it.
3. **Does the output cover EVERYTHING?** Compare the exported count against the live count. A workflow export that holds 14 of 63 workflows is a partial backup wearing a backup's clothes.
4. **Is there a restore path, and has it been exercised?**

The failure mode to expect: a script whose API key expired months ago, still
scheduled, still logging to a file, exporting a SUBSET. It passes every
"does the cron exist" check.

The licence-free substitute for Enterprise source control: a nightly export of
every workflow into a **git repo** on the host. Make it **verify the count and
exit non-zero on a partial export** — a backup that silently exports a subset
is worse than no backup, because it looks like it is working.

```bash
exported=$(ls -1 "$dir"/*.json | wc -l)
expected=$(<workflow_list> | jq '.data | length')
[ "$exported" -eq "$expected" ] || { log "INCOMPLETE EXPORT"; exit 1; }
```

## 13. Audit error-handling coverage, and prove the alert path

Count the `onError` settings in active workflows:

| `onError` | effect |
|---|---|
| `continueRegularOutput` | on error, continue with EMPTY data — execution still reports **success**, and it can **never** fire an error workflow |
| `continueErrorOutput` | route to the node's error output (index 1) and continue |
| `stopWorkflow` | the execution fails — and only now can the error workflow fire |

Then check the wiring: `errorWorkflow` lives in the **target** workflow's
settings, so a handler is only reachable from workflows that name it. An
unreferenced handler is an ORPHAN that can never fire.

Three distinct "the handler has 0 executions" explanations, and the difference
matters: (a) no failures happened, (b) nothing is wired to it, (c) the nodes
swallow errors so no failure ever reaches it. Cross-check against the error
executions in the window — if errors occurred on workflows with NO handler, the
handler's silence is explained, and those errors were un-alerted.

**Prove the chain rather than assuming it.** Fire a deliberate failure through
a throwaway webhook workflow wired to the handler, and confirm the alert is
actually DELIVERED (the Telegram node's output containing `ok: true` and a
`message_id`). A verified credential and bot are necessary but not sufficient —
the trigger wiring, the node's own `onError`, and the delivery are three
separate things.

## Reporting template that worked

Lead with the three findings that matter, each with numbers and a
recommendation. Then a prioritised list (P1..P5) with effort estimates.
Explicitly separate:
- **measured now** (from the live instance),
- **verified against the images** (version claims),
- **inferred** (root cause where you tested but did not prove).

Call out what is NOT a problem too — the client needs to know the 60 s Code
timeout does not apply, so they do not spend time on it.
