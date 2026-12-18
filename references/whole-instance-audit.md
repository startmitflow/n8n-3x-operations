# Whole-instance security + system audit

Recipe for auditing EVERY workflow on a client instance (not one workflow at a time). Proven on the <CLIENT_NAME> instance: 60 workflows, 2026-11-01.

## Why this exists

`REVIEW_CHECKLIST.md` in `n8n-workflow-lifecycle-official` is a manual per-workflow walk. For a whole instance, automate the mechanical parts, then MANUALLY verify every MUST FIX claim before reporting — an automated audit that reports false positives destroys trust and wastes client time.

## Steps

1. **Pull everything** — `GET /api/v1/workflows?limit=250` → iterate `.data[]` (n8n 2.36.x shape is `{data, nextCursor}`; `.workflows[]` silently yields zero rows). Then `GET /api/v1/workflows/{id}` for each, in parallel (6 workers is fine). Save each to `wf/{id}.json`.
2. **Build an ID set** of all workflow ids on the instance — needed to check that `settings.errorWorkflow` targets and `executeWorkflow` targets actually exist.
3. **Run the static analyzer** over `wf/*.json` (see `templates/instance_audit.py`).
4. **Manually verify each MUST FIX** against the live JSON. Do NOT report analyzer output directly.
5. **Separate active from inactive** in the report. A MUST FIX in an archived workflow is not the same urgency as one in an active workflow — but the secrets in it are still compromised and still need rotation.
6. **Live-probe the highest-severity claims** (see below).
7. **Pull execution health** — `GET /api/v1/executions?limit=250`, map `workflowId` → name, filter to 14 days, tally by status. Then `GET /api/v1/executions/{id}?includeData=true` for each failing run to get `data.resultData.error` and per-node errors.

## Analyzer pitfalls that caused false positives

### IF/Switch output indexing — the big one
For `n8n-nodes-base.if` and `n8n-nodes-base.switch`:
- `main[0]` = true branch
- `main[1]` = **false branch** (NOT the error output)
- `main[2]` = error output

For every other node type:
- `main[0]` = main output
- `main[1]` = error output

Getting this wrong produced **53 false MUST FIX findings** on the first pass ("error output wired but onError is not set" on every IF node in the estate). Always special-case branching nodes:

```python
err_idx = 2 if ntype in ('n8n-nodes-base.if', 'n8n-nodes-base.switch') else 1
```

### Secret scanning needs TWO passes
A generic secret regex over the JSON string misses secrets embedded in **URL query strings** (`?api_key=...`), which is where the one live production secret was hiding. Scan both:
- JSON text for `Bearer …`, `Basic …`, `sk-…`, `AIza…`, JWT, `hsk_…`, `xox[baprs]-…`
- Every `parameters.url` / `uri` / `endpoint` for `(?i)(api[_-]?key|access[_-]?token|key)=[^&\s"]{10,}`

### HTTP auth header checks
Three distinct states, each a different severity:
- auth-ish header + NO credential bound → MUST FIX
- auth-ish header + literal (non-expression) value + no `httpHeaderAuth` credential → MUST FIX
- auth-ish header + `=` expression + no `httpHeaderAuth` credential → MUST FIX
- auth-ish header + `httpHeaderAuth` credential bound → OK (value comes from the credential)

Also: `authentication: predefinedCredentialType` + `nodeCredentialType: X` with NO `credentials` block → MUST FIX. The parameters alone are silently ignored and the request goes out unauthenticated.

### Don't flag inactive-webhook-reaches-side-effect at MUST FIX blindly
A webhook with `authentication: none` is MUST FIX only if it leads to a side-effecting node (send/write/external HTTP). On a read-only lookup path it is SHOULD FIX.

### Unknown node parameters are silently ignored — check the REAL name
A node can carry a parameter key that n8n does not know, and n8n **ignores it silently** — no warning, no error, the node just runs with its default. The Merge node's real parameter is **`numberInputs`**, not `inputs`. A node with `{"inputs": 3}` runs with the DEFAULT 2 inputs, so the third connection (index 2) is **dropped without any error**.

Runtime proof pattern (<CLIENT_NAME> Topic Generator v2.1, exec 5410): compare each producer's output count against the consumer's input count. The sheet read produced **8** rows, the Merge emitted **4** — the 8 vanished with no error anywhere.

Catch it by diffing producer output counts against the consumer's input count in the execution runData, and by checking the node's real parameter list via `get_node(nodeType)`. The MCP validator's `MERGE_EXTRA_INPUTS_IGNORED` warning only fires when `numberInputs` is truly absent, so a node carrying the WRONG key name slips through the validator as well.

