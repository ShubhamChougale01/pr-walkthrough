#!/usr/bin/env python3
"""Play a saved walkthrough package live in a Playwright browser window.

A narrator voice plays, captions show at the bottom, a visible cursor moves to each
change and a box highlights it. No video file is made. Read-only: every request that
is not GET/HEAD is aborted, navigation is limited to this PR's pages, and the player
only uses the fixed operations in pw_targets.SafePage (see safety.py).

Controls (in the page and on the keyboard): Space pause/resume, Right or n next beat,
Left or p previous beat (if less than 2 s in, the one before; otherwise this one again),
r restart, c captions on/off, q or Esc quit. A toolbar at the top right mirrors them.

Usage:
    python play_walkthrough.py PROJECT/walkthrough/vN [--size auto|1600x900] [--limit 2]
                               [--profile DIR] [--lead 0.4] [--headless] [--exit-when-done]
                               [--test-host http://127.0.0.1:PORT]      (tests only)
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pr_common as pc  # noqa: E402
import replay_check  # noqa: E402
import safety  # noqa: E402
from pw_targets import PageUnavailable, SafePage  # noqa: E402

DEFAULT_PROFILE = Path.home() / ".pr-walkthrough" / "profile"
CONTROLS = "Space pause/resume · ← → previous/next · r restart · c captions · q quit"
CONTROLS_CONSOLE = "Space pause/resume | Left/Right previous/next | r restart | c captions | q quit"
START_TIMEOUT = 4.0      # seconds to wait for the audio to start before using our own clock
PREV_WINDOW = 2.0        # "previous" within this many seconds goes to the beat before


class Player:
    t_zero = time.perf_counter()     # set by main() when the command starts

    def __init__(self, package_dir, allow, lead=None, gap=0.5, limit=None, start=0,
                 exit_when_done=False, on_tick=None, notice=None):
        self.dir = package_dir
        self.allow = allow
        with open(os.path.join(package_dir, "timeline.json"), encoding="utf-8") as f:
            self.timeline = json.load(f)
        with open(os.path.join(package_dir, "package.json"), encoding="utf-8") as f:
            self.package = json.load(f)
        self.beats = self.timeline["beats"][:limit] if limit else self.timeline["beats"]
        self.lead = self.timeline.get("lead", 0.4) if lead is None else lead
        self.gap, self.start, self.exit_when_done, self.on_tick = gap, start, exit_when_done, on_tick
        self.notice = notice            # shown with the controls at the start (for example: the PR changed)
        self.session = None            # set after the browser is open (SafePage)
        self.cmds = []
        self.timings = {}
        self.events = []               # what happened and when; tests and the report read this
        self.notes = []
        self.page_kind = None
        self.last_t = 0.0
        self.t0 = time.monotonic()
        self._last_caption = None

    # ------------------------------------------------------------- commands
    def on_command(self, name):
        self.cmds.append(name)

    def _log(self, what, **kw):
        self.events.append(dict(kind=what, wall=round(time.monotonic() - self.t0, 3), **kw))

    # ----------------------------------------------------------------- pages
    def _ensure_page(self, kind):
        if self.page_kind == kind:
            return
        url = self.allow.pr_url if kind == "description" else self.allow.changes_url
        self.session.goto_allowed(url, kind)
        self.page_kind = kind

    # ----------------------------------------------------------------- beats
    def _do(self, beat, action, audio_t):
        s = self.session
        t = action["type"]
        target = action.get("target") or {}
        self._log("action", beat=beat["id"], type=t, planned=action["t"], audio_t=round(audio_t, 3),
                  target=target)
        try:
            if t == "scroll_to":
                s.scroll_to(target)
            elif t == "cursor_to":
                s.cursor_to(target)
            elif t == "highlight":
                s.highlight(target)
            elif t == "clear_highlight":
                s.clear_highlight()
            elif t == "expand_diff":
                s.expand_diff(target.get("file", ""))
        except safety.SafetyError:
            raise
        except Exception as e:                      # one bad action never ends the walkthrough
            if "closed" in str(e).lower():
                raise
            s._warn("beat %d: %s failed (%s: %s); continuing." % (beat["id"], t, type(e).__name__, str(e)[:120]))

    def _log_captions(self, beat):
        """Caption times as the page saw them (exact audio seconds), for the report and tests."""
        try:
            for c in self.session.overlay("captionLog") or []:
                self._log("caption", beat=beat["id"], text=c["text"], audio_t=round(c["t"], 3))
        except Exception:
            pass

    def _drain_commands(self, allow_pause=True):
        """Handle queued commands. Returns an outcome for navigation commands, else None."""
        while self.cmds:
            cmd = self.cmds.pop(0)
            self._log("command", cmd=cmd)
            if cmd == "pause" and allow_pause:
                self.session.overlay("togglePause")
            elif cmd == "captions":
                self.session.overlay("toggleCaptions")
            elif cmd in ("next", "prev", "restart", "quit"):
                return cmd
        return None

    def _play_beat(self, i):
        s, b = self.session, self.beats[i]
        self.last_t = 0.0
        s.overlay("progress", {"beat": i + 1, "beats": len(self.beats)})
        s.overlay("stopAudio")
        s.overlay("hideCursor")
        s.clear_highlight()
        if b["kind"] == "page":
            self._ensure_page(b["page"])
            s.overlay("clearCard")
        else:
            s.overlay("showCard", {"card": b.get("card"), "title": b.get("title"), "lines": b.get("lines", [])})
        self._log("beat", beat=b["id"], index=i, beat_kind=b["kind"], page=b.get("page"), card=b.get("card"))
        self._last_caption = None
        s.start_beat(os.path.join(self.dir, "audio", b["audio"]), b["sentences"])
        self.timings.setdefault("first_audio_at", round(time.perf_counter() - self.t_zero, 2))
        pending = sorted(b.get("actions", []), key=lambda a: a["t"])
        started = time.monotonic()
        fallback_from = None                         # wall time when we switched to our own clock

        while True:
            if self.on_tick:
                self.on_tick(self)
            outcome = self._drain_commands(allow_pause=fallback_from is None)
            if outcome:
                s.overlay("stopAudio")
                return outcome
            s.guard.raise_if_violated()
            st = s.state()
            if fallback_from is None and (st["blocked"] or st["error"] or
                                          (not st["started"] and time.monotonic() - started > START_TIMEOUT)):
                fallback_from = time.monotonic()
                s._warn("beat %d: the audio did not play in the browser; used a timer instead (pause is off)." % b["id"])
            t = st["t"] if fallback_from is None else time.monotonic() - fallback_from
            self.last_t = t
            if not st["paused"]:
                while pending and pending[0]["t"] - self.lead <= t:
                    self._do(b, pending.pop(0), t)
            finished = st["ended"] if fallback_from is None else t >= b["duration"]
            if finished and not pending:
                break
            if finished:                             # run any late actions, then move on
                for a in pending:
                    self._do(b, a, t)
                break
            s.wait(30)

        self._log_captions(b)
        end = time.monotonic() + self.gap            # short breath between beats, controls still work
        while time.monotonic() < end:
            outcome = self._drain_commands(allow_pause=False)
            if outcome:
                return outcome
            s.wait(40)
        return "done"

    # ------------------------------------------------------------------ run
    def play(self):
        s = self.session
        n = len(self.beats)
        t_page = time.perf_counter()
        self._ensure_page("description")
        self.timings["page_load"] = round(time.perf_counter() - t_page, 2)
        s.overlay("toast", {"text": ((self.notice + "\n\n") if self.notice else "") + CONTROLS,
                            "ms": 14000 if self.notice else 7000})
        i = max(0, self.start)
        try:
            while True:
                if i >= n:
                    if self.exit_when_done:
                        break
                    s.overlay("toast", {"text": "Finished. r replays, ← goes back, q quits.", "ms": 600000})
                    cmd = self._wait_after_end()
                    if cmd == "restart":
                        i = 0
                        continue
                    if cmd == "prev":
                        i = n - 1
                        continue
                    break
                outcome = self._play_beat(i)
                if outcome in ("done", "next"):
                    i += 1
                elif outcome == "prev":
                    i = max(0, i - 1) if self.last_t < PREV_WINDOW else i
                elif outcome == "restart":
                    i = 0
                elif outcome == "quit":
                    break
        except Exception as e:
            if "closed" in str(e).lower():
                self.notes.append("The window was closed.")
            else:
                raise
        return self.report()

    def _wait_after_end(self):
        while True:
            self.session.guard.raise_if_violated()
            cmd = self._drain_commands(allow_pause=False)
            if cmd in ("restart", "prev", "quit"):
                return cmd
            if self.on_tick:
                self.on_tick(self)
            self.session.wait(100)

    def report(self):
        return {"warnings": list(self.session.warnings) if self.session else [],
                "notes": self.notes + (list(self.session.notes) if self.session else []),
                "events": self.events, "timings": dict(self.timings), "blocked_requests": len(self.session.guard.blocked) if self.session else 0}


def open_player(p, package_dir, headless=False, test_host=None, profile=None, size=(1600, 900), **opts):
    """Launch Chromium (read-only guard on) and return (context, Player). `p` is the
    sync_playwright() object."""
    with open(os.path.join(package_dir, "package.json"), encoding="utf-8") as f:
        ref = pc.parse_pr_ref(json.load(f)["pr_url"])
    allow = safety.AllowList(ref["owner"], ref["repo"], ref["number"], test_host)
    player = Player(package_dir, allow, **opts)
    flags = ["--autoplay-policy=no-user-gesture-required"]
    # A visible window fills itself (maximized, page size follows the window). A fixed page size
    # in a smaller or display-scaled window pushes the captions and toolbar off the screen.
    # Headless runs and an explicit --size use a fixed viewport.
    fit_window = size is None and not headless
    if fit_window:
        flags.append("--start-maximized")
        view = {"no_viewport": True}
    else:
        size = size or (1600, 900)
        view = {"viewport": {"width": size[0], "height": size[1]}}
    if profile and not test_host and Path(profile).is_dir():
        ctx = p.chromium.launch_persistent_context(
            str(profile), headless=headless, args=flags, bypass_csp=True,
            ignore_default_args=["--enable-automation"], **view)
    else:
        browser = p.chromium.launch(headless=headless, args=flags)
        ctx = browser.new_context(bypass_csp=True, **view)
    player.session = SafePage(ctx, allow, safety.RequestGuard(allow), player.on_command)
    return ctx, player


def parse_size(text):
    if text.strip().lower() == "auto":
        return None
    w, _, h = text.lower().partition("x")
    return int(w), int(h)


def main():
    pc.console_safe()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("package", help="a walkthrough/vN folder, or a project folder (plays its latest version)")
    ap.add_argument("--version", type=int, help="with a project folder: which vN to play")
    ap.add_argument("--no-head-check", action="store_true", help="do not look up the PR's current head commit")
    ap.add_argument("--size", default="auto",
                    help="WxH, or auto (default): a visible window is maximized and fills itself; headless uses 1600x900")
    ap.add_argument("--limit", type=int, help="play only the first N beats (a test run)")
    ap.add_argument("--start", type=int, default=0, help="start at beat index (0-based)")
    ap.add_argument("--profile", default=str(DEFAULT_PROFILE),
                    help="saved login profile (default: ~/.pr-walkthrough/profile if it exists)")
    ap.add_argument("--lead", type=float, help="seconds to start each action early (default: from the package)")
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--exit-when-done", action="store_true")
    ap.add_argument("--test-host", help=argparse.SUPPRESS)
    args = ap.parse_args()
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("ERROR: Playwright is not installed (pip install playwright; playwright install chromium).")
        return 1
    try:
        package = replay_check.resolve_package(args.package, args.version)
    except ValueError as e:
        print("ERROR:", e)
        return 1
    notice = None
    t_start = time.perf_counter()
    Player.t_zero = t_start
    timings = {}
    if not args.test_host and not args.no_head_check:
        check = replay_check.head_check(package)
        timings["head_check"] = round(time.perf_counter() - t_start, 2)
        print(check["message"])
        if check["state"] == "changed":
            notice = check["message"]
    try:
        with sync_playwright() as p:
            ctx, player = open_player(p, package, notice=notice, headless=args.headless, test_host=args.test_host,
                                      profile=args.profile, size=parse_size(args.size), lead=args.lead,
                                      limit=args.limit, start=args.start, exit_when_done=args.exit_when_done)
            player.timings.update(timings)
            player.timings["launch"] = round(time.perf_counter() - t_start - timings.get("head_check", 0), 2)
            print("Playing %d beats. Controls: %s" % (len(player.beats), CONTROLS_CONSOLE))
            try:
                report = player.play()
            finally:
                try:
                    ctx.close()
                except Exception:
                    pass
    except (safety.SafetyError, PageUnavailable) as e:
        print("STOPPED:", e)
        return 2
    except ValueError as e:
        print("ERROR:", e)
        return 1
    for n in report["notes"]:
        print("NOTE:", n)
    for w in report["warnings"]:
        print("WARNING:", w)
    if report.get("timings"):
        print("Window start: " + ", ".join("%s %.1fs" % (k, v) for k, v in report["timings"].items()))
    beats = sum(1 for e in report["events"] if e["kind"] == "beat")
    print("Done: %d beat(s) played, %d warning(s)." % (beats, len(report["warnings"])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
