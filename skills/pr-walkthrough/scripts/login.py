#!/usr/bin/env python3
"""One-time manual GitHub login for private repositories.

    python login.py             open a plain window at GitHub's login page
    python login.py --status    is the saved profile signed in? (no window)
    python login.py --logout    show what would be deleted; add --yes to delete it

The login window runs NO automation and NO request guard: you type your credentials
yourself (password, passkey, Google, 2FA ...); this script never sees or stores them.
It only watches which session cookies exist and tells you when it is safe to close
the window.

The profile folder holds your GitHub session like a password. It lives outside the
repo (<home>/.pr-walkthrough/profile), is never read by anything but the walkthrough
player (read-only), and `--logout` deletes it, but only with --yes, which the skill
passes only after the user says yes. Do not copy it, commit it or share it.
"""
import argparse
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pr_common as pc  # noqa: E402

DEFAULT_PROFILE = Path.home() / ".pr-walkthrough" / "profile"
SESSION_COOKIES = ("user_session", "logged_in")


def inside_git_repo(path):
    """True if `path` (or a parent) is a git work tree: a session must never end up in a repo."""
    p = Path(path).resolve()
    for d in [p] + list(p.parents):
        if (d / ".git").exists():
            return True
    return False


def resolve_profile(arg=None):
    profile = Path(arg).expanduser() if arg else DEFAULT_PROFILE
    if inside_git_repo(profile.parent if not profile.exists() else profile):
        raise ValueError("The profile folder %s is inside a git repository. It holds your GitHub "
                         "session, so keep it outside any repo (default: %s)." % (profile, DEFAULT_PROFILE))
    return profile


def status(profile):
    """{'exists', 'signed_in', 'user'}; opens the profile headless, read-only, no navigation."""
    result = {"exists": Path(profile).is_dir(), "signed_in": False, "user": None}
    if not result["exists"]:
        return result
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(str(profile), headless=True)
        try:
            cookies = {c["name"]: c for c in ctx.cookies("https://github.com")}
        finally:
            ctx.close()
    result["signed_in"] = "user_session" in cookies
    if "dotcom_user" in cookies:
        result["user"] = cookies["dotcom_user"]["value"]
    return result


def logout(profile, yes):
    """Delete the saved session. Returns (done, message). Nothing is deleted without `yes`."""
    profile = Path(profile)
    if not profile.exists():
        return True, "Nothing to delete: no saved login at %s." % profile
    if not yes:
        return False, ("This would delete the saved GitHub session at %s. Nothing was deleted. "
                       "Ask the user, and only after a yes run: login.py --logout --yes" % profile)
    shutil.rmtree(profile)
    return True, "Deleted the saved GitHub session at %s." % profile


def login(profile, auto_close=False):
    from playwright.sync_api import sync_playwright
    profile.mkdir(parents=True, exist_ok=True)
    print("Opening GitHub's login page in a plain window. Sign in yourself; I never see your credentials.")
    print("The saved session works like a password: it stays in %s (outside the repo)." % profile, flush=True)
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            str(profile), headless=False, viewport={"width": 1280, "height": 850},
            ignore_default_args=["--enable-automation"])
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto("https://github.com/login")
        last, told = None, False
        while True:
            try:
                page.wait_for_timeout(2000)
                names = sorted(k["name"] for k in ctx.cookies("https://github.com") if k["name"] in SESSION_COOKIES)
            except Exception:
                break                                   # the window was closed
            if names != last:
                print("github session cookies:", names, flush=True)
                last = names
            if "user_session" in names and not told:
                told = True
                if auto_close:
                    print("Signed in. Saving the session and closing the window ...", flush=True)
                    page.wait_for_timeout(6000)          # let the browser write the cookie to disk
                    ctx.close()
                    break
                print("Signed in. Wait a few seconds, then you can close the window.", flush=True)
        try:
            ctx.close()
        except Exception:
            pass
    return 0


def main():
    pc.console_safe()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--status", action="store_true", help="check the saved login without opening a window")
    ap.add_argument("--logout", action="store_true", help="delete the saved login (needs --yes)")
    ap.add_argument("--yes", action="store_true", help="confirm --logout (only after the user said yes)")
    ap.add_argument("--auto-close", action="store_true", help="close the window by itself once signed in")
    ap.add_argument("--profile", help="profile folder (default: %s)" % DEFAULT_PROFILE)
    args = ap.parse_args()
    try:
        profile = resolve_profile(args.profile)
    except ValueError as e:
        print("ERROR:", e)
        return 1
    if args.logout:
        done, msg = logout(profile, args.yes)
        print(msg)
        return 0 if done else 3
    try:
        import playwright  # noqa: F401
    except ImportError:
        print("ERROR: Playwright is not installed (pip install playwright; playwright install chromium).")
        return 1
    if args.status:
        s = status(profile)
        if not s["exists"]:
            print("No saved login. Run login.py once to sign in.")
            return 1
        if not s["signed_in"]:
            print("A profile exists but is not signed in. Run login.py and wait for 'Signed in'.")
            return 1
        print("Signed in%s." % (" as %s" % s["user"] if s["user"] else ""))
        return 0
    return login(profile, args.auto_close)


if __name__ == "__main__":
    sys.exit(main())