### The Sheets read node REPLACES the incoming items — it does not merge
A `googleSheets` node in **read** mode emits one item per sheet row. When it is wired directly after a node that produced items (e.g. a Code node that parsed items), **its output replaces the incoming items entirely**. The parsed items are gone.

Symptom: a dedup/filter Code node that uses `$input.all()` suddenly sees the SHEET ROWS instead of the items it is supposed to filter. Every item then looks like a duplicate of a sheet row, the filter empties the batch, and the workflow writes nothing — **silently**, with `status: success`.

Proven 2026-12-02 (<CLIENT_NAME> Digest Topics Daily): parse produced 6 digest items, the Sheets read produced 97 rows, the dedup received the 97 rows and skipped all 6 items as "duplicates of themselves". Two fixes, both needed:
1. Read each side **by node name** in the Code node — `$('Parse Digest Items').all()` and `$('Get Digest Topics from Sheet').all()` — instead of `$input.all()`. Node-name references survive upstream re-wiring.
2. Put a **Merge node** between the two branches so both item sets reach the filter.

Audit rule: whenever a Code node filters items against a second data source, check WHERE its input comes from. If a Sheets read or any other many-row node sits upstream in the chain, `$input.all()` is the wrong variable.

### Title Jaccard alone misses rephrased duplicates — add concept similarity
A word-overlap (Jaccard) title check at a fixed threshold catches literal re-titles but MISSES the same topic phrased differently. Proven 2026-12-02 (<CLIENT_NAME> Topic Generator, 114 real rows):

```
'We Tested n8n's New AI Gateway for 30 Days: When Credits Beat...'   Jaccard 0.44
'We Ran 2,400 Prompts Through n8n's New AI Gateway: Here's When...'   Jaccard 0.44
```
Both were written even though they are the same topic — Jaccard 0.44 was under the 0.6 threshold.

**Concept similarity** fixes this: strip stopwords + marketing filler, then measure the overlap of significant words normalised by the **SHORTER** title (so a long specific title that contains a short generic one scores 1.0).

```js
function topicTokens(s) {
  return new Set(normalize(s).split(' ').filter(w =>
    w.length > 2 && !STOP.has(w)));
}
function conceptSimilarity(a, b) {
  const ta = topicTokens(a), tb = topicTokens(b);
  if (!ta.size || !tb.size) return 0;
  let inter = 0;
  for (const w of ta) if (tb.has(w)) inter++;
  return inter ? inter / Math.min(ta.size, tb.size) : 0;
}
```

**Calibrate against the real sheet before picking a threshold** — do not guess. At <CLIENT_NAME>: `concept >= 0.60` flagged 4 pairs, ALL genuine near-duplicates; `0.45–0.60` flagged 6 pairs, ALL legitimately different topics (AI-security *strategy* vs *audit guide*; n8n vs Make vs Zapier vs what-is-n8n). Below 0.60 it over-blocks and starts eating distinct topics.

**Add independent signals too.** `seo_keyword` equality is a strong, cheap signal the title check misses entirely (that sheet had `'n8n ai gateway'` x3 and `'ai agent security'` x3). Use title + concept + keyword + tool-name-cooldown together, and report each counter separately (`dup`, `dup_concept`, `dup_keyword`) so the summary shows which rule fired.

**Verify by executing the SHIPPED code.** Extract the actual `jsCode` from the workflow payload and run it in Node against the real sheet contents — a Python re-implementation can drift from the JS and give a false verdict. `verify_v22_dedup.py` (<CLIENT_NAME> repo) is the pattern: extract the helper block, feed it the live rows, assert which pairs get blocked and which genuinely-new topics still pass.

### Score existing output with the WORKFLOW'S OWN rubric — lift it, don't rewrite it
When asked to rate something a workflow already produces, reuse the workflow's own quality gate instead of inventing a rubric. The scores then line up with the gate the output already had to pass, and any threshold discussion is grounded.

Proven 2026-12-02 (<CLIENT_NAME>): 45 published blog posts scored with the Blog Writer's own Jev QA node (`api.typesafe.ai/v1/systemone`, model `jev-latest`).

The pitfalls, all found the hard way:

- **Lift the rubric VERBATIM from the workflow's node.** A hand-rolled equivalent is rejected by the API with *"Bad request - please check your parameters"*. The `lang_ok` question needs BOOLEAN criteria keys (`{true: ..., false: ...}`) and every question needs `instructions` + 4 `criteria` entries. Extract the `questions` object by **brace matching** (string-aware), not with a regex — a regex cut leaves an unbalanced block (6 open / 7 close braces) and the request silently fails.
- **The API credential lives on the instance** (`httpHeaderAuth`), not in the agent's `.env`. Pick it by credential NAME — the instance has a dozen `httpHeaderAuth` creds (FAL, Pexels, Unsplash, WordPress…) and taking the first sends the request with the wrong key.
- **The webhook payload nests the request.** Sending `{"body": {...}}` arrives as `body.body`; sending it flat arrives as `body`. The Code node must handle both (`b.state || b.body?.state`).
- **A large payload in an inline n8n expression throws** in the expression parser and surfaces as HTTP 500 on the webhook. Build the request in a Code node and serialise it with `JSON.stringify($json.body)`.
- **`POST /api/v1/workflows` returns the full workflow object**, not `{id}` — read `.get("id")`.
- **Read the execution detail BEFORE deleting the helper** — deleting a workflow removes its execution records.

