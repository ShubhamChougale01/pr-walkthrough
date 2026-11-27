#!/usr/bin/env python3
"""Read the files around a PR at its head commit, so "how does the new code fit into the
existing system" can use more than the diff. Read-only: GET requests only, nothing is
cloned, nothing is run.

Fetches, in this order and within the caps below:
  1. every changed file, in full (not removed, not binary, not a lock file or minified)
  2. the local files those changed files import (Python and JS/TS)
  3. entry points and config near the change (main, app, server, routes, middleware,
     settings, Dockerfile, compose, CI workflow, manifests), when the repo's file list is known

Same three ways in as fetch_pr.py, chosen from pr_data.json's "source" (or --source):
  gh       gh api, if installed and signed in
  api      GitHub's public REST API (public repos; rate limited)
  browser  private repos: GET inside the saved Playwright login (run login.py first)
A token is never asked for.

Writes <out>/context/<path> for each file plus <out>/context/context_index.json listing
what was fetched, why, and what could not be fetched. The folder holds repository code
(private repos too): it sits under output/, which is git-ignored.

Usage:
    python fetch_context.py pr_data.json [--out DIR] [--source auto|gh|api|browser]
                            [--max-files 8] [--parallel 6] [--max-bytes 200000]

This is the OPTIONAL deep read (prepare.py --deep). The default route reads the diff only and makes
no request for files outside the PR. At most --max-files files are read (default 8, the most
important changed files first), up to --parallel at a time. Only GET requests are made.
"""
import argparse
import json
import os
import posixpath
import re
import subprocess
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import fetch_pr  # noqa: E402
import pr_common as pc  # noqa: E402
import scan_pr_risks  # noqa: E402

SKIP_EXT = (".png", ".jpg", ".jpeg", ".gif", ".ico", ".svg", ".webp", ".pdf", ".zip", ".gz", ".tar", ".jar", ".exe", ".dll",
            ".so", ".woff", ".woff2", ".ttf", ".eot", ".mp3", ".mp4", ".mov", ".lock", ".map", ".pyc", ".bin", ".parquet")
SKIP_NAME = re.compile(r"(\.min\.(js|css)$|(^|/)(package-lock\.json|yarn\.lock|pnpm-lock\.yaml|poetry\.lock|Pipfile\.lock|go\.sum)$|(^|/)(node_modules|vendor|dist|build)/)")
ENTRY_NAMES = re.compile(
    r"(^|/)(main|app|server|index|wsgi|asgi|manage|routes?|urls|router|middleware|settings|config)[^/]*\.(py|js|ts|go|java|rb)$"
    r"|(^|/)middleware/|(^|/)Dockerfile$|(^|/)docker-compose[^/]*\.ya?ml$|\.github/workflows/[^/]+\.ya?ml$"
    r"|(^|/)(package\.json|pyproject\.toml|requirements\.txt|go\.mod)$", re.I)
JS_EXT = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs")


class ContextError(RuntimeError):
    pass


# ---------------------------------------------------------------- paths

def safe_rel(path):
    """A repository path that is safe to use under an output folder, or None. Paths come from
    the PR (untrusted), so: no absolute paths, no '..', no backslashes or drive letters."""
    if not isinstance(path, str) or not path or "\x00" in path or "\\" in path or ":" in path:
        return None
    norm = posixpath.normpath(path)
    if norm.startswith(("/", "../")) or norm == ".." or "/../" in norm or norm == ".":
        return None
    return norm


def skip_path(path):
    return path.lower().endswith(SKIP_EXT) or bool(SKIP_NAME.search(path))


# -------------------------------------------------------------- imports

def local_roots(paths):
    """Directory names that appear in the given repo paths: an absolute import such as
    `app.db` is only worth guessing when `app` is one of them (so stdlib and third-party
    imports are never requested)."""
    roots = set()
    for p in paths:
        roots.update(posixpath.dirname(p).split("/"))
    roots.discard("")
    return roots


