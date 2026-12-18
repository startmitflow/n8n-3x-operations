// llm-code-bench.mjs — execution-graded LLM coding benchmark
//
// Purpose: compare two models on CODING ability, separately from prose quality.
// Each model's code is executed in a vm sandbox against hidden assertions.
//
// This file is a TEMPLATE. Replace TASKS with your own task list and keep the
// harness scaffolding unchanged — every rule below exists because its absence
// produced a wrong verdict.
//
// Run:
//   node llm-code-bench.mjs --selfcheck     validate the oracle only, no model calls
//   node llm-code-bench.mjs                 run every cell
//   node llm-code-bench.mjs --resume        skip cells already in the results file
//   node llm-code-bench.mjs --resume --only-failed   re-run only TIMEOUT cells
//
// Env:
//   BENCH_CALL_TIMEOUT  per-call ms (default 240000; use >=600000 for hard reasoning tasks)
//   OLLAMA_API_KEY      bearer token
//   LLM_BENCH_ENDPOINT  default https://api.ollama.com/api/generate
//   LLM_BENCH_MODELS    comma-separated, default minimax-m3.1-flash,glm-5.3
//   LLM_BENCH_RESULTS   default ./coding-bench.json
//
// ── HOW TO ADD A TASK ──────────────────────────────────────────────────────────
// Each task needs four fields:
//   id        unique label, e.g. 'T2-iso-week'
//   probeFn   the function name the model must define (used for the parse pre-flight)
//   prompt    the text sent to the model — name EVERY required function and count
//             them correctly ("You MUST define all three: a, b, c")
//   oracle    a reference implementation, used ONLY by --selfcheck to prove the
//             expectations are right before any model call is made
//   harness   the assertions run against the MODEL's code. It is never sent to
//             the model. Use the helpers provided by the prelude:
//               __t(name, actual, expected)   assert equality
//               __eq(a, b)                    JSON-based equality helper
//             The helpers are __-prefixed on purpose: the model's code shares the
//             same script scope, so a plain `results` or `t` would collide with a
//             model that happens to declare the same name.
// ───────────────────────────────────────────────────────────────────────────────

import fs from 'node:fs';
import vm from 'node:vm';

const KEY = process.env.OLLAMA_API_KEY;
const ENDPOINT = process.env.LLM_BENCH_ENDPOINT || 'https://api.ollama.com/api/generate';
const MODELS = (process.env.LLM_BENCH_MODELS || 'minimax-m3.1-flash,glm-5.3').split(',');
const RUNS = 2;
const CALL_TIMEOUT = parseInt(process.env.BENCH_CALL_TIMEOUT || '240000', 10);
const RESULTS_FILE = process.env.LLM_BENCH_RESULTS || './coding-bench.json';

const TASKS = [
  {
    id: 'T1-merge-rows',
    probeFn: 'mergeRows',
    prompt: `Implement a single JavaScript function:

function mergeRows(rows)

rows is an array of objects with at least { id, updated, ... }.
Return one object per id: the newest row wins, but values missing on the newest row
are filled from older rows with the same id.`,
    oracle: `
function mergeRows(rows) {
  const byId = new Map();
  for (const r of rows) {
    const prev = byId.get(r.id);
    if (!prev) { byId.set(r.id, { ...r }); continue; }
    if (r.updated > prev.updated) {
      byId.set(r.id, { ...prev, ...r });
    } else {
      for (const k of Object.keys(r)) if (prev[k] === undefined) prev[k] = r[k];
    }
  }
  return [...byId.values()];
}`,
    harness: `
  __t('single row', mergeRows([{ id: 'a', updated: '2024-01-01', v: 1 }]), [{ id: 'a', updated: '2024-01-01', v: 1 }]);
  __t('newest wins', mergeRows([
      { id: 'a', updated: '2024-01-01', v: 1 },
      { id: 'a', updated: '2024-02-01', v: 2 }]), [{ id: 'a', updated: '2024-02-01', v: 2 }]);
  __t('fills missing', mergeRows([
      { id: 'a', updated: '2024-01-01', v: 1, extra: 'x' },
      { id: 'a', updated: '2024-02-01' }]), [{ id: 'a', updated: '2024-02-01', v: 1, extra: 'x' }]);
  __t('two ids', mergeRows([
      { id: 'a', updated: '2024-01-01' },
      { id: 'b', updated: '2024-01-01' }]).length, 2);`,
  },
];

