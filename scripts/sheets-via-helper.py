#!/usr/bin/env python3
"""Fire ONE Google-Sheets values.* call through an n8n instance's Sheets credential.

Agent-side processes hold no Google OAuth token; the n8n instance does
(googleSheetsOAuth2Api credential). This script builds a throwaway [Temp] helper workflow
(webhook -> Code -> HTTP Request with the instance credential), fires it once with the
values-API call, prints the JSON result, and ALWAYS deactivates + deletes the helper.

Usage (from agent code):
    sheets-via-helper.py --base https://n8n.example.com --env /path/.env \
        --method GET --doc <spreadsheetId> \
        --path "/values/%27Tab%27%21A1%3AT50?majorDimension=ROWS"
    sheets-via-helper.py ... --method PUT --doc <id> \
        --path "/values/%27Tab%27%21A1%3AT97?valueInputOption=RAW" \
        --body '{"values": [["cell", "values"], ["row2a", "row2b"]]}'

Rules baked in:
- URL-encode the range yourself: %27 for tab-name quotes, %21 for '!', and include
  ?majorDimension=ROWS (reads) or ?valueInputOption=RAW (writes).
- GET -> sendBody:false; PUT -> sendBody:true + specifyBody:json + jsonBody from the body.
- Activating registers the webhook asynchronously: sleep before firing.
- A values GET/PUT can answer a bare HTTP 500; reads are retried twice with spacing.
  One 500 is a retry signal, never data loss.
- The credential id is discovered via GET /credentials?limit=100 (first
  googleSheetsOAuth2Api credential), or pass --cred-id when an instance has several.

Output: 'RESULT: <json>' on stdout; non-zero exit with 'ERROR ...' on stderr on failure.
The .env file must hold N8N_BASE_URL and N8N_API_KEY; values are used for the call only
and never printed.
"""
import argparse
import hashlib
import json
import re
import sys
import time
import urllib.error
import urllib.request


def load_env(path):
    env = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            m = re.match(r"^([A-Z_0-9]+)=(.*?)\s*$", line)
            if m:
                env[m.group(1)] = m.group(2)
    return env


def api(base, key, method, path, payload=None):
    data = json.dumps(payload, ensure_ascii=False).encode() if payload is not None else b"{}"
    req = urllib.request.Request(
        f"{base}/api/v1/{path}", method=method, data=data,
        headers={"X-N8N-API-KEY": key, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def find_sheets_cred_id(base, key):
    creds = api(base, key, "GET", "credentials?limit=100")
    items = creds.get("data", creds) if isinstance(creds, dict) else creds
    for c in items:
        if isinstance(c, dict) and c.get("type") == "googleSheetsOAuth2Api":
            return c["id"]
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=None, help="n8n host; defaults to $N8N_BASE_URL from --env")
    ap.add_argument("--env", default=".env")
    ap.add_argument("--method", choices=["GET", "PUT"], default="GET")
    ap.add_argument("--doc", required=True, help="spreadsheet id")
    ap.add_argument("--path", required=True, help="URL-encoded values-API path, e.g. /values/...")
    ap.add_argument("--body", default=None, help='JSON body for PUT, e.g. {"values": [[..]]}')
    ap.add_argument("--cred-id", default=None)
    ap.add_argument("--retry-500", type=int, default=3)
    args = ap.parse_args()

    env = load_env(args.env)
    base = (args.base or env.get("N8N_BASE_URL", "")).rstrip("/")
    key = env.get("N8N_API_KEY")
    if not (base and key):
        sys.exit("ERROR need N8N_BASE_URL and N8N_API_KEY in --env (or --base/--env with the key)")
    cred_id = args.cred_id or find_sheets_cred_id(base, key)
    if not cred_id:
        sys.exit("ERROR no googleSheetsOAuth2Api credential found on the instance")

    hex1 = hashlib.sha1(f"{time.time()}|{args.path}".encode()).hexdigest()[:6]
    wh = f"sheets-via-helper-{hex1}"

    js = ("const b = $json.body;\n"
          "return [{ json: { url: 'https://sheets.googleapis.com/v4/spreadsheets/' + b.doc\n"
          "  + b.path, method: b.method, body: b.body || undefined } }];")
    http_params = {"method": "={{ $json.method }}", "url": "={{ $json.url }}",
                   "authentication": "predefinedCredentialType",
                   "nodeCredentialType": "googleSheetsOAuth2Api",
                   "sendBody": False, "options": {"timeout": 60000}}
    if args.method == "PUT":
        http_params.update({"sendBody": True, "specifyBody": "json",
                            "jsonBody": "={{ JSON.stringify($json.body) }}"})

    helper = {
        "name": f"[Temp] – Sheets helper {hex1}",
        "nodes": [
            {"id": "wh", "name": "Get", "type": "n8n-nodes-base.webhook", "typeVersion": 2,
             "position": [400, 300],
             "parameters": {"httpMethod": "POST", "path": wh, "responseMode": "lastNode",
                            "options": {}}},
            {"id": "cd", "name": "Build", "type": "n8n-nodes-base.code", "typeVersion": 2,
             "position": [640, 300], "parameters": {"jsCode": js}},
            {"id": "ht", "name": "Sheets", "type": "n8n-nodes-base.httpRequest", "typeVersion": 4.2,
             "position": [880, 300], "parameters": http_params,
             "credentials": {"googleSheetsOAuth2Api": {"id": cred_id, "name": "Sheets"}}}],
        "connections": {"Get": {"main": [[{"node": "Build", "type": "main", "index": 0}]]},
                         "Build": {"main": [[{"node": "Sheets", "type": "main", "index": 0}]]}},
        "settings": {"executionOrder": "v1"}}

    result, err = None, None
    hid = None
    try:
        hid = api(base, key, "POST", "workflows", helper)["id"]
        api(base, key, "POST", f"workflows/{hid}/activate", {})
        time.sleep(3)
        payload = {"doc": args.doc, "method": args.method, "path": args.path}
        if args.body is not None:
            payload["body"] = json.loads(args.body)
        last = None
        for attempt in range(max(1, args.retry_500)):
            try:
                req = urllib.request.Request(f"{base}/webhook/{wh}", method="POST",
                                             data=json.dumps(payload).encode(),
                                             headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=120) as r:
                    result = json.load(r)
                break
            except urllib.error.HTTPError as e:
                last = e
                if e.code == 500 and attempt + 1 < max(1, args.retry_500):
                    time.sleep(4)
                    continue
                err = f"HTTP {e.code}: {e.read().decode(errors='replace')[:200]}"
        if result is None and err is None and last is not None:
            err = f"HTTP {last.code}"
    finally:
        if hid is not None:
            try:
                api(base, key, "POST", f"workflows/{hid}/deactivate", {})
            except Exception:
                pass
            try:
                api(base, key, "DELETE", f"workflows/{hid}")
            except Exception:
                pass

    if err:
        sys.exit("ERROR " + err)
    print("RESULT:", json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
