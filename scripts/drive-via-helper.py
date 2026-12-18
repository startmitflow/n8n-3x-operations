#!/usr/bin/env python3
"""Fire ONE Google-Drive v3 call through an n8n instance's Drive credential.

Same pattern as sheets-via-helper.py, but for Drive. The agent side holds no
Google OAuth token; the n8n instance does (googleDriveOAuth2Api credential).
This builds a throwaway [Temp] helper workflow
(webhook -> Code -> HTTP Request with the instance credential), fires it once
with the Drive-API call, prints the JSON result, and ALWAYS deactivates +
deletes the helper.

Usage:
    drive-via-helper.py --env /path/.env \
        --method GET --path "/files?q=name%20contains%20%27AI-Digest-%27%20and%20trashed%20%3D%20false&fields=files(id,name,createdTime)"
    drive-via-helper.py ... --method GET --path "/files/<id>?alt=media" --raw

The Drive API base is https://www.googleapis.com/drive/v3
Output: 'RESULT: <json>' on stdout; non-zero exit with 'ERROR ...' on stderr.

URL SHAPE - the forms that work, and the one that does not:
    /files?q=...                                  -> JSON listing  (works)
    /files/<fileId>?alt=media                     -> file CONTENT   (works)
    /files/<fileId>/alt=media                     -> HTTP 500       (alt=media is a QUERY param)
    /files/<fileId>?alt=media  + responseFormat text  -> returns the raw text

Copy the exact URL form out of a production node instead of constructing one:
the digest workflow's download node uses
    https://www.googleapis.com/drive/v3/files/<id>?alt=media
"""
import argparse
import hashlib
import json
import re
import sys
import time
import urllib.error
import urllib.request

DRIVE_BASE = "https://www.googleapis.com/drive/v3"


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


def find_drive_cred_id(base, key):
    creds = api(base, key, "GET", "credentials?limit=100")
    items = creds.get("data", creds) if isinstance(creds, dict) else creds
    for c in items:
        if isinstance(c, dict) and c.get("type") == "googleDriveOAuth2Api":
            return c["id"]
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=None, help="n8n host; defaults to $N8N_BASE_URL")
    ap.add_argument("--env", default=".env")
    ap.add_argument("--method", choices=["GET", "POST", "PATCH", "DELETE"], default="GET")
    ap.add_argument("--path", required=True, help="Drive-API path, e.g. /files?q=...")
    ap.add_argument("--body", default=None, help="JSON body for POST/PATCH")
    ap.add_argument("--cred-id", default=None)
    ap.add_argument("--retry-500", type=int, default=3)
    ap.add_argument("--raw", action="store_true",
                    help="print a text body verbatim instead of JSON")
    args = ap.parse_args()

    env = load_env(args.env)
    base = (args.base or env.get("N8N_BASE_URL", "")).rstrip("/")
    key = env.get("N8N_API_KEY")
    if not (base and key):
        sys.exit("ERROR need N8N_BASE_URL and N8N_API_KEY in --env (or --base/--env with the key)")
    cred_id = args.cred_id or find_drive_cred_id(base, key)
    if not cred_id:
        sys.exit("ERROR no googleDriveOAuth2Api credential found on the instance")

    hex1 = hashlib.sha1(f"{time.time()}|{args.path}".encode()).hexdigest()[:6]
    wh = f"drive-via-helper-{hex1}"

    js = ("const b = $json.body;\n"
          "return [{ json: { url: '" + DRIVE_BASE + "' + b.path, method: b.method,\n"
          "  body: b.body || undefined } }];")
    http_params = {"method": "={{ $json.method }}", "url": "={{ $json.url }}",
                   "authentication": "predefinedCredentialType",
                   "nodeCredentialType": "googleDriveOAuth2Api",
                   "sendBody": False, "options": {"timeout": 60000}}
    if args.method in ("POST", "PATCH"):
        http_params.update({"sendBody": True, "specifyBody": "json",
                            "jsonBody": "={{ JSON.stringify($json.body) }}"})

    helper = {
        "name": f"[Temp] – Drive helper {hex1}",
        "nodes": [
            {"id": "wh", "name": "Get", "type": "n8n-nodes-base.webhook", "typeVersion": 2,
             "position": [400, 300],
             "parameters": {"httpMethod": "POST", "path": wh, "responseMode": "lastNode",
                            "options": {}}},
            {"id": "cd", "name": "Build", "type": "n8n-nodes-base.code", "typeVersion": 2,
             "position": [640, 300], "parameters": {"jsCode": js}},
            {"id": "ht", "name": "Drive", "type": "n8n-nodes-base.httpRequest", "typeVersion": 4.2,
             "position": [880, 300], "parameters": http_params,
             "credentials": {"googleDriveOAuth2Api": {"id": cred_id, "name": "Drive"}}}],
        "connections": {"Get": {"main": [[{"node": "Build", "type": "main", "index": 0}]]},
                         "Build": {"main": [[{"node": "Drive", "type": "main", "index": 0}]]}},
        "settings": {"executionOrder": "v1"}}

    result, err = None, None
    hid = None
    try:
        hid = api(base, key, "POST", "workflows", helper)["id"]
        api(base, key, "POST", f"workflows/{hid}/activate", {})
        time.sleep(3)
        payload = {"method": args.method, "path": args.path}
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
    if args.raw and isinstance(result, str):
        print("RESULT:", result)
    else:
        print("RESULT:", json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
