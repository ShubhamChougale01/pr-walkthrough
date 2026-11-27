"""Tests for pr-walkthrough phase 2: validate_plan, build_beats, check_timing, write_package.
No network and no speech engine: audio is faked (empty files plus a hand-made manifest).
"""
import copy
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

import build_beats  # noqa: E402
import check_timing  # noqa: E402
import pr_common as pc  # noqa: E402
import validate_plan  # noqa: E402
import write_package  # noqa: E402


def read(name):
    with open(os.path.join(FIX, name), encoding="utf-8") as f:
        return f.read()


SCRIPT = read("small_script.md")
PLAN = json.loads(read("small_plan.json"))
DATA = pc.load_pr_data(os.path.join(FIX, "small.json"))


def validate(plan=None, script=SCRIPT, data=None):
    return validate_plan.validate(copy.deepcopy(plan or PLAN), data or DATA, script)


def fake_manifest(script_text, with_sentences=True, engine="edge", skip=()):
    """A make_audio-style manifest: 0.4 s a word, optional sentence timings."""
    from check_timing import proportional_sentences
    import split_slides
    slides = {}
    for s in split_slides.split(script_text)["slides"]:
        n = s["slide_num"]
        if n in skip:
            continue
        dur = round(s["word_count"] * 0.4, 3)
        slides[str(n)] = {"file": "slide_%02d.mp3" % n, "duration": dur,
                          "timings": proportional_sentences(s["narration"], dur) if with_sentences else [],
                          "words": [], "hash": "x", "voice": "en-US-AriaNeural"}
    return {"engine": engine, "voice": "en-US-AriaNeural", "rate": "+0%", "slides": slides}


