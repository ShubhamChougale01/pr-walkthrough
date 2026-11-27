#!/usr/bin/env python3
"""Safety rules for the PR player, enforced in code (plan section 5).

1. URL allow-list: only this PR's /pull/N, /files, /changes and /commits pages.
2. Request guard: every request that is not GET or HEAD is aborted.
3. A static scan of the player and overlay files for calls that could change
   anything (fill, type, press, free click, fetch, form submit ...).

Nothing here needs Playwright; the guard works on any object with the route API.
"""
import re
from urllib.parse import urlsplit

SAFE_METHODS = ("GET", "HEAD")


class SafetyError(RuntimeError):
    """The run was stopped because something left the allowed pages."""


def validate_test_host(value):
    """`--test-host` accepts only http://127.0.0.1:<port>; it is rejected for real hosts."""
    parts = urlsplit(value or "")
    if (parts.scheme != "http" or parts.hostname != "127.0.0.1" or parts.port is None
            or parts.path not in ("", "/") or parts.query or parts.fragment or parts.username):
        raise ValueError("--test-host must be http://127.0.0.1:<port> (tests only), got %r." % (value,))
    return "http://127.0.0.1:%d" % parts.port


class AllowList:
    """The pages one walkthrough may open: https://github.com/<owner>/<repo>/pull/<N>
    plus /files, /changes and /commits (and /commits/<sha>), with any #diff- anchor."""

    def __init__(self, owner, repo, number, test_host=None):
        self.owner, self.repo, self.number = owner, repo, int(number)
        self.base = validate_test_host(test_host) if test_host else "https://github.com"
        self._path = re.compile(
            r"/%s/%s/pull/%d(?:/(?:files|changes|commits(?:/[0-9a-f]{7,40})?))?/?" % (
                re.escape(owner), re.escape(repo), self.number), re.I)

    @property
    def pr_url(self):
        return "%s/%s/%s/pull/%d" % (self.base, self.owner, self.repo, self.number)

    @property
    def changes_url(self):
        return self.pr_url + "/changes"

    def allows(self, url):
        try:
            parts = urlsplit(url)
        except ValueError:
            return False
        if "%s://%s" % (parts.scheme, parts.netloc) != self.base:
            return False
        return bool(self._path.fullmatch(parts.path))


class RequestGuard:
    """Route handler for `context.route("**/*", guard.handle)`.

    Aborts every non-GET/HEAD request (telemetry POSTs included; they are harmless).
    Also refuses a main-frame navigation to any page outside the allow-list and
    remembers it in `violation`, which the player checks to stop the run.
    """

    def __init__(self, allow):
        self.allow = allow
        self.blocked = []          # (method, url) of aborted non-GET requests
        self.violation = None      # first refused navigation: (url, reason)

    def handle(self, route):
        req = route.request
        if req.method.upper() not in SAFE_METHODS:
            self.blocked.append((req.method, req.url))
            route.abort()
            return
        if self._is_main_navigation(req) and not self.allow.allows(req.url):
            if self.violation is None:
                self.violation = (req.url, "navigation outside the allowed PR pages")
            route.abort()
            return
        route.continue_()

    @staticmethod
    def _is_main_navigation(req):
        try:
            return req.is_navigation_request() and req.frame.parent_frame is None
        except Exception:
            return False

    def message(self):
        url, why = self.violation
        text = "Stopped: %s (%s)" % (url, why)
        if urlsplit(url).path.startswith(("/login", "/session")):
            text += (". GitHub asked for a sign-in: the PR is private or the saved login has expired. "
                     "Run login.py once and sign in, then play again")
        return text

    def check_url(self, url):
        """Raise SafetyError if `url` (for example the page's current URL) is not allowed."""
        if not self.allow.allows(url):
            self.violation = self.violation or (url, "page is outside the allowed PR pages")
            raise SafetyError(self.message())

    def raise_if_violated(self):
        if self.violation:
            raise SafetyError(self.message())


# ----------------------------------------------------------------- static scan

