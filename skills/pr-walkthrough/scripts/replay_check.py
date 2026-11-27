#!/usr/bin/env python3
"""Replay helpers: find the package to play, and warn when the PR has changed since it
was made (the saved highlights point at lines of the old head commit).

    python replay_check.py PACKAGE_OR_PROJECT [--version N]

Everything here is read-only and best-effort: if the current head commit cannot be
looked up (offline, private repo without a saved login) the answer is "unknown" and
playback goes ahead.
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import fetch_pr  # noqa: E402
import pr_common as pc  # noqa: E402


def versions(project):
    wdir = os.path.join(project, "walkthrough")
    if not os.path.isdir(wdir):
        return []
    return sorted(int(m.group(1)) for d in os.listdir(wdir)
                  if (m := re.fullmatch(r"v(\d+)", d)) and os.path.isfile(os.path.join(wdir, d, "package.json")))


def resolve_package(path, version=None):
    """`path` is a walkthrough/vN folder (has package.json) or a project folder (plays the
    latest vN, or the one given). Raises ValueError with a plain message otherwise."""
    path = os.path.abspath(path)
    if os.path.isfile(os.path.join(path, "package.json")) and os.path.isfile(os.path.join(path, "timeline.json")):
        return path
    vs = versions(path)
    if not vs:
        raise ValueError("No walkthrough package at %s (expected walkthrough/vN with package.json and "
                         "timeline.json). Make one first." % path)
    n = version if version is not None else vs[-1]
    if n not in vs:
        raise ValueError("Version v%s does not exist in %s (have: %s)." % (
            n, path, ", ".join("v%d" % v for v in vs)))
    return os.path.join(path, "walkthrough", "v%d" % n)


def head_check(package_dir, lookup=None):
    """Compare the package's head commit with the PR's head commit now.

    Returns {"state": same|changed|unknown, "message": str, "saved": sha, "current": sha}.
    `lookup(ref) -> (sha, how)` can be replaced in tests.
    """
    with open(os.path.join(package_dir, "package.json"), encoding="utf-8") as f:
        meta = json.load(f)
    saved = (meta.get("head_sha") or "").strip()
    ref = pc.parse_pr_ref(meta["pr_url"])
    if not saved:
        return {"state": "unknown", "saved": "", "current": None,
                "message": "NOTE: this package has no saved head commit, so I cannot tell whether the PR changed."}
    current, how = (lookup or fetch_pr.current_head_sha)(ref)
    if current is None:
        return {"state": "unknown", "saved": saved, "current": None,
                "message": "NOTE: could not check whether the PR changed since this walkthrough was made (%s)." % how}
    if current.lower() == saved.lower():
        return {"state": "same", "saved": saved, "current": current,
                "message": "The PR is unchanged since this walkthrough was made (head %s)." % saved[:7]}
    return {"state": "changed", "saved": saved, "current": current,
            "message": ("WARNING: the PR has new commits since this walkthrough was made (head %s, now %s). "
                        "Highlights may be off, and the narration may be out of date. Make a new version "
                        "to refresh it." % (saved[:7], current[:7]))}


def main():
    pc.console_safe()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("path")
    ap.add_argument("--version", type=int)
    args = ap.parse_args()
    try:
        package = resolve_package(args.path, args.version)
    except ValueError as e:
        print("ERROR:", e)
        return 1
    print("Package:", package)
    check = head_check(package)
    print(check["message"])
    return 0 if check["state"] != "changed" else 2


if __name__ == "__main__":
    sys.exit(main())
