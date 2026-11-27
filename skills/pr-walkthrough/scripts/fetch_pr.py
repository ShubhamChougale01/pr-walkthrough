#!/usr/bin/env python3
"""Fetch a GitHub pull request into pr_data.json (read-only).

Three ways, tried in this order with --source auto:
  gh       the `gh` CLI, if installed and signed in (local, read-only)
  api      GitHub's public REST API, public repos only, no sign-in (rate limited)
  browser  private repos: reads the PR pages inside the saved Playwright profile
           (run login.py once first). GET requests only.
A token is never asked for. Totals are computed from the data, never typed.

Usage:
    python fetch_pr.py PR_URL_OR_NUMBER [--repo owner/repo] [--out pr_data.json]
                       [--source auto|gh|api|browser] [--summary]
    python fetch_pr.py --summary-of pr_data.json
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pr_common as pc  # noqa: E402

API = "https://api.github.com"
PROFILE = Path.home() / ".pr-walkthrough" / "profile"
TOOL_VERSION = "0.1"


class FetchError(RuntimeError):
    pass


class PrivateOrMissing(FetchError):
    """404 / 403 without sign-in: the repo is private or the PR does not exist."""


# ------------------------------------------------------------------ api

def _http_get(url, accept="application/vnd.github+json"):
    req = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": "pr-walkthrough"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def _api_json(url, http_get):
    status, body = http_get(url)
    if status in (403, 429) and "rate limit" in body.lower():
        raise FetchError("GitHub's public API rate limit was reached (60 requests an hour "
                         "without sign-in). Wait, or use the gh CLI or the browser source.")
    if status in (401, 403, 404):
        raise PrivateOrMissing("GitHub returned %d for %s: the repo is private or the PR "
                               "does not exist." % (status, url))
    if status != 200:
        raise FetchError("GitHub returned %d for %s." % (status, url))
    return json.loads(body)


def _api_pages(url, http_get, limit=30):
    out = []
    for page in range(1, limit + 1):
        sep = "&" if "?" in url else "?"
        chunk = _api_json("%s%sper_page=100&page=%d" % (url, sep, page), http_get)
        out += chunk
        if len(chunk) < 100:
            break
    return out


def fetch_api(ref, http_get=_http_get):
    base = "%s/repos/%s/%s/pulls/%d" % (API, ref["owner"], ref["repo"], ref["number"])
    pr = _api_json(base, http_get)
    commits = _api_pages(base + "/commits", http_get)
    files = _api_pages(base + "/files", http_get)
    return pc.finalize({
        "source": "api",
        "url": ref["url"], "owner": ref["owner"], "repo": ref["repo"], "number": ref["number"],
        "title": pr.get("title") or "", "body": pr.get("body") or "",
        "author": (pr.get("user") or {}).get("login") or "",
        "state": pr.get("state") or "",
        "base": (pr.get("base") or {}).get("ref") or "",
        "head": (pr.get("head") or {}).get("ref") or "",
        "head_sha": (pr.get("head") or {}).get("sha") or "",
        "commits": [{"sha": c["sha"], "message": (c.get("commit") or {}).get("message") or ""}
                    for c in commits],
        "files": [pc.make_file(f["filename"], f.get("status", "modified"), f.get("patch"),
                               f.get("additions"), f.get("deletions"), f.get("previous_filename"))
                  for f in files],
    })


# ------------------------------------------------------------------- gh

def gh_ready(run=subprocess.run):
    if not shutil.which("gh"):
        return False
    try:
        return run(["gh", "auth", "status"], capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def fetch_gh(ref, run=subprocess.run):
    repo = "%s/%s" % (ref["owner"], ref["repo"])
    fields = "title,body,author,baseRefName,headRefName,headRefOid,commits,state"
    view = run(["gh", "pr", "view", str(ref["number"]), "-R", repo, "--json", fields],
               capture_output=True, text=True, encoding="utf-8", timeout=60)
    if view.returncode != 0:
        raise FetchError("gh pr view failed: %s" % view.stderr.strip()[:300])
    diff = run(["gh", "pr", "diff", str(ref["number"]), "-R", repo],
               capture_output=True, text=True, encoding="utf-8", timeout=120)
    if diff.returncode != 0:
        raise FetchError("gh pr diff failed: %s" % diff.stderr.strip()[:300])
    pr = json.loads(view.stdout)
    return pc.finalize({
        "source": "gh",
        "url": ref["url"], "owner": ref["owner"], "repo": ref["repo"], "number": ref["number"],
        "title": pr.get("title") or "", "body": pr.get("body") or "",
        "author": (pr.get("author") or {}).get("login") or "",
        "state": (pr.get("state") or "").lower(),
        "base": pr.get("baseRefName") or "", "head": pr.get("headRefName") or "",
        "head_sha": pr.get("headRefOid") or "",
        "commits": [{"sha": c["oid"],
                     "message": (c.get("messageHeadline") or "") +
                                ("\n\n" + c["messageBody"].strip() if (c.get("messageBody") or "").strip() else "")}
                    for c in pr.get("commits", [])],
        "files": pc.parse_unified_diff(diff.stdout),
    })


# -------------------------------------------------------------- browser

def has_login(profile=PROFILE):
    """True if the saved profile holds a GitHub user_session cookie."""
    if not Path(profile).is_dir():
        return False
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(str(profile), headless=True)
        try:
            return any(c["name"] == "user_session" for c in ctx.cookies("https://github.com"))
        finally:
            ctx.close()


def browser_head_sha(ref, profile=PROFILE):
    """Private repos: the PR's current head commit, read from the .patch inside the saved login."""
    from playwright.sync_api import sync_playwright
    if not Path(profile).is_dir():
        raise FetchError("No saved login.")
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(str(profile), headless=True)
        try:
            ctx.route("**/*", lambda r: r.abort() if r.request.method not in ("GET", "HEAD") else r.continue_())
            if not any(c["name"] == "user_session" for c in ctx.cookies("https://github.com")):
                raise FetchError("The saved profile is not signed in to GitHub.")
            r = ctx.request.get(ref["url"] + ".patch")
            if r.status != 200:
                raise PrivateOrMissing("GitHub returned %d for the PR." % r.status)
            commits = pc.parse_patch_commits(r.text())
            if not commits:
                raise FetchError("The PR has no commits.")
            return commits[-1]["sha"]
        finally:
            ctx.close()


