"""Tests that close the gaps found in the definition-of-done review (plan section 11):

- point 5: nothing that makes audio, a package or a playback window can run before the user
  approved the script and plan;
- point 2: one review-lead profile: scripts and plans inside 100-135 words and 1-3 page beats;
- Windows console: every script prints without crashing on a cp1252 stdout, even when the PR
  text has an emoji or CJK.

No network, no speech engine, no browser.
"""
import copy
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "skills", "pr-walkthrough", "scripts")
FIX = os.path.join(ROOT, "tests", "fixtures", "pr")
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, os.path.join(ROOT, "skills", "pr-walkthrough", "scripts", "vendor"))

import build_beats  # noqa: E402
import pr_common as pc  # noqa: E402
import split_slides  # noqa: E402
import validate_plan  # noqa: E402
import write_package  # noqa: E402


def read(name):
    with open(os.path.join(FIX, name), encoding="utf-8") as f:
        return f.read()


def run(script, *args, env_extra=None, cwd=None):
    env = dict(os.environ)
    env.pop("PYTHONUTF8", None)
    env["PYTHONIOENCODING"] = "cp1252"           # what a Windows pipe or console often is
    env.update(env_extra or {})
    return subprocess.run([sys.executable, os.path.join(SCRIPTS, script)] + list(args),
                          capture_output=True, cwd=cwd, env=env, timeout=60)


