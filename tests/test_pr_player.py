"""Player tests against a local mock PR site (synthetic HTML in tests/mock_pr_site.py,
served on 127.0.0.1 in test mode). Real headless Chromium, fake audio (generated tones).

Skipped with a clear message if Playwright or its Chromium is not installed.
"""
import json
import math
import os
import shutil
import struct
import sys
import tempfile
import unittest
import wave

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "skills", "pr-walkthrough", "scripts")
FIX = os.path.join(ROOT, "tests", "fixtures", "pr")
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, os.path.join(ROOT, "tests"))

import pr_common as pc  # noqa: E402
import safety  # noqa: E402
import write_package  # noqa: E402

try:
    from playwright.sync_api import sync_playwright
    import play_walkthrough as pw
    import pw_targets
    HAVE_PLAYWRIGHT = True
except ImportError:
    HAVE_PLAYWRIGHT = False

from mock_pr_site import MockSite  # noqa: E402

SKIP_MSG = "Playwright (or its Chromium) is not installed: pip install playwright; playwright install chromium"


def read(name):
    with open(os.path.join(FIX, name), encoding="utf-8") as f:
        return f.read()


def load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def write_tone(path, seconds, freq=330.0, rate=16000):
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        frames = b"".join(struct.pack("<h", int(2500 * math.sin(2 * math.pi * freq * i / rate)))
                          for i in range(int(rate * seconds)))
        w.writeframes(frames)


def build_package(tmp, plan=None):
    """A real replay package for the small fixture: tone audio, sentence timings 0.9 s long
    every 1.15 s, written through write_package so the whole chain is exercised."""
    import split_slides
    proj = os.path.join(tmp, "output", "pr-acme-uploader-123")
    audio = os.path.join(proj, "work", "audio")
    os.makedirs(audio)
    script = read("small_script.md")
    slides = {}
    for s in split_slides.split(script)["slides"]:
        n = s["slide_num"]
        sents = [x for x in __import__("re").split(r"(?<=[.!?])\s+", s["narration"].strip()) if x]
        timings = [{"start": round(0.15 + i * 1.15, 3), "end": round(0.15 + i * 1.15 + 0.9, 3), "text": t}
                   for i, t in enumerate(sents)]
        dur = round(timings[-1]["end"] + 0.3, 3)
        name = "slide_%02d.wav" % n
        write_tone(os.path.join(audio, name), dur)
        slides[str(n)] = {"file": name, "duration": dur, "timings": timings, "words": [], "hash": "x", "voice": None}
    with open(os.path.join(audio, "audio_manifest.json"), "w", encoding="utf-8") as f:
        json.dump({"engine": "pyttsx3", "voice": None, "rate": "+0%", "slides": slides}, f)
    write_package.pc.write_approval(os.path.join(proj, "work"), script)     # the user approved (step 7)
    plan_path = os.path.join(FIX, "small_plan.json")
    if plan is not None:
        plan_path = os.path.join(tmp, "plan.json")
        with open(plan_path, "w", encoding="utf-8") as f:
            json.dump(plan, f)
    pkg, msgs = write_package.write_package(
        proj, os.path.join(FIX, "small_script.md"), os.path.join(FIX, "small_claims.md"), plan_path,
        os.path.join(FIX, "small.json"))
    assert pkg, msgs
    return pkg


