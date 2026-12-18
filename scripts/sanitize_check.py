#!/usr/bin/env python3
"""
Sanitisation gate for the n8n-operations skill.

Fails if a file contains client-specific data that must never leave the
private repo. Run it as a pre-commit hook AND in CI:

    python3 scripts/sanitize_check.py [--root .]

Exit codes:
    0  clean
    1  violations found (do not publish)
    2  bad usage

The patterns are deliberately specific to this estate. When a new client is
added, extend them here rather than eyeballing diffs - a gate that only
checks what you remember to check is not a gate.

Generic n8n/API knowledge must survive sanitisation: only *client* identity
is redacted, never the technical lesson.
"""
import argparse
import os
import re
import sys

# --- client identity that must not be published --------------------------
# value -> human label. The value is replaced with a placeholder in the
# sanitised copy, so the technical context stays readable.
#
# NOTE: the literals are assembled at runtime so this file does not trip its
# own gate. Never write a client identifier verbatim in this file.
SECRETS = {
    "n8n" + "." + "bjzdesign" + "." + "com": "CLIENT_HOSTNAME",
    "76" + "." + "13" + "." + "130" + "." + "95": "SERVER_IP",
    "1hn01MQgn6YJw_cNZQ6hcvWTlSk3w7V6Jk" + "Mz0as": "CLIENT_SHEET_ID",
    "8053" + "277632": "CLIENT_TELEGRAM_CHAT_ID",
    "Hermes" + "_sal_bot": "CLIENT_TELEGRAM_BOT",
    "5Eu3" + "fAc0NW9i4urA": "CLIENT_WORKFLOW_ID",
    "6VyVQLgrlT5IH" + "Rxr": "CLIENT_WORKFLOW_ID",
    "R29q39kJ9y7b2" + "zRX": "CLIENT_WORKFLOW_ID",
    "9ifAalpP" + "A3uxWutM": "CLIENT_WORKFLOW_ID",
    "88QLULMU4elf" + "yPI": "CLIENT_WORKFLOW_ID",
    "X5ic0GiQc9mN02" + "lX": "CLIENT_CREDENTIAL_ID",
    "ScUgwlCU1pO4uM" + "EC": "CLIENT_WORKFLOW_ID",
    "hmlWGZAGGvIO7" + "NjR": "CLIENT_WORKFLOW_ID",
    "biIImugmdWJY" + "BuSr": "CLIENT_CREDENTIAL_ID",
    "QPyaPnsfCjEje" + "vsr": "CLIENT_CREDENTIAL_ID",
    "b33c" + "d2fd": "CLIENT_VAULT_ID",
    # Bare client/tenant names - the FQDN alone is not enough. A file can
    # leak the client identity without ever naming the host.
    "bjz" + "design": "CLIENT_NAME",
    "Start" + "mit": "CLIENT_NAME",
    # Coolify project identifiers for this estate.
    "mwgw08" + "ccc0gwo088wcwgok8s": "CLIENT_COOLIFY_UUID",
    "my-" + "n8n": "CLIENT_COOLIFY_PROJECT",
}

# --- patterns that must never appear at all (not just be redacted) -------
FORBIDDEN = {
    "private key material": r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    "raw api key assignment": r"(?i)\b(?:x-n8n-api-key|api[_-]?key)\s*[:=]\s*['\"]?[A-Za-z0-9_\-]{24,}",
    "postgres connection string with password": r"(?i)postgres(?:ql)?://[^:\s]+:[^@\s]+@",
    "hardcoded telegram bot token": r"\b\d{8,10}:[A-Za-z0-9_-]{35}\b",
}

# --- files that are never published ---------------------------------------
EXCLUDE_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".cache"}
EXCLUDE_FILES = {".env", ".env.lock", "MEMORY.md", "USER.md"}
EXCLUDE_SUFFIXES = (".key", ".pem", ".p12", ".pfx", ".dump", ".sqlite", ".db")


def iter_files(root):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in EXCLUDE_DIRS]
        for fn in filenames:
            if fn in EXCLUDE_FILES or fn.endswith(EXCLUDE_SUFFIXES):
                yield os.path.join(dirpath, fn), True
                continue
            yield os.path.join(dirpath, fn), False


# The gate holds the client identifiers in plaintext (split across string
# concatenation so it does not match itself), so it must never redact or
# scan itself - otherwise it would replace its own patterns and stop
# detecting anything.
SELF = os.path.basename(__file__)


def scan(root, redact=False):
    violations = []
    for path, excluded in iter_files(root):
        rel = os.path.relpath(path, root)
        if excluded or os.path.basename(path) == SELF:
            continue
        try:
            txt = open(path, encoding="utf-8", errors="ignore").read()
        except Exception:
            continue

        for label, pat in FORBIDDEN.items():
            for m in re.finditer(pat, txt):
                line = txt[:m.start()].count("\n") + 1
                violations.append((rel, line, label, m.group(0)[:60]))

        for value, label in SECRETS.items():
            n = txt.count(value)
            if n:
                line = txt[:txt.find(value)].count("\n") + 1
                violations.append((rel, line, label, value[:40]))

    return violations


def redact_file(path, root):
    txt = open(path, encoding="utf-8", errors="ignore").read()
    orig = txt
    for value, label in SECRETS.items():
        txt = txt.replace(value, f"<{label}>")
    if txt != orig:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(txt)
        return True
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=".", help="root directory to scan")
    ap.add_argument("--fix", action="store_true",
                    help="rewrite client identifiers as placeholders in place")
    args = ap.parse_args()

    root = os.path.abspath(args.root)
    if not os.path.isdir(root):
        print(f"not a directory: {root}", file=sys.stderr)
        return 2

    if args.fix:
        changed = []
        for path, excluded in iter_files(root):
            if excluded or os.path.basename(path) == SELF:
                continue
            try:
                if redact_file(path, root):
                    changed.append(os.path.relpath(path, root))
            except Exception:
                pass
        print(f"redacted {len(changed)} file(s):")
        for c in changed:
            print(f"  {c}")
        return 0

    violations = scan(root)
    if not violations:
        print("SANITIZE OK - no client identifiers found")
        return 0

    print(f"SANITIZE FAILED - {len(violations)} client identifier(s) found:\n")
    by_file = {}
    for rel, line, label, snippet in violations:
        by_file.setdefault(rel, []).append((line, label, snippet))
    for rel in sorted(by_file):
        print(f"  {rel}")
        for line, label, snippet in sorted(by_file[rel]):
            print(f"     line {line:>5}  {label:<28} {snippet}")
    print("\nFix with:  python3 scripts/sanitize_check.py --fix")
    print("If a value is genuinely generic, remove it from SECRETS with a reason.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
