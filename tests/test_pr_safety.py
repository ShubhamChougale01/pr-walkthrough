"""Safety tests for the PR walkthrough player (plan section 5): static scan of the player
and overlay files, the URL allow-list, and the request guard. No browser needed."""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "skills", "pr-walkthrough", "scripts")
sys.path.insert(0, SCRIPTS)

import safety  # noqa: E402


def read(name):
    with open(os.path.join(SCRIPTS, name), encoding="utf-8") as f:
        return f.read()


class StaticScanTests(unittest.TestCase):
    def test_real_files_are_clean(self):
        self.assertEqual(safety.scan_python(read("play_walkthrough.py"), "play_walkthrough.py"), [])
        self.assertEqual(safety.scan_python(read("pw_targets.py"), "pw_targets.py",
                                            allow_evaluate_in=("_run",), allow_click_in=("expand_diff",),
                                            allow_init_script_in=("__init__",)), [])
        self.assertEqual(safety.scan_js(read("pw_overlay.js"), "pw_overlay.js"), [])
        self.assertEqual(safety.scan_css(read("pw_overlay.css"), "pw_overlay.css"), [])

    def test_exactly_one_click_and_it_is_in_expand_diff(self):
        src = read("pw_targets.py")
        self.assertEqual(src.count(".click("), 1)
        lines = src.splitlines()
        idx = next(i for i, l in enumerate(lines) if ".click(" in l)
        self.assertEqual(safety._enclosing_def(lines, idx), "expand_diff")
        self.assertNotIn(".click(", read("play_walkthrough.py"))

    def test_player_has_no_page_scripts_or_keyboard(self):
        src = read("play_walkthrough.py")
        for bad in (".evaluate(", ".fill(", ".type(", ".press(", ".keyboard", ".locator(", ".dispatch_event("):
            self.assertNotIn(bad, src, bad)

    def test_python_scan_catches_bad_calls(self):
        cases = {
            "page.fill('#x', 'y')": "fill", "page.type('#x', 'y')": "type", "el.press('Enter')": "press",
            "page.keyboard.press('a')": "keyboard", "page.mouse.click(1, 2)": "mouse",
            "page.mouse.down()": "mouse", "context.request.post(url)": "network",
            "x.select_option('a')": "select_option", "x.check()": "check", "x.set_input_files('f')": "input",
            "import requests": "requests", "import subprocess": "subprocess", "eval('1')": "eval",
        }
        for code, what in cases.items():
            f = safety.scan_python("def go():\n    %s\n" % code, "t.py")
            self.assertTrue(f, "not flagged: %s" % code)

    def test_click_only_in_allowed_function(self):
        src = "def expand_diff(self):\n    b.click()\n\ndef other(self):\n    b.click()\n"
        f = safety.scan_python(src, "t.py", allow_click_in=("expand_diff",))
        self.assertEqual(len(f), 1)
        self.assertIn(":5:", f[0])

    def test_evaluate_and_run_rules(self):
        self.assertTrue(safety.scan_python("def go():\n    page.evaluate('x')\n", "t.py"))
        ok = "def _run(self, s, a=None):\n    return self.page.evaluate(s, a)\n"
        self.assertEqual(safety.scan_python(ok, "t.py", allow_evaluate_in=("_run",)), [])
        self.assertTrue(safety.scan_python("def go(self):\n    self._run('1+1')\n", "t.py", allow_evaluate_in=("_run",)))
        self.assertTrue(safety.scan_python("def go(self):\n    self._run(script)\n", "t.py", allow_evaluate_in=("_run",)))
        self.assertEqual(safety.scan_python("def go(self):\n    self._run(FIND_JS, arg)\n", "t.py", allow_evaluate_in=("_run",)), [])

    def test_init_script_rule(self):
        bad = "def go(self):\n    ctx.add_init_script('alert(1)')\n"
        self.assertTrue(safety.scan_python(bad, "t.py", allow_init_script_in=("__init__",)))
        ok = "def __init__(self):\n    ctx.add_init_script(overlay_init_script())\n"
        self.assertEqual(safety.scan_python(ok, "t.py", allow_init_script_in=("__init__",)), [])

    def test_js_scan_catches_bad_calls(self):
        for code in ("fetch('/x')", "new XMLHttpRequest()", "form.submit()", "btn.click()", "input.value = 'x'",
                     "location.href = '/merge'", "navigator.sendBeacon('/x')", "new WebSocket('ws://x')",
                     "el.innerHTML = text", "eval(code)", "new Function('x')", "window.open('/x')",
                     "document.createElement('form')", "document.createElement('input')",
                     "form.requestSubmit()", "el.dispatchEvent(ev)", "document.cookie", "localStorage.x"):
            self.assertTrue(safety.scan_js("var a = 1;\n%s;\n" % code, "t.js"), "not flagged: %s" % code)

    def test_js_scan_ignores_comments(self):
        self.assertEqual(safety.scan_js("// we never call fetch( or .click(\n/* eval( */\nvar a = 1;\n"), [])

    def test_css_scan(self):
        self.assertTrue(safety.scan_css("@import url(x.css);"))
        self.assertTrue(safety.scan_css(".a { background: url(https://evil.test/x.png); }"))
        self.assertTrue(safety.scan_css(".a { background: url(//evil.test/x.png); }"))
        self.assertEqual(safety.scan_css(".a { color: red; }"), [])