def local_imports(path, text, known=None, roots=None):
    """Candidate repo paths of local modules that `text` (the file at `path`) imports.
    `known` is the set of repo paths when the file list is available: candidates are filtered
    to it. Without it, `roots` (see local_roots) limits which absolute imports are guessed."""
    base = posixpath.dirname(path)
    out = []

    def local(mod):
        return roots is None or mod.split(".")[0] in roots

    def add(c):
        c = posixpath.normpath(c)
        if safe_rel(c) and c not in out and c != path:
            out.append(c)

    low = path.lower()
    if low.endswith(".py"):
        for m in re.finditer(r"^\s*from\s+(\.*)([\w.]*)\s+import\s+([\w, ()*]+)", text, re.M):
            dots, mod, names = len(m.group(1)), m.group(2), m.group(3)
            root = base
            for _ in range(max(dots - 1, 0)):
                root = posixpath.dirname(root)
            if not dots and not local(mod):
                continue                                   # stdlib or third party
            rel = mod.replace(".", "/")
            start = root if dots else ""
            if rel:
                add(posixpath.join(start, rel + ".py"))
                add(posixpath.join(start, rel, "__init__.py"))
            elif dots:
                for n in re.findall(r"\w+", names):
                    add(posixpath.join(root, n + ".py"))
            if not dots and rel:
                add(posixpath.join(base, rel + ".py"))
        for m in re.finditer(r"^\s*import\s+([\w.]+)", text, re.M):
            if not local(m.group(1)):
                continue
            rel = m.group(1).replace(".", "/")
            add(rel + ".py")
            add(posixpath.join(rel, "__init__.py"))
    elif low.endswith(JS_EXT):
        specs = re.findall(r"""(?:from\s+|require\(\s*|import\(\s*)["'](\.{1,2}/[^"']+)["']""", text)
        for spec in specs:
            target = posixpath.normpath(posixpath.join(base, spec))
            if target.lower().endswith(JS_EXT):
                add(target)
            else:
                for ext in (".ts", ".tsx", ".js", ".jsx", ".mjs"):
                    add(target + ext)
                for ext in (".ts", ".tsx", ".js", ".jsx"):
                    add(posixpath.join(target, "index" + ext))
    if known is not None:
        out = [c for c in out if c in known]
    return out


def pick_entry_points(changed, known, limit=12):
    """Entry points and config files from the repo file list, nearest to the changed files first."""
    dirs = {posixpath.dirname(p) for p in changed}

    def distance(p):
        d = posixpath.dirname(p)
        best = 99
        for c in dirs:
            common = len(posixpath.commonpath([d or ".", c or "."]).split("/")) if (d or c) else 0
            best = min(best, abs(len(d.split("/")) - common) + abs(len(c.split("/")) - common))
        return best

    cands = [p for p in known if ENTRY_NAMES.search(p) and not skip_path(p) and p not in changed]
    cands.sort(key=lambda p: (distance(p), p.count("/"), p))
    return cands[:limit]


# -------------------------------------------------------------- getters
# A getter is a function path -> (status, text). A tree function is () -> [paths] or None.

