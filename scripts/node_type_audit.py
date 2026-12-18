#!/usr/bin/env python3
"""Verify a n8n major-version upgrade by asking the TARGET IMAGE what it ships.

A hand-written removal list produces false positives: nodes that were believed
removed still ship in the new major and are running normally, which makes
healthy ACTIVE workflows look broken.

This script:
  1. lists the node directories the target image ships (base + langchain),
  2. reads the node types the instance's workflows actually use,
  3. reports the types that are USED but NOT shipped by the target image.

Usage:
    python3 node_type_audit.py <workflows.json> [target-image]
      workflows.json  = the raw body of GET /api/v1/workflows?limit=200
                       (a list, or {"data": [...]})
      target-image    = e.g. n8nio/n8n:3.7.2   (default)

The image probe runs over `docker run --rm --entrypoint node <image> -e ...`,
so run it where docker + the image are available (the n8n host).
Exit code 0 = every used node type is shipped by the target image.
"""
import json
import subprocess
import sys

DEFAULT_IMAGE = "n8nio/n8n:3.7.2"

PROBE = r"""
const fs=require('fs'),path=require('path');
const roots=[
 '/usr/local/lib/node_modules/n8n/node_modules/n8n-nodes-base/dist/nodes',
 '/usr/local/lib/node_modules/n8n/node_modules/@n8n/n8n-nodes-langchain/dist/nodes'];
const out={};
for(const r of roots){
  if(!fs.existsSync(r)) continue;
  const pkg=r.split('/').slice(-2)[0]==='dist' ? r.split('/').slice(-3)[0] : r.split('/').slice(-2)[0];
  out[pkg]=fs.readdirSync(r).filter(x=>!x.startsWith('.')).sort();
}
console.log(JSON.stringify(out));
"""


def shipped(image):
    r = subprocess.run(
        ["docker", "run", "--rm", "--entrypoint", "node", image, "-e", PROBE],
        capture_output=True, text=True,
    )
    if r.returncode != 0:
        sys.exit(f"image probe failed for {image}:\n{r.stderr[:600]}")
    return json.loads(r.stdout.strip().splitlines()[-1])


def used_types(workflows):
    used = {}
    for w in workflows:
        for n in w.get("nodes", []):
            t = n.get("type")
            if not t:
                continue
            e = used.setdefault(t, {"count": 0, "active": 0, "where": []})
            e["count"] += 1
            if w.get("active"):
                e["active"] += 1
            if len(e["where"]) < 3:
                e["where"].append(f"{w.get('name')} :: {n.get('name')}")
    return used


def dir_to_type(name):
    """Map a node DIRECTORY name to the node TYPE string(s) it can provide."""
    return {
        "HttpRequest": "n8n-nodes-base.httpRequest",
        "Code": "n8n-nodes-base.code",
        "Schedule": "n8n-nodes-base.scheduleTrigger",
        "EditImage": "n8n-nodes-base.editImage",
        "ExtractFromFile": "n8n-nodes-base.extractFromFile",
        "Telegram": "n8n-nodes-base.telegram",
        "TelegramTrigger": "n8n-nodes-base.telegramTrigger",
        "WhatsApp": "n8n-nodes-base.whatsApp",
        "WhatsAppTrigger": "n8n-nodes-base.whatsAppTrigger",
        "GoogleSheets": "n8n-nodes-base.googleSheets",
        "GoogleDrive": "n8n-nodes-base.googleDrive",
        "GoogleDriveTrigger": "n8n-nodes-base.googleDriveTrigger",
        "GoogleSheetsTool": "n8n-nodes-base.googleSheetsTool",
        "GoogleCalendarTool": "n8n-nodes-base.googleCalendarTool",
        "Wordpress": "n8n-nodes-base.wordpress",
        "RssFeedRead": "n8n-nodes-base.rssFeedRead",
        "DataTable": "n8n-nodes-base.dataTable",
        "Postgres": "n8n-nodes-base.postgres",
        "ErrorTrigger": "n8n-nodes-base.errorTrigger",
        "ExecuteWorkflow": "n8n-nodes-base.executeWorkflow",
        "ExecuteWorkflowTrigger": "n8n-nodes-base.executeWorkflowTrigger",
        "ManualTrigger": "n8n-nodes-base.manualTrigger",
        "RespondToWebhook": "n8n-nodes-base.respondToWebhook",
        "Webhook": "n8n-nodes-base.webhook",
        "Wait": "n8n-nodes-base.wait",
        "Merge": "n8n-nodes-base.merge",
        "SplitInBatches": "n8n-nodes-base.splitInBatches",
        "SplitOut": "n8n-nodes-base.splitOut",
        "Switch": "n8n-nodes-base.switch",
        "If": "n8n-nodes-base.if",
        "Set": "n8n-nodes-base.set",
        "NoOp": "n8n-nodes-base.noOp",
        "StickyNote": "n8n-nodes-base.stickyNote",
        "Twitter": "n8n-nodes-base.twitter",
        "EmailSend": "n8n-nodes-base.emailSend",
        "ConvertToFile": "n8n-nodes-base.convertToFile",
        "Facebook": "n8n-nodes-base.facebookGraphApi",
    }


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    wf_path = sys.argv[1]
    image = sys.argv[2] if len(sys.argv) > 2 else DEFAULT_IMAGE

    raw = json.load(open(wf_path))
    workflows = raw["data"] if isinstance(raw, dict) else raw
    used = used_types(workflows)

    ship = shipped(image)
    base_dirs = set(ship.get("n8n-nodes-base", []))
    lc_dirs = set(ship.get("@n8n/n8n-nodes-langchain", []))

    provided = set(dir_to_type().values())
    for d in base_dirs:
        provided.add("n8n-nodes-base." + d)
    for d in lc_dirs:
        provided.add("@n8n/n8n-nodes-langchain." + d)

    print(f"target image: {image}")
    print(f"  base node dirs shipped     : {len(base_dirs)}")
    print(f"  langchain node dirs shipped: {len(lc_dirs)}")
    print(f"  distinct node types in use : {len(used)}")
    print()

    missing = []
    for t, info in sorted(used.items()):
        base = t.split(".")[-1]
        if t in provided or base in provided:
            continue
        # langchain tools are named toolXxx in the dir but typed toolXxx
        if "@n8n/n8n-nodes-langchain." + base in provided:
            continue
        missing.append((t, info))

    print("=== node types USED but NOT shipped by the target image ===")
    if not missing:
        print("  NONE — every node type used by the workflows is available.")
    for t, info in missing:
        print(f"  {t}   ({info['count']} uses, {info['active']} in ACTIVE workflows)")
        for w in info["where"]:
            print(f"      {w}")

    print()
    print("=== node types in use, with ACTIVE usage (these MUST resolve at runtime) ===")
    for t, info in sorted(used.items(), key=lambda kv: -kv[1]["active"]):
        flag = "ACTIVE" if info["active"] else "  -   "
        print(f"  {flag} {t:<54}{info['count']} uses")

    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