@unittest.skipUnless(HAVE_PLAYWRIGHT, SKIP_MSG)
class PlayerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            with sync_playwright() as p:
                p.chromium.launch(headless=True).close()
        except Exception as e:                                   # browser binary missing
            raise unittest.SkipTest("%s (%s)" % (SKIP_MSG, str(e)[:80]))
        cls.tmp = tempfile.mkdtemp()
        cls.data = pc.load_pr_data(os.path.join(FIX, "small.json"))
        cls.pkg = build_package(cls.tmp)
        cls.site = MockSite(cls.data, lazy={"tests/test_upload.py"}).start()

    @classmethod
    def tearDownClass(cls):
        cls.site.stop()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        self.site.requests.clear()

    def run_player(self, on_tick=None, pkg=None, **opts):
        opts.setdefault("exit_when_done", True)
        with sync_playwright() as p:
            ctx, player = pw.open_player(p, pkg or self.pkg, headless=True, test_host=self.site.host,
                                         on_tick=on_tick, **opts)
            try:
                report = player.play()
            finally:
                ctx.close()
        return report, player

    # ------------------------------------------------------------- the main run
    def test_full_walkthrough_syncs_everything(self):
        snaps, checks = [], {}
        s_path = "src/upload.py"
        sha = pw_targets.path_sha(s_path)

        def tick(pl):
            ev = pl.events
            beats = [e for e in ev if e["kind"] == "beat"]
            if not beats:
                return
            bid = beats[-1]["beat"]
            st = pl.session.state()
            snaps.append((bid, st["card"], st["caption"], round(st["t"], 3)))
            if bid == 3 and "geom" not in checks and any(
                    e["kind"] == "action" and e["beat"] == 3 and e["type"] == "highlight" for e in ev):
                last = None
                for _ in range(40):                      # wait for the smooth scroll to settle
                    pl.session.wait(60)
                    now = pl.session.page.evaluate("window.scrollY")
                    if now == last:
                        break
                    last = now
                checks["geom"] = pl.session.page.evaluate("""([sha]) => {
                    const sr = document.getElementById('__pw_overlay').shadowRoot;
                    const hl = sr.querySelector('.hl').getBoundingClientRect();
                    const cells = [...document.querySelectorAll(`table[data-diff-anchor="diff-${sha}"] td[data-line-number][data-diff-side="right"]`)]
                        .filter(c => +c.dataset.lineNumber >= 43 && +c.dataset.lineNumber <= 61);
                    const rows = cells.map(c => c.closest('tr').getBoundingClientRect());
                    const blk = document.getElementById('diff-' + sha).getBoundingClientRect();
                    const cur = window.__pw.state().cursor, sy = window.scrollY;
                    return {hlTop: hl.top, hlBottom: hl.bottom, hlLeft: hl.left, hlRight: hl.right,
                            rowsTop: Math.min(...rows.map(r => r.top)), rowsBottom: Math.max(...rows.map(r => r.bottom)),
                            nRows: new Set(cells.map(c => c.dataset.lineNumber)).size,
                            blockTop: blk.top, curY: cur ? cur.y - sy : null, vh: window.innerHeight};
                }""", [sha])

        report, player = self.run_player(on_tick=tick)
        events = report["events"]

        # 1. every beat played, in order
        self.assertEqual([e["beat"] for e in events if e["kind"] == "beat"], [1, 2, 3, 4, 5])

        # 2. cards on the card beats only
        cards = {}
        for bid, card, _, _ in snaps:
            cards.setdefault(bid, set()).add(card)
        self.assertEqual(cards[1], {"title"})
        self.assertEqual(cards[5], {"summary"})
        for b in (2, 3, 4):
            self.assertEqual(cards[b], {""}, "card showing on beat %d" % b)

        # 3. captions: each sentence appears within 0.3 s of its start
        timeline = load_json(os.path.join(self.pkg, "timeline.json"))
        for beat in timeline["beats"]:
            for sent in beat["sentences"]:
                first_words = " ".join(sent["text"].split()[:3])
                seen = [e for e in events if e["kind"] == "caption" and e["beat"] == beat["id"]
                        and e["text"].startswith(first_words)]
                self.assertTrue(seen, "caption never shown: %r" % sent["text"])
                delta = seen[0]["audio_t"] - sent["start"]
                self.assertTrue(-0.12 <= delta <= 0.3, "caption off by %.2fs: %r" % (delta, sent["text"]))

        # 4. actions fire at (sentence start - lead), within 0.3 s
        late = []
        for e in events:
            if e["kind"] == "action" and e["planned"] > 0.5:
                due = e["planned"] - player.lead
                if not 0 <= e["audio_t"] - due <= 0.3:
                    late.append((e["beat"], e["type"], e["planned"], e["audio_t"]))
        self.assertEqual(late, [])
        self.assertTrue(any(e["kind"] == "action" and e["planned"] > 0.5 for e in events))

        # 5. highlight box sits on lines 43-61 of src/upload.py, cursor on those lines, file in view
        g = checks["geom"]
        self.assertEqual(g["nRows"], 19)
        self.assertLess(abs(g["hlTop"] - (g["rowsTop"] - 4)), 14)
        self.assertLess(abs(g["hlBottom"] - (g["rowsBottom"] + 4)), 14)
        self.assertTrue(g["rowsTop"] - 30 <= g["curY"] <= g["rowsBottom"] + 30)
        self.assertLessEqual(g["blockTop"], g["vh"])

        # 6. lazy file (beat 4) was found without falling back; nothing was changed anywhere
        self.assertEqual(report["warnings"], [])
        self.assertEqual(self.site.non_get(), [])

    # ------------------------------------------------------------------ controls
    def press_when(self, steps):
        """on_tick that presses each key once the matching condition holds."""
        state = {"i": 0, "seen": 0}

        def tick(pl):
            nb = sum(1 for e in pl.events if e["kind"] == "beat")
            if state["i"] < len(steps) and nb > state["seen"] and pl.last_t > 0.3:
                pl.session.page.keyboard.press(steps[state["i"]])
                state["i"] += 1
                state["seen"] = nb
        return tick

    def test_next_previous_restart_quit(self):
        tick = self.press_when(["n", "p", "ArrowRight", "n", "r", "q"])
        report, _ = self.run_player(on_tick=tick, exit_when_done=False)
        seq = [e["beat"] for e in report["events"] if e["kind"] == "beat"]
        self.assertEqual(seq, [1, 2, 1, 2, 3, 1])
        cmds = [e["cmd"] for e in report["events"] if e["kind"] == "command"]
        self.assertEqual(cmds, ["next", "prev", "next", "next", "restart", "quit"])

    def test_previous_after_two_seconds_restarts_the_same_beat(self):
        done = {"pressed": False}

        def tick(pl):
            beats = [e for e in pl.events if e["kind"] == "beat"]
            if len(beats) == 1 and pl.last_t > 2.0 and not done["pressed"]:
                done["pressed"] = True
                pl.session.page.keyboard.press("p")
            if len(beats) == 2 and pl.last_t > 0.3 and not done.get("q"):
                done["q"] = True
                pl.session.page.keyboard.press("q")
        report, _ = self.run_player(on_tick=tick, exit_when_done=False)
        self.assertEqual([e["beat"] for e in report["events"] if e["kind"] == "beat"], [1, 1])

    def test_escape_quits(self):
        done = {}

        def tick(pl):
            if pl.last_t > 0.3 and not done:
                done["x"] = True
                pl.session.page.keyboard.press("Escape")
        report, _ = self.run_player(on_tick=tick, exit_when_done=False)
        self.assertEqual(len([e for e in report["events"] if e["kind"] == "beat"]), 1)

    def test_pause_freezes_the_audio_and_resume_continues(self):
        rec = {"stage": 0}

        def tick(pl):
            st = pl.session.state()
            if rec["stage"] == 0 and st["t"] > 0.4:
                pl.session.page.keyboard.press("Space")
                rec.update(stage=1, t_pause=st["t"], at=pl.session.page.evaluate("performance.now()"))
            elif rec["stage"] == 1 and st["paused"]:
                rec["stage"] = 2
                rec["t_frozen"] = st["t"]
                rec["at"] = pl.session.page.evaluate("performance.now()")
            elif rec["stage"] == 2 and pl.session.page.evaluate("performance.now()") - rec["at"] > 900:
                rec["stage"] = 3
                rec["t_after_wait"] = st["t"]
                rec["paused_after_wait"] = st["paused"]
                pl.session.page.keyboard.press("Space")
            elif rec["stage"] == 3 and not st["paused"] and st["t"] > rec["t_after_wait"] + 0.25:
                rec["stage"] = 4
                rec["resumed"] = True
        self.run_player(on_tick=tick, limit=1)
        self.assertTrue(rec.get("resumed"), rec)
        self.assertTrue(rec["paused_after_wait"])
        self.assertLess(abs(rec["t_after_wait"] - rec["t_frozen"]), 0.08)      # frozen for 0.9 s

    def test_actions_wait_while_paused(self):
        """A paused narration must not fire its next action."""
        rec = {}

        def tick(pl):
            st = pl.session.state()
            beats = [e for e in pl.events if e["kind"] == "beat"]
            if len(beats) == 1 and "pressed" not in rec and st["t"] > 0.2:   # beat 3: clear_highlight at sentence 1 (1.3 s)
                rec["pressed"] = True
                pl.session.page.keyboard.press("Space")
                rec["wall"] = pl.session.page.evaluate("performance.now()")
            elif rec.get("pressed") and not rec.get("resumed") and \
                    pl.session.page.evaluate("performance.now()") - rec["wall"] > 2500:
                rec["cleared_while_paused"] = any(e["kind"] == "action" and e["beat"] == 3 and e["type"] == "clear_highlight"
                                                  for e in pl.events)
                rec["resumed"] = True
                pl.session.page.keyboard.press("Space")
        report, _ = self.run_player(on_tick=tick, start=2, limit=3)
        self.assertTrue(rec.get("resumed"))
        self.assertFalse(rec["cleared_while_paused"])
        self.assertTrue(any(e["kind"] == "action" and e["beat"] == 3 and e["type"] == "clear_highlight"
                            for e in report["events"]))                         # and it fired after resuming

    def test_captions_toggle(self):
        rec = {"stage": 0}

        def caption_visible(pl):
            return pl.session.page.evaluate(
                "!document.getElementById('__pw_overlay').shadowRoot.querySelector('.caption').classList.contains('empty')")

        def tick(pl):
            st = pl.session.state()
            if rec["stage"] == 0 and st["caption"]:
                rec["stage"] = 1
                pl.session.wait(120)
                rec["before"] = caption_visible(pl)
                pl.session.page.keyboard.press("c")
            elif rec["stage"] == 1 and not pl.session.state()["captionsOn"]:
                pl.session.wait(120)
                rec["off"] = caption_visible(pl)
                rec["stage"] = 2
        self.run_player(on_tick=tick, limit=1)
        # beat 1 is a card, so captions are hidden under it: use a page beat instead
        rec.clear()
        rec["stage"] = 0
        self.run_player(on_tick=tick, start=1, limit=2)
        self.assertTrue(rec.get("before"), rec)
        self.assertFalse(rec.get("off"), rec)

    def click_when(self, buttons):
        """on_tick that clicks each toolbar button once the matching condition holds."""
        state = {"i": 0, "seen": 0}

        def tick(pl):
            nb = sum(1 for e in pl.events if e["kind"] == "beat")
            if state["i"] < len(buttons) and nb > state["seen"] and pl.last_t > 0.3:
                pl.session.page.locator("button[data-cmd=%s]" % buttons[state["i"]]).click()
                state["i"] += 1
                state["seen"] = nb
        return tick

    def test_toolbar_buttons_work_like_the_keys(self):
        tick = self.click_when(["next", "prev", "next", "next", "restart", "quit"])
        report, _ = self.run_player(on_tick=tick, exit_when_done=False)
        self.assertEqual([e["beat"] for e in report["events"] if e["kind"] == "beat"], [1, 2, 1, 2, 3, 1])
        self.assertEqual([e["cmd"] for e in report["events"] if e["kind"] == "command"],
                         ["next", "prev", "next", "next", "restart", "quit"])

    def test_toolbar_pause_and_captions_buttons(self):
        rec = {"stage": 0}

        def tick(pl):
            st = pl.session.state()
            page = pl.session.page
            if rec["stage"] == 0 and st["caption"]:
                rec["stage"] = 1
                page.locator("button[data-cmd=pause]").click()
            elif rec["stage"] == 1 and st["paused"]:
                rec["stage"] = 2
                rec["frozen"] = st["t"]
                rec["wall"] = page.evaluate("performance.now()")
                page.locator("button[data-cmd=captions]").click()
            elif rec["stage"] == 2 and page.evaluate("performance.now()") - rec["wall"] > 700:
                rec["stage"] = 3
                rec["still_frozen"] = abs(st["t"] - rec["frozen"]) < 0.08
                rec["captions_off"] = not st["captionsOn"]
                page.locator("button[data-cmd=pause]").click()
            elif rec["stage"] == 3 and not st["paused"] and st["t"] > rec["frozen"] + 0.2:
                rec["stage"] = 4
        self.run_player(on_tick=tick, start=1, limit=2)
        self.assertEqual(rec["stage"], 4, rec)
        self.assertTrue(rec["still_frozen"])
        self.assertTrue(rec["captions_off"])

    def test_typing_in_a_page_field_does_not_trigger_controls(self):
        """On GitHub, typing in search or comment boxes must never move the walkthrough."""
        rec = {"stage": 0}

        def tick(pl):
            page = pl.session.page
            if rec["stage"] == 0 and pl.last_t > 0.3:
                rec["stage"] = 1
                page.focus("#q")
                for key in ("n", "p", "r", "c", "q", "Space", "ArrowRight"):
                    page.keyboard.press(key)
                rec["typed"] = page.input_value("#q")
                rec["cmds_while_typing"] = [e for e in pl.events if e["kind"] == "command"]
                page.evaluate("document.activeElement.blur()")
                page.keyboard.press("q")
        report, _ = self.run_player(on_tick=tick, exit_when_done=False)
        self.assertEqual(rec["typed"], "nprcq ")                      # the keys reached the field
        self.assertEqual(rec["cmds_while_typing"], [])                # and the player ignored them
        self.assertEqual([e["cmd"] for e in report["events"] if e["kind"] == "command"], ["quit"])

    def test_notice_is_shown_with_the_controls(self):
        seen = {}

        def tick(pl):
            if "toast" not in seen and pl.last_t > 0.2:
                seen["toast"] = pl.session.page.evaluate(
                    "document.getElementById('__pw_overlay').shadowRoot.querySelector('.toast').textContent")
        self.run_player(on_tick=tick, limit=1, notice="WARNING: the PR has new commits since this was made.")
        self.assertIn("the PR has new commits", seen["toast"])
        self.assertIn("Space pause/resume", seen["toast"])

    # -------------------------------------------------------------------- safety
    def test_mutating_request_and_foreign_navigation_are_blocked(self):
        rec = {}

        def tick(pl):
            if "post" not in rec and pl.last_t > 0.3:
                rec["post"] = pl.session.page.evaluate(
                    """async () => { try { await fetch('/acme/uploader/pull/123/merge', {method: 'POST', body: 'x'}); return 'sent'; }
                                     catch (e) { return 'blocked'; } }""")
                pl.session.page.evaluate("window.location.href = '/other'")
        with self.assertRaises(safety.SafetyError):
            self.run_player(on_tick=tick, limit=2)
        self.assertEqual(rec["post"], "blocked")
        self.assertEqual(self.site.non_get(), [])               # the POST never reached the server
        self.assertEqual(self.site.hits("/other"), [])          # nor did the foreign page

    def test_session_refuses_pages_outside_the_allow_list(self):
        with sync_playwright() as p:
            ctx, player = pw.open_player(p, self.pkg, headless=True, test_host=self.site.host)
            try:
                with self.assertRaises(safety.SafetyError):
                    player.session.goto_allowed(self.site.host + "/other", "description")
            finally:
                ctx.close()
        self.assertEqual(self.site.hits("/other"), [])

    # ------------------------------------------------------------ target finding
    def test_finding_targets_and_fallbacks(self):
        with sync_playwright() as p:
            ctx, player = pw.open_player(p, self.pkg, headless=True, test_host=self.site.host)
            s = player.session
            try:
                s.goto_allowed(player.allow.pr_url, "description")
                self.assertEqual(s.find({"section": "description"})["kind"], "section")
                s.goto_allowed(player.allow.changes_url, "files")        # /changes
                self.assertEqual(s.find({"file": "src/upload.py", "lines": [43, 61], "side": "R"})["kind"], "lines")
                self.assertEqual(s.find({"file": "src/upload.py", "lines": [40, 47], "side": "L"})["kind"], "lines")
                self.assertEqual(s.warnings, [])
                lazy = s.find({"file": "tests/test_upload.py", "lines": [10, 12], "side": "R"})   # renders on scroll
                self.assertEqual(lazy["kind"], "lines")
                self.assertEqual(s.find({"file": "nope.py"})["kind"], "none")
                missing = s.find({"file": "README.md", "lines": [900, 905], "side": "R"})
                self.assertEqual(missing["kind"], "file")                # falls back to the whole block
                self.assertEqual(len(s.warnings), 2)
                self.assertTrue(any("nope.py" in w for w in s.warnings))
                self.assertTrue(any("whole file block" in w for w in s.warnings))
                s.scroll_to({"file": "README.md"})
                last = None
                for _ in range(40):                                     # smooth scroll: wait until it stops
                    s.wait(80)
                    now = s.page.evaluate("window.scrollY")
                    if now == last:
                        break
                    last = now
                y = s.page.evaluate("document.getElementById('diff-%s').getBoundingClientRect().top"
                                    % pw_targets.path_sha("README.md"))
                self.assertTrue(0 <= y < 300, y)
                self.assertFalse(s.expand_diff("src/upload.py"))        # no Load diff control: a warning, no crash
            finally:
                ctx.close()

    def test_rows_that_render_late_are_waited_for(self):
        """Big files on GitHub: the table exists at once but its rows fill in after scrolling."""
        site = MockSite(self.data, slow_rows={"src/upload.py"}).start()
        try:
            with sync_playwright() as p:
                ctx, player = pw.open_player(p, self.pkg, headless=True, test_host=site.host)
                s = player.session
                try:
                    s.goto_allowed(player.allow.changes_url, "files")
                    res = s.find({"file": "src/upload.py", "lines": [43, 61], "side": "R"})
                    self.assertEqual(res["kind"], "lines")
                    self.assertEqual(s.warnings, [])
                finally:
                    ctx.close()
        finally:
            site.stop()

    def test_collapsed_large_diff_is_loaded_with_the_one_allowed_click(self):
        """GitHub hides big diffs behind 'Load Diff'. Needing lines from one loads it, and nothing else is clicked."""
        site = MockSite(self.data, collapsed={"src/upload.py"}).start()
        try:
            with sync_playwright() as p:
                ctx, player = pw.open_player(p, self.pkg, headless=True, test_host=site.host)
                s = player.session
                try:
                    s.goto_allowed(player.allow.changes_url, "files")
                    self.assertEqual(s.find({"file": "src/upload.py", "lines": [43, 61], "side": "R"})["kind"], "lines")
                    self.assertTrue(any("src/upload.py" in n and "collapsed" in n for n in s.notes), s.notes)
                    self.assertEqual(s.warnings, [])
                    # a file that is not collapsed is never clicked
                    self.assertEqual(s.find({"file": "README.md", "lines": [5, 6], "side": "R"})["kind"], "lines")
                    self.assertEqual(len(s.notes), 1)
                finally:
                    ctx.close()
            self.assertEqual(site.non_get(), [])
        finally:
            site.stop()

    def test_explicit_expand_diff_action(self):
        site = MockSite(self.data, collapsed={"README.md"}).start()
        try:
            with sync_playwright() as p:
                ctx, player = pw.open_player(p, self.pkg, headless=True, test_host=site.host)
                s = player.session
                try:
                    s.goto_allowed(player.allow.changes_url, "files")
                    s.scroll_to({"file": "README.md"})
                    self.assertTrue(s.expand_diff("README.md"))
                    self.assertFalse(s.expand_diff("README.md"))          # already loaded: nothing to click
                    self.assertEqual(s.find({"file": "README.md", "lines": [5, 6], "side": "R"})["kind"], "lines")
                finally:
                    ctx.close()
        finally:
            site.stop()

    def test_lines_that_never_appear_are_waited_for_only_once(self):
        import time
        with sync_playwright() as p:
            ctx, player = pw.open_player(p, self.pkg, headless=True, test_host=self.site.host)
            s = player.session
            s.sel["table_wait_ms"] = 800
            try:
                s.goto_allowed(player.allow.changes_url, "files")
                target = {"file": "README.md", "lines": [900, 905], "side": "R"}
                t0 = time.time()
                self.assertEqual(s.find(target)["kind"], "file")
                first = time.time() - t0
                t1 = time.time()
                self.assertEqual(s.find(target)["kind"], "file")
                second = time.time() - t1
                self.assertGreater(first, 0.3)
                self.assertLess(second, 0.3)                              # not another wait
                self.assertEqual(len(s.warnings), 1)                      # one warning, not two
            finally:
                ctx.close()

    def test_a_missing_pr_page_stops_with_a_login_hint(self):
        """A private PR looks like a 404 when signed out. Say so, do not play a blank page."""
        site = MockSite(self.data, pr_status=404).start()
        try:
            with sync_playwright() as p:
                ctx, player = pw.open_player(p, self.pkg, headless=True, test_host=site.host)
                try:
                    with self.assertRaises(pw_targets.PageUnavailable) as cm:
                        player.play()
                finally:
                    ctx.close()
            self.assertIn("404", str(cm.exception))
            self.assertIn("login.py", str(cm.exception))
        finally:
            site.stop()

    def test_cli_exit_code_and_message_for_a_missing_pr(self):
        import subprocess
        site = MockSite(self.data, pr_status=404).start()
        try:
            r = subprocess.run([sys.executable, "-I", os.path.join(SCRIPTS, "play_walkthrough.py"), self.pkg,
                                "--headless", "--exit-when-done", "--no-head-check", "--test-host", site.host],
                               capture_output=True, text=True, timeout=90)
        finally:
            site.stop()
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("STOPPED", r.stdout)
        self.assertIn("login.py", r.stdout)

    def test_files_url_redirects_to_changes(self):
        with sync_playwright() as p:
            ctx, player = pw.open_player(p, self.pkg, headless=True, test_host=self.site.host)
            try:
                player.session.goto_allowed(player.allow.pr_url + "/files", "files")
                self.assertTrue(player.session.url.endswith("/changes"))
            finally:
                ctx.close()

    def test_missing_target_never_crashes_the_run(self):
        plan = load_json(os.path.join(FIX, "small_plan.json"))
        plan["beats"][2]["actions"][0]["target"]["file"] = "src/upload.py"
        plan["beats"][2]["actions"][1]["target"]["lines"] = [500, 510]      # outside the hunks: a warning, not an error
        plan["beats"][2]["actions"][2]["target"]["lines"] = [500, 510]
        tmp = tempfile.mkdtemp()
        try:
            pkg = build_package(tmp, plan)
            report, _ = self.run_player(pkg=pkg, start=2, limit=3)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        self.assertTrue(any("whole file block" in w for w in report["warnings"]))
        self.assertEqual([e["beat"] for e in report["events"] if e["kind"] == "beat"], [3])