def make_gh(ref, sha, run=subprocess.run):
    repo = "%s/%s" % (ref["owner"], ref["repo"])

    def get(path):
        r = run(["gh", "api", "-H", "Accept: application/vnd.github.raw",
                 "repos/%s/contents/%s?ref=%s" % (repo, urllib.parse.quote(path), sha)],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        if r.returncode != 0:
            return (404 if "404" in r.stderr else 500), ""
        return 200, r.stdout

    def tree():
        r = run(["gh", "api", "repos/%s/git/trees/%s?recursive=1" % (repo, sha)],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90)
        if r.returncode != 0:
            return None
        return [e["path"] for e in json.loads(r.stdout).get("tree", []) if e.get("type") == "blob"]
    return get, tree


def make_api(ref, sha, http_get=None):
    http_get = http_get or fetch_pr._http_get
    base = "%s/repos/%s/%s" % (fetch_pr.API, ref["owner"], ref["repo"])

    def get(path):
        return http_get("%s/contents/%s?ref=%s" % (base, urllib.parse.quote(path), sha), "application/vnd.github.raw")

    def tree():
        status, body = http_get("%s/git/trees/%s?recursive=1" % (base, sha))
        if status != 200:
            return None
        return [e["path"] for e in json.loads(body).get("tree", []) if e.get("type") == "blob"]
    return get, tree


class BrowserSession:
    """GET files inside the saved login. One headless context for the whole run; non-GET aborted.

    Playwright's sync API cannot be used from several threads, so the session runs the async API
    on its own event loop in one background thread: `get` is one request, `get_many` runs a batch
    at once (at most `concurrency` in flight). Only GET and HEAD are ever allowed through."""

    def __init__(self, ref, sha, profile=fetch_pr.PROFILE, concurrency=6):
        self.ref, self.sha, self.profile, self.concurrency = ref, sha, profile, concurrency
        self._p = self._ctx = self._loop = self._thread = None

    def _run(self, coro):
        import asyncio
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result()

    async def _start(self):
        from playwright.async_api import async_playwright

        async def guard(route):
            if route.request.method not in ("GET", "HEAD"):
                await route.abort()
            else:
                await route.continue_()
        self._p = await async_playwright().start()
        self._ctx = await self._p.chromium.launch_persistent_context(str(self.profile), headless=True)
        await self._ctx.route("**/*", guard)
        return any(c["name"] == "user_session" for c in await self._ctx.cookies("https://github.com"))

    async def _stop(self):
        try:
            if self._ctx:
                await self._ctx.close()
        finally:
            if self._p:
                await self._p.stop()

    def __enter__(self):
        import asyncio
        import threading
        from playwright.async_api import async_playwright  # noqa: F401  (ImportError is reported by the caller)
        if not Path(self.profile).is_dir():
            raise ContextError("No saved login. Run login.py once and sign in to GitHub first.")
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        self._thread.start()
        try:
            signed_in = self._run(self._start())
        except BaseException:
            self.__exit__()
            raise
        if not signed_in:
            self.__exit__()
            raise ContextError("The saved profile is not signed in to GitHub. Run login.py again.")
        return self

    def __exit__(self, *exc):
        try:
            if self._loop and (self._ctx or self._p):
                self._run(self._stop())
        finally:
            if self._loop:
                self._loop.call_soon_threadsafe(self._loop.stop)
                self._thread.join(timeout=10)
            self._p = self._ctx = self._loop = self._thread = None

    def _raw_url(self, path):
        return "https://github.com/%s/%s/raw/%s/%s" % (self.ref["owner"], self.ref["repo"], self.sha, urllib.parse.quote(path))

    async def _get(self, path):
        r = await self._ctx.request.get(self._raw_url(path))
        return r.status, (await r.text() if r.status == 200 else "")

    def get(self, path):
        return self._run(self._get(path))

    def get_many(self, paths):
        """{path: (status, text)} or {path: the exception} for each path, concurrently."""
        import asyncio

        async def batch():
            sem = asyncio.Semaphore(self.concurrency)

            async def one(p):
                async with sem:
                    return await self._get(p)
            results = await asyncio.gather(*[one(p) for p in paths], return_exceptions=True)
            return dict(zip(paths, results))
        return self._run(batch())

    def tree(self):
        # Best effort: GitHub's own file-finder endpoint. Not a public API, may change.
        async def read():
            r = await self._ctx.request.get("https://github.com/%s/%s/tree-list/%s" % (self.ref["owner"], self.ref["repo"], self.sha))
            if r.status != 200:
                return None
            paths = (await r.json()).get("paths")
            return paths if isinstance(paths, list) else None
        try:
            return self._run(read())
        except Exception:
            return None


# --------------------------------------------------------------- the run

def prioritize(data, paths):
    """The order to read changed files in when a cap may cut the list: source code first, biggest
    change first; tests, then docs and data last. Stable for equal files."""
    lines = {f["path"]: f.get("additions", 0) + f.get("deletions", 0) for f in data.get("files", [])}

    def tier(p):
        if p.lower().endswith(scan_pr_risks.DOC_EXT):
            return 2
        return 1 if scan_pr_risks.is_test_path(p) else 0
    return sorted(paths, key=lambda p: (tier(p), -lines.get(p, 0), p))


def collect(data, get, tree, max_files=40, max_bytes=200000, max_attempts=120, max_guesses=15,
            get_many=None, workers=1):
    """Fetch the context files with the given getter. Returns (files, missing, notes):
    files = [{"path", "why", "bytes", "truncated", "text"}]. When the repository file list is
    not available, at most `max_guesses` guessed import paths are requested.

    Requests for a group of files (the changed files, then their imports, then entry points) are
    made together: with `get_many(paths) -> {path: (status, text) or an exception}`, or with
    `workers` > 1 threads calling `get`. Never more than the files still allowed by `max_files`.
    When the changed files do not fit under `max_files`, the most important are read first."""
    files, missing, notes, attempts, guesses = [], [], [], [0], [0]
    have = set()
    cache = {}

    def prefetch(paths):
        """Request the paths in `paths` at once so `fetch` finds them in the cache."""
        if get_many is None and workers <= 1:
            return
        todo, seen = [], set()
        for p in paths:
            rel = safe_rel(p)
            if rel and p not in have and rel not in cache and rel not in seen and not skip_path(rel):
                seen.add(rel)
                todo.append(rel)
        todo = todo[:max(0, min(max_files - len(files), max_attempts - attempts[0]))]
        if not todo:
            return
        if get_many is not None:
            cache.update(get_many(todo))
            return
        from concurrent.futures import ThreadPoolExecutor

        def one(p):
            try:
                return get(p)
            except Exception as e:
                return e
        with ThreadPoolExecutor(max_workers=min(workers, len(todo))) as pool:
            cache.update(zip(todo, pool.map(one, todo)))
    known = None
    try:
        t = tree()
        if t:
            known = set(t)
    except Exception as e:                     # a tree failure must not stop the run
        notes.append("The repository file list could not be read (%s); entry points were not looked for." % str(e)[:80])
    if known is None and not notes:
        notes.append("The repository file list is not available from this source; entry points were not looked for "
                     "and imports were guessed from paths.")

    def fetch(path, why):
        if len(files) >= max_files or attempts[0] >= max_attempts or path in have:
            return None
        rel = safe_rel(path)
        if rel is None:
            missing.append({"path": path, "reason": "unsafe path, not fetched"})
            return None
        have.add(path)
        attempts[0] += 1
        try:
            got = cache.pop(rel) if rel in cache else get(rel)
            if isinstance(got, BaseException):
                raise got
            status, text = got
        except Exception as e:
            missing.append({"path": rel, "reason": "request failed: %s" % str(e)[:80]})
            return None
        if status != 200:
            missing.append({"path": rel, "reason": "HTTP %s" % status})
            return None
        raw = text.encode("utf-8", "replace")
        truncated = len(raw) > max_bytes
        if truncated:
            text = raw[:max_bytes].decode("utf-8", "ignore")
        if "\x00" in text:
            missing.append({"path": rel, "reason": "binary"})
            return None
        item = {"path": rel, "why": why, "bytes": min(len(raw), max_bytes), "truncated": truncated, "text": text}
        files.append(item)
        return item

    changed = [f["path"] for f in data.get("files", []) if f.get("status") != "removed"]
    changed_ok = [p for p in changed if not skip_path(p)]
    if len(changed_ok) > max_files:
        notes.append("Only the %d most important of %d changed files were read (source code and the biggest "
                     "changes first)." % (max_files, len(changed_ok)))
        changed_ok = prioritize(data, changed_ok)
    prefetch(changed_ok)
    for p in changed_ok:
        fetch(p, "changed")
    if len(changed_ok) < len(changed):
        notes.append("%d changed file(s) were skipped (binary, lock or generated)." % (len(changed) - len(changed_ok)))

    roots = local_roots(changed)
    if len(files) < max_files:                    # imports: request them together, then walk them in order
        wave = []
        for item in list(files):
            wave += [c for c in local_imports(item["path"], item["text"], known, None if known else roots)
                     if c not in have]
        prefetch(wave[:max_guesses] if known is None else wave)
    for item in list(files):
        for cand in local_imports(item["path"], item["text"], known, None if known else roots):
            if len(files) >= max_files:
                break
            if known is None:
                if guesses[0] >= max_guesses:
                    break
                if cand in have:
                    continue
                guesses[0] += 1
            fetch(cand, "imported by " + item["path"])
        # a guessed import path that does not exist (HTTP 404) is expected, not a problem
    if known is None and guesses[0] >= max_guesses:
        notes.append("Stopped guessing imported files after %d tries (no repository file list)." % max_guesses)

    if known:
        entry = pick_entry_points(set(changed), known)
        prefetch(entry)
        for p in entry:
            if len(files) >= max_files:
                break
            fetch(p, "entry point or config near the change")
    if len(files) >= max_files:
        notes.append("Stopped at the cap of %d files." % max_files)
    if attempts[0] >= max_attempts:
        notes.append("Stopped at the cap of %d requests." % max_attempts)
    return files, missing, notes


def write_context(out_dir, ref_info, files, missing, notes):
    ctx = os.path.join(out_dir, "context")
    os.makedirs(ctx, exist_ok=True)
    root = os.path.realpath(ctx)
    for f in files:
        dest = os.path.realpath(os.path.join(ctx, *f["path"].split("/")))
        if not dest.startswith(root + os.sep):
            raise ContextError("refusing to write outside the context folder: %s" % f["path"])
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "w", encoding="utf-8", newline="") as fh:
            fh.write(f["text"])
    index = {
        "pr": ref_info.get("url", ""), "head_sha": ref_info.get("head_sha", ""),
        "files": [{k: v for k, v in f.items() if k != "text"} for f in files],
        "missing": missing, "notes": notes,
        "note": "This folder holds repository code (private repos too). Keep it under output/, never commit it.",
    }
    with open(os.path.join(ctx, "context_index.json"), "w", encoding="utf-8") as fh:
        json.dump(index, fh, indent=2)
    return ctx, index