class ValidatePlanTests(unittest.TestCase):
    def assertError(self, errors, text):
        self.assertTrue(any(text in e for e in errors), "no error containing %r in %r" % (text, errors))

    def test_good_plan(self):
        e, w = validate()
        self.assertEqual(e, [])                                      # 107 words is inside 100-135
        self.assertEqual(w, [])

    def test_a_leftover_audience_key_in_an_old_plan_is_ignored(self):
        plan = copy.deepcopy(PLAN)
        plan["audience"] = "reviewer"
        e, _ = validate(plan)
        self.assertEqual(e, [])

    def test_action_type_not_allowed(self):
        plan = copy.deepcopy(PLAN)
        plan["beats"][2]["actions"][1]["type"] = "click"
        e, _ = validate(plan)
        self.assertError(e, "'click' is not allowed")

    def test_target_file_not_in_pr(self):
        plan = copy.deepcopy(PLAN)
        plan["beats"][2]["actions"][0]["target"]["file"] = "src/nope.py"
        e, _ = validate(plan)
        self.assertError(e, "not in the PR")

    def test_lines_outside_hunks_is_a_warning(self):
        plan = copy.deepcopy(PLAN)
        plan["beats"][2]["actions"][1]["target"]["lines"] = [500, 510]
        e, w = validate(plan)
        self.assertEqual(e, [])
        self.assertTrue(any("outside the changed hunks" in x for x in w))

    def test_bad_lines_and_side(self):
        plan = copy.deepcopy(PLAN)
        plan["beats"][2]["actions"][1]["target"]["lines"] = [9, 3]
        plan["beats"][2]["actions"][2]["target"]["side"] = "X"
        e, _ = validate(plan)
        self.assertError(e, "'lines' must be")
        self.assertError(e, "side must be")

    def test_bad_at(self):
        plan = copy.deepcopy(PLAN)
        plan["beats"][2]["actions"][0]["at"] = "later"
        e, _ = validate(plan)
        self.assertError(e, "'at' must be")

    def test_missing_target(self):
        plan = copy.deepcopy(PLAN)
        del plan["beats"][2]["actions"][1]["target"]
        e, _ = validate(plan)
        self.assertError(e, "needs a target")

    def test_section_target_on_files_beat(self):
        plan = copy.deepcopy(PLAN)
        plan["beats"][2]["actions"][0]["target"] = {"section": "description"}
        e, _ = validate(plan)
        self.assertError(e, "belongs on a description page beat")

    def test_no_title_or_summary_card(self):
        plan = copy.deepcopy(PLAN)
        plan["beats"][0]["card"] = "summary"
        plan["beats"][-1]["card"] = "title"
        e, _ = validate(plan)
        self.assertError(e, "first beat must be the title card")
        self.assertError(e, "last beat must be the summary card")

    def test_beat_ids(self):
        plan = copy.deepcopy(PLAN)
        plan["beats"][1]["id"] = 7
        e, _ = validate(plan)
        self.assertError(e, "Beat ids must be 1..N")

    def _page_beat_errors(self, page_beats):
        plan = copy.deepcopy(PLAN)
        page = [b for b in plan["beats"] if b["kind"] == "page"]
        extra = [copy.deepcopy(page[-1]) for _ in range(max(0, page_beats - len(page)))]
        plan["beats"] = [plan["beats"][0]] + (page + extra)[:page_beats] + [plan["beats"][-1]]
        for i, b in enumerate(plan["beats"], 1):
            b["id"] = i
        e, _ = validate_plan.validate(plan, DATA, None)
        return [x for x in e if "page beats" in x]

    def test_one_to_three_page_beats_are_allowed(self):
        for n in (1, 2, 3):
            self.assertEqual(self._page_beat_errors(n), [], n)

    def test_zero_or_four_page_beats_are_refused(self):
        for n in (0, 4, 8):
            e = self._page_beat_errors(n)
            self.assertEqual(len(e), 1, n)
            self.assertIn("needs 1 to 3", e[0])

    def test_a_tiny_pr_needs_no_special_minimum(self):
        data = copy.deepcopy(DATA)
        data["files"] = data["files"][:1]
        data.pop("totals", None)
        plan = copy.deepcopy(PLAN)
        plan["beats"] = [plan["beats"][0], plan["beats"][1], plan["beats"][-1]]
        for i, b in enumerate(plan["beats"], 1):
            b["id"] = i
        e, _ = validate_plan.validate(plan, data, None)
        self.assertEqual([x for x in e if "page beats" in x], [])

    def test_script_over_135_words_is_an_error(self):
        words = validate_plan.split_slides.split(SCRIPT)["total_words"]
        padded = SCRIPT.rstrip() + " " + " ".join(["more"] * (136 - words)) + "\n"
        e, _ = validate(script=padded)
        self.assertError(e, "limit is 135 (60 seconds of audio)")
        self.assertError(e, "Cut about 1 words")

    def test_135_words_exactly_is_allowed(self):
        words = validate_plan.split_slides.split(SCRIPT)["total_words"]
        padded = SCRIPT.rstrip() + " " + " ".join(["more"] * (135 - words)) + "\n"
        self.assertEqual(validate_plan.split_slides.split(padded)["total_words"], 135)
        e, _ = validate(script=padded)
        self.assertEqual([x for x in e if "words" in x], [])

    def test_script_under_100_words_is_an_error(self):
        short = SCRIPT.replace("The tests cover the retry limit. They live in test upload dot py.", "Tests.")
        words = validate_plan.split_slides.split(short)["total_words"]
        self.assertLess(words, 100)
        e, _ = validate(script=short)
        self.assertError(e, "minimum is 100")

    def test_card_numbers_must_match_totals(self):
        plan = copy.deepcopy(PLAN)
        plan["beats"][0]["lines"] = ["acme/uploader #123", "7 files, +220 -40"]
        e, _ = validate(plan)
        self.assertError(e, "card says 7 files")
        self.assertError(e, "card says 220 additions")
        self.assertError(e, "card says 40 deletions")

    def test_actions_on_card(self):
        plan = copy.deepcopy(PLAN)
        plan["beats"][0]["actions"] = [{"at": "start", "type": "clear_highlight"}]
        e, _ = validate(plan)
        self.assertError(e, "a card beat has no actions")

    def test_narration_must_exist(self):
        e, _ = validate(script=SCRIPT.replace("## Summary\n", "## Summary\n\n"))
        self.assertEqual(e, [])
        e, _ = validate(script=SCRIPT.split("## Summary")[0])
        self.assertError(e, "has 4 '##' sections but the plan has 5 beats")
        empty = SCRIPT.replace("The tests cover the retry limit. They live in test upload dot py.", "")
        e, _ = validate(script=empty)
        self.assertError(e, "has no narration")

    def test_text_ref_must_match(self):
        plan = copy.deepcopy(PLAN)
        plan["beats"][1]["text_ref"] = "script:4"
        e, _ = validate(plan)
        self.assertError(e, "text_ref")

    def test_no_script_is_a_warning(self):
        e, w = validate(script=None)
        self.assertEqual(e, [])
        self.assertTrue(any("No script given" in x for x in w))

    def test_head_sha_change_warns(self):
        plan = copy.deepcopy(PLAN)
        plan["pr"]["head_sha"] = "9" * 40
        _, w = validate(plan)
        self.assertTrue(any("changed since the plan" in x for x in w))

    def test_parse_at(self):
        p = validate_plan.parse_at
        self.assertEqual(p("start"), ("start", 0.0))
        self.assertEqual(p("sentence:3"), ("sentence", 3))
        self.assertEqual(p(2.5), ("seconds", 2.5))
        for bad in ("sentence:x", "now", -1, True, None):
            self.assertIsNone(p(bad), bad)