PY_FORBIDDEN = [
    (r"\.fill\(", "fill"), (r"\.type\(", "type"), (r"\.press\(", "press"),
    (r"\.press_sequentially\(", "press_sequentially"), (r"\.check\(", "check"), (r"\.uncheck\(", "uncheck"),
    (r"\.set_checked\(", "set_checked"), (r"\.select_option\(", "select_option"),
    (r"\.set_input_files\(", "set_input_files"), (r"\.dispatch_event\(", "dispatch_event"),
    (r"\.dblclick\(", "dblclick"), (r"\.tap\(", "tap"), (r"\.drag_to\(", "drag_to"),
    (r"\.drag_and_drop\(", "drag_and_drop"), (r"\.keyboard\b", "keyboard"),
    (r"\bmouse\.(down|up|click|dblclick|wheel)\b", "mouse button or wheel"),
    (r"\.request\.(post|put|patch|delete|fetch|head|get)\b", "network request from the player"),
    (r"\bimport\s+requests\b", "requests"), (r"\burllib\b", "urllib"), (r"\bsocket\b", "socket"),
    (r"\bsubprocess\b", "subprocess"), (r"\bos\.system\b", "os.system"), (r"\bexec\(|\beval\(", "exec/eval"),
]
JS_FORBIDDEN = [
    (r"\bfetch\s*\(", "fetch"), (r"XMLHttpRequest", "XMLHttpRequest"), (r"\.submit\s*\(", "form submit"),
    (r"\.click\s*\(", "click()"), (r"\.requestSubmit\s*\(", "requestSubmit"), (r"sendBeacon", "sendBeacon"),
    (r"\bWebSocket\b", "WebSocket"), (r"\bEventSource\b", "EventSource"), (r"\bimportScripts\b", "importScripts"),
    (r"\bimport\s*\(", "dynamic import"), (r"\beval\s*\(", "eval"), (r"new\s+Function\b", "new Function"),
    (r"\.value\s*=[^=]", "writes a form field value"), (r"\.checked\s*=[^=]", "writes a checkbox"),
    (r"\.innerHTML\b", "innerHTML"), (r"\.outerHTML\b", "outerHTML"), (r"document\.write", "document.write"),
    (r"\binsertAdjacentHTML\b", "insertAdjacentHTML"), (r"window\.open\b", "window.open"),
    (r"\blocation\s*[.=]", "location change"), (r"\.dispatchEvent\s*\(", "dispatchEvent"),
    (r"\bdocument\.cookie\b", "cookie access"), (r"\blocalStorage\b|\bsessionStorage\b", "storage access"),
    (r"<form\b|createElement\(\s*['\"](form|input|textarea|select|a|iframe|script)['\"]", "form, link or script element"),
]
CSS_FORBIDDEN = [(r"@import", "@import"), (r"url\(\s*['\"]?(https?:)?//", "remote url()")]


def _strip_py_comments(src):
    return "\n".join(line.split("#", 1)[0] if "#" in line and not re.search(r"['\"].*#.*['\"]", line)
                     else line for line in src.splitlines())


def _enclosing_def(lines, idx):
    for j in range(idx, -1, -1):
        m = re.match(r"\s*def\s+(\w+)", lines[j])
        if m:
            return m.group(1)
    return None


def scan_python(src, filename="<py>", allow_evaluate_in=(), allow_click_in=(), allow_init_script_in=()):
    """Findings for a player source file. `.click(` is only allowed inside the functions
    named in allow_click_in; `.evaluate(` family only inside allow_evaluate_in, and every
    `_run(` call must pass an ALL_CAPS constant (a fixed script, never built text)."""
    findings = []
    lines = _strip_py_comments(src).splitlines()
    for i, line in enumerate(lines):
        for pat, what in PY_FORBIDDEN:
            if re.search(pat, line):
                findings.append("%s:%d: forbidden %s: %s" % (filename, i + 1, what, line.strip()))
        if re.search(r"\.click\(", line) and _enclosing_def(lines, i) not in allow_click_in:
            findings.append("%s:%d: forbidden click outside the Load-diff helper: %s" % (filename, i + 1, line.strip()))
        if re.search(r"\.(evaluate|evaluate_handle|evaluate_all|eval_on_selector\w*|add_script_tag|add_style_tag)\(", line):
            if _enclosing_def(lines, i) not in allow_evaluate_in:
                findings.append("%s:%d: page script call outside the fixed-script runner: %s" % (filename, i + 1, line.strip()))
        if re.search(r"\.add_init_script\(", line):
            if _enclosing_def(lines, i) not in allow_init_script_in or "overlay_init_script()" not in line:
                findings.append("%s:%d: init script other than the fixed overlay: %s" % (filename, i + 1, line.strip()))
        for m in re.finditer(r"\._run\(\s*([^,)\s]*)", line):
            if not re.fullmatch(r"[A-Z][A-Z0-9_]*", m.group(1)):
                findings.append("%s:%d: _run() must get a fixed ALL_CAPS script, got %r" % (filename, i + 1, m.group(1)))
    return findings


def scan_js(src, filename="<js>"):
    findings = []
    stripped = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
    for i, line in enumerate(stripped.splitlines(), 1):
        line = re.sub(r"(?<!:)//.*$", "", line)
        for pat, what in JS_FORBIDDEN:
            if re.search(pat, line):
                findings.append("%s:%d: forbidden %s: %s" % (filename, i, what, line.strip()))
    return findings


def scan_css(src, filename="<css>"):
    findings = []
    for i, line in enumerate(src.splitlines(), 1):
        for pat, what in CSS_FORBIDDEN:
            if re.search(pat, line):
                findings.append("%s:%d: forbidden %s: %s" % (filename, i, what, line.strip()))
    return findings


if __name__ == "__main__":
    import os
    import sys
    here = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, here)
    from pr_common import console_safe
    console_safe()
    bad = []
    for name, fn, kw in (("play_walkthrough.py", scan_python, {}),
                         ("pw_targets.py", scan_python, {"allow_evaluate_in": ("_run",), "allow_click_in": ("expand_diff",), "allow_init_script_in": ("__init__",)}),
                         ("pw_overlay.js", scan_js, {}), ("pw_overlay.css", scan_css, {})):
        with open(os.path.join(here, name), encoding="utf-8") as f:
            bad += fn(f.read(), name, **kw)
    print("\n".join(bad) or "OK: no forbidden calls in the player and overlay files.")
    sys.exit(1 if bad else 0)
