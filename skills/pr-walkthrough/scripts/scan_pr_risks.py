#!/usr/bin/env python3
"""Scan a PR's changed lines for candidate risks: secrets, security patterns, performance
patterns, breaking changes, wiring into the app, and test coverage. Read-only and local.

These are CANDIDATES found by simple patterns. They are leads for the walkthrough, not
verdicts: confirm each one by reading the code before narrating it, cite it with file and
line, and say what was scanned and what was not (the `limits` list below). Finding nothing
means "found nothing in the scanned lines", never "there is nothing".

Secret values are masked in the output; the raw value is never printed or saved.

Usage:
    python scan_pr_risks.py pr_data.json [--out pr_risks.json] [--context-dir DIR] [--brief]
`--context-dir` (the folder fetch_context.py wrote) lets the scan also read the full
changed files and note which entry points and config files were fetched.
Exit code is 0 whether or not anything is found; 1 only for unreadable input.
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pr_common as pc  # noqa: E402

CATEGORIES = ("security", "perf", "break", "fit", "tests")
SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2, "info": 3}

TEST_PATH = re.compile(r"(^|/)(tests?|__tests__|spec|specs)/|(^|/)test_[^/]*$|[._-](test|spec)\.[a-z0-9]+$|_test\.(go|py)$", re.I)
JS_EXT = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs")
CODE_EXT = (".py", ".js", ".jsx", ".ts", ".tsx", ".go", ".java", ".kt", ".rb", ".php", ".cs", ".rs", ".c", ".cc", ".cpp", ".h", ".swift", ".scala")
DOC_EXT = (".md", ".rst", ".txt", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".lock")
CONFIG_PAT = re.compile(r"(\.ya?ml$|\.toml$|\.ini$|\.cfg$|\.conf$|(^|/)settings[^/]*\.py$|(^|/)Dockerfile|docker-compose|\.github/workflows/|(^|/)package\.json$|(^|/)requirements[^/]*\.txt$|(^|/)pyproject\.toml$|(^|/)\.env)", re.I)
SECRET_FILE = re.compile(r"(^|/)(\.env(\.[\w.-]+)?|id_rsa|id_dsa|id_ecdsa|id_ed25519|credentials(\.json)?|[^/]+\.(pem|p12|pfx|key|keystore|jks))$", re.I)
SECRET_FILE_OK = re.compile(r"\.(example|sample|template|dist)$|\.pub$", re.I)
MIGRATION_PAT = re.compile(r"(^|/)(migrations?|alembic/versions|db/migrate)/|\.sql$", re.I)

PLACEHOLDER = re.compile(r"(?i)(changeme|change_me|your[_-]|<[^>]+>|\$\{|\{\{|xxx+|example|placeholder|dummy|sample|todo|redacted|\*{3,}|process\.env|os\.environ|getenv)")


class Rule:
    def __init__(self, rid, category, severity, pattern, message, exts=None, mask=True, flags=0, skip_tests=False):
        self.id, self.category, self.severity = rid, category, severity
        self.rx = re.compile(pattern, flags)
        self.message, self.exts, self.mask, self.skip_tests = message, exts, mask, skip_tests


# Rules over ADDED lines. For secret rules `mask` hides the matched value in the evidence.
LINE_RULES = [
    Rule("SEC-AWS-KEY", "security", "high", r"\b(AKIA|ASIA)[0-9A-Z]{16}\b", "Looks like an AWS access key id."),
    Rule("SEC-PRIVATE-KEY", "security", "high", r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |PGP |ENCRYPTED )?PRIVATE KEY-----", "A private key is in the diff."),
    Rule("SEC-GITHUB-TOKEN", "security", "high", r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})\b", "Looks like a GitHub token."),
    Rule("SEC-SLACK-TOKEN", "security", "high", r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b", "Looks like a Slack token."),
    Rule("SEC-GOOGLE-KEY", "security", "high", r"\bAIza[0-9A-Za-z_\-]{35}\b", "Looks like a Google API key."),
    Rule("SEC-STRIPE-KEY", "security", "high", r"\b[sr]k_live_[0-9a-zA-Z]{16,}\b", "Looks like a live Stripe key."),
    Rule("SEC-JWT-LITERAL", "security", "high", r"\beyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\b", "A JWT is hard-coded in the diff."),
    Rule("SEC-HARDCODED-SECRET", "security", "high",
         r"""(?i)\b(?:[\w]*(?:password|passwd|pwd|secret|api[_-]?key|apikey|access[_-]?key|auth[_-]?token|token|private[_-]?key))\s*[:=]\s*(?P<v>["'][^"'\s]{8,}["'])""",
         "A secret-looking value is assigned as a string literal."),
    Rule("SEC-SQL-FORMAT", "security", "medium",
         r"""(?i)(?:execute|query|raw|exec_driver_sql)\s*\(\s*(?:f["'][^"']*\b(?:select|insert|update|delete)\b|["'][^"']*\b(?:select|insert|update|delete)\b[^"']*["']\s*(?:%|\+|\.format\())|\bf["'][^"']*\b(?:select\s.+\sfrom|insert\s+into|update\s+\w+\s+set|delete\s+from)\b[^"']*\{""",
         "SQL built by string formatting: possible injection.", mask=False),
    Rule("SEC-EVAL", "security", "medium", r"(?<![\w.])(?:eval|exec)\s*\(", "eval or exec of dynamic text.", exts=(".py", ".js", ".jsx", ".ts", ".tsx", ".rb", ".php"), mask=False, skip_tests=True),
    Rule("SEC-SHELL", "security", "medium", r"shell\s*=\s*True|os\.system\s*\(|child_process\.exec\s*\(", "A shell command is run; check what reaches it.", mask=False, skip_tests=True),
    Rule("SEC-UNSAFE-DESERIALIZE", "security", "medium", r"\bpickle\.loads?\s*\(|\bmarshal\.loads?\s*\(|\byaml\.load\s*\((?![^)]*Loader\s*=\s*(?:yaml\.)?Safe)", "Deserialising data that may be untrusted.", mask=False, skip_tests=True),
    Rule("SEC-TLS-OFF", "security", "medium", r"verify\s*=\s*False|rejectUnauthorized\s*:\s*false|NODE_TLS_REJECT_UNAUTHORIZED|InsecureSkipVerify\s*:\s*true", "Certificate checking is switched off.", mask=False, skip_tests=True),
    Rule("SEC-JWT-NOVERIFY", "security", "high", r"""verify_signature["']?\s*[:=]\s*False|algorithms?\s*=\s*\[\s*["']none["']|jwt\.decode\([^)]*verify\s*=\s*False|ignoreExpiration\s*:\s*true""", "JWT signature or expiry checking looks disabled.", mask=False),
    Rule("SEC-XSS", "security", "medium", r"\binnerHTML\s*=|dangerouslySetInnerHTML|document\.write\s*\(", "Raw HTML is written to the page: possible XSS.", exts=(".js", ".jsx", ".ts", ".tsx", ".html", ".vue"), mask=False),
    Rule("SEC-CORS-ANY", "security", "medium", r"""Access-Control-Allow-Origin["']?\s*[:,]\s*["']?\*|allow_origins\s*=\s*\[\s*["']\*["']|origin\s*:\s*["']\*["']""", "CORS allows any origin.", mask=False),
    Rule("SEC-DEBUG-ON", "security", "low", r"^\s*DEBUG\s*=\s*True\b", "Debug mode switched on.", exts=(".py",), mask=False, skip_tests=True),
    Rule("SEC-WEAK-HASH", "security", "low", r"""hashlib\.(?:md5|sha1)\s*\(|createHash\(\s*["'](?:md5|sha1)["']""", "MD5 or SHA-1 used; fine for checksums, not for passwords or signatures.", mask=False),
    Rule("PERF-SELECT-STAR", "perf", "low", r"(?i)\bselect\s+\*\s+from\b", "SELECT * pulls every column.", mask=False),
    Rule("PERF-READ-ALL", "perf", "low", r"\.readlines\s*\(\s*\)|\.read\s*\(\s*\)|readFileSync\s*\(|\.read_text\s*\(\s*\)", "Reads a whole file or response into memory.", exts=CODE_EXT, mask=False, skip_tests=True),
    Rule("PERF-SLEEP", "perf", "low", r"\btime\.sleep\s*\(|Thread\.sleep\s*\(", "A blocking sleep.", exts=CODE_EXT, mask=False, skip_tests=True),
    Rule("PERF-UNBOUNDED-LOOP", "perf", "low", r"^\s*while\s+(?:True|1)\s*:|while\s*\(\s*true\s*\)|for\s*\(\s*;\s*;\s*\)", "A loop with no condition; check it can exit.", exts=CODE_EXT, mask=False, skip_tests=True),
    Rule("PERF-CREATE-INDEX", "perf", "medium", r"(?i)\bcreate\s+(?:unique\s+)?index\b(?!\s+concurrently)", "Index created without CONCURRENTLY: may lock the table.", mask=False),
    Rule("PERF-ALTER-TABLE", "perf", "medium", r"(?i)\balter\s+table\b", "Schema change on an existing table: check locks and backfill time.", mask=False),
    Rule("BRK-NEW-ENV", "break", "medium", r"""os\.environ\[\s*["']|os\.getenv\(\s*["'][A-Za-z0-9_]+["']\s*\)|process\.env\.[A-Z][A-Z0-9_]+(?!\s*(?:\|\||\?\?))""", "A new setting is read from the environment with no default: deploys without it may fail.", exts=CODE_EXT, mask=False, skip_tests=True),
    Rule("BRK-ROUTE", "break", "info", r"""@(?:app|router|bp|blueprint|api)\.(?:route|get|post|put|patch|delete)\s*\(|\b(?:app|router)\.(?:get|post|put|patch|delete|use)\s*\(\s*["'/]""", "Adds or changes an HTTP route.", exts=CODE_EXT, mask=False, skip_tests=True),
    Rule("FIT-REGISTER", "fit", "info", r"""\b(?:app|router)\.use\s*\(|add_middleware\s*\(|include_router\s*\(|register_blueprint\s*\(|urlpatterns|INSTALLED_APPS|MIDDLEWARE\s*=|app\.mount\s*\(|\.addFilter\s*\(|\.wrap\s*\(""", "Wires something into the app (middleware, router, settings).", exts=CODE_EXT, mask=False, skip_tests=True),
]

DEF_REMOVED = [
    re.compile(r"^\s*(?:async\s+)?def\s+([A-Za-z_]\w*)\s*\(([^)]*)"),
    re.compile(r"^\s*class\s+([A-Za-z_]\w*)\b"),
    re.compile(r"^\s*export\s+(?:default\s+)?(?:async\s+)?(?:function|class|const|let)\s+([A-Za-z_$][\w$]*)"),
    re.compile(r"^\s*func\s+(?:\([^)]*\)\s*)?([A-Za-z_]\w*)\s*\(([^)]*)"),
    re.compile(r"^\s*public\s+(?:static\s+)?[\w<>\[\]]+\s+([A-Za-z_]\w*)\s*\(([^)]*)"),
]
LOOP_START = re.compile(r"^\s*(?:for\b.*:\s*$|for\s*\(.*\)\s*\{?\s*$|while\b.*:\s*$|.*\.(?:forEach|map)\s*\(|for\b.*\bin\b.*\bdo\b)")
LOOP_CALL_PY = re.compile(r"\.(?:execute|executemany|query|fetchone|fetchall|find_one|first|all)\s*\(|\bobjects\.|requests\.(?:get|post|put|delete)\s*\(|\bsession\.(?:get|post|query)\s*\(|urlopen\s*\(")
LOOP_CALL_JS = re.compile(r"\.(?:execute|query|findOne|findMany|findUnique|find_one)\s*\(|\bfetch\s*\(|\baxios\.|\bawait\b.*\.(?:get|find|query|findOne)\s*\(|\$\.(?:get|post|ajax)\s*\(")
DEP_FILE = re.compile(r"(^|/)(requirements[^/]*\.txt|package\.json|pyproject\.toml|go\.mod|Gemfile|pom\.xml|build\.gradle)$")
NEW_TEST = re.compile(r"^\s*(?:async\s+)?def\s+(test_\w+)|^\s*(?:it|test)\s*\(\s*[\"'`]|^\s*func\s+(Test\w+)\s*\(")


def is_test_path(path):
    return bool(TEST_PATH.search(path))


def is_code_path(path):
    return path.lower().endswith(CODE_EXT)


def mask_value(text):
    """Keep the first 4 characters of a secret so it is recognisable, hide the rest."""
    text = text.strip("\"' ")
    return (text[:4] + "...[masked]") if len(text) > 6 else "[masked]"


def parse_patch(patch):
    """[(side, line_no, text)] for every added (R) and removed (L) line of a patch body."""
    out, old_n, new_n = [], 0, 0
    for line in (patch or "").splitlines():
        m = re.match(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@", line)
        if m:
            old_n, new_n = int(m.group(1)), int(m.group(2))
            continue
        if not old_n and not new_n:
            continue
        if line.startswith("+") and not line.startswith("+++"):
            out.append(("R", new_n, line[1:]))
            new_n += 1
        elif line.startswith("-") and not line.startswith("---"):
            out.append(("L", old_n, line[1:]))
            old_n += 1
        else:
            old_n += 1
            new_n += 1
    return out


def snippet_for(rule, text, match):
    """The evidence line with any secret value masked and the length capped."""
    s = text.rstrip()
    if rule.mask:
        if "v" in match.groupdict() and match.group("v"):
            v = match.group("v")
            s = s.replace(v, '"%s"' % mask_value(v))
        else:
            s = s.replace(match.group(0), mask_value(match.group(0)))
    s = re.sub(r"\s+", " ", s).strip()
    return s[:160]


def scan(data, context_index=None, context_dir=None):
    findings, skipped = [], []
    added_total = removed_total = 0
    files = data.get("files", [])
    all_added_text, parsed = [], {}
    for f in files:
        patch = f.get("patch")
        path = f["path"]
        if patch is None and f.get("status") != "removed" and f.get("additions", 0) + f.get("deletions", 0) > 0:
            skipped.append({"file": path, "reason": "no diff text (binary, too large, or not returned by GitHub)"})
        lines = parse_patch(patch)
        parsed[path] = lines
        added_total += sum(1 for s, _, _ in lines if s == "R")
        removed_total += sum(1 for s, _, _ in lines if s == "L")
        all_added_text += [t for s, _, t in lines if s == "R"]
    added_blob = "\n".join(all_added_text)

    def add(rid, cat, sev, path, line, side, snip, msg):
        findings.append({"id": "%s-%d" % (rid, sum(1 for x in findings if x["rule"] == rid) + 1), "rule": rid,
                         "category": cat, "severity": sev, "file": path, "line": line, "side": side,
                         "snippet": snip, "message": msg})

    for f in files:
        path, status = f["path"], f.get("status", "modified")
        lines = parsed[path]
        test_file = is_test_path(path)
        # whole-file findings
        if status != "removed" and SECRET_FILE.search(path) and not SECRET_FILE_OK.search(path):
            add("SEC-SECRET-FILE", "security", "high", path, 0, "R", path, "A file that normally holds secrets is part of the PR.")
        if status in ("removed", "renamed"):
            add("BRK-FILE-" + status.upper(), "break", "medium" if status == "removed" else "low", path, 0,
                "L", f.get("old_path", path), "File %s%s." % (status, " from " + f["old_path"] if f.get("old_path") else ""))
        if MIGRATION_PAT.search(path) and status != "removed":
            add("BRK-MIGRATION", "break", "medium", path, 0, "R", path, "A database migration or SQL file: needs to run on deploy.")
        if DEP_FILE.search(path):
            for side, n, text in lines:
                if side == "R" and re.search(r"[A-Za-z0-9_.-]+\s*(?:[=<>~!]=?|@|:)\s*[\"']?[\^~]?\d", text) and not text.strip().startswith(("#", "//")):
                    add("BRK-DEPENDENCY", "break", "low", path, n, "R", re.sub(r"\s+", " ", text).strip()[:160],
                        "A dependency is added or its version changed.")
        if CONFIG_PAT.search(path) and not DEP_FILE.search(path) and status != "removed":
            add("FIT-CONFIG", "fit", "info", path, 0, "R", path, "A configuration, build or deploy file is changed.")

        # per-line rules on added lines
        for side, n, text in lines:
            if side != "R" or not text.strip():
                continue
            for rule in LINE_RULES:
                if rule.exts and not path.lower().endswith(rule.exts):
                    continue
                if rule.skip_tests and test_file:
                    continue
                m = rule.rx.search(text)
                if not m:
                    continue
                if rule.id == "SEC-HARDCODED-SECRET":
                    v = m.group("v")
                    if PLACEHOLDER.search(v) or PLACEHOLDER.search(text) or (test_file and not re.search(r"\d", v)):
                        continue
                add(rule.id, rule.category, "info" if (test_file and not rule.mask) else rule.severity,
                    path, n, side, snippet_for(rule, text, m), rule.message)

        # call inside a loop (N+1 candidate): a loop line then a DB/HTTP call within 6 added lines
        if not test_file and is_code_path(path):
            added = [(n, t) for s, n, t in lines if s == "R"]
            for i, (n, t) in enumerate(added):
                if LOOP_START.match(t):
                    for n2, t2 in added[i + 1:i + 7]:
                        if n2 - n > 8:
                            break
                        if (LOOP_CALL_JS if path.lower().endswith(JS_EXT) else LOOP_CALL_PY).search(t2):
                            add("PERF-CALL-IN-LOOP", "perf", "medium", path, n2, "R",
                                re.sub(r"\s+", " ", t2).strip()[:160],
                                "A query or network call inside a loop (line %d): possible N+1 or slow path." % n)
                            break

        # removed definitions that are not re-added anywhere in the PR; signature changes
        if not test_file and is_code_path(path):
            removed = [(n, t) for s, n, t in lines if s == "L"]
            added = [(n, t) for s, n, t in lines if s == "R"]
            for n, t in removed:
                for rx in DEF_REMOVED:
                    m = rx.match(t)
                    if not m:
                        continue
                    name = m.group(1)
                    if name.startswith("_") and not name.startswith("__"):
                        break                                  # private helper
                    re_added = [(n2, t2) for n2, t2 in added if rx.match(t2) and rx.match(t2).group(1) == name]
                    if re_added:
                        old_sig = re.sub(r"\s+", "", m.group(2) if m.lastindex and m.lastindex >= 2 else "")
                        new_m = rx.match(re_added[0][1])
                        new_sig = re.sub(r"\s+", "", new_m.group(2) if new_m.lastindex and new_m.lastindex >= 2 else "")
                        if old_sig != new_sig:
                            old_args = [a for a in old_sig.split(",") if a]
                            new_args = [a for a in new_sig.split(",") if a]
                            compat = (new_args[:len(old_args)] == old_args and len(new_args) > len(old_args)
                                      and all("=" in a or a.startswith("*") for a in new_args[len(old_args):]))
                            add("BRK-SIGNATURE", "break", "info" if compat else "medium", path, re_added[0][0], "R",
                                re.sub(r"\s+", " ", re_added[0][1]).strip()[:160],
                                ("'%s' gained optional parameters: existing calls still work." % name) if compat
                                else "Signature of '%s' changed: callers may break." % name)
                    elif not re.search(r"\b%s\b" % re.escape(name), added_blob):
                        add("BRK-REMOVED-DEF", "break", "medium", path, n, "L",
                            re.sub(r"\s+", " ", t).strip()[:160],
                            "'%s' is removed and nothing in the PR defines or mentions it again: callers elsewhere may break." % name)
                    break

    # tests: which changed source files have a test file in the same PR
    test_files = [f for f in files if is_test_path(f["path"]) and f.get("status") != "removed"]
    test_stems = [os.path.splitext(os.path.basename(f["path"]))[0].lower() for f in test_files]
    new_tests = 0
    for f in test_files:
        for s, n, t in parsed[f["path"]]:
            if s == "R" and NEW_TEST.match(t):
                new_tests += 1
    sources = [f for f in files if is_code_path(f["path"]) and not is_test_path(f["path"]) and f.get("status") != "removed"]
    # a source file counts as covered when a test file in the PR is named for it, or any test file
    # in the PR (the added lines, or the whole file when fetch_context.py read it) names it
    test_blob = "\n".join(t for f in test_files for s, _, t in parsed[f["path"]] if s == "R")
    if context_dir:
        for f in test_files:
            try:
                with open(os.path.join(context_dir, *f["path"].split("/")), encoding="utf-8", errors="replace") as fh:
                    test_blob += "\n" + fh.read()
            except OSError:
                pass
    untested = []
    for f in sources:
        stem = os.path.splitext(os.path.basename(f["path"]))[0].lower()
        named = any(stem in ts or ts.replace("test_", "").replace("_test", "") == stem for ts in test_stems)
        referenced = len(stem) >= 4 and re.search(r"\b%s\b" % re.escape(stem), test_blob, re.I)
        if not (named or referenced):
            untested.append(f)
    if test_files:
        add("TEST-SUMMARY", "tests", "info", test_files[0]["path"], 0, "R",
            "%d test file(s), %d new test case(s)" % (len(test_files), new_tests),
            "Tests in this PR: %s." % ", ".join(f["path"] for f in test_files[:6]))
    elif sources:
        add("TEST-NONE", "tests", "medium", sources[0]["path"], 0, "R", "no test file in the PR",
            "The PR changes %d source file(s) and adds or changes no test file." % len(sources))
    for f in untested[:12]:
        add("TEST-NO-MATCH", "tests", "low", f["path"], 0, "R", f["path"],
            "No test file in this PR is named for, or mentions, %s (it may still be covered by other tests)." % os.path.basename(f["path"]))

    limits = [
        "Only the lines added or removed in this PR were scanned for patterns (%d added, %d removed)." % (added_total, removed_total),
        "Pattern matching finds candidates only; it cannot prove code is safe or correct.",
        "Existing tests outside the PR were not run or read: 'no test file in the PR' does not mean untested.",
        "Secrets already in the repository's history or in files outside this PR were not scanned.",
        "Dependency versions were not checked against a vulnerability database.",
    ]
    if skipped:
        limits.append("%d changed file(s) had no diff text and were not scanned: %s." % (
            len(skipped), ", ".join(s["file"] for s in skipped[:6])))
    ctx = {}
    if context_index:
        ctx = {"fetched_files": len(context_index.get("files", [])), "missing": context_index.get("missing", [])}
    else:
        limits.append("No files outside the diff were read (prepare.py --deep reads more): 'how it fits the system' can only use the diff.")

    findings.sort(key=lambda x: (SEVERITY_ORDER[x["severity"]], CATEGORIES.index(x["category"]), x["file"], x["line"]))
    return {
        "pr": data.get("url", ""), "head_sha": data.get("head_sha", ""),
        "scanned": {"files": len(files), "added_lines": added_total, "removed_lines": removed_total, "skipped": skipped,
                    "test_files": len(test_files), "new_test_cases": new_tests},
        "context": ctx, "limits": limits, "findings": findings,
    }


def secret_values(data):
    """The raw secret-looking values in the PR's added lines (8+ characters), for one purpose:
    the claims checker uses them to make sure a script never quotes one. Never printed or saved."""
    found = set()
    for f in data.get("files", []):
        test_file = is_test_path(f["path"])
        for side, _, text in parse_patch(f.get("patch")):
            if side != "R":
                continue
            for rule in LINE_RULES:
                if not (rule.category == "security" and rule.severity == "high" and rule.mask):
                    continue
                m = rule.rx.search(text)
                if not m:
                    continue
                raw = (m.group("v").strip("\"'") if "v" in m.groupdict() and m.group("v") else m.group(0))
                if rule.id == "SEC-HARDCODED-SECRET" and (PLACEHOLDER.search(raw) or PLACEHOLDER.search(text) or (test_file and not re.search(r"\d", raw))):
                    continue
                if len(raw) >= 8:
                    found.add(raw)
    return found


def summary(result):
    f = result["findings"]
    lines = ["Scanned %d files, %d added and %d removed lines." % (
        result["scanned"]["files"], result["scanned"]["added_lines"], result["scanned"]["removed_lines"])]
    for cat in CATEGORIES:
        items = [x for x in f if x["category"] == cat]
        high = sum(1 for x in items if x["severity"] == "high")
        lines.append("  %-9s %2d candidate(s)%s" % (cat, len(items), ", %d high" % high if high else ""))
        for x in items[:4]:
            loc = "%s:%d" % (x["file"], x["line"]) if x["line"] else x["file"]
            lines.append("      [%s] %s %s | %s" % (x["severity"], x["id"], loc, x["snippet"][:70]))
        if len(items) > 4:
            lines.append("      ... %d more in the output file" % (len(items) - 4))
    lines.append("Limits:")
    lines += ["  - " + l for l in result["limits"]]
    return "\n".join(lines)


BRIEF_TOP = 3
NOISE_RULES = ("TEST-SUMMARY", "TEST-NO-MATCH", "FIT-REGISTER")


def top_findings(result, n=BRIEF_TOP):
    """The few findings worth a clause in a 60 second walkthrough: ranked by severity, then
    category (the order of `findings`). Info-level pattern hits that are only context (test
    summary, registration) come last and only when there is nothing stronger."""
    f = result["findings"]
    strong = [x for x in f if x["severity"] != "info"]
    weak = [x for x in f if x["severity"] == "info" and x["rule"] not in NOISE_RULES]
    return (strong + weak)[:n]


def _loc(x):
    return "%s:%d" % (x["file"], x["line"]) if x["line"] else x["file"]


def coverage_draft(result):
    """A draft of the eight Coverage lines for pr_claims.md. The `checked:` text states what
    the scan really covered; `found:` carries the candidate ids to confirm by reading the code
    (replace them with claim ids), or `none`."""
    sc, ctx = result["scanned"], result.get("context") or {}
    by_cat = {}
    for x in result["findings"]:
        by_cat.setdefault(x["category"], []).append(x)

    def found(cat):
        items = [x for x in by_cat.get(cat, []) if x["rule"] not in NOISE_RULES]
        if not items:
            return "none"
        return "<claim ids> (candidates: %s)" % ", ".join("%s %s" % (x["id"], _loc(x)) for x in items[:3])

    fit_seen = ("the diff and %d fetched context file(s)" % ctx["fetched_files"] if ctx.get("fetched_files")
                else "the changed lines only (no file outside the diff was read)")
    lines = [
        "- topic: about | checked: the title, description and changed files | found: <claim id>",
        "- topic: why | checked: the description and commit messages | found: <claim id or none>",
        "- topic: files | checked: all %d changed files | found: <claim id>" % sc["files"],
        "- topic: fit | checked: %s | found: %s" % (fit_seen, found("fit")),
        "- topic: break | checked: removed and changed definitions in the diff | found: %s" % found("break"),
        "- topic: security | checked: scanned %d added lines for secrets and unsafe patterns | found: %s" % (
            sc["added_lines"], found("security")),
        "- topic: perf | checked: reads, queries and loops in the added lines | found: %s" % found("perf"),
        "- topic: tests | checked: %d test file(s) in the PR against the changed source | found: %s" % (
            sc["test_files"], found("tests")),
    ]
    return lines


def brief(result):
    """The short fact sheet for the one-route flow: totals, the top findings, a Coverage draft
    and the scan limits. Never contains a secret value (snippets are not printed)."""
    sc = result["scanned"]
    out = ["Scanned %d files, %d added and %d removed lines." % (sc["files"], sc["added_lines"], sc["removed_lines"])]
    top = top_findings(result)
    out.append("Top findings (confirm each by reading the code before using it):" if top
               else "Top findings: none flagged in the scanned lines.")
    for i, x in enumerate(top, 1):
        out.append("  %d. [%s] %s %s: %s" % (i, x["severity"], x["id"], _loc(x), x["message"]))
    out.append("Coverage draft (copy into pr_claims.md, replace <...>):")
    out += ["  " + l for l in coverage_draft(result)]
    out.append("Scan limits:")
    out += ["  - " + l for l in result["limits"][:4]]
    return "\n".join(out)


def main():
    pc.console_safe()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("pr_data")
    ap.add_argument("--out", default=None, help="default: pr_risks.json next to pr_data.json")
    ap.add_argument("--context-dir", help="the folder fetch_context.py wrote (optional)")
    ap.add_argument("--brief", action="store_true",
                    help="print only the short fact sheet: top 3 findings, a Coverage draft, the limits")
    args = ap.parse_args()
    try:
        data = pc.load_pr_data(args.pr_data)
    except (OSError, ValueError) as e:
        print("ERROR: cannot read %s: %s" % (args.pr_data, e))
        return 1
    index = None
    if args.context_dir:
        try:
            with open(os.path.join(args.context_dir, "context_index.json"), encoding="utf-8") as f:
                index = json.load(f)
        except (OSError, ValueError):
            print("WARNING: no context_index.json in %s; scanning the diff only." % args.context_dir)
    result = scan(data, index, args.context_dir)
    out = args.out or os.path.join(os.path.dirname(os.path.abspath(args.pr_data)), "pr_risks.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)
    print(brief(result) if args.brief else summary(result))
    print("Wrote", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
