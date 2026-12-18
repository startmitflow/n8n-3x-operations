#!/usr/bin/env python3
"""$('...') reference audit for an n8n workflow JSON (Public-API payload or export).

Verifies every $('Node Name') reference is an ANCESTOR of its user on ALL paths
from the trigger: enumerate simple paths (one visit per node, back-edges safe)
from the workflow's trigger to each referencing node; a reference is safe iff
the referenced node appears EARLIER on every such path.

Catches the three silent killers of edited workflows:
- references to nodes that were disabled/renamed/removed (they throw
  "Node 'X' hasn't been executed" at runtime, NOT at validation time)
- shared terminal nodes reached from multiple branches referencing a node that
  ran on only SOME branches (fragile)
- dangling connection endpoints (a renamed source/target leaves dead edges)

Usage: python3 audit_refs_paths.py <workflow.json>   [exit 0 = safe, 1 = unsafe, 2 = no trigger]
"""
import json, re, sys

if len(sys.argv) < 2:
    print(__doc__)
    sys.exit(2)
d = json.load(open(sys.argv[1]))
conns = d['connections']
node_list = d['nodes']
nodes = {n['name']: n for n in node_list}

succ = {}
for src, spec in conns.items():
    outs = [c['node'] for br in (spec.get('main') or []) for c in (br or [])]
    succ[src] = outs

# structural check: every connection endpoint must be a real node
bad = 0
for src, spec in conns.items():
    if src not in nodes:
        print('MISSING SOURCE:', src); bad += 1
    for br in (spec.get('main') or []):
        for c in (br or []):
            if c['node'] not in nodes:
                print(f'MISSING TARGET: {src} -> {c["node"]}'); bad += 1
print(f'nodes: {len(node_list)} | dangling connection endpoints: {bad}')

# derive the entry point (manual or execute-workflow trigger)
START = next((n['name'] for n in node_list
              if 'manualTrigger' in n['type'] or 'executeWorkflowTrigger' in n['type']), None)
if START is None:
    print('NO TRIGGER NODE FOUND')
    sys.exit(2)
print('start trigger:', START)
print()


def path_sets(target, max_paths=200):
    """All simple paths START -> target (cycle-limited); returns the path prefixes."""
    results, stack = [], [(START, [START])]
    while stack:
        cur, path = stack.pop()
        if cur == target:
            results.append(path)
            if len(results) >= max_paths:
                return results
            continue
        for t in succ.get(cur, ()):
            if t in path:
                continue
            stack.append((t, path + [t]))
    return results


def strip_comments(text):
    """Work on the JSON-escaped string; \\n is a real break. Comments quoted inside
    JS strings look like $('...') references - removing comment lines avoids
    false positives from prose mentions."""
    text = text.replace('\\n', '\n')
    text = re.sub(r'/\*[\s\S]*?\*/', ' ', text)
    text = re.sub(r'(?m)^\s*//.*$', ' ', text)
    return text


print('=== ANCESTOR SAFETY (simple paths, cycles visited once) ===')
refs_reported = 0
for n in node_list:
    js = strip_comments(json.dumps(n.get('parameters', {})))
    refs = sorted(set(re.findall(r"\$\('([^']+)'\)", js)))
    if not refs:
        continue
    my = n['name']
    if my == START:
        continue
    paths = path_sets(my)
    if not paths:
        print(f"{my[:36]:38} UNREACHABLE FROM TRIGGER")
        bad += 1
        continue
    for r in refs:
        refs_reported += 1
        if r == my:
            print(f"  {my[:34]:36} -> SELF-REFERENCE ** BUG **"); bad += 1; continue
        if r not in nodes:
            print(f"  {my[:34]:36} -> {r[:32]:34} NO SUCH NODE ** WILL THROW **"); bad += 1; continue
        if all(r in p for p in paths):
            print(f"  {my[:34]:36} -> {r[:32]:34} ok (ancestor on all {len(paths)} path(s))")
        else:
            tag = 'SOME PATHS ONLY ** FRAGILE **' if any(r in p for p in paths) \
                else 'NO PATH ** WILL THROW **'
            print(f"  {my[:34]:36} -> {r[:32]:34} {tag}"); bad += 1

print(f'\nreferences checked: {refs_reported} | problems: {bad}')
print('ALL REFERENCES SAFE:', bad == 0)
sys.exit(0 if bad == 0 else 1)
