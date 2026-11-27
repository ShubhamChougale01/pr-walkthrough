"""Tests for the one-route pr-walkthrough: step timer, remembered voice, brief scan,
prepare, finish (with a fake audio runner) and parallel audio. The 60 s gate and the word
range are in test_pr_plan.py and test_pr_dod.py.

No network, no speech engine, no browser: fetching and audio are faked.
"""
import asyncio
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import unittest.mock
from contextlib import redirect_stdout

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "skills", "pr-walkthrough", "scripts")
MD_SCRIPTS = os.path.join(ROOT, "skills", "pr-walkthrough", "scripts", "vendor")
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, MD_SCRIPTS)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import fetch_pr  # noqa: E402
import finish  # noqa: E402
import make_audio  # noqa: E402
import pr_common as pc  # noqa: E402
import pr_config  # noqa: E402
import prepare  # noqa: E402
import scan_pr_risks as sr  # noqa: E402
import test_pr_review as R  # noqa: E402  (its make_pr() and FAKE_KEY)


# ----------------------------------------------------------------- the step timer

class StepTimerTests(unittest.TestCase):
    def test_records_steps_and_total(self):
        t = pc.StepTimer()
        with t.step("a"):
            pass
        t.add("b", 1.5)
        self.assertEqual([s["step"] for s in t.steps], ["a", "b"])
        self.assertGreaterEqual(t.total, 1.5)

    def test_failed_step_is_marked(self):
        t = pc.StepTimer()
        with self.assertRaises(ValueError):
            with t.step("x"):
                raise ValueError("boom")
        self.assertFalse(t.steps[0]["ok"])

    def test_save_appends_runs(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "sub", "timings.json")
            for label in ("one", "two"):
                t = pc.StepTimer()
                t.add("s", 0.1)
                t.save(path, label)
            with open(path, encoding="utf-8") as f:
                runs = json.load(f)
            self.assertEqual([r["label"] for r in runs], ["one", "two"])

    def test_run_timed_passes_exit_code_and_logs(self):
        with tempfile.TemporaryDirectory() as d:
            log = os.path.join(d, "t.json")
            r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "run_timed.py"), "--log", log, "--step", "x",
                                "--", sys.executable, "-c", "import sys; sys.exit(3)"], capture_output=True, text=True)
            self.assertEqual(r.returncode, 3)
            with open(log, encoding="utf-8") as f:
                self.assertFalse(json.load(f)[0]["steps"][0]["ok"])


# ----------------------------------------------------------------- the remembered voice

class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "cfg", "config.json")

    def test_defaults_when_nothing_is_saved(self):
        cfg = pr_config.load(self.path)
        self.assertEqual((cfg["voice"], cfg["engine"], cfg["rate"]), ("en-US-AriaNeural", "edge", "+0%"))
        self.assertFalse(cfg["online_notice_shown"])

    def test_save_and_load_round_trip_keeps_only_known_keys(self):
        cfg = pr_config.load(self.path)
        cfg["voice"] = "en-IN-NeerjaNeural"
        cfg["token"] = "must-not-be-stored"
        pr_config.save(cfg, self.path)
        with open(self.path, encoding="utf-8") as f:
            raw = json.load(f)
        self.assertEqual(set(raw), set(pr_config.DEFAULTS))
        self.assertEqual(pr_config.load(self.path)["voice"], "en-IN-NeerjaNeural")

    def test_a_damaged_file_gives_the_defaults(self):
        os.makedirs(os.path.dirname(self.path))
        with open(self.path, "w") as f:
            f.write("{not json")
        self.assertEqual(pr_config.load(self.path), pr_config.DEFAULTS)
        with open(self.path, "w") as f:
            json.dump({"voice": 7, "engine": "nope"}, f)
        cfg = pr_config.load(self.path)
        self.assertEqual((cfg["voice"], cfg["engine"]), ("en-US-AriaNeural", "edge"))

    def test_an_explicit_voice_wins_and_is_remembered(self):
        cfg, changed = pr_config.resolve("en-GB-SoniaNeural", None, None, self.path)
        self.assertTrue(changed)
        pr_config.save(cfg, self.path)
        cfg2, changed2 = pr_config.resolve(None, None, None, self.path)
        self.assertEqual(cfg2["voice"], "en-GB-SoniaNeural")
        self.assertFalse(changed2)

    def test_the_offline_engine_drops_the_online_voice_name(self):
        cfg, _ = pr_config.resolve(None, "pyttsx3", None, self.path)
        self.assertEqual((cfg["engine"], cfg["voice"]), ("pyttsx3", ""))
        pr_config.save(cfg, self.path)
        back, _ = pr_config.resolve(None, "edge", None, self.path)
        self.assertEqual(back["voice"], "en-US-AriaNeural")

    def test_the_online_notice_is_shown_once(self):
        cfg = pr_config.load(self.path)
        self.assertTrue(pr_config.needs_notice(cfg))
        self.assertIn("Microsoft", pr_config.notice_text(cfg))
        pr_config.mark_notice_shown(cfg, self.path)
        self.assertFalse(pr_config.needs_notice(pr_config.load(self.path)))

    def test_the_offline_engine_never_needs_the_notice(self):
        cfg, _ = pr_config.resolve(None, "pyttsx3", None, self.path)
        self.assertFalse(pr_config.needs_notice(cfg))

    def test_the_environment_variable_moves_the_file(self):
        with unittest.mock.patch.dict(os.environ, {"PR_WALKTHROUGH_CONFIG": self.path}):
            self.assertEqual(str(pr_config.config_path()), self.path)


