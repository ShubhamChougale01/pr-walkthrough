#!/usr/bin/env python3
"""The only way the player touches the browser page.

SafePage exposes a short, fixed list of operations (plan section 5, rule 3):
goto_allowed, scroll_to, cursor_to, highlight, clear_highlight, mouse_move,
overlay calls (fixed names), and expand_diff, which clicks only the "Load diff"
control. There is no fill, type, press or free click. Every script that runs inside
the page is one of the fixed ALL_CAPS constants below (or pw_overlay.js); nothing is
built from PR text.

Selectors come from references/selectors.md (the ```json selectors block), so a
GitHub page change is a one-file fix. A target that cannot be found never crashes
the run: it falls back to the whole file block, then to nothing, and logs a warning.
"""
import base64
import hashlib
import json
import mimetypes
import os
import re
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(HERE)
SELECTORS_MD = os.path.join(SKILL_DIR, "references", "selectors.md")

class PageUnavailable(RuntimeError):
    """GitHub answered with an error page (404 for a private PR when signed out, rate limit ...)."""


OVERLAY_METHODS = frozenset([
    "startBeat", "stopAudio", "togglePause", "toggleCaptions", "state", "highlight",
    "clearHighlight", "cursorTo", "hideCursor", "showCard", "clearCard", "toast", "progress", "captionLog"])


def load_selectors(path=SELECTORS_MD):
    with open(path, encoding="utf-8") as f:
        text = f.read()
    m = re.search(r"```json selectors\s*\n(.*?)```", text, re.S)
    if not m:
        raise ValueError("%s has no ```json selectors block." % path)
    return json.loads(m.group(1))


def overlay_init_script():
    with open(os.path.join(HERE, "pw_overlay.css"), encoding="utf-8") as f:
        css = f.read()
    with open(os.path.join(HERE, "pw_overlay.js"), encoding="utf-8") as f:
        js = f.read()
    return "window.__PW_CSS = %s;\n%s" % (json.dumps(css), js)