@unittest.skipUnless(HAVE_PLAYWRIGHT, SKIP_MSG)
class ClassicViewTests(unittest.TestCase):
    """Signed-out GitHub serves the classic diff DOM (line ids like diff-<sha>R77, no data-diff-side)."""

    @classmethod
    def setUpClass(cls):
        try:
            with sync_playwright() as p:
                p.chromium.launch(headless=True).close()
        except Exception as e:
            raise unittest.SkipTest("%s (%s)" % (SKIP_MSG, str(e)[:80]))
        cls.tmp = tempfile.mkdtemp()
        cls.data = pc.load_pr_data(os.path.join(FIX, "small.json"))
        cls.pkg = build_package(cls.tmp)
        cls.site = MockSite(cls.data, lazy={"tests/test_upload.py"}, view="classic").start()

    @classmethod
    def tearDownClass(cls):
        cls.site.stop()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_lines_found_on_both_sides_and_lazy_files(self):
        with sync_playwright() as p:
            ctx, player = pw.open_player(p, self.pkg, headless=True, test_host=self.site.host)
            s = player.session
            try:
                s.goto_allowed(player.allow.changes_url, "files")
                self.assertEqual(s.find({"file": "src/upload.py", "lines": [43, 61], "side": "R"})["kind"], "lines")
                self.assertEqual(s.find({"file": "src/upload.py", "lines": [40, 47], "side": "L"})["kind"], "lines")
                self.assertEqual(s.find({"file": "tests/test_upload.py", "lines": [10, 12], "side": "R"})["kind"], "lines")
                self.assertEqual(s.warnings, [])
            finally:
                ctx.close()

    def test_beat_plays_without_fallbacks(self):
        with sync_playwright() as p:
            ctx, player = pw.open_player(p, self.pkg, headless=True, test_host=self.site.host,
                                         start=2, limit=3, exit_when_done=True)
            try:
                report = player.play()
            finally:
                ctx.close()
        self.assertEqual(report["warnings"], [])
        self.assertTrue(any(e["kind"] == "action" and e["type"] == "highlight" for e in report["events"]))


