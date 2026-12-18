# Model A/B testing on a live n8n instance

Comparing two LLMs (or a new model against the incumbent) for a workflow that is already live on a client instance. The comparison is only meaningful if it runs the **production prompt through the production gate** — a synthetic prompt proves nothing about which model you should ship.

## The measurement principle

**The metrics are the production gate's own thresholds.** Do not invent quality scores: read the QA node's thresholds and report each model against them. A result table shaped like the gate looks like this:

| Gate | Threshold | Model A | Model B | Winner |
|---|---|---|---|---|
| AI-flavor | ≤ 2.2 | 0.74 | 0.52 | B |
| On-topic | ≥ 1.5 | 2.95 | 2.98 | B |
| Words | ≥ 400 | 1,348 | 1,577 | B (deeper) |
| Output tokens | — | 5,682 | 9,171 | A (−38%) |

Add the two axes a gate does not score: **output tokens** and **latency**, both read from the model node's response (`eval_count` / `prompt_eval_count`) — token cost is a first-class production criterion, not a footnote.

## Recipe

### 1. Read the production contract first
GET the live workflow and extract, verbatim, the nodes that define the work: the **prompt builder** (usually a Code node that assembles `systemPrompt` from a sheet row), the **defensive parser**, the **QA gate** (the HTTP node with the LLM-judge questions), and the **threshold node** (the Code node where `AI_MAX`/`TOPIC_MIN`/etc. live). These are the comparison. Note where the model token sits (`model: "<name>"` inside the HTTP node's `jsonBody`) — that string is the only thing that differs per model.

### 2. Build one side-effect-free staging variant per model
POST a NEW workflow per model (never touch production). Take the production nodes by deep copy, then:

- **Swap only the model token** in the generation node's `jsonBody`.
- **Keep the production prompt builder intact**, but replace its data source with fixed constants (the sheet row becomes a literal `const topic = {...}`) so the run needs no upstream state. Do not substitute a short hand-written prompt — the prompt *is* the workload, and a shorter prompt changes which model wins.
- **Drop every side-effect node** (publish, sheet update, notify, upload) — the variant ends at a `Result` Set node that captures the verdict fields.
- **Add a Result node** exposing the gate scores, word count, title, and the model's raw output length, so the comparison data lands in `runData` instead of needing a re-parse.
- Keep `availableInMCP: false` on bench artifacts.

### 3. The trigger problem (read before building the variant)
**A manual trigger cannot be fired through the Public API.** `POST /workflows/{id}/activate` refuses a workflow whose only trigger is `n8n-nodes-base.manualTrigger` — *"Workflow cannot be activated because it has no trigger node. At least one trigger, webhook, or polling node is required."* There is also no `testWebhook` endpoint for manual triggers (405 for POST and PUT). Use a **webhook** node in bench variants:

```json
{"type": "n8n-nodes-base.webhook", "typeVersion": 2,
 "parameters": {"httpMethod": "POST", "path": "<unique-path>", "responseMode": "onReceived", "options": {}}}
```

Then `POST {BASE_URL}/webhook/<path>` starts the run.

### 4. Fire and PROVE a new execution exists
After activate, fire the webhook and verify a **new** execution row appeared — the webhook's `{"message":"Workflow was started"}` is a generic ack and is returned even when the run never starts. Poll `GET /executions?workflowId=X&limit=20`, sort by `startedAt` descending yourself, and take the newest. `limit=1` can hand back an older run, which reads as "no new execution" while a fresh one is sitting in the list.

If the run stops early, read `data.resultData.lastNodeExecuted` and `data.resultData.error` — a run that halts after node 2 with `status: success` is a wiring bug, not a model failure.

### 5. Read the verdict
`GET /executions/{id}?includeData=true` → `data.resultData.runData` maps node name → attempts → `data.main[0][0].json`. The gate's own answers (`answers.<id>.score` / `.noul`) and the threshold node's computed verdict give you the table directly; the model node's `response` length and the parsed title/word count give you the cost and length axes.

### 6. Clean up
Deactivate → `DELETE /api/v1/workflows/{id}` for each bench artifact (allowed for our own staging artifacts). Then **read back production** and confirm it is untouched: same `active`, same `versionCounter`, same `updatedAt`, same model token. Keep the bench variant JSON in the client's `backups/` dir for the audit trail.

## Failure modes (each of these produced a wrong or missing number)

| Symptom | Cause | Fix |
|---|---|---|
| Both variants test the same model | A generator wrote every variant to one shared filename and a `cp` copied the last one | Write each variant to its own path **from its own argument**, then assert the discriminator (`model` token) inside each file before pushing |
| The run stops at node 2, `status: success` | Renaming a node while rebuilding `connections` replaced the whole map — only the renamed node's edge survived | Rewrite only the affected key; after every PUT count `connections` entries + total edges and compare with what you sent |
| `ReferenceError: x is not defined [line N]` on an extracted Code node | The slice kept the script body but cut the preamble that defined the variables | After extracting a node's script, syntax-check it standalone and diff its opening lines against the original node's — carry the definitions across |
| The model node returns an empty response | The prompt builder never ran or produced no `systemPrompt`; the model was handed `undefined` | Read the generation node's input in `runData` and confirm the prompt field is populated before blaming the model |
| The whole harness hangs with no output | Model-API calls had no per-request timeout, so one slow call blocked everything | Give every model call an `AbortController` timeout (~75 s) and a watchdog that prints partial results, then exits |
| A stale run is reported as the new one | Polling used `limit=1` | `limit=20` + sort by `startedAt` desc |
| Runs fail with `Internal Server Error` / `timeout of 300000ms exceeded` while a bench is running | Your own concurrent bench saturated the model API | **Never run two model benchmarks at once.** The failures look like model-quality problems but are pure load artifacts. Fire serially with 20-25 s spacing, and re-run every run that hit an API error — count them as invalid, not as model failures |
| Two bench processes race on the same output file | A previous background bench was never killed | Before starting a bench, `pgrep` for the previous one and kill it. Two processes = double load + clobbered results |

## Variance runs need n≥3 per cell — and re-runs must be serial

A single run per cell proves contract compliance; it cannot measure variance. With n=3 (Blog Writer v3, 2026-10-20) the pass rates were M3.1 Flash 3/4 and GLM 5.3 3/3, and the interesting cell was M3.1's run with `lang=0.42` — just under the 0.5 German-confidence threshold. **A single failed run is ambiguous: model weakness or API hiccup?** Always read the failing execution's per-node error before counting it against the model. If the error is an HTTP 5xx or a client-side timeout, the run is void and must be re-fired, not scored.

The cost of n=3 is wall-clock: each generation is 40-90 s, so 6 runs plus the re-runs of void runs is 15-25 minutes. Run them as one background job that writes each verdict to a file incrementally, so a global timeout never loses completed work.

## Coding-ability benchmarks: grade by execution, not by eye

Prose quality and coding ability are separate axes. To compare coding ability, build a suite of non-trivial tasks, define the expected output with a **reference oracle that you run FIRST** (a self-check mode that validates every expected value before any model call is made), then have each model's code execute in a `vm` sandbox against hidden assertions. A working harness skeleton is in `templates/llm-code-bench.mjs` — copy it and replace the task list.

**Harness rules that prevent fake model failures:**

- Assign the score to `globalThis.__score` — never a bare `__score`. A model answer starting with `"use strict"` makes the whole concatenated script strict, and a bare assignment throws `ReferenceError: __score is not defined`, which reads exactly like "the model defined no function".
- Give the sandbox `console` the full surface (`log, error, warn, info, debug, assert, dir, table, trace, group, groupEnd`). `console.assert is not a function` is a verdict about your stub, not the model.
- Count the required functions in the prompt and name them all ("You MUST define all three: a, b, c"). "Implement TWO functions" followed by three specs produces models that define two.
- Use a **≥600 s per-call timeout** for hard reasoning tasks. Every cell recorded as a failure at 240 s scored PERFECTLY at 600 s.
- A timeout is an unmeasured cell, not a failed cell. Keep a `--only-failed` resume mode that re-runs just the timeout cells and keeps the rest.
- Write one-off probes as `.mjs` **files**, not `node - <<'JS'` heredocs: a heredoc mixing `require()` with top-level `await` dies with `ERR_AMBAGUOUS_MODULE_SYNTAX` and costs a retry.

**Read the failure message before blaming the model.** `__score is not defined`, `console.assert is not a function` and `PARSE/SYNTAX ERROR` are harness verdicts about your own code; a `THREW:` verdict is the model's code; a `TIMEOUT` is unmeasured. Only the last two are evidence about the model.

**Provider response shape:** the API's `stream:false` hangs on long generations, the stream carries reasoning in a separate `thinking` field, and `think:false` is not honoured by every model — read `n8n-builder` → *Ollama Cloud API* for the full rules and their consequences.

## Quick prompt A/B without a bench workflow

For a same-prompt/different-model spot check you can skip the staging bench: call
`https://ollama.com/v1/chat/completions` directly from the box with the instance's Ollama API key
(profile `.env` `OLLAMA_API_KEY`; never print it). Rules:

- `https://api.ollama.com/api/chat` is bot-signature-blocked for script clients (403 error 1010)
  — the `ollama.com/v1` OpenAI-compat host answers the same key.
- The /v1 endpoint can return ONE complete JSON object even with `stream:true` — parse both
  shapes: single `{choices[0].message.content}` and NDJSON `delta.content` accumulation. An empty
  extraction after a fast 2xx is your parser, not the model, until both shapes are tried.
- Reasoning-capable models (kimi family) may return only reasoning deltas under a short cap —
  zero output tokens there is a parser/limit artifact, not a model verdict. A/B the proven
  non-thinking models first and only chase reasoning-stream parsing if the decision needs them.
- This is the contract-compliance/quality look; the full gate-threshold bench above stays the
  tool for shipping decisions.

## Keep the bench auditable: name the authoritative pass

A bench that needs several passes (bug fixes, longer timeouts, a re-run of void cells) leaves several logs behind. **Record which pass is authoritative and why each earlier pass was superseded** — otherwise a reader cannot tell which numbers the verdict rests on, and a superseded pass looks like contradictory data. Ship three things: the final results JSON, a per-pass log list with one line of reason each, and a report section that states explicitly that earlier-pass numbers were used only as evidence for the harness-bug findings.

Keep the superseded logs. They are the evidence for the harness-bug rules above — a rule whose origin is deleted cannot be re-verified.

## Reporting

Give the table, then a one-paragraph verdict naming which model to use where (e.g. "keep the incumbent for the primary path because quality is the product there; use the cheaper model for the regeneration path, where the retry re-sends the whole draft and hook quality matters least"). State the sample size honestly — a single run per cell proves contract compliance and shows the quality delta, it does not measure variance.

Two things a verdict must carry when the models disagree across axes:

- **Name the axis each model wins on.** "Cheaper but 6× the variance" is a decision; "89.9% mean accuracy" alone is not.
- **Say which paths the losing model may still serve.** A model that loses on correctness can still be the right choice for a retry path where the gate re-runs. Ending on "use the better model" without naming the permitted uses throws away the finding.

## The completed verdict for Blog Writer v3 (2026-10-20)

Measured through the live production prompt + the real Jev gate (n=4 M3.1 / n=3 GLM), plus a 5-task execution-graded coding suite (2 runs per cell):

| | M3.1 Flash | GLM 5.3 |
|---|---|---|
| Article gate pass rate | 3/4 (one `lang=0.42` < 0.5) | **3/3** |
| Mean AI-flavor / hook | 0.81 / 2.24 | **0.64 / 2.77** |
| Mean words | 1,401 | **1,544** |
| Coding mean accuracy | 89.9% | **98.5%** |
| Coding stdev | 17.5 pp | **3.0 pp** |
| Coding perfect scores | 6/9 | **8/10** |
| Mean tokens | **21,225** | 32,720 |

**Verdict:** GLM 5.3 = primary generation. M3.1 Flash = regeneration only. **Never** let M3.1 write code that lands in a Code node unreviewed — its average is fine but the tail is not (4/8 on a bug-hunt task, 12/18 on date logic, where GLM never dropped below 92%).

**Two workflow changes this argues for** (not applied): (a) test any model-written Code-node script before deploying it; (b) add a German-confidence floor that regenerates instead of publishing — M3.1's `lang=0.42` run would otherwise have shipped a weak draft.

**The transferable lesson:** a coding benchmark must report the *variance*, not just the mean. A model with a good average and a wide spread is the dangerous one — its failures are invisible until one lands in production. The flash tier's 89.9% average looked acceptable; its 17.5 pp spread is what disqualified it from writing code.