Then **cross-check the rubric score objectively** rather than trusting it. Counting the AI-tell patterns the rubric names (vocabulary, triads, reveal bridges, filler) across all 45 posts gave 0 triads / 0 reveal bridges / 1 filler — while the rubric scored one post 1.61 with zero patterns, and the correlation with its own pattern definition was **-0.15** (inverted). The rubric was measuring rhythm, not vocabulary. That finding matters because the score gates rewrites: do not tighten it on that evidence, and do not treat a rubric's self-description as its behaviour.

## Live verification probes (do these before reporting)

| Claim | Probe |
|---|---|
| Secret in a URL is still valid | `curl` the API with the key, e.g. `GET https://api.convertkit.com/v3/tags?api_key=…` → HTTP 200 = live |
| Unauthenticated webhook endpoint is registered | `curl -X POST {BASE}/webhook/{path}` → 404 = NOT live (inactive workflow), 2xx/4xx = live |
| Error-workflow target is active | Check the target's `active` flag — an INACTIVE error target = silent failures |
| Execute-Workflow target is inactive | Same check — an inactive target silently no-ops |

The webhook probe is the decisive one: an inactive workflow's webhook is **not registered**, so the endpoint returns 404 and the finding drops from "exploitable" to "latent". Report the distinction honestly.

## Execution-health analysis

`GET /api/v1/executions?limit=250` returns `{data, nextCursor}`.

### A `success` status does NOT mean the workflow did its job
`onError: continueRegularOutput` on a side-effect node turns a hard failure into a **silent** one: the run reports `success`, the downstream Telegram/notification branch still fires, and the client sees a healthy-looking notification while the actual write (sheet append, publish, DB write) never happened.

Proven 2026-12-02 on <CLIENT_NAME>: the Digest Topics sheet was a month stale while every Monday run reported `success` and the Telegram summary arrived on time. The failure was only visible by reading the LAST node's per-run output, not the run status.

**Audit rule:** for every workflow with a scheduled trigger, compare the trigger's expected cadence against the count of successful runs AND verify the side-effect actually happened. A run that is `success` but whose final write produced zero new rows is a failure. Walk the runData of the LAST node in each branch and compare its output count against what the previous run produced.

- Filter to active workflows only, then to the last 14 days.
- Tally `status`: `success` / `error` / `waiting` / `running`.
- `status: waiting` is NOT an error — HITL nodes (sendAndWait) pause for user input.
- A workflow can show `success` overall while containing branch failures — always walk the per-node runData.

Per-node error extraction from `includeData=true`:

```python
rd = (e.get('data') or {}).get('resultData') or {}
print(rd.get('error', {}).get('message'))
for nm, attempts in (rd.get('runData') or {}).items():
    for a in attempts:
        if isinstance(a, dict) and a.get('error'):
            # per-node error
```

`lastNodeExecuted` + `resultData.error` gives the stop cause. If `lastNodeExecuted` is the ERROR REPORTER itself, the reporter died — that is the "error reporter references a node which never ran" trap: n8n throws *"Node 'X' hasn't been executed"* and the real cause is never delivered.

## Report structure that worked

1. Headline table (total vs active-only counts)
2. MUST FIX — active workflows first, each with: workflow name + id, node name, one-sentence issue, live verification result, impact, fix
3. MUST FIX — inactive/archived (grouped; note that secrets there are still compromised → rotate)
4. SHOULD FIX — active, grouped by theme (error handling, reliability, monitoring)
5. NICE TO HAVE — summarized, not itemized
6. Live execution health table + per-exec root causes
7. Recommended fix order (ordered table with a "why first" column)
8. Verification notes — state explicitly which analyzer false positives were corrected

The "why first" column is what the client actually acts on. Order by: confirmed-live exposure → confirmed-exploitable active path → guaranteed runtime failure → silent-failure prevention (error handlers) → reliability hardening → hygiene.

## Related

- `references/rest-api-patterns.md` — endpoint details, execution-log analysis, trigger-swap recipe
- `templates/instance_audit.py` — the analyzer (copy into the client repo, parameterize the workflow dir)
