#!/usr/bin/env python3
"""Static security + system audit over all n8n workflows on the client instance."""
import json, re, sys, os
from collections import defaultdict

WF_DIR = sys.argv[1] if len(sys.argv) > 1 else '.'

# ---------- secret patterns ----------
SECRET_PATTERNS = [
    (r'Bearer\s+[A-Za-z0-9_\-\.=]{12,}', 'bearer-token'),
    (r'\bsk-[A-Za-z0-9_\-]{16,}', 'openai-style-key'),
    (r'\bsk-ant-[A-Za-z0-9_\-]{16,}', 'anthropic-key'),
    (r'\bghp_[A-Za-z0-9]{20,}', 'github-pat'),
    (r'\bAIza[0-9A-Za-z_\-]{30,}', 'google-api-key'),
    (r'\bAKIA[0-9A-Z]{16}', 'aws-access-key'),
    (r'\bxox[baprs]-[A-Za-z0-9\-]{10,}', 'slack-token'),
    (r'\bey[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}', 'jwt'),
    (r'\bhsk_[A-Za-z0-9]{16,}', 'hindsight-key'),
    (r'(?i)\b(api[_-]?key|apikey|secret|passwd|password|token|passphrase)\b\s*[:=]\s*["\']?[A-Za-z0-9_\-\.]{16,}', 'assigned-secret'),
    (r'(?i)["\'](?:password|passwd|secret|api_key|apikey|token)["\']\s*:\s*["\'][^"\']{8,}["\']', 'json-secret-field'),
]

SENSITIVE_HINT = re.compile(r'(?i)authorization|x-api-key|api[-_]?key|secret|token|password|bearer|credential|cookie|auth')

# node types that make external calls / side effects
NETWORK_NODES = {
    'n8n-nodes-base.httpRequest','n8n-nodes-base.graphql','n8n-nodes-base.rssFeedRead',
    'n8n-nodes-base.wordpress','n8n-nodes-base.notion','n8n-nodes-base.slack',
    'n8n-nodes-base.telegram','n8n-nodes-base.gmail','n8n-nodes-base.discord',
    'n8n-nodes-base.googleSheets','n8n-nodes-base.googleCalendar','n8n-nodes-base.airtable',
    'n8n-nodes-base.postgres','n8n-nodes-base.mySql','n8n-nodes-base.mongoDb',
    'n8n-nodes-base.ollama','n8n-nodes-base.openAi','n8n-nodes-base.emailSend',
    'n8n-nodes-base.executeCommand','n8n-nodes-base.readWriteFile','n8n-nodes-base.ssh',
    '@n8n/n8n-nodes-langchain.lmChatOllama','@n8n/n8n-nodes-langchain.lmChatOpenAi',
    '@n8n/n8n-nodes-langchain.lmChatGoogleGemini','@n8n/n8n-nodes-langchain.lmChatAnthropic',
    '@n8n/n8n-nodes-langchain.agent','@n8n/n8n-nodes-langchain.chainLlm',
    '@n8n/n8n-nodes-langchain.chainSummarization','@n8n/n8n-nodes-langchain.textClassifier',
    '@n8n/n8n-nodes-langchain.informationExtractor','@n8n/n8n-nodes-langchain.outputParserStructured',
    '@n8n/n8n-nodes-langchain.toolWorkflow','@n8n/n8n-nodes-langchain.toolCode',
    '@n8n/n8n-nodes-langchain.toolHttpRequest','@n8n/n8n-nodes-langchain.memoryBufferWindow',
    '@n8n/n8n-nodes-langchain.vectorStore','@n8n/n8n-nodes-langchain.embeddingsOpenAi',
    '@n8n/n8n-nodes-langchain.documentDefaultDataLoader','@n8n/n8n-nodes-langchain.chatTrigger',
    '@n8n/n8n-nodes-langchain.embeddingsOllama','@n8n/n8n-nodes-langchain.embeddingsGoogleGemini',
}
EXECUTE_WORKFLOW = 'n8n-nodes-base.executeWorkflow'

TRIGGER_TYPES = {
    'n8n-nodes-base.webhook','n8n-nodes-base.scheduleTrigger','n8n-nodes-base.manualTrigger',
    'n8n-nodes-base.executeWorkflowTrigger','n8n-nodes-base.formTrigger',
    '@n8n/n8n-nodes-langchain.chatTrigger','n8n-nodes-base.emailReadImap','n8n-nodes-base.localFileTrigger',
    'n8n-nodes-base.cronHelper','n8n-nodes-base.rssFeedRead',
}