def main():
    pc.console_safe()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("pr_data")
    ap.add_argument("--out", help="default: the folder of pr_data.json")
    ap.add_argument("--source", default="auto", choices=["auto", "gh", "api", "browser"])
    ap.add_argument("--max-files", type=int, default=8,
                    help="most files to read (default 8: the most important changed files first)")
    ap.add_argument("--max-bytes", type=int, default=200000)
    ap.add_argument("--parallel", type=int, default=6, metavar="N",
                    help="read up to N files at once (default 6; 1 is one at a time)")
    args = ap.parse_args()
    data = pc.load_pr_data(args.pr_data)
    if not data.get("head_sha"):
        print("ERROR: pr_data.json has no head_sha, so the files cannot be read at the PR head.")
        return 1
    ref = {"owner": data["owner"], "repo": data["repo"], "number": data["number"], "url": data["url"]}
    sha = data["head_sha"]
    out = args.out or os.path.dirname(os.path.abspath(args.pr_data))
    source = args.source if args.source != "auto" else data.get("source", "api")
    try:
        if source == "gh":
            if not fetch_pr.gh_ready():
                print("ERROR: gh is not installed or not signed in.")
                return 1
            get, tree = make_gh(ref, sha)
            files, missing, notes = collect(data, get, tree, args.max_files, args.max_bytes, workers=args.parallel)
        elif source == "browser":
            with BrowserSession(ref, sha, concurrency=max(1, args.parallel)) as s:
                files, missing, notes = collect(data, s.get, s.tree, args.max_files, args.max_bytes,
                                                get_many=s.get_many if args.parallel > 1 else None)
        else:
            get, tree = make_api(ref, sha)
            files, missing, notes = collect(data, get, tree, args.max_files, args.max_bytes, workers=args.parallel)
    except ContextError as e:
        print("ERROR:", e)
        return 1
    except ImportError:
        print("ERROR: Playwright is not installed; the browser source needs it.")
        return 1
    if not files:
        print("ERROR: no files could be read at %s (%d failed). Try --source browser after login.py."
              % (sha[:7], len(missing)))
        return 1
    ctx, index = write_context(out, data, files, missing, notes)
    changed = sum(1 for f in files if f["why"] == "changed")
    print("Read %d file(s) at %s: %d changed, %d imported or nearby." % (len(files), sha[:7], changed, len(files) - changed))
    for n in notes:
        print("NOTE:", n)
    real_missing = [m for m in missing if m["reason"] != "HTTP 404"]
    if real_missing:
        print("WARNING: %d file(s) could not be read: %s" % (len(real_missing), ", ".join(m["path"] for m in real_missing[:5])))
    print("Wrote", ctx)
    return 0


if __name__ == "__main__":
    sys.exit(main())