def current_head_sha(ref, http_get=_http_get, run=subprocess.run, profile=PROFILE):
    """(sha, how) for the PR's head commit now, or (None, why not). Never raises."""
    why = []
    if gh_ready(run):
        try:
            out = run(["gh", "pr", "view", str(ref["number"]), "-R", "%s/%s" % (ref["owner"], ref["repo"]),
                       "--json", "headRefOid"], capture_output=True, text=True, encoding="utf-8", timeout=60)
            if out.returncode == 0:
                return json.loads(out.stdout)["headRefOid"], "gh"
            why.append("gh: %s" % out.stderr.strip()[:80])
        except (OSError, ValueError, subprocess.SubprocessError, KeyError) as e:
            why.append("gh: %s" % e)
    try:
        pr = _api_json("%s/repos/%s/%s/pulls/%d" % (API, ref["owner"], ref["repo"], ref["number"]), http_get)
        return pr["head"]["sha"], "api"
    except PrivateOrMissing:
        why.append("the public API cannot see it (private repo)")
    except (FetchError, OSError, ValueError, KeyError) as e:
        why.append("public API: %s" % str(e)[:100])
    if Path(profile).is_dir():
        try:
            return browser_head_sha(ref, profile), "browser"
        except ImportError:
            why.append("Playwright is not installed")
        except Exception as e:
            why.append("saved login: %s" % str(e)[:100])
    return None, "; ".join(why) or "no way to look it up"