// ─────────────────────────────────────────────────────────── harness parts
// Prelude runs BEFORE the task harness (it defines the helpers the task uses).
function prelude() {
  return `
  function __eq(a, b) { return JSON.stringify(a) === JSON.stringify(b); }
  const __results = [];
  function __t(name, actual, expected) {
    __results.push({ name: name, pass: __eq(actual, expected), actual: actual, expected: expected });
  }`;
}

// Epilogue runs AFTER the task harness (it reads the accumulated results).
function epilogue() {
  return `
  // Assign to globalThis, never a bare identifier. A model answer starting with
  // "use strict" makes the whole script strict, and a bare assignment throws
  // ReferenceError: __score is not defined — which reads like "no function defined".
  globalThis.__score = {
    passed: __results.filter(function (r) { return r.pass; }).length,
    total: __results.length,
    details: __results
  };`;
}

// Full console surface — a stub missing console.assert marks correct code as broken.
const consoleStub = {
  log() {}, error() {}, warn() {}, info() {}, debug() {},
  assert() {}, dir() {}, table() {}, trace() {}, group() {}, groupEnd() {},
};

function extractCode(text) {
  const fenced = text.match(/```(?:javascript|js)?\s*([\s\S]*?)```/i);
  const code = fenced ? fenced[1] : text;
  return code.replace(/^\s*```[a-z]*\s*$/i, '').trim();
}

function scoreCode(code, task) {
  // Pre-flight: does the model code alone parse and terminate? A syntax error in
  // the model's answer must be reported as PARSE/SYNTAX ERROR, and a script that
  // never terminates as TIMEOUT — never both, or the label misleads the reader.
  try {
    vm.runInContext(
      code + '\n;globalThis.__probe = (typeof ' + (task.probeFn || 'undefined') + ');',
      vm.createContext({ console: consoleStub }),
      { timeout: 2000 },
    );
  } catch (pe) {
    const msg = String(pe && pe.message ? pe.message : pe);
    const label = /timed out|timeout/i.test(msg) ? 'TIMEOUT in model code' : 'PARSE/SYNTAX ERROR';
    return { ok: false, error: label + ': ' + msg.slice(0, 160) };
  }
  const ctx = vm.createContext({ console: consoleStub });
  try {
    vm.runInContext(code + '\n' + prelude() + '\n' + task.harness + '\n' + epilogue(), ctx, { timeout: 5000 });
    const score = ctx.__score;
    if (!score) return { ok: false, error: 'NO_SCORE: model code did not define the expected function' };
    return { ok: true, score };
  } catch (e) {
    return { ok: false, error: 'THREW: ' + String(e && e.message ? e.message : e).slice(0, 180) };
  }
}

// ─────────────────────────────────────────────────────────── model call
// stream:true is mandatory. stream:false hangs on long generations.
async function callModel(model, prompt, temperature = 0.2, timeoutMs = CALL_TIMEOUT) {
  const ac = new AbortController();
  const to = setTimeout(() => ac.abort(), timeoutMs);
  const t0 = Date.now();
  try {
    const res = await fetch(ENDPOINT, {
      method: 'POST',
      signal: ac.signal,
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${KEY}` },
      body: JSON.stringify({ model, prompt, stream: true, options: { temperature } }),
    });
    if (!res.ok) {
      return { ok: false, error: `HTTP ${res.status}: ${(await res.text()).slice(0, 150)}`, ms: Date.now() - t0 };
    }
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = '', text = '', evalTokens = 0, thinkChars = 0, firstRespMs = null;
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let i;
      while ((i = buf.indexOf('\n')) !== -1) {
        const line = buf.slice(0, i).trim();
        buf = buf.slice(i + 1);
        if (!line) continue;
        try {
          const j = JSON.parse(line);
          if (j.response) { text += j.response; if (firstRespMs === null) firstRespMs = Date.now() - t0; }
          if (j.thinking) thinkChars += j.thinking.length;
          if (typeof j.eval_count === 'number') evalTokens = j.eval_count;
        } catch { /* partial line */ }
      }
    }
    return { ok: true, text, ms: Date.now() - t0, evalTokens, thinkChars, firstRespMs };
  } catch (e) {
    return {
      ok: false,
      error: e.name === 'AbortError' ? `TIMEOUT ${timeoutMs}ms` : String(e).slice(0, 150),
      ms: Date.now() - t0,
    };
  } finally { clearTimeout(to); }
}