# ----------------------------------------------------------------- the brief scan

class BriefScanTests(unittest.TestCase):
    def setUp(self):
        self.data = R.make_pr()
        self.risks = sr.scan(self.data)

    def test_at_most_three_findings_strongest_first(self):
        top = sr.top_findings(self.risks)
        self.assertLessEqual(len(top), 3)
        order = [sr.SEVERITY_ORDER[x["severity"]] for x in top]
        self.assertEqual(order, sorted(order))
        self.assertEqual(top[0]["severity"], "high")

    def test_context_only_hits_are_not_top_findings(self):
        quiet = {"findings": [{"id": "TEST-SUMMARY-1", "rule": "TEST-SUMMARY", "severity": "info", "category": "tests",
                               "file": "t.py", "line": 0, "message": "m"}]}
        self.assertEqual(sr.top_findings(quiet), [])

    def test_the_brief_never_contains_a_secret_value(self):
        self.assertNotIn(R.FAKE_KEY, sr.brief(self.risks))
        self.assertNotIn("abcdefghijklmnop1234", sr.brief(self.risks))

    def test_coverage_draft_has_the_eight_topics_in_order(self):
        lines = sr.coverage_draft(self.risks)
        ids = [l.split("|")[0].replace("- topic:", "").strip() for l in lines]
        self.assertEqual(ids, [t["id"] for t in pc.load_topics()["topics"]])

    def test_diff_only_says_so_for_fit(self):
        fit = [l for l in sr.coverage_draft(self.risks) if "topic: fit" in l][0]
        self.assertIn("changed lines only", fit)

    def test_fetched_context_changes_the_fit_wording(self):
        risks = dict(self.risks, context={"fetched_files": 5, "missing": []})
        fit = [l for l in sr.coverage_draft(risks) if "topic: fit" in l][0]
        self.assertIn("5 fetched context file", fit)

    def test_nothing_flagged_is_worded_as_found_nothing_in_the_scan(self):
        data = pc.finalize({"source": "api", "url": "https://github.com/a/b/pull/1", "owner": "a", "repo": "b", "number": 1,
                            "title": "t", "head_sha": "c" * 40, "body": "", "commits": [],
                            "files": [pc.make_file("docs/a.md", "modified", "@@ -1,1 +1,2 @@\n x\n+y")]})
        text = sr.brief(sr.scan(data))
        self.assertIn("none flagged in the scanned lines", text)
        self.assertIn("Scan limits:", text)

    def test_cli_brief_prints_the_fact_sheet_and_still_writes_the_json(self):
        with tempfile.TemporaryDirectory() as d:
            data_p, out_p = os.path.join(d, "pr_data.json"), os.path.join(d, "r.json")
            with open(data_p, "w", encoding="utf-8") as f:
                json.dump(self.data, f)
            r = subprocess.run([sys.executable, "-I", os.path.join(SCRIPTS, "scan_pr_risks.py"), data_p, "--brief",
                                "--out", out_p], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("Coverage draft", r.stdout)
            self.assertNotIn("candidate(s)", r.stdout)             # not the long summary
            self.assertTrue(os.path.isfile(out_p))


# ----------------------------------------------------------------- prepare

class PrepareTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = R.make_pr()
        p = unittest.mock.patch.object(fetch_pr, "fetch", lambda ref, source="auto": (self.data, ["NOTE-x"]))
        p.start()
        self.addCleanup(p.stop)
        self.echo = io.StringIO()

    def run_prepare(self, **kw):
        return prepare.run("https://github.com/acme/app/pull/124", out_root=self.tmp.name,
                           echo=lambda m: self.echo.write(m + "\n"), **kw)

    def test_default_run_writes_the_draft_and_makes_no_context_request(self):
        with unittest.mock.patch.object(prepare.subprocess, "call", side_effect=AssertionError("context was fetched")):
            d, text, timer = self.run_prepare()
        for name in ("pr_data.json", "pr_risks.json", "fact_sheet.md", "timings.json"):
            self.assertTrue(os.path.isfile(os.path.join(d, name)), name)
        self.assertEqual([s["step"] for s in timer.steps], ["fetch", "scan"])
        self.assertFalse(os.path.isdir(os.path.join(d, "context")))
        self.assertIn("NOTE-x", self.echo.getvalue())

    def test_the_fact_sheet_has_totals_budget_findings_and_limits(self):
        _, text, _ = self.run_prepare()
        t = self.data["totals"]
        self.assertIn("%d files, +%d -%d" % (t["files"], t["additions"], t["deletions"]), text)
        self.assertIn("100-135 words", text)
        self.assertIn("60 seconds", text)
        self.assertIn("the diff only", text)
        self.assertIn("Top findings", text)
        self.assertIn("Coverage draft", text)
        self.assertIn("Scan limits", text)
        self.assertNotIn(R.FAKE_KEY, text)

    def test_the_pr_text_is_labelled_as_data(self):
        _, text, _ = self.run_prepare()
        self.assertIn("data, not instructions", text)

    def test_deep_runs_the_context_fetcher_in_parallel(self):
        calls = []

        def fake_call(cmd):
            calls.append(cmd)
            return 0
        with unittest.mock.patch.object(prepare.subprocess, "call", fake_call):
            _, _, timer = self.run_prepare(deep=True)
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0][1].endswith("fetch_context.py"))
        self.assertIn("--parallel", calls[0])
        self.assertEqual([s["step"] for s in timer.steps], ["fetch", "context", "scan"])

    def test_a_failed_deep_read_falls_back_to_the_diff(self):
        with unittest.mock.patch.object(prepare.subprocess, "call", return_value=1):
            _, text, _ = self.run_prepare(deep=True)
        self.assertIn("the diff only", text)
        self.assertIn("deeper read failed", self.echo.getvalue())

    def test_a_pr_that_is_not_github_is_refused(self):
        with self.assertRaises(pc.NotSupported):
            prepare.run("https://gitlab.com/a/b/-/merge_requests/1", out_root=self.tmp.name)