class AllowListTests(unittest.TestCase):
    def setUp(self):
        self.allow = safety.AllowList("acme", "uploader", 123)

    def test_accepts_the_pr_pages(self):
        for url in ("https://github.com/acme/uploader/pull/123",
                    "https://github.com/acme/uploader/pull/123/",
                    "https://github.com/acme/uploader/pull/123/files",
                    "https://github.com/acme/uploader/pull/123/changes",
                    "https://github.com/acme/uploader/pull/123/commits",
                    "https://github.com/acme/uploader/pull/123/commits/0123456789abcdef0123456789abcdef01234567",
                    "https://github.com/acme/uploader/pull/123/files#diff-5352ee4067f17e7948e1425843f0a454e045bc8edf338f0bcf75c6804ddabd9aR12",
                    "https://github.com/acme/uploader/pull/123/changes?diff=split",
                    "https://github.com/Acme/Uploader/pull/123"):
            self.assertTrue(self.allow.allows(url), url)

    def test_rejects_everything_else(self):
        for url in ("https://github.com/acme/uploader/pull/123/merge",
                    "https://github.com/acme/uploader/pull/123/comments",
                    "https://github.com/acme/uploader/pull/123/files/extra",
                    "https://github.com/acme/uploader/pull/1234",
                    "https://github.com/acme/uploader/pull/12",
                    "https://github.com/acme/other/pull/123",
                    "https://github.com/evil/uploader/pull/123",
                    "https://github.com/acme/uploader/issues/123",
                    "https://github.com/acme/uploader",
                    "https://github.com/login?return_to=https%3A%2F%2Fgithub.com%2Facme%2Fuploader%2Fpull%2F123",
                    "https://github.com/settings/tokens",
                    "http://github.com/acme/uploader/pull/123",
                    "https://github.com.evil.test/acme/uploader/pull/123",
                    "https://evil.test/acme/uploader/pull/123",
                    "https://github.com@evil.test/acme/uploader/pull/123",
                    "https://gist.github.com/acme/uploader/pull/123",
                    "javascript:alert(1)", "about:blank", "file:///etc/passwd", ""):
            self.assertFalse(self.allow.allows(url), url)

    def test_urls(self):
        self.assertEqual(self.allow.pr_url, "https://github.com/acme/uploader/pull/123")
        self.assertEqual(self.allow.changes_url, "https://github.com/acme/uploader/pull/123/changes")

    def test_test_host_only_for_local_mock(self):
        a = safety.AllowList("acme", "uploader", 123, "http://127.0.0.1:8123")
        self.assertTrue(a.allows("http://127.0.0.1:8123/acme/uploader/pull/123/changes"))
        self.assertFalse(a.allows("http://127.0.0.1:8123/other"))
        self.assertFalse(a.allows("http://127.0.0.1:9999/acme/uploader/pull/123"))
        self.assertFalse(a.allows("https://github.com/acme/uploader/pull/123"))     # real host is off in test mode
        for bad in ("https://github.com", "http://github.com:80", "http://localhost:8123", "http://127.0.0.1",
                    "http://127.0.0.1.evil.test:80", "http://127.0.0.1:8123/path", "http://user@127.0.0.1:8123",
                    "http://0.0.0.0:80", "ftp://127.0.0.1:21"):
            with self.assertRaises(ValueError, msg=bad):
                safety.AllowList("acme", "uploader", 123, bad)


