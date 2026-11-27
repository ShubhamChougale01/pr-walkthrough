#!/usr/bin/env python3
"""Check what the PR walkthrough needs. Reports and prints install hints; never installs.

    python check_env_pr.py [--json] [--login]

Required: Python 3.10+, Playwright with its Chromium, and one speech engine (edge-tts
online, or pyttsx3 offline). Optional: the gh CLI (a private-repo fetch path) and a
saved GitHub login (--login also opens the profile, headless, to check it).
The narration scripts are vendored from md-to-video in scripts/vendor/; they need only the speech engine.

Exit 0 when everything required is present, 1 otherwise.
"""
import argparse
import importlib.util
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pr_common as pc  # noqa: E402

MIN_PYTHON = (3, 10)
PROFILE = Path.home() / ".pr-walkthrough" / "profile"


def has_module(name):
    return importlib.util.find_spec(name) is not None


def chromium_launches():
    """(ok, detail): can Playwright start its Chromium? Opens and closes a headless browser."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return False, "Playwright is not installed"
    try:
        with sync_playwright() as p:
            b = p.chromium.launch(headless=True)
            version = b.version
            b.close()
        return True, "Chromium %s" % version
    except Exception as e:
        return False, str(e).strip().splitlines()[0][:120]


def run_checks(login=False, module_finder=has_module, launcher=chromium_launches,
               which=shutil.which, profile=PROFILE):
    checks = []

    def add(name, required, ok, detail, hint=""):
        checks.append({"name": name, "required": required, "ok": bool(ok), "detail": detail, "hint": hint})

    add("python", True, sys.version_info >= MIN_PYTHON, sys.version.split()[0],
        "Install Python %d.%d or newer." % MIN_PYTHON)
    pw = module_finder("playwright")
    add("playwright", True, pw, "installed" if pw else "not installed",
        "pip install playwright   (about 40 MB, into your virtual environment)")
    if pw:
        ok, detail = launcher()
        add("chromium", True, ok, detail, "playwright install chromium   (about 120-280 MB download)")
    else:
        add("chromium", True, False, "needs Playwright first", "playwright install chromium")
    edge, tts = module_finder("edge_tts"), module_finder("pyttsx3")
    add("edge-tts", False, edge, "installed" if edge else "not installed",
        "pip install edge-tts   (online voice: sends narration text to Microsoft)")
    add("pyttsx3", False, tts, "installed" if tts else "not installed",
        "pip install pyttsx3   (offline voice; recommended for private repos)")
    add("speech engine", True, edge or tts, "edge-tts" if edge else "pyttsx3" if tts else "none",
        "Install edge-tts or pyttsx3.")
    gh = which("gh")
    add("gh CLI", False, gh, gh or "not installed (optional: the public API and the saved login also work)",
        "winget install GitHub.cli   |   brew install gh")
    saved = Path(profile).is_dir()
    if login and saved and pw:
        try:
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            import login as login_mod
            s = login_mod.status(profile)
            add("github login", False, s["signed_in"],
                "signed in%s" % (" as %s" % s["user"] if s["user"] else "") if s["signed_in"]
                else "profile exists but is not signed in", "python login.py")
        except Exception as e:
            add("github login", False, False, "could not check: %s" % str(e)[:80], "python login.py")
    else:
        add("github login", False, saved, "saved profile found (use --login to verify it)" if saved
            else "none (only needed for private repos)", "python login.py")
    return checks


def main():
    pc.console_safe()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--login", action="store_true", help="also check the saved GitHub login (opens it headless)")
    args = ap.parse_args()
    checks = run_checks(login=args.login)
    ready = all(c["ok"] for c in checks if c["required"])
    if args.json:
        print(json.dumps({"ready": ready, "checks": checks}, indent=2))
    else:
        for c in checks:
            mark = "OK     " if c["ok"] else ("MISSING" if c["required"] else "absent ")
            print("[%s] %-14s %s" % (mark, c["name"], c["detail"]))
            if not c["ok"] and c["hint"]:
                print("          -> %s" % c["hint"])
        print("Ready." if ready else "Not ready: install what is marked MISSING (ask first; this script never installs).")
    return 0 if ready else 1


if __name__ == "__main__":
    sys.exit(main())