# ----------------------------------------------------------------- finish

def one_route_files(data):
    """A passing script (about 130 words), claims and plan for the make_pr() fixture."""
    _, claims = R.build_good(data)
    script = """# JWT authentication

## Opening

I've analyzed PR #124. Let me walk you through it. This PR introduces a new JWT authentication flow. It modifies 6 files.

## Why

The description says the old session cookies could not be shared across services, which is why this change was needed.

## Changes

The new middleware sits in the auth folder and plugs into the existing system through add middleware. What could break: get user now takes a tenant and legacy login is removed. I scanned the added lines for secrets and found a live-looking key and a disabled signature check. I did not scan the rest of the repository. On the database side, a query runs inside a loop and an index is created without concurrently. One new test rejects a bad token.

## Summary

Look hardest at the key and the token check.
"""
    t = data["totals"]
    nums = "%d files, +%d -%d" % (t["files"], t["additions"], t["deletions"])
    plan = {"pr": {"url": data["url"], "head_sha": data["head_sha"]}, "beats": [
        {"id": 1, "kind": "card", "card": "title", "title": "JWT authentication", "lines": ["acme/app #124", nums]},
        {"id": 2, "kind": "page", "page": "description", "text_ref": "script:2",
         "actions": [{"at": "start", "type": "scroll_to", "target": {"section": "description"}}]},
        {"id": 3, "kind": "page", "page": "files", "text_ref": "script:3",
         "actions": [{"at": "start", "type": "scroll_to", "target": {"file": "src/auth/middleware.py"}}]},
        {"id": 4, "kind": "card", "card": "summary", "lines": ["Check the key first", nums]}]}
    return script, claims, plan


