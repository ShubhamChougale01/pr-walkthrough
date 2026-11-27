"""Tests for pr-walkthrough: URL parsing, diff parsing, totals, fetching (mocked), audiences.
No network. Run: .venv\\Scripts\\python -m unittest discover -s tests -v
"""
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "skills", "pr-walkthrough", "scripts")
FIX = os.path.join(ROOT, "tests", "fixtures", "pr")
sys.path.insert(0, SCRIPTS)

import fetch_pr  # noqa: E402
import pr_common as pc  # noqa: E402


def fixture(name):
    return pc.load_pr_data(os.path.join(FIX, name + ".json"))


class ParseRefTests(unittest.TestCase):
    def test_full_urls(self):
        for url in ("https://github.com/acme/up-loader/pull/12",
                    "https://github.com/acme/up-loader/pull/12/",
                    "https://github.com/acme/up-loader/pull/12/files",
                    "https://github.com/acme/up-loader/pull/12/changes#diff-abc",
                    "https://github.com/acme/up-loader/pull/12/commits/0123456789abcdef"):
            r = pc.parse_pr_ref(url)
            self.assertEqual((r["owner"], r["repo"], r["number"]), ("acme", "up-loader", 12), url)
            self.assertEqual(r["url"], "https://github.com/acme/up-loader/pull/12")

    def test_number_with_repo(self):
        self.assertEqual(pc.parse_pr_ref("#7", repo="a/b")["url"], "https://github.com/a/b/pull/7")
        self.assertEqual(pc.parse_pr_ref("7", repo="a/b")["number"], 7)

    def test_rejections(self):
        bad = ["https://gitlab.com/a/b/merge_requests/3", "https://github.com/a/b/issues/3",
               "https://github.com/a/b/pull/3/merge", "http://github.com.evil.test/a/b/pull/3",
               "https://github.com/a/b", "42", "not a link", ""]
        for b in bad:
            with self.assertRaises(pc.NotSupported, msg=b):
                pc.parse_pr_ref(b)
        with self.assertRaises(pc.NotSupported):
            pc.parse_pr_ref("5", repo="not-a-repo")

    def test_non_github_message(self):
        with self.assertRaises(pc.NotSupported) as cm:
            pc.parse_pr_ref("https://gitlab.com/a/b/merge_requests/3")
        self.assertIn("not supported yet", str(cm.exception))

    def test_project_name(self):
        self.assertEqual(pc.project_name("acme", "uploader", 123), "pr-acme-uploader-123")


DIFF = """diff --git a/src/a.py b/src/a.py
index 111..222 100644
--- a/src/a.py
+++ b/src/a.py
@@ -1,3 +1,4 @@
 one
+two
 three
 four
@@ -10,2 +11,2 @@ def f():
-old
+new
 keep
diff --git a/new.txt b/new.txt
new file mode 100644
--- /dev/null
+++ b/new.txt
@@ -0,0 +1,2 @@
+a
+b
diff --git a/gone.txt b/gone.txt
deleted file mode 100644
--- a/gone.txt
+++ /dev/null
@@ -1 +0,0 @@
-x
diff --git a/old.py b/moved.py
similarity index 90%
rename from old.py
rename to moved.py
diff --git a/img.png b/img.png
Binary files a/img.png and b/img.png differ
"""


class DiffTests(unittest.TestCase):
    def test_parse_unified_diff(self):
        files = {f["path"]: f for f in pc.parse_unified_diff(DIFF)}
        self.assertEqual(set(files), {"src/a.py", "new.txt", "gone.txt", "moved.py", "img.png"})
        a = files["src/a.py"]
        self.assertEqual((a["additions"], a["deletions"], a["status"]), (2, 1, "modified"))
        self.assertEqual(a["hunks"][0], {"old_start": 1, "old_lines": 3, "new_start": 1, "new_lines": 4})
        self.assertEqual(a["hunks"][1]["new_start"], 11)
        self.assertEqual(files["new.txt"]["status"], "added")
        self.assertEqual(files["new.txt"]["hunks"][0]["old_lines"], 0)
        self.assertEqual(files["gone.txt"]["status"], "removed")
        self.assertEqual(files["gone.txt"]["hunks"][0]["old_lines"], 1)   # "@@ -1 +0,0 @@"
        self.assertEqual((files["moved.py"]["status"], files["moved.py"]["old_path"]), ("renamed", "old.py"))
        self.assertEqual(files["img.png"]["hunks"], [])

    def test_commits_from_patch(self):
        text = ("From %s Mon Sep 17 00:00:00 2001\nFrom: A <a@x>\nSubject: [PATCH 1/2] First\n thing\n\n"
                "Because reasons.\n---\n f | 1 +\n\ndiff --git a/f b/f\n"
                "From %s Mon Sep 17 00:00:00 2001\nFrom: A <a@x>\nSubject: [PATCH 2/2] Second\n\n---\n f | 1 +\n"
                % ("a" * 40, "b" * 40))
        c = pc.parse_patch_commits(text)
        self.assertEqual([x["sha"][0] for x in c], ["a", "b"])
        self.assertEqual(c[0]["message"], "First thing\n\nBecause reasons.")
        self.assertEqual(c[1]["message"], "Second")