class TimerFallbackAndCliTests(unittest.TestCase):
    def test_parse_size(self):
        if not HAVE_PLAYWRIGHT:
            self.skipTest(SKIP_MSG)
        self.assertEqual(pw.parse_size("1600x900"), (1600, 900))
        self.assertIsNone(pw.parse_size("auto"))

    def _launch_args(self, headless, size):
        """What open_player hands to Chromium, with a fake Playwright (nothing is launched)."""
        import unittest.mock
        calls = {}

        class Fake:
            class chromium:
                @staticmethod
                def launch(**kw):
                    calls["launch"] = kw

                    class B:
                        @staticmethod
                        def new_context(**k):
                            calls["ctx"] = k
                            return object()
                    return B()
        tmp = tempfile.mkdtemp()
        try:
            pkg = build_package(tmp)
            with unittest.mock.patch.object(pw, "SafePage", lambda *a, **k: object()):
                pw.open_player(Fake, pkg, headless=headless, profile=None, size=size)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        return calls

    def test_a_visible_window_fills_itself_so_captions_stay_on_screen(self):
        if not HAVE_PLAYWRIGHT:
            self.skipTest(SKIP_MSG)
        c = self._launch_args(headless=False, size=None)
        self.assertTrue(c["ctx"].get("no_viewport"))
        self.assertNotIn("viewport", c["ctx"])
        self.assertIn("--start-maximized", c["launch"]["args"])

    def test_headless_and_explicit_size_keep_a_fixed_viewport(self):
        if not HAVE_PLAYWRIGHT:
            self.skipTest(SKIP_MSG)
        self.assertEqual(self._launch_args(True, None)["ctx"]["viewport"], {"width": 1600, "height": 900})
        self.assertEqual(self._launch_args(False, (1280, 720))["ctx"]["viewport"], {"width": 1280, "height": 720})

    def test_console_text_is_ascii(self):
        """Windows consoles (cp1252) crash on arrows; only the on-screen toast may use them."""
        if not HAVE_PLAYWRIGHT:
            self.skipTest(SKIP_MSG)
        self.assertTrue(pw.CONTROLS_CONSOLE.isascii())

    def test_cli_refuses_a_real_host_as_test_host(self):
        if not HAVE_PLAYWRIGHT:
            self.skipTest(SKIP_MSG)
        import subprocess
        tmp = tempfile.mkdtemp()
        try:
            pkg = build_package(tmp)
            r = subprocess.run([sys.executable, "-I", os.path.join(SCRIPTS, "play_walkthrough.py"), pkg,
                                "--headless", "--test-host", "https://github.com", "--exit-when-done"],
                               capture_output=True, text=True, timeout=60)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("--test-host must be http://127.0.0.1", r.stdout)


if __name__ == "__main__":
    unittest.main()