def path_sha(path):
    return hashlib.sha256(path.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- fixed scripts
CALL_JS = """([name, arg]) => (window.__pw && typeof window.__pw[name] === 'function') ? window.__pw[name](arg) : '__no_overlay__'"""

VIEW_JS = """() => ({sx: window.scrollX, sy: window.scrollY, w: window.innerWidth, h: window.innerHeight})"""

SCROLL_JS = """(a) => {
  const far = Math.abs(a.y - window.scrollY) > window.innerHeight * 2;
  window.scrollTo({top: Math.max(0, a.y), behavior: far ? 'instant' : 'smooth'});
  return window.scrollY;
}"""

SCROLLY_JS = """() => window.scrollY"""

OVERLAY_READY_JS = """() => !!(window.__pw && document.getElementById('__pw_overlay'))"""

FIND_JS = """(arg) => {
  const sx = window.scrollX, sy = window.scrollY;
  const box = (r) => ({x: r.left + sx, y: r.top + sy, w: r.width, h: r.height});
  const union = (rs) => {
    const l = Math.min(...rs.map(r => r.left)), t = Math.min(...rs.map(r => r.top));
    const rt = Math.max(...rs.map(r => r.right)), b = Math.max(...rs.map(r => r.bottom));
    return {left: l, top: t, right: rt, bottom: b, width: rt - l, height: b - t};
  };
  if (arg.kind === 'section') {
    const el = document.querySelector(arg.descSel);
    if (!el) return {kind: 'none'};
    const r = el.getBoundingClientRect();
    return {kind: 'section', rect: box(r), first: box({left: r.left, top: r.top, width: r.width, height: Math.min(r.height, 40)})};
  }
  const block = document.querySelector(arg.blockSel);
  if (!block) return {kind: 'none'};
  const br = block.getBoundingClientRect();
  const out = {kind: 'file', rect: box(br),
               first: box({left: br.left, top: br.top, width: br.width, height: Math.min(br.height, 40)})};
  const table = block.querySelector(arg.tableSel) || document.querySelector(arg.tableSel);
  out.tableReady = !!table;
  if (arg.lines && table) {
    const rows = [];
    const a = arg.lines[0], b = Math.min(arg.lines[1], a + 400);
    for (let n = a; n <= b; n++) {
      const cells = table.querySelectorAll(arg.lineSel.split('{n}').join(String(n)));
      for (const c of cells) { const tr = c.closest('tr'); if (tr && rows.indexOf(tr) < 0) rows.push(tr); }
    }
    if (rows.length) {
      const rs = rows.map(r => r.getBoundingClientRect());
      out.kind = 'lines';
      out.rect = box(union(rs));
      out.first = box(rs[0]);
    }
  }
  return out;
}"""


class SafePage:
    """Wraps one Playwright page. See the module docstring for what it will and will not do."""

    def __init__(self, context, allow, guard, on_command):
        self.context, self.allow, self.guard = context, allow, guard
        self.sel = load_selectors()
        self.warnings = []
        self.notes = []                                          # things that went fine but are worth saying
        self._gave_up = {}                                       # (file, lines) -> when they were looked for and not found
        context.route("**/*", guard.handle)                       # read-only request guard
        context.add_init_script(overlay_init_script())
        context.expose_binding("__pwCmd", lambda source, name: on_command(name))
        self.page = context.pages[0] if context.pages else context.new_page()

    # ------------------------------------------------------------ plumbing
    def _run(self, script, arg=None):
        """Run one fixed script inside the page."""
        return self.page.evaluate(script, arg)

    def _warn(self, text):
        if text not in self.warnings:
            self.warnings.append(text)

    def wait(self, ms):
        self.page.wait_for_timeout(ms)

    @property
    def url(self):
        return self.page.url

    def is_closed(self):
        return self.page.is_closed()

    # ------------------------------------------------------------ navigation
    def goto_allowed(self, url, kind):
        """Open an allowed PR page and wait until it, and the overlay, are ready."""
        if not self.allow.allows(url):
            self.guard.violation = self.guard.violation or (url, "not an allowed PR page")
            self.guard.raise_if_violated()
        try:
            response = self.page.goto(url, wait_until="domcontentloaded", timeout=45000)
        except Exception:
            self.guard.raise_if_violated()                       # a refused redirect (for example to /login)
            raise
        self.guard.raise_if_violated()
        status = response.status if response is not None else 200
        if status in (401, 403, 404, 410):
            raise PageUnavailable(
                "GitHub answered %d for %s. The PR does not exist, or it is private and you are not signed in. "
                "For a private repo run login.py once, then play again." % (status, url))
        if status == 429 or status >= 500:
            raise PageUnavailable("GitHub answered %d for %s (rate limit or a GitHub problem). Wait a "
                                  "minute and play again." % (status, url))
        self.guard.check_url(self.page.url)
        ready = self.sel.get("page_ready", {}).get(kind)
        if ready:
            try:
                self.page.wait_for_selector(ready, state="attached", timeout=12000)
            except Exception:
                self._warn("The %s page did not show the expected content (%s); continuing." % (kind, ready))
        self.wait(self.sel.get("settle_ms", 1200))
        for _ in range(40):
            if self._run(OVERLAY_READY_JS):
                return
            self.wait(100)
        raise RuntimeError("The overlay did not load on %s." % url)

    # --------------------------------------------------------------- overlay
    def overlay(self, name, arg=None):
        if name not in OVERLAY_METHODS:
            raise ValueError("overlay method %r is not allowed" % name)
        return self._run(CALL_JS, [name, arg])

    def state(self):
        try:
            return self.overlay("state")
        except Exception as e:
            if "context was destroyed" in str(e) or "navigation" in str(e).lower():
                self.wait(300)                                   # a refused navigation: say so, do not crash
                self.guard.raise_if_violated()
            raise

    def start_beat(self, audio_path, sentences):
        mime = mimetypes.guess_type(audio_path)[0] or "audio/mpeg"
        with open(audio_path, "rb") as f:
            url = "data:%s;base64,%s" % (mime, base64.b64encode(f.read()).decode("ascii"))
        return self.overlay("startBeat", {"url": url, "sentences": sentences})

    # --------------------------------------------------------------- finding
    def _find_arg(self, target):
        if "section" in target:
            return {"kind": "section", "descSel": self.sel["description_body"]}
        sha = path_sha(target["file"])
        letter = target.get("side") or "R"
        name = self.sel["sides"].get(letter, "right")
        line_sel = ", ".join(t.replace("{sha}", sha).replace("{S}", letter).replace("{side}", name)
                             for t in self.sel["line_cells"])            # {n} is filled in the page
        return {"kind": "file", "lines": target.get("lines"),
                "blockSel": self.sel["file_block"].replace("{sha}", sha),
                "tableSel": self.sel["file_table"].replace("{sha}", sha),
                "lineSel": line_sel}

    def _label(self, target):
        if "section" in target:
            return "the description"
        lines = target.get("lines")
        return "%s%s" % (target["file"], " lines %d-%d" % tuple(lines) if lines else "")

    def find(self, target):
        """Locate a target. Returns {kind: lines|file|section|none, rect, first} in document
        coordinates. Falls back lines -> file block -> none, with a warning each time."""
        arg = self._find_arg(target)
        res = self._run(FIND_JS, arg)
        if res["kind"] == "none":
            self._warn("Not found on the page: %s." % self._label(target))
            return res
        if arg["kind"] == "file" and arg["lines"] and res["kind"] != "lines":
            key = (arg["blockSel"], tuple(arg["lines"]), arg["lineSel"])
            if time.time() - self._gave_up.get(key, 0) > 8:      # a miss is remembered for a few seconds only
                res = self._bring_lines_into_view(arg, res, target["file"])
                if res["kind"] != "lines":
                    self._gave_up[key] = time.time()             # do not wait for these lines again right away
            if res["kind"] != "lines":
                self._warn("Lines not found, used the whole file block instead: %s." % self._label(target))
        return res

    def _wait_for_lines(self, arg, res, ms):
        deadline = time.time() + ms / 1000.0
        while res["kind"] != "lines" and time.time() < deadline:
            self.wait(150)
            res = self._run(FIND_JS, arg)
            if res["kind"] == "none":
                break
        return res

    def _bring_lines_into_view(self, arg, res, file_path):
        """GitHub renders diff rows as they scroll into view, and collapses large diffs behind a
        'Load Diff' control. Scroll to the file; if it is collapsed, load it (the one click the
        player may make); wait for the rows; then jump near the wanted line and wait again."""
        total = self.sel.get("table_wait_ms", 3000)
        self._scroll_y(res["rect"]["y"] - self.sel["scroll_offset"], wait_ms=1500)    # let the jump finish first
        res = self._run(FIND_JS, arg)
        if res["kind"] == "file" and not res.get("tableReady") and self.expand_diff(file_path, warn=False):
            self.notes.append("Loaded the collapsed diff of %s (GitHub does not render large diffs by default)." % file_path)
        res = self._wait_for_lines(arg, self._run(FIND_JS, arg), total)
        if res["kind"] in ("lines", "none"):
            return res
        if not res.get("tableReady"):                            # no table at all: nudge the scroll to re-trigger rendering
            y = res["rect"]["y"] - self.sel["scroll_offset"]
            self._scroll_y(y - 500, wait_ms=500)
            self._scroll_y(y, wait_ms=900)
            res = self._wait_for_lines(arg, self._run(FIND_JS, arg), total)
            if res["kind"] in ("lines", "none"):
                return res
        first_line = arg["lines"][0]
        view = self._run(VIEW_JS)
        top, height = res["rect"]["y"], res["rect"]["h"]
        guess = top + 100 + (first_line - 1) * self.sel.get("row_height_guess", 20)
        guess = min(guess, top + max(0, height - view["h"] / 2))
        if guess > top + view["h"]:                              # only worth a jump when it is far down
            self._scroll_y(guess - self.sel["scroll_offset"])
            res = self._wait_for_lines(arg, self._run(FIND_JS, arg), total)
        return res

    # ---------------------------------------------------------------- scrolling
    def _scroll_y(self, y, wait_ms=0):
        self._run(SCROLL_JS, {"y": y})
        last, stable, waited = None, 0, 0
        while waited < wait_ms and stable < 3:
            self.wait(60)
            waited += 60
            now = self._run(SCROLLY_JS)
            stable = stable + 1 if now == last else 0
            last = now

    def _visible(self, rect, margin_top=None):
        v = self._run(VIEW_JS)
        top = rect["y"] - v["sy"]
        lo = (margin_top if margin_top is not None else self.sel["scroll_offset"]) - 60
        return lo <= top <= v["h"] - 140

    def scroll_to(self, target):
        res = self.find(target)
        if res["kind"] == "none":
            return res
        self._scroll_y(res["rect"]["y"] - self.sel["scroll_offset"])
        return res

    # ------------------------------------------------------------------ actions
    def cursor_to(self, target, ms=600, real_mouse=False):
        res = self.find(target)
        if res["kind"] == "none":
            return res
        if not self._visible(res["first"]):
            self._scroll_y(res["first"]["y"] - self.sel["scroll_offset"], wait_ms=1100)
            res = self.find(target)
            if res["kind"] == "none":
                return res
        f = res["first"]
        x = f["x"] + min(f["w"] * (0.35 if res["kind"] == "lines" else 0.1), 360)
        y = f["y"] + min(f["h"], 40) / 2
        self.overlay("cursorTo", {"x": x, "y": y, "ms": ms})
        if real_mouse:        # off by default: a real pointer makes GitHub show its blue "+" comment buttons
            v = self._run(VIEW_JS)
            self.mouse_move(x - v["sx"], y - v["sy"], steps=14)
        return res

    def mouse_move(self, x, y, steps=12):
        self.page.mouse.move(x, y, steps=steps)

    def highlight(self, target):
        res = self.find(target)
        if res["kind"] == "none":
            return res
        if not self._visible(res["first"]):
            self._scroll_y(res["first"]["y"] - self.sel["scroll_offset"], wait_ms=1100)
            res = self.find(target)
            if res["kind"] == "none":
                return res
        self.overlay("highlight", res["rect"])
        return res

    def clear_highlight(self):
        self.overlay("clearHighlight")

    def expand_diff(self, file_path, warn=True):
        """The one click the player may make: the 'Load diff' control inside one file block."""
        block = self.page.locator(self.sel["file_block"].replace("{sha}", path_sha(file_path)))
        button = block.get_by_role("button", name=self.sel["load_diff_text"])
        if button.count() == 0:
            if warn:
                self._warn("No '%s' control for %s (already loaded?)." % (self.sel["load_diff_text"], file_path))
            return False
        button.first.click(timeout=4000)
        self.wait(800)
        return True