class BuildBeatsTests(unittest.TestCase):
    def test_beats_annotated(self):
        data, errors = build_beats.build(SCRIPT, PLAN)
        self.assertEqual(errors, [])
        self.assertEqual([s["slide_num"] for s in data["slides"]], [1, 2, 3, 4, 5])
        self.assertEqual(data["slides"][0]["card"], "title")
        self.assertEqual(data["slides"][2]["page"], "files")
        self.assertEqual(data["slides"][2]["beat"], 3)

    def test_count_mismatch_and_empty(self):
        _, errors = build_beats.build(SCRIPT.split("## Summary")[0], PLAN)
        self.assertTrue(any("5 beats" in e for e in errors))
        _, errors = build_beats.build(SCRIPT.replace("The tests cover the retry limit. They live in test upload dot py.", ""))
        self.assertTrue(any("no narration" in e for e in errors))


class CheckTimingTests(unittest.TestCase):
    def run_check(self, plan=None, manifest=None, script=SCRIPT):
        return check_timing.check(copy.deepcopy(plan or PLAN), manifest or fake_manifest(script), script)

    def assertError(self, errors, text):
        self.assertTrue(any(text in e for e in errors), "no error containing %r in %r" % (text, errors))

    def test_good(self):
        e, w, notes, tl = self.run_check()
        self.assertEqual((e, notes), ([], []))
        self.assertEqual(len(tl["beats"]), 5)
        b3 = tl["beats"][2]
        self.assertEqual(b3["timing"], "manifest")
        self.assertEqual(b3["actions"][0], {"t": 0.0, "type": "scroll_to", "target": {"file": "src/upload.py"}})
        starts = [s["start"] for s in b3["sentences"]]
        self.assertEqual([a["t"] for a in b3["actions"] if a["type"] == "clear_highlight"], [starts[1]])
        self.assertEqual(tl["lead"], 0.4)

    def test_missing_audio(self):
        e, _, _, _ = self.run_check(manifest=fake_manifest(SCRIPT, skip=(3,)))
        self.assertError(e, "beat 3 has no audio")

    def test_sentence_does_not_exist(self):
        plan = copy.deepcopy(PLAN)
        plan["beats"][2]["actions"][3]["at"] = "sentence:9"
        e, _, _, _ = self.run_check(plan)
        self.assertError(e, "sentence:9 does not exist")

    def test_action_after_beat_ends(self):
        plan = copy.deepcopy(PLAN)
        plan["beats"][3]["actions"][1]["at"] = 999
        e, _, _, _ = self.run_check(plan)
        self.assertError(e, "after the beat ends")

    def test_conflicting_actions(self):
        plan = copy.deepcopy(PLAN)
        b = plan["beats"][2]
        b["actions"].append({"at": "sentence:0", "type": "highlight",
                             "target": {"file": "src/upload.py", "lines": [50, 52], "side": "R"}})
        e, _, _, _ = self.run_check(plan)
        self.assertError(e, "highlight and highlight both happen")
        plan = copy.deepcopy(PLAN)
        plan["beats"][2]["actions"].append({"at": "sentence:1", "type": "highlight",
                                            "target": {"file": "src/upload.py", "lines": [43, 61]}})
        e, _, _, _ = self.run_check(plan)                      # highlight + clear at the same moment
        self.assertError(e, "conflict")

    def test_same_action_twice_is_fine(self):
        plan = copy.deepcopy(PLAN)
        plan["beats"][2]["actions"].append(copy.deepcopy(plan["beats"][2]["actions"][2]))
        e, _, _, _ = self.run_check(plan)
        self.assertEqual(e, [])

    def test_proportional_conversion(self):
        e, _, notes, tl = self.run_check(manifest=fake_manifest(SCRIPT, with_sentences=False, engine="pyttsx3"))
        self.assertEqual(e, [])
        self.assertTrue(notes and "proportional" in notes[0])
        self.assertIn("3", notes[0])
        b3 = tl["beats"][2]
        self.assertEqual(b3["timing"], "proportional")
        sents = b3["sentences"]
        self.assertEqual(sents[0]["start"], 0.0)
        self.assertAlmostEqual(sents[-1]["end"], b3["duration"], places=2)
        self.assertGreater(sents[1]["start"], 0)

    def test_cli_writes_timeline(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name, text in (("plan.json", json.dumps(PLAN)), ("script.md", SCRIPT),
                               ("audio_manifest.json", json.dumps(fake_manifest(SCRIPT)))):
                with open(os.path.join(tmp, name), "w", encoding="utf-8") as f:
                    f.write(text)
            import subprocess
            r = subprocess.run([sys.executable, "-I", os.path.join(SCRIPTS, "check_timing.py"), tmp],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertTrue(os.path.isfile(os.path.join(tmp, "timeline.json")))


class WritePackageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.proj = os.path.join(self.tmp, "output", "pr-acme-uploader-123")
        self.audio = os.path.join(self.proj, "work", "audio")
        os.makedirs(self.audio)
        manifest = fake_manifest(SCRIPT)
        for e in manifest["slides"].values():
            with open(os.path.join(self.audio, e["file"]), "wb") as f:
                f.write(b"fake")
        with open(os.path.join(self.audio, "audio_manifest.json"), "w", encoding="utf-8") as f:
            json.dump(manifest, f)
        pc.write_approval(os.path.join(self.proj, "work"), SCRIPT)     # the user approved (step 7)
        self.paths = {k: os.path.join(FIX, v) for k, v in (
            ("script", "small_script.md"), ("claims", "small_claims.md"),
            ("plan", "small_plan.json"), ("data", "small.json"))}

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, **over):
        p = dict(self.paths)
        p.update(over)
        return write_package.write_package(self.proj, p["script"], p["claims"], p["plan"], p["data"])

    def test_versions_increment_and_nothing_is_overwritten(self):
        pkg1, _ = self.write()
        self.assertTrue(pkg1.endswith("v1"))
        marker = os.path.join(pkg1, "marker.txt")
        with open(marker, "w") as f:
            f.write("keep me")
        pkg2, _ = self.write()
        self.assertTrue(pkg2.endswith("v2"))
        self.assertTrue(os.path.isfile(marker))                # v1 untouched
        self.assertEqual(write_package.versions(os.path.dirname(pkg1)), [1, 2])

    def test_package_contents(self):
        pkg, _ = self.write()
        for name in ("package.json", "pr_data.json", "pr_claims.md", "script.md", "plan.json",
                     "audio_manifest.json", "timeline.json"):
            self.assertTrue(os.path.isfile(os.path.join(pkg, name)), name)
        self.assertEqual(sorted(os.listdir(os.path.join(pkg, "audio"))),
                         ["slide_%02d.mp3" % i for i in range(1, 6)])
        with open(os.path.join(pkg, "package.json"), encoding="utf-8") as f:
            meta = json.load(f)
        self.assertEqual((meta["version"], meta["profile"], meta["engine"], meta["voice"]),
                         (1, "review-lead", "edge", "en-US-AriaNeural"))
        self.assertNotIn("audience", meta)
        self.assertEqual(meta["head_sha"], DATA["head_sha"])
        self.assertEqual(meta["pr_url"], "https://github.com/acme/uploader/pull/123")
        self.assertTrue(meta["created"].endswith("Z"))
        self.assertEqual(meta["beats"], 5)

    def test_failed_checks_write_nothing(self):
        bad = json.loads(json.dumps(PLAN))
        bad["beats"][2]["actions"][0]["target"]["file"] = "src/nope.py"
        bad_path = os.path.join(self.tmp, "bad_plan.json")
        with open(bad_path, "w", encoding="utf-8") as f:
            json.dump(bad, f)
        pkg, msgs = self.write(plan=bad_path)
        self.assertIsNone(pkg)
        self.assertTrue(any("not in the PR" in m for m in msgs))
        self.assertFalse(os.path.exists(os.path.join(self.proj, "walkthrough")))

    def _slow_audio(self, seconds_per_word):
        manifest = fake_manifest(SCRIPT)
        for n, e in manifest["slides"].items():
            e["duration"] = round(e["duration"] / 0.4 * seconds_per_word, 3)
        with open(os.path.join(self.audio, "audio_manifest.json"), "w", encoding="utf-8") as f:
            json.dump(manifest, f)

    def test_audio_over_60_seconds_writes_no_package(self):
        self._slow_audio(0.6)                                  # 107 words x 0.6 s = 64 s
        pkg, msgs = self.write()
        self.assertIsNone(pkg)
        self.assertTrue(any("the limit is 60 s" in m for m in msgs), msgs)
        self.assertFalse(os.path.exists(os.path.join(self.proj, "walkthrough")))

    def test_audio_just_under_60_seconds_is_written(self):
        self._slow_audio(0.55)                                 # 107 words x 0.55 s = 58.9 s
        pkg, _ = self.write()
        self.assertIsNotNone(pkg)

    def test_the_error_says_how_many_words_to_cut(self):
        self._slow_audio(0.6)
        _, msgs = self.write()
        self.assertTrue(any("about" in m and "words" in m for m in msgs), msgs)

    def test_missing_manifest(self):
        os.remove(os.path.join(self.audio, "audio_manifest.json"))
        pkg, msgs = self.write()
        self.assertIsNone(pkg)
        self.assertTrue(any("make_audio.py" in m for m in msgs))


if __name__ == "__main__":
    unittest.main()