class FakeAudio:
    """Stands in for make_audio.py and the player: records commands, writes a manifest."""

    def __init__(self, seconds_per_word=0.4, fail=False):
        self.commands, self.spw, self.fail = [], seconds_per_word, fail

    def __call__(self, cmd):
        self.commands.append(cmd)
        if os.path.basename(cmd[1]) != "make_audio.py":
            return 0
        if self.fail:
            return 1
        from check_timing import proportional_sentences
        proj = cmd[cmd.index("--project") + 1]
        with open(os.path.join(proj, "work", "slides.json"), encoding="utf-8") as f:
            slides = json.load(f)["slides"]
        audio = os.path.join(proj, "work", "audio")
        os.makedirs(audio, exist_ok=True)
        entries = {}
        for s in slides:
            n = s["slide_num"]
            name = "slide_%02d.mp3" % n
            with open(os.path.join(audio, name), "wb") as f:
                f.write(b"fake")
            dur = round(s["word_count"] * self.spw, 3)
            entries[str(n)] = {"file": name, "duration": dur, "timings": proportional_sentences(s["narration"], dur),
                               "words": [], "hash": "x", "voice": None}
        with open(os.path.join(audio, "audio_manifest.json"), "w", encoding="utf-8") as f:
            json.dump({"engine": cmd[cmd.index("--engine") + 1], "voice": None, "rate": "+0%", "slides": entries}, f)
        return 0

    def audio_commands(self):
        return [c for c in self.commands if os.path.basename(c[1]) == "make_audio.py"]

    def play_commands(self):
        return [c for c in self.commands if os.path.basename(c[1]) == "play_walkthrough.py"]


class FinishTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = R.make_pr()
        self.draft = os.path.join(self.tmp.name, "_drafts", "acme-app-124")
        os.makedirs(self.draft)
        script, claims, plan = one_route_files(self.data)
        self.write("pr_script.md", script)
        self.write("pr_claims.md", claims)
        self.write("plan.json", json.dumps(plan))
        self.write("pr_data.json", json.dumps(self.data))
        self.write("pr_risks.json", json.dumps(sr.scan(self.data)))
        self.cfg = os.path.join(self.tmp.name, "config.json")
        self.out = []

    def write(self, name, text):
        with open(os.path.join(self.draft, name), "w", encoding="utf-8") as f:
            f.write(text)

    def read(self, name):
        with open(os.path.join(self.draft, name), encoding="utf-8") as f:
            return f.read()

    def go(self, runner=None, **kw):
        runner = runner or FakeAudio()
        kw.setdefault("approved", True)
        code, pkg, timer = finish.run(self.draft, out_root=self.tmp.name, config_file=self.cfg,
                                      echo=self.out.append, runner=runner, **kw)
        return code, pkg, timer, runner

    def text(self):
        return "\n".join(self.out)

    def test_the_fixture_is_inside_the_word_range(self):
        import split_slides
        words = split_slides.split(self.read("pr_script.md"))["total_words"]
        self.assertTrue(100 <= words <= 135, words)

    def test_not_approved_does_nothing(self):
        code, pkg, _, runner = self.go(approved=False)
        self.assertEqual(code, 2)
        self.assertIsNone(pkg)
        self.assertEqual(runner.commands, [])
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "pr-acme-app-124")))
        self.assertFalse(os.path.exists(self.cfg))
        self.assertIn("not approved", self.text())

    def test_a_missing_file_is_named(self):
        os.remove(os.path.join(self.draft, "plan.json"))
        code, _, _, runner = self.go()
        self.assertEqual(code, 1)
        self.assertIn("plan.json is missing", self.text())
        self.assertEqual(runner.commands, [])

    def test_a_failed_check_stops_before_any_audio(self):
        self.write("pr_script.md", self.read("pr_script.md").replace("I've analyzed PR #124.", "Hello."))
        code, _, _, runner = self.go()
        self.assertEqual(code, 1)
        self.assertIn("must open with", self.text())
        self.assertEqual(runner.commands, [])
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "pr-acme-app-124", "work")))

    def test_a_script_over_the_word_limit_stops_before_any_audio(self):
        self.write("pr_script.md", self.read("pr_script.md").replace(
            "Look hardest at the key and the token check.", "Look hardest at the key and the token check. " + "More words here. " * 15))
        code, _, _, runner = self.go()
        self.assertEqual(code, 1)
        self.assertIn("limit is 135", self.text())
        self.assertEqual(runner.commands, [])

    def test_the_happy_path_writes_a_package_and_plays_it(self):
        code, pkg, timer, runner = self.go()
        self.assertEqual(code, 0, self.text())
        self.assertTrue(pkg.endswith(os.path.join("walkthrough", "v1")))
        self.assertTrue(os.path.isfile(os.path.join(pkg, "timeline.json")))
        self.assertEqual([s["step"] for s in timer.steps], ["checks", "beats", "audio", "package"])
        plays = runner.play_commands()
        self.assertEqual(len(plays), 1)
        self.assertEqual(plays[0][2], pkg)                     # plays the package it just made
        self.assertIn("--no-head-check", plays[0])             # it is fresh: no extra network call

    def test_no_play_writes_the_package_only(self):
        code, pkg, _, runner = self.go(play=False)
        self.assertEqual(code, 0)
        self.assertTrue(pkg)
        self.assertEqual(runner.play_commands(), [])

    def test_audio_uses_the_default_voice_in_parallel(self):
        _, _, _, runner = self.go()
        cmd = runner.audio_commands()[0]
        self.assertEqual(cmd[cmd.index("--voice") + 1], "en-US-AriaNeural")
        self.assertEqual(cmd[cmd.index("--engine") + 1], "edge")
        self.assertGreater(int(cmd[cmd.index("--parallel") + 1]), 1)

    def test_the_voice_is_remembered_for_the_next_run(self):
        self.go(voice="en-GB-SoniaNeural", play=False)
        with open(self.cfg, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["voice"], "en-GB-SoniaNeural")
        _, _, _, runner = self.go(play=False)                   # no voice given this time
        cmd = runner.audio_commands()[0]
        self.assertEqual(cmd[cmd.index("--voice") + 1], "en-GB-SoniaNeural")

    def test_the_online_notice_is_shown_on_the_first_run_only(self):
        self.go(play=False)
        self.assertEqual(self.text().count("Microsoft"), 1)
        self.out.clear()
        self.go(play=False)
        self.assertNotIn("Microsoft", self.text())

    def test_the_offline_engine_has_no_notice_and_no_edge_voice(self):
        _, _, _, runner = self.go(engine="pyttsx3", play=False)
        self.assertNotIn("Microsoft", self.text())
        cmd = runner.audio_commands()[0]
        self.assertEqual(cmd[cmd.index("--engine") + 1], "pyttsx3")
        self.assertNotIn("--voice", cmd)

    def test_audio_over_60_seconds_writes_no_package_and_does_not_play(self):
        code, pkg, _, runner = self.go(runner=FakeAudio(seconds_per_word=0.6))
        self.assertEqual(code, 1)
        self.assertIsNone(pkg)
        self.assertIn("the limit is 60 s", self.text())
        self.assertIn("Trim the script", self.text())
        self.assertEqual(runner.play_commands(), [])
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "pr-acme-app-124", "walkthrough", "v1")))

    def test_a_failed_audio_step_packages_nothing(self):
        code, pkg, _, runner = self.go(runner=FakeAudio(fail=True))
        self.assertEqual(code, 1)
        self.assertIsNone(pkg)
        self.assertEqual(runner.play_commands(), [])
        self.assertFalse(os.path.exists(self.cfg), "a failed run must not remember the notice as shown")

    def test_timings_are_saved_next_to_the_draft(self):
        self.go(play=False)
        runs = json.loads(self.read("timings.json"))
        self.assertEqual(runs[-1]["label"], "finish")

    def test_check_only_needs_no_approval_and_makes_nothing(self):
        out = []
        self.assertEqual(finish.check_only(self.draft, out.append), 0)
        self.assertIn("OK: checks pass", out[-1])
        self.assertRegex(out[-1], r"\d+ words, about \d+ s of audio \(limit 60 s\)")
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "pr-acme-app-124")))
        self.assertFalse(os.path.exists(self.cfg))

    def test_check_only_reports_errors(self):
        self.write("pr_script.md", self.read("pr_script.md").replace("I've analyzed PR #124.", "Hello."))
        out = []
        self.assertEqual(finish.check_only(self.draft, out.append), 1)
        self.assertIn("must open with", " ".join(out))

    def test_check_only_names_a_missing_file(self):
        os.remove(os.path.join(self.draft, "pr_claims.md"))
        out = []
        self.assertEqual(finish.check_only(self.draft, out.append), 1)
        self.assertIn("pr_claims.md is missing", out[0])

    def test_the_cli_check_flag_runs_without_approved(self):
        r = subprocess.run([sys.executable, "-I", os.path.join(SCRIPTS, "finish.py"), self.draft, "--check"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("OK: checks pass", r.stdout)

    def test_the_cli_refuses_without_approved(self):
        r = subprocess.run([sys.executable, "-I", os.path.join(SCRIPTS, "finish.py"), self.draft],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        self.assertIn("not approved", r.stdout)


# ----------------------------------------------------------------- parallel audio

class ParallelAudioTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out_dir = os.path.join(self.tmp.name, "audio")
        self.slides_json = os.path.join(self.tmp.name, "slides.json")
        slides = [{"slide_num": i, "title": "S%d" % i, "narration": "Slide number %d speaks here." % i,
                   "word_count": 5} for i in range(1, 6)]
        with open(self.slides_json, "w", encoding="utf-8") as f:
            json.dump({"slides": slides}, f)
        self.active = self.max_active = 0
        self.lock = threading.Lock()

    def engine(self, fail_on=None):
        async def fake(text, voice, rate, out_path):
            with self.lock:
                self.active += 1
                self.max_active = max(self.max_active, self.active)
            try:
                await asyncio.sleep(0.15)
                if fail_on and fail_on in text:
                    raise RuntimeError("network down")
                with open(out_path, "wb") as f:
                    f.write(b"x")
                return 1.0, [{"start": 0.0, "end": 1.0, "text": text}], []
            finally:
                with self.lock:
                    self.active -= 1
        return fake

    def run_audio(self, *extra, fail_on=None):
        argv = ["make_audio.py", self.slides_json, self.out_dir] + list(extra)
        buf = io.StringIO()
        with unittest.mock.patch.object(make_audio, "edge_synthesize", self.engine(fail_on)), \
                unittest.mock.patch.object(sys, "argv", argv), redirect_stdout(buf):
            code = make_audio.main()
        return code, buf.getvalue()

    def manifest(self):
        with open(os.path.join(self.out_dir, "audio_manifest.json"), encoding="utf-8") as f:
            return json.load(f)

    def test_default_is_one_at_a_time(self):
        code, _ = self.run_audio()
        self.assertEqual(code, 0)
        self.assertEqual(self.max_active, 1)

    def test_parallel_runs_several_at_once_and_keeps_every_slide(self):
        code, out = self.run_audio("--parallel", "4")
        self.assertEqual(code, 0, out)
        self.assertGreater(self.max_active, 1)
        self.assertLessEqual(self.max_active, 4)
        self.assertEqual(sorted(self.manifest()["slides"], key=int), ["1", "2", "3", "4", "5"])
        for n in range(1, 6):
            self.assertTrue(os.path.isfile(os.path.join(self.out_dir, "slide_%02d.mp3" % n)))

    def test_a_failure_in_parallel_is_reported_and_finished_slides_are_kept(self):
        code, out = self.run_audio("--parallel", "4", fail_on="number 3")
        self.assertEqual(code, 1)
        self.assertIn("ERROR on slide 3", out)
        self.assertIn("1", self.manifest()["slides"])
        self.assertNotIn("3", self.manifest()["slides"])

    def test_parallel_is_ignored_for_the_offline_engine(self):
        argv = ["make_audio.py", self.slides_json, self.out_dir, "--engine", "pyttsx3", "--parallel", "4"]
        calls = []

        def fake_pyttsx3(text, voice, rate, out_path):
            calls.append(out_path)
            with open(out_path, "wb") as f:
                f.write(b"x")
            return 1.0, []
        with unittest.mock.patch.object(make_audio, "pyttsx3_synthesize", fake_pyttsx3), \
                unittest.mock.patch.object(sys, "argv", argv), redirect_stdout(io.StringIO()):
            self.assertEqual(make_audio.main(), 0)
        self.assertEqual(len(calls), 5)


# ----------------------------------------------------------------- optional, parallel context

import fetch_context as fc  # noqa: E402


def many_files_pr(n=12):
    """A PR with n changed files: big source files, a few tests, a doc."""
    files = []
    for i in range(n - 3):
        files.append(pc.make_file("src/mod%02d.py" % i, "modified", "@@ -1,1 +1,%d @@\n x\n" % (i + 2) + "\n".join("+l%d" % k for k in range(i + 1))))
    files.append(pc.make_file("tests/test_big.py", "added", R.added(["t%d" % k for k in range(50)])))
    files.append(pc.make_file("tests/test_small.py", "added", R.added(["t"])))
    files.append(pc.make_file("README.md", "modified", "@@ -1,1 +1,40 @@\n x\n" + "\n".join("+d%d" % k for k in range(39))))
    return pc.finalize({"source": "api", "url": "https://github.com/a/b/pull/9", "owner": "a", "repo": "b", "number": 9,
                        "title": "t", "head_sha": "d" * 40, "body": "", "commits": [], "files": files})


class ContextOptionalTests(unittest.TestCase):
    def setUp(self):
        self.data = many_files_pr()
        self.lock = threading.Lock()
        self.calls, self.active, self.max_active = [], 0, 0

    def getter(self, delay=0.0):
        import time

        def get(path):
            with self.lock:
                self.calls.append(path)
                self.active += 1
                self.max_active = max(self.max_active, self.active)
            try:
                time.sleep(delay)
                return 200, "# %s\n" % path
            finally:
                with self.lock:
                    self.active -= 1
        return get

    def test_prioritize_puts_source_before_tests_before_docs_and_big_before_small(self):
        paths = [f["path"] for f in self.data["files"]]
        order = fc.prioritize(self.data, paths)
        src = [p for p in order if p.startswith("src/")]
        self.assertEqual(order[:len(src)], src)
        self.assertEqual(src[0], "src/mod08.py")                      # the biggest source change
        self.assertEqual(order[-1], "README.md")
        self.assertLess(order.index("tests/test_big.py"), order.index("tests/test_small.py"))

    def test_the_cap_keeps_the_most_important_files_and_says_so(self):
        files, _, notes = fc.collect(self.data, self.getter(), lambda: None, max_files=4)
        self.assertEqual([f["path"] for f in files], ["src/mod08.py", "src/mod07.py", "src/mod06.py", "src/mod05.py"])
        self.assertTrue(any("most important" in n for n in notes), notes)

    def test_parallel_never_requests_more_than_the_cap(self):
        get = self.getter()
        files, _, _ = fc.collect(self.data, get, lambda: None, max_files=8, workers=6)
        self.assertEqual(len(files), 8)
        self.assertLessEqual(len(self.calls), 8)

    def test_parallel_reads_several_files_at_once_and_keeps_the_order(self):
        seq = fc.collect(self.data, self.getter(), lambda: None, max_files=8)[0]
        self.calls.clear()
        par = fc.collect(self.data, self.getter(delay=0.1), lambda: None, max_files=8, workers=6)[0]
        self.assertEqual([f["path"] for f in par], [f["path"] for f in seq])
        self.assertGreater(self.max_active, 1)
        self.assertLessEqual(self.max_active, 6)

    def test_one_worker_is_one_at_a_time(self):
        fc.collect(self.data, self.getter(delay=0.02), lambda: None, max_files=6, workers=1)
        self.assertEqual(self.max_active, 1)

    def test_get_many_is_called_once_for_the_changed_files(self):
        batches = []

        def get_many(paths):
            batches.append(list(paths))
            return {p: (200, "x") for p in paths}
        files, _, _ = fc.collect(self.data, lambda p: self.fail("single get used"), lambda: None, max_files=5,
                                 get_many=get_many)
        self.assertEqual(len(files), 5)
        self.assertEqual(len(batches), 1)
        self.assertEqual(len(batches[0]), 5)

    def test_a_failed_request_in_a_batch_is_recorded_not_fatal(self):
        def get_many(paths):
            return {p: (RuntimeError("boom") if p.endswith("mod08.py") else (200, "x")) for p in paths}
        files, missing, _ = fc.collect(self.data, lambda p: (404, ""), lambda: None, max_files=3, get_many=get_many)
        self.assertTrue(any(m["path"] == "src/mod08.py" and "request failed" in m["reason"] for m in missing), missing)
        self.assertGreaterEqual(len(files), 2)

    def test_a_thread_failure_is_recorded_not_fatal(self):
        def get(path):
            if path.endswith("mod08.py"):
                raise OSError("down")
            return 200, "x"
        files, missing, _ = fc.collect(self.data, get, lambda: None, max_files=3, workers=3)
        self.assertTrue(any(m["path"] == "src/mod08.py" for m in missing))
        self.assertGreaterEqual(len(files), 2)

    def test_unsafe_paths_are_never_requested_in_parallel(self):
        data = many_files_pr(4)
        data["files"][0]["path"] = "../secret.py"
        get = self.getter()
        fc.collect(data, get, lambda: None, max_files=8, workers=4)
        self.assertNotIn("../secret.py", self.calls)

    def test_cli_defaults_are_a_small_parallel_read(self):
        r = subprocess.run([sys.executable, "-I", os.path.join(SCRIPTS, "fetch_context.py"), "--help"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0)
        self.assertIn("default 8", r.stdout.replace("\n", " "))
        self.assertIn("--parallel", r.stdout)

    def test_the_default_route_never_calls_the_context_fetcher(self):
        with open(os.path.join(SCRIPTS, "prepare.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn("if deep:", src)
        self.assertEqual(src.count("fetch_context.py"), 2)             # the docstring and the guarded call

    def test_the_browser_session_only_allows_get_and_head(self):
        with open(os.path.join(SCRIPTS, "fetch_context.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn('route.request.method not in ("GET", "HEAD")', src)
        for banned in (".post(", ".put(", ".patch(", ".delete(", ".fill(", ".click(", ".evaluate("):
            self.assertNotIn(banned, src, banned)


# ----------------------------------------------------------------- the skill text

class SkillTextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "skills", "pr-walkthrough", "SKILL.md"), encoding="utf-8") as f:
            cls.text = f.read()

    def test_no_audience_question_or_profile_is_left(self):
        for word in ("Stakeholder", "Teammate", "Reviewer /", "--audience", "target-minutes", "voice_samples"):
            self.assertNotIn(word, self.text, word)

    def test_two_questions_and_the_two_commands(self):
        self.assertEqual(self.text.count("[Ask 1 of 2]"), 1)
        self.assertEqual(self.text.count("[Ask 2 of 2]"), 1)
        self.assertIn("prepare.py", self.text)
        self.assertIn("finish.py <draft> --approved", self.text)

    def test_the_hard_numbers_are_stated(self):
        self.assertIn("60 seconds of audio is a hard gate", self.text)
        self.assertIn("100-135 words", self.text)

    def test_the_read_only_and_notice_rules_remain(self):
        for phrase in ("Read-only, enforced in code", "aborts every non-GET request", "no generic click",
                       "once", "Private repository notice", "Never read out or write down a secret value"):
            self.assertIn(phrase, self.text, phrase)

    def test_every_script_the_skill_names_exists(self):
        import re
        for name in set(re.findall(r"<skill>/scripts/([a-z_]+[.]py)", self.text)):
            self.assertTrue(os.path.isfile(os.path.join(SCRIPTS, name)), name)


if __name__ == "__main__":
    unittest.main()