def fetch_browser(ref, profile=PROFILE):
    """Private repos: GET the PR page, .diff and .patch inside the saved profile."""
    from playwright.sync_api import sync_playwright
    if not Path(profile).is_dir():
        raise FetchError("No saved login. Run login.py once and sign in to GitHub first.")
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(str(profile), headless=True)
        try:
            # Read-only: refuse anything that is not GET/HEAD, same rule as the player.
            ctx.route("**/*", lambda r: r.abort() if r.request.method not in ("GET", "HEAD")
                      else r.continue_())
            if not any(c["name"] == "user_session" for c in ctx.cookies("https://github.com")):
                raise FetchError("The saved profile is not signed in to GitHub. Run login.py again "
                                 "and close the window only after it prints user_session.")
            diff_r = ctx.request.get(ref["url"] + ".diff")
            patch_r = ctx.request.get(ref["url"] + ".patch")
            if diff_r.status != 200 or patch_r.status != 200:
                raise PrivateOrMissing("GitHub returned %d for the diff: the PR does not exist or "
                                       "this account cannot see it." % diff_r.status)
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto(ref["url"], wait_until="domcontentloaded")
            page.wait_for_timeout(2500)
            info = page.evaluate("""() => {
                const t = (document.title || '');
                const bodyEl = document.querySelector('.markdown-body');
                const header = (document.body.innerText || '').slice(0, 4000);
                const m = header.match(/wants to merge[^\\n]*?into\\s+(\\S+)\\s+from\\s+(\\S+)/);
                const au = document.querySelector('a.author, [data-hovercard-type=user].author, a[data-testid=issue-body-header-author]');
                const st = document.querySelector('[class*="StateLabel"], span.State');
                return {title: t, body: bodyEl ? bodyEl.innerText : '',
                        base: m ? m[1] : '', head: m ? m[2] : '', author: au ? au.textContent.trim() : '',
                        state: st ? st.textContent.trim().toLowerCase() : ''};
            }""")
            title = re.sub(r" by \S+ · Pull Request #\d+ · .*$", "", info["title"]).strip()
            commits = pc.parse_patch_commits(patch_r.text())
            return pc.finalize({
                "source": "browser",
                "url": ref["url"], "owner": ref["owner"], "repo": ref["repo"], "number": ref["number"],
                "title": title, "body": info["body"], "author": info["author"], "state": info.get("state", ""),
                "base": info["base"], "head": info["head"],
                "head_sha": commits[-1]["sha"] if commits else "",
                "commits": commits,
                "files": pc.parse_unified_diff(diff_r.text()),
            })
        finally:
            ctx.close()


# ----------------------------------------------------------------- main

def fetch(ref, source="auto", http_get=_http_get):
    notes = []
    if source in ("auto", "gh") and gh_ready():
        try:
            return fetch_gh(ref), notes
        except FetchError as e:
            if source == "gh":
                raise
            notes.append("gh failed (%s); trying the public API." % e)
    elif source == "gh":
        raise FetchError("gh is not installed or not signed in.")
    if source in ("auto", "api"):
        try:
            return fetch_api(ref, http_get), notes
        except PrivateOrMissing as e:
            if source == "api":
                raise
            notes.append("Public API: %s Trying the saved browser login." % e)
    if source in ("auto", "browser"):
        try:
            return fetch_browser(ref), notes
        except ImportError:
            raise FetchError("Playwright is not installed; the browser source needs it "
                             "(pip install playwright; playwright install chromium).")
    raise FetchError("Unknown source %r." % source)


def summary(data):
    t = data.get("totals") or pc.compute_totals(data)
    lines = ["%s #%s: %s" % ("%s/%s" % (data.get("owner"), data.get("repo")), data.get("number"),
                              data.get("title")),
             "%d files, +%d -%d, %d commits (source: %s)" % (
                 t["files"], t["additions"], t["deletions"], t["commits"], data.get("source", "?"))]
    lines.append("LARGE PR: cover the main themes and list what is skipped."
                 if pc.is_large(data) else "Size: normal (not a large PR).")
    lines.append("By folder:")
    for k, g in sorted(pc.group_by_dir(data).items(), key=lambda kv: -kv[1]["changed_lines"]):
        lines.append("  %-40s %3d files, %5d changed lines" % (k, g["files"], g["changed_lines"]))
    if not (data.get("body") or "").strip():
        lines.append("NOTE: the PR has no description; the 'why' must come from commits or code comments.")
    return "\n".join(lines)


def main():
    pc.console_safe()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("pr", nargs="?", help="PR link, or a number with --repo")
    ap.add_argument("--repo", help="owner/repo when PR is a bare number")
    ap.add_argument("--out", default="pr_data.json")
    ap.add_argument("--source", default="auto", choices=["auto", "gh", "api", "browser"])
    ap.add_argument("--summary", action="store_true", help="print a summary after fetching")
    ap.add_argument("--summary-of", metavar="PR_DATA", help="only summarise an existing pr_data.json")
    args = ap.parse_args()

    if args.summary_of:
        print(summary(pc.load_pr_data(args.summary_of)))
        return 0
    if not args.pr:
        ap.error("give a PR link or number")
    try:
        ref = pc.parse_pr_ref(args.pr, args.repo)
        data, notes = fetch(ref, args.source)
    except (pc.NotSupported, FetchError) as e:
        print("ERROR:", e)
        return 1
    for n in notes:
        print("NOTE:", n)
    data["fetched_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    data["tool_version"] = TOOL_VERSION
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    print("Wrote", args.out)
    print(summary(data))
    return 0


if __name__ == "__main__":
    sys.exit(main())
