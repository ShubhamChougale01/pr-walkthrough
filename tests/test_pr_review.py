"""Tests for the AI-reviewer format: scan_pr_risks, fetch_context and the coverage checks in
check_pr_claims (opening line, the eight topics, cited findings, no absolute claims, no secret
read aloud). The PR is synthetic and built here; the fake secret is assembled at run time so no
secret-looking string sits in the repository. No network, no browser, no speech engine.
"""
import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "skills", "pr-walkthrough", "scripts")
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, os.path.join(ROOT, "skills", "pr-walkthrough", "scripts", "vendor"))

import check_pr_claims as cc  # noqa: E402
import fetch_context as fc  # noqa: E402
import pr_common as pc  # noqa: E402
import scan_pr_risks as sr  # noqa: E402

FAKE_KEY = "sk_" + "live_" + "abcdefghijklmnop1234"           # never stored whole in the repo


def added(lines):
    return "@@ -0,0 +1,%d @@\n" % len(lines) + "\n".join("+" + l for l in lines)


MIDDLEWARE = [
    "import os",
    "import jwt",
    "from db import conn",
    'JWT_AUDIENCE = os.environ["JWT_AUDIENCE"]',
    'API_KEY = "%s"' % FAKE_KEY,
    "def decode(token):",
    '    return jwt.decode(token, options={"verify_signature": False})',
    "def load_roles(users):",
    "    roles = []",
    "    for u in users:",
    '        roles.append(conn.execute("SELECT role FROM roles WHERE id = %s" % u.id))',
    "    return roles",
    "def find(name):",
    "    return conn.execute(f\"SELECT * FROM users WHERE name = '{name}'\")",
    "app.add_middleware(AuthMiddleware)",
]
USERS_PATCH = ("@@ -10,5 +10,3 @@\n def other(): pass\n-def get_user(id):\n+def get_user(id, tenant):\n"
               "     return db.get(id)\n-def legacy_login(user):\n-    return True")


def make_pr():
    files = [
        pc.make_file("src/auth/middleware.py", "added", added(MIDDLEWARE)),
        pc.make_file("src/api/users.py", "modified", USERS_PATCH),
        pc.make_file("migrations/0007_add_index.sql", "added", added(["CREATE INDEX idx_users_email ON users(email);"])),
        pc.make_file("tests/test_middleware.py", "added", added(["def test_rejects_bad_token():", "    assert True"])),
        pc.make_file("requirements.txt", "modified", "@@ -1,1 +1,2 @@\n flask==3.0.0\n+pyjwt==2.8.0"),
        pc.make_file("README.md", "modified", "@@ -1,1 +1,2 @@\n # App\n+Auth notes."),
    ]
    return pc.finalize({
        "source": "api", "url": "https://github.com/acme/app/pull/124", "owner": "acme", "repo": "app", "number": 124,
        "title": "Add JWT authentication flow", "author": "dev", "state": "open", "base": "main", "head": "jwt",
        "head_sha": "a" * 40, "body": "Adds JWT auth. The old session cookies could not be shared across services.",
        "commits": [{"sha": "b" * 40, "message": "Add JWT middleware"}], "files": files,
    })


def line_of(data, path, text):
    for s, n, t in sr.parse_patch(next(f for f in data["files"] if f["path"] == path)["patch"]):
        if text in t:
            return n
    raise AssertionError("%r not in %s" % (text, path))


def rules(result):
    return {f["rule"] for f in result["findings"]}


class ScannerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = make_pr()
        cls.result = sr.scan(cls.data)

    def test_finds_each_kind_of_candidate(self):
        got = rules(self.result)
        for rule in ("SEC-STRIPE-KEY", "SEC-HARDCODED-SECRET", "SEC-JWT-NOVERIFY", "SEC-SQL-FORMAT", "PERF-CALL-IN-LOOP",
                     "PERF-SELECT-STAR", "PERF-CREATE-INDEX", "BRK-NEW-ENV", "BRK-REMOVED-DEF", "BRK-SIGNATURE",
                     "BRK-MIGRATION", "BRK-DEPENDENCY", "FIT-REGISTER", "TEST-SUMMARY", "TEST-NO-MATCH"):
            self.assertIn(rule, got, "missing %s in %s" % (rule, sorted(got)))

    def test_secret_value_is_masked_everywhere(self):
        blob = json.dumps(self.result)
        self.assertNotIn(FAKE_KEY, blob)
        self.assertNotIn("abcdefghijklmnop1234", blob)
        f = next(x for x in self.result["findings"] if x["rule"] == "SEC-STRIPE-KEY")
        self.assertIn("[masked]", f["snippet"])
        self.assertEqual(f["file"], "src/auth/middleware.py")
        self.assertEqual(f["line"], line_of(self.data, "src/auth/middleware.py", "API_KEY"))

    def test_summary_text_never_shows_the_secret(self):
        self.assertNotIn("abcdefghijklmnop1234", sr.summary(self.result))

    def test_signature_and_removed_definition(self):
        sig = next(x for x in self.result["findings"] if x["rule"] == "BRK-SIGNATURE")
        self.assertIn("get_user", sig["message"])
        rem = next(x for x in self.result["findings"] if x["rule"] == "BRK-REMOVED-DEF")
        self.assertIn("legacy_login", rem["message"])

    def test_call_in_loop_points_at_the_call(self):
        f = next(x for x in self.result["findings"] if x["rule"] == "PERF-CALL-IN-LOOP")
        self.assertEqual(f["line"], line_of(self.data, "src/auth/middleware.py", "roles.append(conn.execute"))

    def test_untested_source_file_is_named(self):
        names = {x["file"] for x in self.result["findings"] if x["rule"] == "TEST-NO-MATCH"}
        self.assertIn("src/api/users.py", names)
        self.assertNotIn("src/auth/middleware.py", names)       # tests/test_middleware.py matches it
        s = next(x for x in self.result["findings"] if x["rule"] == "TEST-SUMMARY")
        self.assertIn("1 new test case", s["snippet"])

    def test_findings_are_sorted_high_first_and_limits_are_listed(self):
        order = [sr.SEVERITY_ORDER[f["severity"]] for f in self.result["findings"]]
        self.assertEqual(order, sorted(order))
        self.assertTrue(any("cannot prove" in l for l in self.result["limits"]))
        self.assertTrue(any("No files outside the diff" in l for l in self.result["limits"]))

    def test_placeholders_and_env_reads_are_not_secrets(self):
        d = copy.deepcopy(self.data)
        d["files"] = [pc.make_file("src/cfg.py", "added", added([
            'password = "changeme123"', 'api_key = os.environ["API_KEY_X"]', 'token = "<your-token-here>"',
            'secret = "${SECRET_VALUE}"', 'DB_URL = "postgres://localhost/app"']))]
        r = sr.scan(pc.finalize(d))
        self.assertNotIn("SEC-HARDCODED-SECRET", rules(r))

    def test_test_files_do_not_trigger_unsafe_call_rules(self):
        d = copy.deepcopy(self.data)
        d["files"] = [pc.make_file("tests/test_x.py", "added", added(["def test_a():", "    eval('1+1')", "    os.system('ls')"]))]
        r = sr.scan(pc.finalize(d))
        self.assertFalse({"SEC-EVAL", "SEC-SHELL"} & rules(r))

    def test_secret_file_and_example_file(self):
        d = copy.deepcopy(self.data)
        d["files"] = [pc.make_file(".env", "added", added(["A=1"])), pc.make_file(".env.example", "added", added(["A="]))]
        r = sr.scan(pc.finalize(d))
        files = {f["file"] for f in r["findings"] if f["rule"] == "SEC-SECRET-FILE"}
        self.assertEqual(files, {".env"})

    def test_file_without_diff_text_is_reported_as_not_scanned(self):
        d = copy.deepcopy(self.data)
        d["files"] = [pc.make_file("big.py", "modified", None, additions=900, deletions=10)]
        r = sr.scan(pc.finalize(d))
        self.assertEqual(r["scanned"]["skipped"][0]["file"], "big.py")
        self.assertTrue(any("not scanned" in l for l in r["limits"]))

    def test_clean_pr_has_no_high_findings_and_says_what_was_scanned(self):
        d = copy.deepcopy(self.data)
        d["files"] = [pc.make_file("src/a.py", "modified", "@@ -1,1 +1,2 @@\n x = 1\n+y = 2"),
                      pc.make_file("tests/test_a.py", "added", added(["def test_y():", "    assert True"]))]
        r = sr.scan(pc.finalize(d))
        self.assertFalse([f for f in r["findings"] if f["severity"] == "high"])
        self.assertIn("3 added", " ".join(r["limits"]))

    def scan_files(self, *files, context_dir=None):
        d = copy.deepcopy(self.data)
        d["files"] = list(files)
        return sr.scan(pc.finalize(d), None, context_dir)

    def test_dict_get_in_a_loop_is_not_a_database_call(self):
        r = self.scan_files(pc.make_file("src/a.py", "added", added(
            ["def f(items, cfg):", "    for i in items:", "        x = cfg.get(i)", "        y = items.find(i)"])))
        self.assertNotIn("PERF-CALL-IN-LOOP", rules(r))

    def test_js_fetch_in_a_loop_is_flagged_but_not_in_python(self):
        js = self.scan_files(pc.make_file("src/a.js", "added", added(
            ["for (const id of ids) {", "  const r = await fetch('/api/' + id)", "}"])))
        self.assertIn("PERF-CALL-IN-LOOP", rules(js))
        py = self.scan_files(pc.make_file("src/a.py", "added", added(
            ["for p in paths:", "    fetch(p)"])))
        self.assertNotIn("PERF-CALL-IN-LOOP", rules(py))

    def test_fixture_patterns_in_test_files_are_never_high_but_real_keys_still_are(self):
        r = self.scan_files(pc.make_file("tests/test_auth.py", "added", added(
            ['def test_x():', '    jwt.decode(t, options={"verify_signature": False})', '    k = "%s"' % FAKE_KEY])))
        by = {f["rule"]: f["severity"] for f in r["findings"]}
        self.assertEqual(by["SEC-JWT-NOVERIFY"], "info")
        self.assertEqual(by["SEC-STRIPE-KEY"], "high")

    def test_added_optional_parameters_are_not_breaking(self):
        patch = "@@ -1,2 +1,2 @@\n-def run(a, b):\n+def run(a, b, flag=False):\n     return a"
        r = self.scan_files(pc.make_file("src/a.py", "modified", patch))
        f = next(x for x in r["findings"] if x["rule"] == "BRK-SIGNATURE")
        self.assertEqual(f["severity"], "info")
        self.assertIn("existing calls still work", f["message"])
        patch2 = "@@ -1,2 +1,2 @@\n-def run(a, b):\n+def run(a, c):\n     return a"
        f2 = next(x for x in self.scan_files(pc.make_file("src/a.py", "modified", patch2))["findings"] if x["rule"] == "BRK-SIGNATURE")
        self.assertEqual(f2["severity"], "medium")

    def test_a_test_that_mentions_the_module_counts_as_covering_it(self):
        src = pc.make_file("scripts/build_beats.py", "modified", "@@ -1 +1,2 @@\n x = 1\n+y = 2")
        t = pc.make_file("tests/test_plan.py", "added", added(["import build_beats", "def test_a():", "    build_beats.run()"]))
        r = self.scan_files(src, t)
        self.assertNotIn("TEST-NO-MATCH", rules(r))
        other = self.scan_files(pc.make_file("scripts/other_mod.py", "modified", "@@ -1 +1,2 @@\n x = 1\n+y = 2"), t)
        self.assertIn("TEST-NO-MATCH", rules(other))

    def test_test_file_content_from_the_context_folder_is_used(self):
        src = pc.make_file("scripts/widget.py", "modified", "@@ -1 +1,2 @@\n x = 1\n+y = 2")
        t = pc.make_file("tests/test_all.py", "modified", "@@ -1 +1,2 @@\n a\n+b")
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "tests"))
            with open(os.path.join(tmp, "tests", "test_all.py"), "w", encoding="utf-8") as f:
                f.write("import widget\n")
            self.assertNotIn("TEST-NO-MATCH", rules(self.scan_files(src, t, context_dir=tmp)))
        self.assertIn("TEST-NO-MATCH", rules(self.scan_files(src, t)))

    def test_secret_values_helper_returns_raw_for_the_checker_only(self):
        self.assertIn(FAKE_KEY, sr.secret_values(self.data))

    def test_cli_writes_json_without_the_secret(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "pr_data.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump(self.data, f)
            r = subprocess.run([sys.executable, "-I", os.path.join(SCRIPTS, "scan_pr_risks.py"), p],
                               capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(r.returncode, 0, r.stderr)
            with open(os.path.join(tmp, "pr_risks.json"), encoding="utf-8") as f:
                self.assertNotIn("abcdefghijklmnop1234", f.read())
            self.assertNotIn("abcdefghijklmnop1234", r.stdout)
            bad = subprocess.run([sys.executable, "-I", os.path.join(SCRIPTS, "scan_pr_risks.py"), os.path.join(tmp, "nope.json")],
                                 capture_output=True, text=True)
            self.assertEqual(bad.returncode, 1)


class ContextTests(unittest.TestCase):
    def test_safe_rel_rejects_unsafe_paths(self):
        for bad in ("../x", "/etc/passwd", "a\\b", "C:/x", "a/../../x", "", ".", "..", "a\x00b"):
            self.assertIsNone(fc.safe_rel(bad), bad)
        self.assertEqual(fc.safe_rel("src/a.py"), "src/a.py")
        self.assertEqual(fc.safe_rel("src/./a.py"), "src/a.py")

    def test_python_imports(self):
        text = "from .tokens import make\nfrom ..core import base\nfrom app.db import conn\nimport app.utils\n"
        c = fc.local_imports("app/auth/mw.py", text)
        for want in ("app/auth/tokens.py", "app/core.py", "app/db.py", "app/utils.py"):
            self.assertIn(want, c)
        self.assertEqual(fc.local_imports("app/auth/mw.py", text, known={"app/db.py"}), ["app/db.py"])

    def test_stdlib_and_third_party_imports_are_never_guessed(self):
        text = "import os\nimport json\nfrom flask import Flask\nfrom app.db import conn\nimport requests\n"
        roots = fc.local_roots(["app/auth/mw.py", "tests/test_mw.py"])
        self.assertEqual(roots, {"app", "auth", "tests"})
        c = fc.local_imports("app/auth/mw.py", text, None, roots)
        self.assertTrue(c and all(p.startswith("app/") for p in c), c)
        self.assertFalse([p for p in c if "os" in p.split("/") or "flask" in p or "requests" in p])

    def test_guessing_is_capped_when_there_is_no_file_list(self):
        data = make_pr()
        data["files"] = [pc.make_file("app/m.py", "modified", "@@ -1 +1 @@\n-a\n+b")]
        body = "\n".join("from app.mod%d import x" % i for i in range(60))
        calls = []

        def get(path):
            calls.append(path)
            return (200, body) if path == "app/m.py" else (404, "")
        files, missing, notes = fc.collect(data, get, lambda: None, max_guesses=15)
        self.assertEqual(len(calls), 1 + 15)
        self.assertTrue(any("Stopped guessing" in n for n in notes))

    def test_js_imports(self):
        text = "import x from './store'\nconst y = require('../lib/y')\nimport z from 'react'\n"
        c = fc.local_imports("src/ui/a.ts", text)
        self.assertIn("src/ui/store.ts", c)
        self.assertIn("src/lib/y.js", c)
        self.assertFalse([p for p in c if "react" in p])

    def test_entry_points_nearest_first_and_changed_excluded(self):
        known = ["src/main.py", "src/auth/middleware.py", "src/auth/settings.py", "docs/x.md", "Dockerfile", "src/util/helpers.py"]
        got = fc.pick_entry_points({"src/auth/middleware.py"}, known)
        self.assertIn("src/auth/settings.py", got)
        self.assertNotIn("src/auth/middleware.py", got)
        self.assertNotIn("docs/x.md", got)

    def run_collect(self, files, tree_paths=None, **kw):
        data = make_pr()
        store = dict(files)
        calls = []

        def get(path):
            calls.append(path)
            return (200, store[path]) if path in store else (404, "")
        return fc.collect(data, get, (lambda: tree_paths), **kw) + (calls,)

    def test_collects_changed_imported_and_entry_files(self):
        store = {"src/auth/middleware.py": "from .tokens import make\n", "src/api/users.py": "x = 1\n",
                 "src/auth/tokens.py": "def make(): pass\n", "src/main.py": "app = 1\n"}
        files, missing, notes, calls = self.run_collect(store, tree_paths=list(store) + ["src/other.py"])
        why = {f["path"]: f["why"] for f in files}
        self.assertEqual(why["src/auth/middleware.py"], "changed")
        self.assertEqual(why["src/auth/tokens.py"], "imported by src/auth/middleware.py")
        self.assertEqual(why["src/main.py"], "entry point or config near the change")
        self.assertEqual(len(why), len(set(why)))              # no file fetched twice

    def test_missing_files_are_recorded_not_fatal(self):
        files, missing, _, _ = self.run_collect({"src/api/users.py": "x"})
        self.assertTrue(any(m["path"] == "src/auth/middleware.py" and m["reason"] == "HTTP 404" for m in missing))

    def test_caps_are_respected(self):
        store = {f["path"]: "x = 1\n" for f in make_pr()["files"]}
        files, _, notes, calls = self.run_collect(store, max_files=2)
        self.assertEqual(len(files), 2)
        self.assertTrue(any("cap of 2 files" in n for n in notes))
        files, _, _, _ = self.run_collect({"src/api/users.py": "y" * 500}, max_bytes=100)
        self.assertTrue(files[0]["truncated"])
        self.assertEqual(files[0]["bytes"], 100)

    def test_binary_lock_and_unsafe_paths_are_not_fetched(self):
        data = make_pr()
        data["files"] = [pc.make_file("a.png", "added", None), pc.make_file("yarn.lock", "modified", "@@ -1 +1 @@\n-a\n+b"),
                         pc.make_file("../../etc/passwd", "modified", "@@ -1 +1 @@\n-a\n+b"), pc.make_file("ok.py", "modified", "@@ -1 +1 @@\n-a\n+b")]
        calls = []
        files, missing, notes = fc.collect(data, lambda p: (calls.append(p), (200, "z"))[1], lambda: None)
        self.assertEqual(calls, ["ok.py"])
        self.assertTrue(any(m["path"] == "../../etc/passwd" and "unsafe" in m["reason"] for m in missing))

    def test_write_context_stays_inside_and_index_has_no_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            files = [{"path": "src/a.py", "why": "changed", "bytes": 3, "truncated": False, "text": "abc"}]
            ctx, index = fc.write_context(tmp, make_pr(), files, [], [])
            with open(os.path.join(ctx, "src", "a.py"), encoding="utf-8") as f:
                self.assertEqual(f.read(), "abc")
            with open(os.path.join(ctx, "context_index.json"), encoding="utf-8") as f:
                self.assertNotIn("abc", f.read())
            with self.assertRaises(fc.ContextError):
                fc.write_context(tmp, make_pr(), [{"path": "../evil.py", "why": "x", "bytes": 1, "truncated": False, "text": "x"}], [], [])
            self.assertFalse(os.path.exists(os.path.join(tmp, "evil.py")))

    def test_api_getter_uses_the_head_sha_and_raw_accept(self):
        seen = []

        def http_get(url, accept="application/vnd.github+json"):
            seen.append((url, accept))
            if "/git/trees/" in url:
                return 200, json.dumps({"tree": [{"path": "a.py", "type": "blob"}, {"path": "d", "type": "tree"}]})
            return 200, "body"
        ref = {"owner": "o", "repo": "r", "number": 1}
        get, tree = fc.make_api(ref, "f" * 40, http_get)
        self.assertEqual(get("src/a b.py"), (200, "body"))
        self.assertIn("ref=" + "f" * 40, seen[0][0])
        self.assertIn("src/a%20b.py", seen[0][0])
        self.assertEqual(seen[0][1], "application/vnd.github.raw")
        self.assertEqual(tree(), ["a.py"])

    def test_gh_getter_runs_gh_api_only(self):
        cmds = []

        def run(cmd, **kw):
            cmds.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, stdout="body", stderr="")
        get, _ = fc.make_gh({"owner": "o", "repo": "r", "number": 1}, "f" * 40, run)
        self.assertEqual(get("a.py"), (200, "body"))
        self.assertEqual(cmds[0][:2], ["gh", "api"])
        self.assertNotIn("-X", cmds[0])

    def test_source_is_get_only(self):
        with open(os.path.join(SCRIPTS, "fetch_context.py"), encoding="utf-8") as f:
            src = f.read()
        for bad in (".post(", ".put(", ".patch(", ".delete(", "method=", "-X", "--method", "-f ", "--field"):
            self.assertNotIn(bad, src.replace("# ", ""), bad)

    def test_cli_needs_a_head_sha(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = make_pr()
            d["head_sha"] = ""
            p = os.path.join(tmp, "pr_data.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump(d, f)
            r = subprocess.run([sys.executable, "-I", os.path.join(SCRIPTS, "fetch_context.py"), p], capture_output=True, text=True)
            self.assertEqual(r.returncode, 1)
            self.assertIn("head_sha", r.stdout)


# ------------------------------------------------------------------ the coverage checks

def build_good(data):
    mw = "src/auth/middleware.py"
    l_key = line_of(data, mw, "API_KEY")
    l_jwt = line_of(data, mw, "verify_signature")
    l_loop = line_of(data, mw, "roles.append")
    l_reg = line_of(data, mw, "add_middleware")
    script = """# JWT authentication

## Opening

I've analyzed PR #124. Let me walk you through it. This PR introduces a new authentication flow using JWT tokens. It modifies 6 files and introduces a new middleware component.

## Why

The description says the old session cookies could not be shared across services, which is why this change was needed.

## Files

The new middleware sits in the auth folder, the users module changes one function, and a migration adds an index.

## Fit

The middleware plugs into the existing system through add middleware, and it runs for every request.

## What could break

What could break is the users module: get user now takes a tenant argument and legacy login is removed, so callers elsewhere may fail.

## Security

I scanned the added lines for secrets and found a live-looking key in the middleware file, plus a token check with signature verification switched off. I did not scan the rest of the repository.

## Performance

On the database side, a query runs inside a loop in the middleware, and the new index on the users table is created without concurrently.

## Tests

The new test file has one test for rejecting a bad token. No test file in this PR is named for the users module.

## Summary

Look hardest at the key, the token check and the loop in the middleware.
"""
    claims = """- [W1] The description says the old session cookies could not be shared across services, which is why this change was needed | ref: description
- [C1] A new middleware component is added | ref: %(mw)s:%(l_reg)d
- [C2] The middleware is registered with the app | ref: %(mw)s:%(l_reg)d
- [C3] get_user now takes a tenant argument and legacy_login is removed | ref: src/api/users.py:10-12
- [C4] A live-looking key is assigned in code | ref: %(mw)s:%(l_key)d
- [C5] The token check has signature verification switched off | ref: %(mw)s:%(l_jwt)d
- [C6] A query runs inside a loop | ref: %(mw)s:%(l_loop)d
- [C7] An index is created without concurrently | ref: migrations/0007_add_index.sql:1
- [C8] One test rejects a bad token | ref: tests/test_middleware.py:1-2

## Coverage
- topic: about | checked: the title, description and changed files | found: C1
- topic: why | checked: the description and commit messages | found: W1
- topic: files | checked: all 6 changed files | found: C1, C3
- topic: fit | checked: the diff and how the middleware is registered | found: C2
- topic: break | checked: removed and changed definitions in the diff | found: C3
- topic: security | checked: scanned all added lines for secrets and unsafe patterns | found: C4, C5
- topic: perf | checked: queries in loops and index creation in the diff | found: C6, C7
- topic: tests | checked: test files in the PR against the changed source files | found: C8

## To verify
- Whether callers elsewhere in the repository use legacy_login.
""" % dict(mw=mw, l_reg=l_reg, l_key=l_key, l_jwt=l_jwt, l_loop=l_loop)
    return script, claims


class CoverageTests(unittest.TestCase):
    def setUp(self):
        self.data = make_pr()
        self.script, self.claims = build_good(self.data)
        self.risks = sr.scan(self.data)

    def check(self, script=None, claims=None, data=None, risks=True):
        return cc.run_checks(script or self.script, claims or self.claims, data or self.data,
                             coverage=True, risks=self.risks if risks else None)

    def errors(self, **kw):
        return self.check(**kw)[0]

    def assertHas(self, errors, text):
        self.assertTrue(any(text in e for e in errors), "no error with %r in %r" % (text, errors))

    def test_a_good_explanation_passes_every_check(self):
        e, w = self.check()
        self.assertEqual(e, [], e)

    def test_the_opening_line_is_required(self):
        s = self.script.replace("I've analyzed PR #124. Let me walk you through it.", "Here is an overview.")
        self.assertHas(self.errors(script=s), "must open with")

    def test_the_opening_line_uses_the_real_pr_number(self):
        self.assertHas(self.errors(script=self.script.replace("#124", "#99")), "must open with")

    def test_the_opening_must_continue_with_walk_through(self):
        s = self.script.replace(" Let me walk you through it.", " Here is the summary.")
        self.assertHas(self.errors(script=s), "walk you through")

    def test_a_missing_coverage_section(self):
        c = self.claims.split("## Coverage")[0] + "## To verify\n- x\n"
        self.assertHas(self.errors(claims=c), "no '## Coverage' section")

    def test_each_topic_is_required(self):
        c = "\n".join(l for l in self.claims.splitlines() if not l.startswith("- topic: security"))
        self.assertHas(self.errors(claims=c), "missing the topic 'security'")

    def test_unknown_field_and_missing_found(self):
        c = self.claims.replace("| found: C8", "| verdict: ok")
        e = self.errors(claims=c)
        self.assertHas(e, "unknown coverage field")
        self.assertHas(e, "add 'found: none'")

    def test_checked_text_is_required(self):
        c = self.claims.replace("checked: scanned all added lines for secrets and unsafe patterns | ", "")
        self.assertHas(self.errors(claims=c), "say what was checked")

    def test_found_must_name_real_claims(self):
        self.assertHas(self.errors(claims=self.claims.replace("found: C8", "found: C99")), "not a claim in the file")

    def test_a_finding_needs_a_code_ref_not_just_the_description(self):
        c = self.claims.replace("- [C8] One test rejects a bad token | ref: tests/test_middleware.py:1-2",
                                "- [C8] One test rejects a bad token | ref: description")
        self.assertHas(self.errors(claims=c), "needs a file and line ref")

    def test_found_none_is_fine_for_a_checked_topic(self):
        c = self.claims.replace("| found: C6, C7", "| found: none")
        self.assertEqual([e for e in self.errors(claims=c) if "Coverage" in e], [])

    def test_why_with_nothing_found_must_be_in_to_verify(self):
        c = self.claims.replace("| found: W1", "| found: none")
        self.assertHas(self.errors(claims=c), "does not state why")
        c2 = c.replace("## To verify\n", "## To verify\n- The PR does not state why the cookies were a problem.\n")
        self.assertEqual([e for e in self.errors(claims=c2) if "Coverage 'why'" in e], [])

    def test_the_script_must_talk_about_every_topic(self):
        s = self.script.replace("I scanned the added lines for secrets and found a live-looking key in the middleware file, "
                                "plus a token check with signature verification switched off. I did not scan the rest of the repository.",
                                "Nothing more to add here.")
        self.assertHas(self.errors(script=s), "never covers 'security'")

    def test_absolute_claims_are_rejected(self):
        for phrase in ("There are no vulnerabilities here.", "This is safe to merge.", "The change is fully tested.",
                       "I found no security issues."):
            s = self.script.replace("## Summary", "## Extra\n\n%s\n\n## Summary" % phrase)
            self.assertHas(self.errors(script=s), "absolute claim")

    def test_a_secret_must_never_be_read_aloud_or_copied(self):
        s = self.script.replace("a live-looking key", "the key %s" % FAKE_KEY)
        self.assertHas(self.errors(script=s), "contains a secret value")
        c = self.claims.replace("A live-looking key is assigned in code", "The key %s is assigned" % FAKE_KEY)
        self.assertHas(self.errors(claims=c), "contains a secret value")

    def test_a_high_severity_finding_must_be_addressed(self):
        c = self.claims.replace("| found: C4, C5", "| found: none")
        self.assertHas(self.errors(claims=c), "high-severity candidate")

    def test_to_verify_can_address_a_high_finding(self):
        c = self.claims.replace("| found: C4, C5", "| found: none").replace(
            "## To verify\n", "## To verify\n- Check the key in src/auth/middleware.py is not a real credential.\n")
        self.assertEqual([e for e in self.errors(claims=c) if "high-severity" in e], [])

    def test_without_the_flag_nothing_new_is_enforced(self):
        e, _ = cc.run_checks(self.script.replace("I've analyzed PR #124.", "Hello."),
                             self.claims.split("## Coverage")[0] + "## To verify\n- x\n", self.data)
        self.assertEqual([x for x in e if "Coverage" in x or "must open" in x], [])

    def test_the_small_fixtures_still_pass_with_coverage_off(self):
        fix = os.path.join(ROOT, "tests", "fixtures", "pr")
        with open(os.path.join(fix, "small_script.md"), encoding="utf-8") as f:
            script = f.read()
        with open(os.path.join(fix, "small_claims.md"), encoding="utf-8") as f:
            claims = f.read()
        e, _ = cc.run_checks(script, claims, pc.load_pr_data(os.path.join(fix, "small.json")))
        self.assertEqual(e, [])

    def test_cli_runs_coverage_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = {}
            for name, body in (("s.md", self.script), ("c.md", self.claims)):
                paths[name] = os.path.join(tmp, name)
                with open(paths[name], "w", encoding="utf-8") as f:
                    f.write(body)
            paths["d"] = os.path.join(tmp, "d.json")
            with open(paths["d"], "w", encoding="utf-8") as f:
                json.dump(self.data, f)
            cli = os.path.join(SCRIPTS, "check_pr_claims.py")
            ok = subprocess.run([sys.executable, "-I", cli, paths["s.md"], paths["c.md"], paths["d"]], capture_output=True, text=True)
            self.assertEqual(ok.returncode, 0, ok.stdout)
            bad_script = os.path.join(tmp, "bad.md")
            with open(bad_script, "w", encoding="utf-8") as f:
                f.write(self.script.replace("I've analyzed PR #124.", "Hello."))
            bad = subprocess.run([sys.executable, "-I", cli, bad_script, paths["c.md"], paths["d"]], capture_output=True, text=True)
            self.assertEqual(bad.returncode, 1)
            self.assertIn("must open with", bad.stdout)
            skip = subprocess.run([sys.executable, "-I", cli, "--no-coverage", bad_script, paths["c.md"], paths["d"]], capture_output=True, text=True)
            self.assertEqual(skip.returncode, 0, skip.stdout)


class TopicSpecTests(unittest.TestCase):
    def test_eight_topics_in_the_requested_order(self):
        spec = pc.load_topics()
        self.assertEqual([t["id"] for t in spec["topics"]],
                         ["about", "why", "files", "fit", "break", "security", "perf", "tests"])
        for t in spec["topics"]:
            self.assertNotIn("depth", t, t["id"])
            self.assertTrue(t["keywords"])

    def test_opening_line(self):
        self.assertEqual(pc.opening_line(124), "I've analyzed PR #124. Let me walk you through it.")

    def test_profile_block_loads(self):
        self.assertEqual(pc.load_profile()["label"], "PR review lead")


if __name__ == "__main__":
    unittest.main()