class TotalsTests(unittest.TestCase):
    def test_fixture_totals_computed(self):
        for name, expect in (("small", (3, 43, 2, 2)), ("medium", (12, 448, 40, 3)),
                             ("large", (45, 3590, 365, 4))):
            d = fixture(name)
            t = pc.compute_totals(d)
            self.assertEqual((t["files"], t["additions"], t["deletions"], t["commits"]), expect, name)
            self.assertEqual(d["totals"], t, name)

    def test_large_rule(self):
        self.assertFalse(pc.is_large(fixture("small")))
        self.assertFalse(pc.is_large(fixture("medium")))
        self.assertTrue(pc.is_large(fixture("large")))
        d = fixture("small")
        d["files"][0]["additions"] = 3001
        self.assertTrue(pc.is_large(pc.finalize(d)))        # many lines, few files

    def test_group_by_dir(self):
        g = pc.group_by_dir(fixture("small"))
        self.assertEqual(g["src"]["files"], 1)
        self.assertEqual(g["."]["files"], 1)                # README at the root

    def test_summary_flags(self):
        self.assertIn("LARGE PR", fetch_pr.summary(fixture("large")))
        self.assertIn("no description", fetch_pr.summary(fixture("medium")))
        self.assertNotIn("LARGE PR", fetch_pr.summary(fixture("small")))


class ApiFetchTests(unittest.TestCase):
    def make_http(self, status=200):
        pr = {"title": "T", "body": "B", "user": {"login": "u"}, "state": "open",
              "base": {"ref": "main"}, "head": {"ref": "f", "sha": "c" * 40}}
        commits = [{"sha": "c" * 40, "commit": {"message": "m"}}]
        files = [{"filename": "a.py", "status": "modified", "additions": 1, "deletions": 1,
                  "patch": "@@ -1,2 +1,2 @@\n-x\n+y\n z"}]
        calls = []

        def http_get(url, accept=None):
            calls.append(url)
            if status != 200:
                return status, "{}"
            body = files if "/files" in url else commits if "/commits" in url else pr
            return 200, json.dumps(body)
        http_get.calls = calls
        return http_get

    def test_fetch_api(self):
        http = self.make_http()
        d = fetch_pr.fetch_api(pc.parse_pr_ref("https://github.com/o/r/pull/3"), http)
        self.assertEqual((d["title"], d["author"], d["base"], d["head"]), ("T", "u", "main", "f"))
        self.assertEqual(d["totals"], {"files": 1, "additions": 1, "deletions": 1, "commits": 1})
        self.assertEqual(d["files"][0]["hunks"][0]["new_lines"], 2)
        self.assertTrue(all(c.startswith("https://api.github.com/") for c in http.calls))

    def test_private_is_reported(self):
        with self.assertRaises(fetch_pr.PrivateOrMissing):
            fetch_pr.fetch_api(pc.parse_pr_ref("https://github.com/o/r/pull/3"), self.make_http(404))

    def test_rate_limit_message(self):
        def http(url, accept=None):
            return 403, '{"message": "API rate limit exceeded"}'
        with self.assertRaises(fetch_pr.FetchError) as cm:
            fetch_pr.fetch_api(pc.parse_pr_ref("https://github.com/o/r/pull/3"), http)
        self.assertIn("rate limit", str(cm.exception))
        self.assertNotIsInstance(cm.exception, fetch_pr.PrivateOrMissing)


class GhFetchTests(unittest.TestCase):
    def test_fetch_gh_with_fake_runner(self):
        class R:
            def __init__(self, out, rc=0):
                self.stdout, self.stderr, self.returncode = out, "", rc

        view = {"title": "T", "body": "B", "author": {"login": "u"}, "baseRefName": "main",
                "headRefName": "f", "headRefOid": "d" * 40, "state": "OPEN",
                "commits": [{"oid": "d" * 40, "messageHeadline": "Head", "messageBody": "Body\n"}]}
        seen = []

        def run(cmd, **kw):
            seen.append(cmd)
            return R(json.dumps(view)) if cmd[2] == "view" else R(DIFF)
        d = fetch_pr.fetch_gh(pc.parse_pr_ref("https://github.com/o/r/pull/3"), run)
        self.assertEqual(d["commits"][0]["message"], "Head\n\nBody")
        self.assertEqual(d["totals"]["files"], 5)
        self.assertTrue(all(c[:2] == ["gh", "pr"] and c[2] in ("view", "diff") for c in seen))  # read-only verbs

    def test_gh_failure_is_reported(self):
        class R:
            stdout, stderr, returncode = "", "not found", 1
        with self.assertRaises(fetch_pr.FetchError):
            fetch_pr.fetch_gh(pc.parse_pr_ref("https://github.com/o/r/pull/3"), lambda *a, **k: R())


class ProfileTests(unittest.TestCase):
    def test_profile_loads(self):
        p = pc.load_profile()
        self.assertEqual((p["min_words"], p["max_words"]), (100, 135))
        self.assertEqual(p["max_seconds"], 60)
        self.assertEqual((p["min_page_beats"], p["max_page_beats"]), (1, 3))

    def test_word_cap_fits_in_60_seconds_at_the_measured_pace(self):
        p = pc.load_profile()
        self.assertLessEqual(p["max_words"] / p["words_per_minute"] * 60, 60)
        self.assertFalse(hasattr(pc, "load_audiences"))



if __name__ == "__main__":
    unittest.main()
