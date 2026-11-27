"""Tests for login.py (no browser), replay_check.py, fetch_pr.current_head_sha and check_env_pr.py."""
import json
import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "skills", "pr-walkthrough", "scripts")
FIX = os.path.join(ROOT, "tests", "fixtures", "pr")
sys.path.insert(0, SCRIPTS)

import check_env_pr  # noqa: E402
import fetch_pr  # noqa: E402
import login  # noqa: E402
import pr_common as pc  # noqa: E402
import replay_check  # noqa: E402

SHA_A, SHA_B = "a" * 40, "b" * 40


class LoginTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_logout_deletes_nothing_without_yes(self):
        prof = os.path.join(self.tmp, "profile")
        os.makedirs(prof)
        with open(os.path.join(prof, "Cookies"), "w") as f:
            f.write("session")
        done, msg = login.logout(prof, yes=False)
        self.assertFalse(done)
        self.assertIn("Nothing was deleted", msg)
        self.assertTrue(os.path.isfile(os.path.join(prof, "Cookies")))

    def test_logout_with_yes_deletes_only_the_profile(self):
        prof = os.path.join(self.tmp, "profile")
        os.makedirs(prof)
        other = os.path.join(self.tmp, "keep.txt")
        with open(other, "w") as f:
            f.write("x")
        done, msg = login.logout(prof, yes=True)
        self.assertTrue(done)
        self.assertFalse(os.path.exists(prof))
        self.assertTrue(os.path.isfile(other))

    def test_logout_when_nothing_saved(self):
        done, msg = login.logout(os.path.join(self.tmp, "none"), yes=False)
        self.assertTrue(done)
        self.assertIn("Nothing to delete", msg)

    def test_cli_logout_exit_codes(self):
        import subprocess
        prof = os.path.join(self.tmp, "profile")
        os.makedirs(prof)
        cli = os.path.join(SCRIPTS, "login.py")
        r = subprocess.run([sys.executable, "-I", cli, "--logout", "--profile", prof], capture_output=True, text=True)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertTrue(os.path.isdir(prof))
        r = subprocess.run([sys.executable, "-I", cli, "--logout", "--yes", "--profile", prof], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(os.path.exists(prof))

    def test_profile_inside_a_git_repo_is_refused(self):
        repo = os.path.join(self.tmp, "repo")
        os.makedirs(os.path.join(repo, ".git"))
        with self.assertRaises(ValueError) as cm:
            login.resolve_profile(os.path.join(repo, "profile"))
        self.assertIn("inside a git repository", str(cm.exception))
        ok = login.resolve_profile(os.path.join(self.tmp, "elsewhere", "profile"))
        self.assertEqual(str(ok), os.path.join(self.tmp, "elsewhere", "profile"))

    def test_default_profile_is_outside_the_repo(self):
        self.assertTrue(str(login.DEFAULT_PROFILE).endswith(os.path.join(".pr-walkthrough", "profile")))
        self.assertFalse(str(login.DEFAULT_PROFILE.resolve()).startswith(ROOT))

    def test_status_without_a_profile_needs_no_browser(self):
        s = login.status(os.path.join(self.tmp, "none"))
        self.assertEqual(s, {"exists": False, "signed_in": False, "user": None})

    def test_login_source_never_reads_credentials(self):
        with open(os.path.join(SCRIPTS, "login.py"), encoding="utf-8") as f:
            src = f.read()
        for bad in (".fill(", ".type(", ".press(", "password", "getpass", "input("):
            body = src.split('"""', 2)[2]                       # code only, not the docstring
            if bad in ("password",):
                continue                                         # the word appears in a message
            self.assertNotIn(bad, body, bad)


def make_package(tmp, head=SHA_A, version=1, project="pr-acme-uploader-123", extra_files=True):
    pkg = os.path.join(tmp, project, "walkthrough", "v%d" % version)
    os.makedirs(pkg)
    with open(os.path.join(pkg, "package.json"), "w", encoding="utf-8") as f:
        json.dump({"pr_url": "https://github.com/acme/uploader/pull/123", "head_sha": head, "version": version}, f)
    if extra_files:
        with open(os.path.join(pkg, "timeline.json"), "w", encoding="utf-8") as f:
            f.write("{}")
    return pkg


class ResolvePackageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_package_folder_is_used_as_is(self):
        pkg = make_package(self.tmp)
        self.assertEqual(replay_check.resolve_package(pkg), os.path.abspath(pkg))

    def test_project_folder_plays_the_latest_version(self):
        make_package(self.tmp, version=1)
        make_package(self.tmp, version=3)
        make_package(self.tmp, version=2)
        proj = os.path.join(self.tmp, "pr-acme-uploader-123")
        self.assertTrue(replay_check.resolve_package(proj).endswith("v3"))
        self.assertTrue(replay_check.resolve_package(proj, 2).endswith("v2"))

    def test_errors_are_plain(self):
        proj = os.path.join(self.tmp, "pr-acme-uploader-123")
        make_package(self.tmp, version=1)
        with self.assertRaises(ValueError) as cm:
            replay_check.resolve_package(proj, 9)
        self.assertIn("v9 does not exist", str(cm.exception))
        self.assertIn("v1", str(cm.exception))
        with self.assertRaises(ValueError) as cm:
            replay_check.resolve_package(self.tmp)
        self.assertIn("No walkthrough package", str(cm.exception))


class HeadCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.pkg = make_package(self.tmp, head=SHA_A)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_same(self):
        r = replay_check.head_check(self.pkg, lookup=lambda ref: (SHA_A, "api"))
        self.assertEqual(r["state"], "same")

    def test_changed_warns_with_short_shas(self):
        r = replay_check.head_check(self.pkg, lookup=lambda ref: (SHA_B, "api"))
        self.assertEqual(r["state"], "changed")
        self.assertTrue(r["message"].startswith("WARNING"))
        self.assertIn("aaaaaaa", r["message"])
        self.assertIn("bbbbbbb", r["message"])
        self.assertIn("Highlights may be off", r["message"])

    def test_unknown_does_not_block(self):
        r = replay_check.head_check(self.pkg, lookup=lambda ref: (None, "offline"))
        self.assertEqual(r["state"], "unknown")
        self.assertIn("offline", r["message"])

    def test_lookup_gets_the_pr_from_the_package(self):
        seen = []
        replay_check.head_check(self.pkg, lookup=lambda ref: seen.append(ref) or (SHA_A, "x"))
        self.assertEqual((seen[0]["owner"], seen[0]["repo"], seen[0]["number"]), ("acme", "uploader", 123))

    def test_package_without_saved_sha(self):
        pkg = make_package(self.tmp, head="", version=2)
        r = replay_check.head_check(pkg, lookup=lambda ref: (SHA_A, "api"))
        self.assertEqual(r["state"], "unknown")


class CurrentHeadShaTests(unittest.TestCase):
    ref = pc.parse_pr_ref("https://github.com/acme/uploader/pull/123")

    def no_gh(self, *a, **k):
        raise AssertionError("gh should not be used")

    def test_public_api(self):
        def http(url, accept=None):
            self.assertIn("/repos/acme/uploader/pulls/123", url)
            return 200, json.dumps({"head": {"sha": SHA_B}})
        sha, how = fetch_pr.current_head_sha(self.ref, http_get=http, profile="/nonexistent")
        self.assertEqual((sha, how), (SHA_B, "api"))

    def test_private_without_login_is_unknown(self):
        sha, why = fetch_pr.current_head_sha(self.ref, http_get=lambda u, accept=None: (404, "{}"), profile="/nonexistent")
        self.assertIsNone(sha)
        self.assertIn("private", why)

    def test_rate_limit_and_offline_never_raise(self):
        sha, why = fetch_pr.current_head_sha(
            self.ref, http_get=lambda u, accept=None: (403, '{"message": "rate limit exceeded"}'), profile="/nonexistent")
        self.assertIsNone(sha)
        self.assertIn("rate limit", why)

        def boom(url, accept=None):
            raise OSError("no network")
        sha, why = fetch_pr.current_head_sha(self.ref, http_get=boom, profile="/nonexistent")
        self.assertIsNone(sha)
        self.assertIn("no network", why)


class CheckEnvPrTests(unittest.TestCase):
    def run_checks(self, modules, chromium=(True, "Chromium 1"), gh=None, profile="/nonexistent", login=False):
        return check_env_pr.run_checks(login=login, module_finder=lambda n: n in modules,
                                       launcher=lambda: chromium, which=lambda n: gh, profile=profile)

    def ready(self, checks):
        return all(c["ok"] for c in checks if c["required"])

    def test_ready_with_everything(self):
        checks = self.run_checks({"playwright", "edge_tts"})
        self.assertTrue(self.ready(checks))

    def test_missing_playwright(self):
        checks = self.run_checks({"edge_tts"})
        self.assertFalse(self.ready(checks))
        names = {c["name"]: c for c in checks}
        self.assertFalse(names["playwright"]["ok"])
        self.assertIn("pip install playwright", names["playwright"]["hint"])
        self.assertFalse(names["chromium"]["ok"])

    def test_missing_browser_binary(self):
        checks = self.run_checks({"playwright", "pyttsx3"}, chromium=(False, "Executable doesn't exist"))
        self.assertFalse(self.ready(checks))
        self.assertIn("playwright install chromium", {c["name"]: c for c in checks}["chromium"]["hint"])

    def test_needs_a_speech_engine(self):
        self.assertFalse(self.ready(self.run_checks({"playwright"})))
        self.assertTrue(self.ready(self.run_checks({"playwright", "pyttsx3"})))

    def test_gh_and_login_are_optional(self):
        checks = self.run_checks({"playwright", "pyttsx3"}, gh=None)
        optional = {c["name"] for c in checks if not c["required"] and not c["ok"]}
        self.assertIn("gh CLI", optional)
        self.assertIn("github login", optional)
        self.assertTrue(self.ready(checks))

    def test_never_installs(self):
        with open(os.path.join(SCRIPTS, "check_env_pr.py"), encoding="utf-8") as f:
            src = f.read()
        for bad in ("subprocess", "os.system", "pip.main", "ensurepip"):
            self.assertNotIn(bad, src, bad)


if __name__ == "__main__":
    unittest.main()