// ─────────────────────────────────────────────────────────── runner
function selfcheck() {
  let failed = 0;
  for (const task of TASKS) {
    const r = scoreCode(task.oracle, task);
    const ok = r.ok && r.score.passed === r.score.total;
    if (!ok) failed++;
    const detail = r.ok ? `${r.score.passed}/${r.score.total}` : 'ORACLE BROKEN — ' + r.error;
    console.log(`  ${task.id}: ${detail} oracle tests pass`);
  }
  console.log(failed
    ? '  → oracle is NOT self-consistent, fix the expectations'
    : '  → oracle is self-consistent; test expectations are valid');
  return failed === 0;
}

async function main() {
  if (process.argv.includes('--selfcheck')) {
    process.exit(selfcheck() ? 0 : 1);
  }
  if (!KEY) { console.error('OLLAMA_API_KEY is not set'); process.exit(1); }

  let results = [];
  if (process.argv.includes('--resume') && fs.existsSync(RESULTS_FILE)) {
    try { results = JSON.parse(fs.readFileSync(RESULTS_FILE, 'utf8')); } catch { results = []; }
  }
  if (process.argv.includes('--only-failed')) {
    const before = results.length;
    results = results.filter(r => !(r.error && String(r.error).includes('TIMEOUT')));
    console.log(`── ONLY-FAILED: dropped ${before - results.length} timeout rows, keeping ${results.length}`);
  }
  const done = new Set(results.map(r => r.task + '|' + r.model + '|' + r.run));

  for (const task of TASKS) {
    for (const model of MODELS) {
      for (let run = 1; run <= RUNS; run++) {
        const key = task.id + '|' + model + '|' + run;
        if (done.has(key)) { console.log(`  ${task.id} | ${model} | run ${run}: SKIP (already have)`); continue; }
        const o = await callModel(model, task.prompt);
        if (!o.ok) {
          console.log(`  ${task.id} | ${model} | run ${run}: CALL FAILED (${o.error})`);
          results.push({ task: task.id, model, run, error: o.error, ms: o.ms, evalTokens: 0 });
        } else {
          const code = extractCode(o.text);
          const r = scoreCode(code, task);
          const sc = r.ok ? `${r.score.passed}/${r.score.total}` : `ERR(${r.error})`;
          console.log(`  ${task.id} | ${model} | run ${run}: ${sc} | ${o.ms}ms | ${o.evalTokens} tok | think=${o.thinkChars}`);
          results.push({
            task: task.id, model, run,
            passed: r.ok ? r.score.passed : 0,
            total: r.ok ? r.score.total : 0,
            failures: r.ok ? r.score.details.filter(d => !d.pass).map(d => d.name) : [],
            error: r.ok ? null : r.error,
            codeSample: r.ok ? '' : code.slice(0, 1200),
            ms: o.ms, evalTokens: o.evalTokens, thinkChars: o.thinkChars, firstRespMs: o.firstRespMs,
          });
        }
        // Write after EVERY cell so a global timeout never loses completed work.
        fs.writeFileSync(RESULTS_FILE, JSON.stringify(results, null, 2));
        await new Promise(r => setTimeout(r, 2000));  // spacing — never saturate the API
      }
    }
  }

  console.log('\n════════════ SUMMARY ════════════\n');
  for (const model of MODELS) {
    const rows = results.filter(r => r.model === model);
    const scored = rows.filter(r => !r.error && r.total);
    const p = scored.reduce((a, r) => a + r.passed, 0);
    const t = scored.reduce((a, r) => a + r.total, 0);
    const toks = rows.map(r => r.evalTokens || 0);
    const ms = rows.map(r => r.ms || 0);
    const avgMs = ms.length ? Math.round(ms.reduce((a, b) => a + b, 0) / ms.length) : 0;
    const avgTok = toks.length ? Math.round(toks.reduce((a, b) => a + b, 0) / toks.length) : 0;
    console.log(`${model}: ${p}/${t} assertions passed | ${scored.length}/${rows.length} runs produced runnable code | avg ${avgMs}ms | avg ${avgTok} out-tok`);
    for (const task of TASKS) {
      const tr = scored.filter(r => r.task === task.id);
      if (!tr.length) continue;
      const tp = tr.reduce((a, r) => a + r.passed, 0);
      const tt = tr.reduce((a, r) => a + r.total, 0);
      const failed = rows.filter(r => r.task === task.id && r.error).length;
      console.log(`   ${task.id.padEnd(20)} ${tp}/${tt}` + (failed ? `  (${failed} run(s) failed)` : ''));
    }
    console.log('');
  }
  console.log(`WROTE ${RESULTS_FILE}`);
}

main();
