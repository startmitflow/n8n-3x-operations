#!/usr/bin/env node
/**
 * Offline gate for a `toolCode` node's jsCode (n8n 3.x agent tool).
 *
 * The n8n Code sandbox runs user code inside an ASYNC function whose `this` is
 * the sandbox instance, and the LLM's tool-call arguments arrive as a free
 * variable named `query`. This harness reproduces that scope so you can assert
 * the two things MCP validation cannot: the return value is a STRING, and the
 * request body is well formed for EVERY argument shape the LLM might use.
 *
 * Usage:  node toolcode_harness.js <workflow-dir-or-json> [...]
 *          workflow-dir  = a dir of workflow JSON files (node types are read
 *                          from each file's nodes[])
 *          workflow-json = one workflow JSON file
 *
 * Exit code 0 = all cases passed.
 */
const fs = require('fs');
const path = require('path');

const TOOL_TYPE = '@n8n/n8n-nodes-langchain.toolCode';

// Argument shapes an LLM actually produces. A naive `query` -> string send
// produces an HTTP 422 on the target API when the value arrives nested.
const CASES = [
  ['plain string', 'Was kostet die Beratung?'],
  ['wrapped some_input', { some_input: 'Was kostet die Beratung?' }],
  ['wrapped input', { input: 'Wert X' }],
  ['wrapped value', { value: 'Wert V' }],
  ['wrapped text', { text: 'Wert T' }],
  ['schema-named key', { query: 'Wert Y' }],
  ['multi-arg object', { xml: '<x/>', case_ref: '12345678901' }],
  ['null', null],
];

function workflowsFrom(argv) {
  const out = [];
  for (const arg of argv) {
    const st = fs.statSync(arg);
    if (st.isDirectory()) {
      for (const f of fs.readdirSync(arg)) {
        if (!f.endsWith('.json') || f.endsWith('.validate.json')) continue;
        out.push(path.join(arg, f));
      }
    } else {
      out.push(arg);
    }
  }
  return out;
}

async function run() {
  const files = workflowsFrom(process.argv.slice(2));
  if (!files.length) {
    console.error('usage: node toolcode_harness.js <workflow-dir-or-json> [...]');
    process.exit(2);
  }

  let failures = 0;
  let checked = 0;

  for (const file of files) {
    const wf = JSON.parse(fs.readFileSync(file, 'utf8'));
    const tools = (wf.nodes || []).filter(n => n.type === TOOL_TYPE);
    if (!tools.length) continue;

    for (const node of tools) {
      const code = node.parameters.jsCode;
      if (!code) {
        console.log(`  ${node.name}: NO jsCode — FAIL`);
        failures++;
        continue;
      }
      console.log(`\n=== ${node.name}  (${wf.name}) ===`);

      for (const [label, q] of CASES) {
        checked++;
        const captured = [];
        const httpStub = async (opts) => {
          captured.push(opts);
          return { ok: true, url: opts.url, body: opts.body, headers: opts.headers };
        };
        try {
          // n8n Code sandbox: user code inside an ASYNC function; `this` = ctx
          const body = new Function('query', 'return (async () => { ' + code + ' })();');
          const ctx = { helpers: { httpRequest: httpStub } };
          const out = await body.call(ctx, q);

          const isStr = typeof out === 'string';
          const sent = captured[0] ? String(captured[0].body) : 'NO REQUEST SENT';
          const hdrs = captured[0] ? Object.keys(captured[0].headers || {}).join(',') : '';

          if (!isStr) {
            console.log(`  [${label}] !! NOT A STRING (${typeof out}) — FAIL`);
            failures++;
            continue;
          }
          if (!captured.length) {
            console.log(`  [${label}] !! no HTTP request was made — FAIL`);
            failures++;
            continue;
          }
          let parsed = true;
          try { JSON.parse(captured[0].body); } catch (e) { parsed = false; }
          if (!parsed) {
            console.log(`  [${label}] !! body is not valid JSON — FAIL`);
            console.log(`      body: ${sent.slice(0, 200)}`);
            failures++;
            continue;
          }
          console.log(`  [${label}] OK  len=${out.length}  headers=${hdrs}  body=${sent.slice(0, 110)}`);
        } catch (e) {
          console.log(`  [${label}] THREW: ${e.message.slice(0, 180)} — FAIL`);
          failures++;
        }
      }
    }
  }

  console.log(`\ncases checked: ${checked}  failures: ${failures}`);
  process.exit(failures ? 1 : 0);
}

run().catch(e => { console.error(e); process.exit(1); });
