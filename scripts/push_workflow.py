#!/usr/bin/env python3
"""Push a workflow payload to a specific n8n workflow id, with verification.

Usage:
    push_workflow.py --workflow-id <id> --payload <file.json> \
        [--env <path>] [--expect-changed "Node A,Node B"]

Why this exists (implements the Safety Protocol step 7 "read-back" as code):
  1. Re-GET the live workflow and keep it as the in-memory pre-change state.
  2. Refuse to push unless the payload matches the TARGET (same id when the
     payload carries one, and always the same workflow name) - a reused
     id-baked script otherwise "succeeds" against the WRONG workflow.
  3. PUT only {name, nodes, connections, settings, description}.
  4. Re-GET and diff node-by-node: assert that the set of nodes that differ
     live is EXACTLY the set that differ between the pre-change state and the
     payload. Drift means something else moved - fail loudly.
  5. Assert connections on live still match the payload.
  6. Print a verdict; non-zero exit on any mismatch.

The workflow id and payload path are ALWAYS parameters (never baked in).
`description` must be a STRING - a null description in the payload makes the
PUT fail with `request/body/description must be string`; set it to "" or a
real description rather than leaving it null.
"""
import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request

ALLOWED_TOP_LEVEL = {"name", "nodes", "connections", "settings", "description"}


def load_env(path):
    env = {}
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            m = re.match(r"^([A-Z_0-9]+)=(.*?)\s*$", line)
            if m:
                env[m.group(1)] = m.group(2)
    return env


def api(base, key, method, path, payload=None):
    data = json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None
    req = urllib.request.Request(
        f"{base}/api/v1/{path}", method=method, data=data,
        headers={"X-N8N-API-KEY": key, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as exc:
        body = exc.read().decode(errors="replace")
        raise SystemExit(f"ERROR HTTP {exc.code} on {method} {path}: {body[:500]}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workflow-id", required=True)
    ap.add_argument("--payload", required=True)
    ap.add_argument("--env", default=os.path.expanduser(
        "~/.hermes/profiles/n8n-engineer/.env"))
    ap.add_argument("--expect-changed", default=None,
                    help="Comma-separated node names that are allowed to differ.")
    args = ap.parse_args()

    env = load_env(args.env)
    base = env.get("N8N_BASE_URL", "").rstrip("/")
    key = env.get("N8N_API_KEY")
    if not (base and key):
        sys.exit("ERROR need N8N_BASE_URL and N8N_API_KEY in --env")

    wf_id = args.workflow_id
    with open(args.payload, encoding="utf-8") as fh:
        payload = json.load(fh)

    # --- Step 1: fresh live state (never patch from a stale copy) ---
    live_before = api(base, key, "GET", f"workflows/{wf_id}")

    # --- Step 2: payload-vs-target guard ---
    if payload.get("id") and payload["id"] != wf_id:
        sys.exit(f"ERROR payload id {payload['id']} != target {wf_id}")
    if payload.get("name") != live_before.get("name"):
        sys.exit(f"ERROR payload name {payload.get('name')!r} != live name "
                 f"{live_before.get('name')!r} - refusing to PUT")
    if payload.get("description") is None:
        sys.exit("ERROR payload description is null - the PUT would fail with "
                 "'request/body/description must be string'; set it to a string")
    print(f"[guard] target={wf_id} name={live_before['name']!r} payload matches")

    body = {k: v for k, v in payload.items() if k in ALLOWED_TOP_LEVEL}
    extra = set(payload.keys()) - ALLOWED_TOP_LEVEL
    if extra:
        print(f"[warn] dropping non-pushable keys: {sorted(extra)}")

    # --- Step 3: PUT ---
    result = api(base, key, "PUT", f"workflows/{wf_id}", body)
    print(f"[push] PUT ok -> id={result.get('id')} active={result.get('active')}")

    # --- Step 4: read-back + diff ---
    live_after = api(base, key, "GET", f"workflows/{wf_id}")

    before_nodes = {n["name"]: n for n in live_before.get("nodes", [])}
    after_nodes = {n["name"]: n for n in live_after.get("nodes", [])}
    payload_nodes = {n["name"]: n for n in body["nodes"]}

    if sorted(before_nodes) != sorted(after_nodes):
        sys.exit(f"ERROR node set changed live: {sorted(before_nodes)} -> {sorted(after_nodes)}")

    live_diff = {k for k in before_nodes if before_nodes[k] != after_nodes[k]}
    payload_diff = {k for k in before_nodes if before_nodes[k] != payload_nodes.get(k)}

    print(f"[diff] nodes differing live vs pre-push : {sorted(live_diff)}")
    print(f"[diff] nodes differing payload vs pre-push: {sorted(payload_diff)}")

    if payload_diff != live_diff:
        sys.exit(f"ERROR drift: payload intended {sorted(payload_diff)} "
                 f"but live changed {sorted(live_diff)}")

    if live_after.get("connections") != body["connections"]:
        sys.exit("ERROR connections on live do not match the payload")
    print("[diff] connections identical to payload")

    if args.expect_changed:
        expected = {s.strip() for s in args.expect_changed.split(",") if s.strip()}
        if live_diff != expected:
            sys.exit(f"ERROR expected changed nodes {sorted(expected)}, got {sorted(live_diff)}")
        print(f"[diff] changed set == expected {sorted(expected)}")

    print("[ok] VERIFIED: only the intended nodes changed; connections intact")


if __name__ == "__main__":
    main()