class ApprovalGateTests(unittest.TestCase):
    """DoD 5: no audio and no browser before the user approves the script and plan."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def build_beats_cli(self, *extra):
        return run("build_beats.py", os.path.join(FIX, "small_script.md"), "--pr-data", os.path.join(FIX, "small.json"),
                   "--plan", os.path.join(FIX, "small_plan.json"), "--out", os.path.join(self.tmp, "output"), *extra)

    def test_build_beats_refuses_without_approval_and_creates_nothing(self):
        r = self.build_beats_cli()
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertIn(b"not approved", r.stdout)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "output")), "nothing may be created before approval")

    def test_build_beats_with_approval_creates_the_project_and_records_it(self):
        r = self.build_beats_cli("--approved")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        proj = os.path.join(self.tmp, "output", "pr-acme-uploader-123")
        self.assertTrue(os.path.isfile(os.path.join(proj, "work", "slides.json")))
        with open(os.path.join(proj, "work", pc.APPROVAL_FILE), encoding="utf-8") as f:
            rec = json.load(f)
        self.assertEqual(len(rec["script_sha256"]), 64)

    def test_write_package_refuses_without_the_approval_record(self):
        proj = os.path.join(self.tmp, "output", "pr-acme-uploader-123")
        os.makedirs(os.path.join(proj, "work", "audio"))
        with open(os.path.join(proj, "work", "audio", "audio_manifest.json"), "w") as f:
            json.dump({"slides": {}}, f)                      # audio exists, approval does not
        pkg, msgs = write_package.write_package(
            proj, os.path.join(FIX, "small_script.md"), None, os.path.join(FIX, "small_plan.json"),
            os.path.join(FIX, "small.json"))
        self.assertIsNone(pkg)
        self.assertTrue(any("no approval recorded" in m for m in msgs), msgs)
        self.assertFalse(os.path.isdir(os.path.join(proj, "walkthrough")), "no package folder may be written")

    def test_pre_approval_scripts_never_open_a_player_or_make_audio(self):
        """The scripts run before the approval checkpoint cannot start the player, Playwright
        windows or speech engines (fetch_pr's headless page read for private PRs is the one
        browser use, and it opens no window and plays nothing)."""
        for name in ("check_pr_claims.py", "validate_plan.py", "build_beats.py", "check_timing.py"):
            with open(os.path.join(SCRIPTS, name), encoding="utf-8") as f:
                src = f.read()
            imports = re.findall(r"^\s*(?:import|from)\s+([\w.]+)", src, re.M)
            for banned in ("playwright", "play_walkthrough", "pw_targets", "make_audio", "edge_tts", "pyttsx3",
                           "voice_samples", "subprocess"):
                self.assertNotIn(banned, [i.split(".")[0] for i in imports], "%s imports %s" % (name, banned))
        with open(os.path.join(SCRIPTS, "fetch_pr.py"), encoding="utf-8") as f:
            self.assertNotIn("headless=False", f.read())

    def test_skill_md_gates_finish_on_the_approval(self):
        with open(os.path.join(ROOT, "skills", "pr-walkthrough", "SKILL.md"), encoding="utf-8") as f:
            text = f.read()
        self.assertRegex(text, r"finish\.py[^\n]*--approved")
        self.assertLess(text.index("### 4. Check"), text.index("### 5. Approval"))
        self.assertLess(text.index("### 5. Approval"), text.index("finish.py <draft> --approved"))


class OneProfileTests(unittest.TestCase):
    """DoD 2: one review-lead profile. Scripts are written here from the medium fixture PR;
    validate_plan is the judge."""

    DATA = pc.load_pr_data(os.path.join(FIX, "medium.json"))

    @classmethod
    def narration(cls, words):
        """`words` words of filler grouped into sentences, deterministic."""
        out, n = [], 0
        while n < words:
            k = min(11, words - n)
            out.append(" ".join(["word%d" % ((n + i) % 7) for i in range(k)]).capitalize() + ".")
            n += k
        return " ".join(out)

    def make(self, n_pages, total_words):
        files = [f["path"] for f in self.DATA["files"]]
        n_beats = n_pages + 2
        per = total_words // n_beats
        beats = [{"id": 1, "kind": "card", "card": "title", "title": "T", "lines": ["x"]}]
        sections = ["# Title\n\n## Intro\n\n" + self.narration(per)]
        for i in range(n_pages):
            beats.append({"id": i + 2, "kind": "page", "page": "files" if i else "description",
                          "actions": [{"at": "start", "type": "scroll_to",
                                       "target": {"file": files[i % len(files)]} if i else {"section": "description"}}]})
            sections.append("## Beat %d\n\n%s" % (i + 2, self.narration(per)))
        beats.append({"id": n_pages + 2, "kind": "card", "card": "summary", "lines": ["x"]})
        sections.append("## Summary\n\n" + self.narration(per))
        return {"pr": {"url": self.DATA["url"]}, "beats": beats}, "\n\n".join(sections) + "\n"

    def judge(self, n_pages, total_words):
        plan, script = self.make(n_pages, total_words)
        errors, _ = validate_plan.validate(copy.deepcopy(plan), self.DATA, script)
        return [e for e in errors if "card says" not in e]

    def test_profile_is_one_block_with_the_decided_numbers(self):
        prof = pc.load_profile()
        self.assertEqual((prof["min_words"], prof["max_words"], prof["max_seconds"]), (100, 135, 60))
        self.assertEqual((prof["min_page_beats"], prof["max_page_beats"]), (1, 3))

    def test_a_script_in_range_passes_for_one_to_three_page_beats(self):
        for pages in (1, 2, 3):
            self.assertEqual(self.judge(pages, 120), [], pages)

    def test_a_script_over_the_word_limit_is_refused(self):
        errors = self.judge(2, 200)
        self.assertTrue(any("limit is 135" in e for e in errors), errors)

    def test_a_script_under_the_minimum_is_refused(self):
        errors = self.judge(2, 60)
        self.assertTrue(any("minimum is 100" in e for e in errors), errors)

    def test_four_page_beats_are_refused(self):
        errors = self.judge(4, 120)
        self.assertTrue(any("page beats" in e for e in errors), errors)

    def test_no_audience_option_is_left_in_the_cli(self):
        for name in ("validate_plan.py", "write_package.py"):
            r = subprocess.run([sys.executable, "-I", os.path.join(SCRIPTS, name), "--help"], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, name)
            self.assertNotIn("audience", r.stdout.lower(), name)
            self.assertNotIn("target-minutes", r.stdout, name)


class ConsoleSafetyTests(unittest.TestCase):
    """Windows consoles and pipes are often cp1252: no script may crash printing PR text."""

    EMOJI = "Add retry ✅ 日本語 café “quoted”"

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        d = json.loads(read("small.json"))
        d["title"] = cls.EMOJI
        d["body"] = (d.get("body") or "") + " " + cls.EMOJI
        cls.unicode_data = os.path.join(cls.tmp, "pr_unicode.json")
        with open(cls.unicode_data, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)

    @classmethod
    def tearDownClass(cls):
        import shutil
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def assertNoCrash(self, r, label):
        self.assertNotIn(b"UnicodeEncodeError", r.stderr, "%s crashed: %s" % (label, r.stderr[-400:]))
        self.assertNotIn(b"Traceback", r.stderr, "%s: %s" % (label, r.stderr[-400:]))

    def test_helper_replaces_instead_of_raising(self):
        code = ("import sys; sys.path.insert(0, %r); import pr_common as pc; pc.console_safe(); "
                "print('ok \\u2705 \\u65e5')" % SCRIPTS)
        r = subprocess.run([sys.executable, "-c", code], capture_output=True,
                           env=dict(os.environ, PYTHONIOENCODING="cp1252:strict"), timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(b"ok ? ?", r.stdout)

    def test_fetch_summary_with_unicode_title(self):
        r = run("fetch_pr.py", "--summary-of", self.unicode_data)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNoCrash(r, "fetch_pr --summary-of")
        self.assertIn(b"Add retry", r.stdout)

    def test_check_pr_claims_with_unicode_pr(self):
        r = run("check_pr_claims.py", os.path.join(FIX, "small_script.md"), os.path.join(FIX, "small_claims.md"), self.unicode_data)
        self.assertNoCrash(r, "check_pr_claims")

    def test_validate_plan_with_unicode_pr(self):
        r = run("validate_plan.py", os.path.join(FIX, "small_plan.json"), self.unicode_data)
        self.assertNoCrash(r, "validate_plan")

    def test_replay_check_error_with_unicode_path(self):
        odd = os.path.join(self.tmp, "no_package_é日")
        os.makedirs(odd, exist_ok=True)
        r = run("replay_check.py", odd)
        self.assertEqual(r.returncode, 1)
        self.assertNoCrash(r, "replay_check")

    def test_help_and_checks_of_every_script_never_crash(self):
        for name in sorted(os.listdir(SCRIPTS)):
            if not name.endswith(".py") or name == "pr_common.py":
                continue
            r = run(name, "--help") if name != "safety.py" else run(name)
            self.assertNoCrash(r, name)

    def test_every_main_calls_console_safe(self):
        for name in sorted(os.listdir(SCRIPTS)):
            if not name.endswith(".py") or name == "pr_common.py":
                continue
            with open(os.path.join(SCRIPTS, name), encoding="utf-8") as f:
                src = f.read()
            if "def main(" in src or "__main__" in src:
                self.assertIn("console_safe()", src, "%s does not call console_safe()" % name)

    def test_printed_literals_in_scripts_are_ascii(self):
        """Fixed strings the scripts print (not regexes, not browser overlay text) must be ASCII."""
        for name in ("login.py", "check_env_pr.py", "replay_check.py", "build_beats.py", "write_package.py"):
            with open(os.path.join(SCRIPTS, name), encoding="utf-8") as f:
                for i, line in enumerate(f, 1):
                    if re.search(r"print\(", line):
                        self.assertTrue(line.isascii(), "%s:%d prints a non-ASCII literal: %s" % (name, i, line.strip()))


if __name__ == "__main__":
    unittest.main()