DB_NODES = {'n8n-nodes-base.postgres','n8n-nodes-base.mySql','n8n-nodes-base.mongoDb',
            'n8n-nodes-base.mssql','n8n-nodes-base.redis','n8n-nodes-base.supabase'}

COMMS_NODES = {'n8n-nodes-base.slack','n8n-nodes-base.telegram','n8n-nodes-base.gmail',
               'n8n-nodes-base.discord','n8n-nodes-base.emailSend','n8n-nodes-base.outlook',
               'n8n-nodes-base.microsoftOutlook','n8n-nodes-base.twilio','n8n-nodes-base.smsTwilio'}

WRITE_SIDE_EFFECT = {'n8n-nodes-base.insert','n8n-nodes-base.update','n8n-nodes-base.delete',
                      'n8n-nodes-base.upsert','n8n-nodes-base.executeCommand',
                      'n8n-nodes-base.readWriteFile','n8n-nodes-base.emailSend'}


def walk_strings(obj, path=''):
    """Yield (path, string_value) for every string in the JSON tree."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from walk_strings(v, f'{path}.{k}')
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from walk_strings(v, f'{path}[{i}]')
    elif isinstance(obj, str):
        yield (path, obj)


def audit(wf):
    """Return list of findings for one workflow dict."""
    name = wf.get('name', '?')
    wid = wf.get('id', '?')
    nodes = wf.get('nodes', []) or []
    conns = wf.get('connections', {}) or {}
    settings = wf.get('settings', {}) or {}
    active = wf.get('active', False)
    F = []  # findings

    def add(sev, domain, msg, node=None):
        F.append({'sev': sev, 'domain': domain, 'msg': msg, 'node': node, 'wf': name, 'id': wid})

    node_by_name = {n.get('name'): n for n in nodes}
    node_names = set(node_by_name.keys())

    # ---------- triggers ----------
    triggers = [n for n in nodes if n.get('type') in TRIGGER_TYPES]
    trigger_types = [n.get('type') for n in triggers]

    # ---------- 1. SECRETS IN TEXT FIELDS ----------
    for n in nodes:
        for path, s in walk_strings(n.get('parameters', {}), 'parameters'):
            for pat, kind in SECRET_PATTERNS:
                if re.search(pat, s):
                    add('MUST FIX', 'Security',
                        f'secret-like value ({kind}) hardcoded in node parameter at {path}',
                        n.get('name'))
                    break
    # credential objects on nodes
    for n in nodes:
        for cred_type, cred in (n.get('credentials') or {}).items():
            if isinstance(cred, dict):
                for k, v in cred.items():
                    if k == 'id':
                        continue
                    if isinstance(v, str) and re.search(r'(?i)bearer|sk-|ey[A-Za-z0-9]{10,}', v):
                        add('MUST FIX', 'Security',
                            f'credential value embedded for {cred_type}.{k}', n.get('name'))

    # ---------- 2. HTTP AUTH HEADERS WITHOUT CREDENTIAL ----------
    for n in nodes:
        if n.get('type') != 'n8n-nodes-base.httpRequest':
            continue
        p = n.get('parameters', {}) or {}
        auth = p.get('authentication')
        nct = p.get('nodeCredentialType')
        # header parameters containing auth-ish names
        hp = p.get('headerParameters') or {}
        hdr_items = hp.get('parameters') or []
        if isinstance(hdr_items, dict):
            hdr_items = [hdr_items]
        auth_hdr = [h for h in hdr_items
                    if isinstance(h, dict) and SENSITIVE_HINT.search(str(h.get('name', '')))]
        if auth_hdr:
            has_cred = bool(n.get('credentials'))
            # headerAuth credential means value comes from cred -> ok
            cred_types = set((n.get('credentials') or {}).keys())
            uses_header_cred = 'httpHeaderAuth' in cred_types
            for h in auth_hdr:
                val = str(h.get('value', ''))
                looks_templated = val.strip().startswith('=') or '{{' in val
                if not has_cred:
                    add('MUST FIX', 'Security',
                        f'auth header "{h.get("name")}" set on HTTP node with NO credential attached',
                        n.get('name'))
                elif looks_templated and not uses_header_cred:
                    add('MUST FIX', 'Security',
                        f'auth header "{h.get("name")}" value is an expression, not from a credential',
                        n.get('name'))
                elif not looks_templated and len(val) > 8 and not uses_header_cred:
                    add('MUST FIX', 'Security',
                        f'auth header "{h.get("name")}" contains a literal value instead of credential',
                        n.get('name'))
        # predefinedCredentialType without credentials block
        if auth == 'predefinedCredentialType' and nct and not n.get('credentials'):
            add('MUST FIX', 'Security',
                f'authentication=predefinedCredentialType/{nct} but no credentials block bound',
                n.get('name'))

    # ---------- 3. WEBHOOK AUTH ----------
    for n in nodes:
        if n.get('type') == 'n8n-nodes-base.webhook':
            p = n.get('parameters', {}) or {}
            wa = p.get('authentication', 'none')
            if wa == 'none':
                # is it sensitive? does it lead to side effects?
                targets = []
                for branch in (conns.get(n.get('name'), {}) or {}).get('main', []) or []:
                    for c in branch or []:
                        targets.append(c.get('node'))
                side = [t for t in targets if t and node_by_name.get(t, {}).get('type') in
                        (COMMS_NODES | WRITE_SIDE_EFFECT | {'n8n-nodes-base.httpRequest',
                         'n8n-nodes-base.wordpress','n8n-nodes-base.googleSheets'})]
                sev = 'MUST FIX' if side else 'SHOULD FIX'
                add(sev, 'Security',
                    f'webhook authentication=none; downstream side-effect nodes: {side or "none"}',
                    n.get('name'))
            elif wa in ('basicAuth', 'headerAuth') and not n.get('credentials'):
                add('MUST FIX', 'Security',
                    f'webhook authentication={wa} but no credential bound', n.get('name'))

    # ---------- 4. SQL INJECTION ----------
    for n in nodes:
        if n.get('type') in DB_NODES:
            q = ''
            for path, s in walk_strings(n.get('parameters', {}), 'parameters'):
                if 'quer' in path.lower() and isinstance(s, str):
                    q += ' ' + s
            if re.search(r'\{\{[^}]*\$json', q) or re.search(r'\$\{[^}]*\$json', q):
                add('MUST FIX', 'Security',
                    'user input interpolated directly into SQL query string', n.get('name'))

    # ---------- 5. $env / $vars as secret ----------
    for n in nodes:
        for path, s in walk_strings(n.get('parameters', {}), 'parameters'):
            if '$env.' in s:
                add('MUST FIX', 'Bug', f'$env reference does not work at runtime ({path})', n.get('name'))
            if '$vars.' in s and SENSITIVE_HINT.search(s):
                add('SHOULD FIX', 'Security', f'secret read from $vars ({path})', n.get('name'))

    # ---------- 6. CONNECTION INTEGRITY ----------
    for src, spec in conns.items():
        if src not in node_names:
            add('MUST FIX', 'Connections',
                f'connections key "{src}" refers to a non-existent node', None)
            continue
        for out_i, branch in enumerate((spec.get('main') or [])):
            for c in branch or []:
                tgt = c.get('node')
                if tgt and tgt not in node_names:
                    add('MUST FIX', 'Connections',
                        f'connection {src}[{out_i}] -> "{tgt}" targets a non-existent node', None)
    for n in nodes:
        nm = n.get('name')
        if nm in conns:
            for out_i, branch in enumerate((conns[nm].get('main') or [])):
                # For IF/Switch nodes output 0=true, 1=false. Error output is index 2.
                # For all other nodes output 0=main, 1=error.
                ntype = node_by_name.get(nm, {}).get('type', '')
                if ntype in ('n8n-nodes-base.if', 'n8n-nodes-base.switch'):
                    err_idx = 2
                else:
                    err_idx = 1
                if out_i == err_idx:
                    if n.get('onError') != 'continueErrorOutput':
                        add('MUST FIX', 'Connections',
                            f'error output (main[{err_idx}]) wired but node onError is not continueErrorOutput',
                            nm)
                if ntype in ('n8n-nodes-base.if', 'n8n-nodes-base.switch'):
                    if out_i > 2:
                        add('SHOULD FIX', 'Connections',
                            f'output index {out_i} wired on a branching node', nm)
    # onError continueErrorOutput but error output not wired
    for n in nodes:
        if n.get('onError') == 'continueErrorOutput':
            ntype = n.get('type', '')
            err_idx = 2 if ntype in ('n8n-nodes-base.if', 'n8n-nodes-base.switch') else 1
            spec = conns.get(n.get('name'), {}) or {}
            mains = spec.get('main') or []
            if len(mains) <= err_idx or not mains[err_idx]:
                add('SHOULD FIX', 'Connections',
                    f'onError=continueErrorOutput set but error output main[{err_idx}] is not wired',
                    n.get('name'))

    # ---------- 7. MERGE NODE ----------
    for n in nodes:
        if n.get('type') == 'n8n-nodes-base.merge':
            p = n.get('parameters', {}) or {}
            num = p.get('numberOfInputs', 2)
            spec = conns.get(n.get('name'), {}) or {}
            wired_inputs = set()
            for src, s2 in conns.items():
                mains = (s2.get('main') or [])
                for branch in mains:
                    for c in branch or []:
                        if c.get('node') == n.get('name'):
                            idx = mains.index(branch)
                            wired_inputs.add(idx)
            if len(wired_inputs) > num:
                add('MUST FIX', 'Connections',
                    f'Merge node has {len(wired_inputs)} wired inputs but numberOfInputs={num}',
                    n.get('name'))
            udo = p.get('useDataOfInput')
            if udo is not None:
                # 1-indexed param vs 0-indexed wiring
                if udo in wired_inputs:
                    add('MUST FIX', 'Connections',
                        f'Merge useDataOfInput={udo} is 1-indexed but index {udo} (0-indexed) is the '
                        f'wire for that slot -> off-by-one picks the wrong source', n.get('name'))
                elif (udo - 1) not in wired_inputs:
                    add('SHOULD FIX', 'Connections',
                        f'Merge useDataOfInput={udo} points at an unwired input', n.get('name'))

    # ---------- 8. SWITCH FALLBACK ----------
    for n in nodes:
        if n.get('type') == 'n8n-nodes-base.switch':
            opts = n.get('parameters', {}).get('options', {}) or {}
            if not opts.get('fallbackOutput'):
                add('SHOULD FIX', 'Robustness',
                    'Switch has no fallbackOutput; unmatched items silently drop', n.get('name'))

    # ---------- 9. NETWORK NODES WITHOUT RETRY/TIMEOUT ----------
    for n in nodes:
        t = n.get('type')
        if t in NETWORK_NODES:
            if not n.get('retryOnFail'):
                add('SHOULD FIX', 'Reliability',
                    f'network/AI node without retryOnFail (transient 5xx/429 kills the run)', n.get('name'))
        if t == 'n8n-nodes-base.httpRequest':
            opts = n.get('parameters', {}).get('options', {}) or {}
            if 'timeout' not in opts:
                add('SHOULD FIX', 'Reliability',
                    'HTTP Request without options.timeout (default 5min hang risk)', n.get('name'))

    # ---------- 10. ERROR WORKFLOW TARGETS ----------
    ew = settings.get('errorWorkflow')
    if ew:
        ew_id = ew if isinstance(ew, str) else ew.get('value') or ew.get('id')
        if ew_id and ew_id not in wf.get('_all_ids', []):
            add('MUST FIX', 'Monitoring',
                f'settings.errorWorkflow points to workflow {ew_id} which does not exist on the instance',
                None)

    # ---------- 11. EXECUTE WORKFLOW TARGETS ----------
    for n in nodes:
        if n.get('type') == EXECUTE_WORKFLOW:
            wfref = (n.get('parameters', {}) or {}).get('workflowId', {})
            rid = wfref.get('value') if isinstance(wfref, dict) else wfref
            if rid and rid not in wf.get('_all_ids', []):
                add('MUST FIX', 'Connections',
                    f'Execute Workflow targets missing workflow id {rid}', n.get('name'))
            mode = (n.get('parameters', {}) or {}).get('mode')
            if mode == 'each':
                add('SHOULD FIX', 'Compatibility',
                    'Execute Workflow mode=each is removed in n8n 3.0 -> migrate to Loop Over Items',
                    n.get('name'))

    # ---------- 12. SWITCH/CONDITIONAL BRANCH COVERAGE ----------
    for n in nodes:
        t = n.get('type')
        if t in ('n8n-nodes-base.if','n8n-nodes-base.switch'):
            spec = conns.get(n.get('name'), {}) or {}
            mains = spec.get('main') or []
            nonempty = [i for i, b in enumerate(mains) if b]
            if t == 'n8n-nodes-base.switch' and len(nonempty) < 2:
                add('SHOULD FIX', 'Robustness',
                    'Switch has fewer than 2 wired outputs (branches silently drop)', n.get('name'))

    # ---------- 13. EXECUTE COMMAND / FILE OPS ----------
    for n in nodes:
        if n.get('type') == 'n8n-nodes-base.executeCommand':
            cmd = (n.get('parameters', {}) or {}).get('command', '')
            if re.search(r'\{\{[^}]*\$json', cmd):
                add('MUST FIX', 'Security',
                    'shell command built from user input (command injection)', n.get('name'))
            if not n.get('credentials'):
                add('SHOULD FIX', 'Security',
                    'Execute Command node without credential bound', n.get('name'))

    # ---------- 14. DISABLED NODES / STALE ----------
    for n in nodes:
        if n.get('disabled'):
            add('NICE TO HAVE', 'Hygiene', f'node is disabled: {n.get("name")}', n.get('name'))

    # ---------- 15. NAMING ----------
    for n in nodes:
        nm = n.get('name', '')
        if re.fullmatch(r'(HTTP Request|Set|Code|IF|Switch|Merge|Edit Fields|NoOp|Filter|Remove Duplicates|'
                        r'Split Out|Aggregate|Schedule Trigger|Webhook|Execute Command|Read Write File|'
                        r'Get Posts|Post Sheets|Create Row|Update Row|Delete Row)\s*\d*', nm):
            add('NICE TO HAVE', 'Naming', f'generic node name "{nm}"', nm)

    # ---------- 16. CODE NODE ANTIPATTERNS ----------
    for n in nodes:
        if n.get('type') == 'n8n-nodes-base.code':
            code = (n.get('parameters', {}) or {}).get('jsCode', '') or ''
            if 'crypto.createHash' in code or 'crypto.createHmac' in code:
                add('SHOULD FIX', 'Best Practice',
                    'Code node uses crypto.* -> use the native Crypto node', n.get('name'))
            if re.search(r'(?i)<item>|</item>|<entry>|</entry>', code) and 'xml' in code.lower():
                add('SHOULD FIX', 'Best Practice',
                    'Code node parses RSS/XML -> use the native XML node', n.get('name'))
            if not n.get('notes') and not (n.get('parameters', {}) or {}).get('notes'):
                add('NICE TO HAVE', 'Readability', 'Code node without a purpose note', n.get('name'))

    # ---------- 17. EXECUTE ONCE / AGGREGATE ----------
    for n in nodes:
        if n.get('type') == 'n8n-nodes-base.aggregate':
            add('SHOULD FIX', 'Best Practice',
                'Aggregate node: verify expressions using .all() have executeOnce set', n.get('name'))

    # ---------- 18. LOOP RESET WITHOUT CEILING ----------
    for n in nodes:
        if n.get('type') == 'n8n-nodes-base.splitInBatches':
            if (n.get('parameters', {}) or {}).get('reset'):
                add('SHOULD FIX', 'Robustness',
                    'Loop Over Items reset=true without explicit stop condition -> potential infinite loop',
                    n.get('name'))

    # ---------- 19. SCHEDULE TIMEZONE ----------
    if 'n8n-nodes-base.scheduleTrigger' in trigger_types:
        if not settings.get('timezone'):
            add('SHOULD FIX', 'Reliability',
                'schedule-triggered workflow with no workflow-level timezone (DST drift)', None)

    # ---------- 20. WEBHOOK RESPONSE / RESPOND NODE ----------
    if 'n8n-nodes-base.webhook' in trigger_types:
        has_respond = any(n.get('type') == 'n8n-nodes-base.respondToWebhook' for n in nodes)
        if has_respond:
            for n in nodes:
                if n.get('type') == 'n8n-nodes-base.respondToWebhook':
                    p = n.get('parameters', {}) or {}
                    rw = p.get('respondWith')
                    if rw == 'json':
                        body = p.get('responseBody', '')
                        if isinstance(body, str) and 'JSON.stringify' in body:
                            add('SHOULD FIX', 'Bug',
                                'respondWith=json but body uses JSON.stringify -> double-encoded body',
                                n.get('name'))
                        if isinstance(body, str) and body.strip().startswith('='):
                            add('MUST FIX', 'Bug',
                                'respondWith=json with an "=" expression -> Invalid JSON at runtime',
                                n.get('name'))
                    elif rw == 'text':
                        body = p.get('responseBody', '')
                        if isinstance(body, str) and body.strip().startswith('='):
                            add('MUST FIX', 'Bug',
                                'respondWith=text does NOT evaluate "=" expressions -> literal text sent',
                                n.get('name'))

    # ---------- 21. MISSING ERROR WORKFLOW (active only) ----------
    if active and not settings.get('errorWorkflow'):
        add('SHOULD FIX', 'Monitoring',
            'active workflow without settings.errorWorkflow (silent failures)', None)

    # ---------- 22. CREDENTIAL-BOUND NODE WITHOUT CREDENTIAL ----------
    for n in nodes:
        p = n.get('parameters', {}) or {}
        if p.get('authentication') == 'predefinedCredentialType' and p.get('nodeCredentialType'):
            if not n.get('credentials'):
                add('MUST FIX', 'Security',
                    f'predefinedCredentialType {p.get("nodeCredentialType")} without bound credential',
                    n.get('name'))
        if p.get('authentication') in ('httpBasicAuth','httpBearerAuth','httpHeaderAuth','httpDigestAuth') \
           and not n.get('credentials'):
            add('MUST FIX', 'Security',
                f'authentication={p.get("authentication")} without bound credential', n.get('name'))

    # ---------- 23. TELEGRAM/SLACK CHAT LOOP GUARD ----------
    for n in nodes:
        if n.get('type') in ('n8n-nodes-base.telegramTrigger','n8n-nodes-base.slackTrigger',
                             '@n8n/n8n-nodes-langchain.chatTrigger'):
            p = n.get('parameters', {}) or {}
            has_filter = False
            for path, s in walk_strings(p, 'p'):
                if 'userIds' in path or 'filter' in path.lower():
                    has_filter = True
            if not has_filter and 'telegramTrigger' == n.get('type'):
                add('SHOULD FIX', 'Robustness',
                    'Telegram trigger without user filter (bot self-message loop risk)', n.get('name'))

    return F


def main():
    import glob
    files = sorted(glob.glob(os.path.join(WF_DIR, '*.json')))
    all_wfs = []
    for f in files:
        with open(f) as fh:
            w = json.load(fh)
        all_wfs.append(w)
    ids = {w.get('id') for w in all_wfs}
    for w in all_wfs:
        w['_all_ids'] = ids

    findings = []
    for w in all_wfs:
        findings.extend(audit(w))

    order = {'MUST FIX': 0, 'SHOULD FIX': 1, 'NICE TO HAVE': 2}
    findings.sort(key=lambda x: (order.get(x['sev'], 3), x['wf'], x['node'] or ''))

    by_sev = defaultdict(list)
    for f in findings:
        by_sev[f['sev']].append(f)

    print(f"WORKFLOWS AUDITED: {len(all_wfs)}")
    print(f"FINDINGS: MUST FIX={len(by_sev['MUST FIX'])}  SHOULD FIX={len(by_sev['SHOULD FIX'])}  "
          f"NICE TO HAVE={len(by_sev['NICE TO HAVE'])}")
    print("=" * 100)
    for sev in ('MUST FIX', 'SHOULD FIX', 'NICE TO HAVE'):
        if not by_sev[sev]:
            continue
        print(f"\n### {sev}  ({len(by_sev[sev])})")
        cur = None
        for f in by_sev[sev]:
            if f['wf'] != cur:
                cur = f['wf']
                print(f"\n  [{f['id']}] {cur}")
            loc = f" -> node '{f['node']}'" if f['node'] else ''
            print(f"    ({f['domain']}){loc}: {f['msg']}")

    with open(os.path.join(WF_DIR, '..', 'findings.json'), 'w') as fh:
        json.dump(findings, fh, indent=1)

    # summary by workflow
    print("\n" + "=" * 100)
    print("PER-WORKFLOW TALLY")
    wfcount = defaultdict(lambda: defaultdict(int))
    for f in findings:
        wfcount[f['wf']][f['sev']] += 1
    for w in sorted(all_wfs, key=lambda x: x.get('name','')):
        c = wfcount.get(w.get('name'), {})
        if c:
            print(f"  {w.get('name')[:60]:62} MF={c.get('MUST FIX',0):2} SF={c.get('SHOULD FIX',0):2} "
                  f"NT={c.get('NICE TO HAVE',0):2}  active={w.get('active')}")

if __name__ == '__main__':
    main()