class FakeFrame:
    def __init__(self, parent=None):
        self.parent_frame = parent


class FakeRequest:
    def __init__(self, method, url, navigation=False, main=True):
        self.method, self.url = method, url
        self._nav, self.frame = navigation, FakeFrame(None if main else FakeFrame())

    def is_navigation_request(self):
        return self._nav


class FakeRoute:
    def __init__(self, request):
        self.request, self.result = request, None

    def abort(self):
        self.result = "abort"

    def continue_(self):
        self.result = "continue"


class RequestGuardTests(unittest.TestCase):
    def setUp(self):
        self.allow = safety.AllowList("acme", "uploader", 123)
        self.guard = safety.RequestGuard(self.allow)

    def run_route(self, method, url, **kw):
        route = FakeRoute(FakeRequest(method, url, **kw))
        self.guard.handle(route)
        return route.result

    def test_get_and_head_pass(self):
        self.assertEqual(self.run_route("GET", "https://github.com/acme/uploader/pull/123"), "continue")
        self.assertEqual(self.run_route("HEAD", "https://avatars.githubusercontent.com/u/1"), "continue")
        self.assertEqual(self.run_route("get", "https://github.githubassets.com/a.js"), "continue")
        self.assertEqual(self.guard.blocked, [])

    def test_every_mutating_method_is_aborted(self):
        for m in ("POST", "PUT", "PATCH", "DELETE", "OPTIONS", "post", "TRACE"):
            self.assertEqual(self.run_route(m, "https://github.com/acme/uploader/pull/123/merge"), "abort", m)
        self.assertEqual(len(self.guard.blocked), 7)
        self.assertIsNone(self.guard.violation)             # blocked telemetry is not a violation

    def test_navigation_outside_the_pr_is_refused(self):
        self.assertEqual(self.run_route("GET", "https://github.com/acme/uploader/pull/123/files", navigation=True), "continue")
        self.assertIsNone(self.guard.violation)
        self.assertEqual(self.run_route("GET", "https://github.com/settings/tokens", navigation=True), "abort")
        self.assertEqual(self.guard.violation[0], "https://github.com/settings/tokens")
        with self.assertRaises(safety.SafetyError):
            self.guard.raise_if_violated()

    def test_subresources_and_iframes_are_not_navigations(self):
        self.assertEqual(self.run_route("GET", "https://github.githubassets.com/x.js", navigation=False), "continue")
        self.assertEqual(self.run_route("GET", "https://example.test/frame", navigation=True, main=False), "continue")
        self.assertIsNone(self.guard.violation)

    def test_check_url(self):
        self.guard.check_url("https://github.com/acme/uploader/pull/123/changes")
        with self.assertRaises(safety.SafetyError):
            self.guard.check_url("https://github.com/login")
        self.assertIsNotNone(self.guard.violation)


if __name__ == "__main__":
    unittest.main()
