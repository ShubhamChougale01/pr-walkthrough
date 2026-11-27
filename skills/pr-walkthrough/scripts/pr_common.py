#!/usr/bin/env python3
"""Shared helpers for the pr-walkthrough scripts: PR URL parsing, unified-diff
parsing, totals, the large-PR rule and the review-lead profile.

Nothing here touches the network.
"""
import json
import os
import re
import sys

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROFILE_MD = os.path.join(SKILL_DIR, "references", "review-lead.md")

# "Large" PR: cover main themes only (plan section 7, step 5).
LARGE_FILES = 30
LARGE_LINES = 3000

_NAME = r"[A-Za-z0-9_.-]+"
_PR_URL = re.compile(
    r"^https://github\.com/(%s)/(%s)/pull/(\d+)(?:/(?:files|changes|commits)(?:/[0-9a-fA-F]{7,40})?)?/?(?:[?#].*)?$"
    % (_NAME, _NAME))
_SHORT = re.compile(r"^#?(\d+)$")
_REPO = re.compile(r"^(%s)/(%s)$" % (_NAME, _NAME))


def console_safe():
    """Never crash on printing. A Windows console or a pipe often uses cp1252, which cannot
    encode an emoji or CJK in a PR title or file name; those characters print as '?'.
    Call this first thing in every script's main()."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError, OSError):
            pass


class StepTimer:
    """Wall-clock timer per step. `with timer.step("fetch"):` records the seconds; `report()`
    prints a table and `save()` appends the run to a JSON file (timings.json) so a run can be
    compared with an earlier one. Nothing here touches the network."""

    def __init__(self):
        import time
        self._clock = time.perf_counter
        self.steps = []

    def step(self, name):
        timer = self

        class _Ctx:
            def __enter__(self):
                self.t0 = timer._clock()
                return self

            def __exit__(self, *exc):
                timer.steps.append({"step": name, "seconds": round(timer._clock() - self.t0, 2),
                                    "ok": exc[0] is None})
                return False
        return _Ctx()

    def add(self, name, seconds, ok=True):
        self.steps.append({"step": name, "seconds": round(float(seconds), 2), "ok": ok})

    @property
    def total(self):
        return round(sum(s["seconds"] for s in self.steps), 2)

    def report(self, stream=None):
        stream = stream or sys.stdout
        for s in self.steps:
            print("  [time] %-12s %6.2fs%s" % (s["step"], s["seconds"], "" if s["ok"] else "  (failed)"), file=stream)
        print("  [time] %-12s %6.2fs" % ("total", self.total), file=stream)

    def save(self, path, label=""):
        import datetime
        runs = []
        if os.path.isfile(path):
            try:
                with open(path, encoding="utf-8") as f:
                    runs = json.load(f)
            except (OSError, ValueError):
                runs = []
        runs.append({"at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                     "label": label, "total": self.total, "steps": self.steps})
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(runs, f, indent=2)


APPROVAL_FILE = "approved.json"


def write_approval(work_dir, script_text):
    """Record that the user approved this script and plan (build_beats.py --approved)."""
    import datetime
    import hashlib
    os.makedirs(work_dir, exist_ok=True)
    with open(os.path.join(work_dir, APPROVAL_FILE), "w", encoding="utf-8") as f:
        json.dump({"approved_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                   "script_sha256": hashlib.sha256(script_text.encode("utf-8")).hexdigest()}, f, indent=2)


def is_approved(work_dir):
    return os.path.isfile(os.path.join(work_dir, APPROVAL_FILE))


class NotSupported(ValueError):
    """The input is not a GitHub pull request we can handle."""


def parse_pr_ref(ref, repo=None):
    """Parse a PR link, or a number plus `owner/repo`.

    Returns {"owner", "repo", "number", "url"} with the canonical PR url.
    Raises NotSupported for anything that is not a github.com pull request.
    """
    ref = (ref or "").strip()
    m = _PR_URL.match(ref)
    if m:
        owner, name, number = m.group(1), m.group(2), int(m.group(3))
    else:
        s = _SHORT.match(ref)
        if s and repo:
            r = _REPO.match(repo.strip())
            if not r:
                raise NotSupported("--repo must look like owner/repo, got %r." % repo)
            owner, name, number = r.group(1), r.group(2), int(s.group(1))
        elif s:
            raise NotSupported("A bare PR number needs --repo owner/repo.")
        elif re.match(r"^https?://", ref):
            raise NotSupported(
                "Only github.com pull request links are supported for now "
                "(https://github.com/<owner>/<repo>/pull/<N>). Other hosts are not supported yet.")
        else:
            raise NotSupported("Could not read %r as a GitHub pull request link or number." % ref)
    return {"owner": owner, "repo": name, "number": number,
            "url": "https://github.com/%s/%s/pull/%d" % (owner, name, number)}


def project_name(owner, repo, number):
    return "pr-%s-%s-%d" % (owner, repo, number)


# ---------------------------------------------------------------- diffs

_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def parse_hunks(patch):
    """Hunk ranges from a patch body: [{old_start, old_lines, new_start, new_lines}]."""
    hunks = []
    for line in (patch or "").splitlines():
        m = _HUNK.match(line)
        if m:
            hunks.append({
                "old_start": int(m.group(1)),
                "old_lines": int(m.group(2)) if m.group(2) is not None else 1,
                "new_start": int(m.group(3)),
                "new_lines": int(m.group(4)) if m.group(4) is not None else 1,
            })
    return hunks


def count_changes(patch):
    """(additions, deletions) counted from the +/- lines of a patch body."""
    add = dele = 0
    in_hunk = False
    for line in (patch or "").splitlines():
        if line.startswith("@@"):
            in_hunk = True
            continue
        if not in_hunk:
            continue
        if line.startswith("+") and not line.startswith("+++"):
            add += 1
        elif line.startswith("-") and not line.startswith("---"):
            dele += 1
    return add, dele


def make_file(path, status, patch, additions=None, deletions=None, old_path=None):
    """One entry of pr_data["files"]. Counts come from the patch when not given."""
    if additions is None or deletions is None:
        a, d = count_changes(patch)
        additions = a if additions is None else additions
        deletions = d if deletions is None else deletions
    f = {"path": path, "status": status, "additions": additions, "deletions": deletions,
         "patch": patch or None, "hunks": parse_hunks(patch)}
    if old_path and old_path != path:
        f["old_path"] = old_path
    return f


def parse_unified_diff(text):
    """Split `git diff` output (a PR .diff or `gh pr diff`) into pr_data file entries."""
    files = []
    chunks = re.split(r"(?m)^diff --git ", text or "")
    for chunk in chunks[1:]:
        head, _, _ = chunk.partition("\n")
        m = re.match(r"a/(.+?) b/(.+)$", head.strip())
        if not m:
            continue
        old_path, path = m.group(1), m.group(2)
        status = "modified"
        if re.search(r"(?m)^new file mode", chunk):
            status = "added"
        elif re.search(r"(?m)^deleted file mode", chunk):
            status = "removed"
        elif re.search(r"(?m)^rename from ", chunk):
            status = "renamed"
        idx = chunk.find("\n@@")
        patch = chunk[idx + 1:] if idx >= 0 else ""
        files.append(make_file(path, status, patch.rstrip("\n"), old_path=old_path))
    return files


def parse_patch_commits(text):
    """Commits from a PR .patch (mbox): [{sha, message}]. Message = subject + body."""
    commits = []
    pieces = re.split(r"(?m)^From ([0-9a-f]{40}) .*$", text or "")
    for i in range(1, len(pieces), 2):
        sha, chunk = pieces[i], pieces[i + 1].lstrip("\n")
        headers, _, rest = chunk.partition("\n\n")
        sm = re.search(r"(?m)^Subject: (.*(?:\n[ \t].*)*)", headers)
        subject = re.sub(r"\s*\n\s*", " ", sm.group(1)).strip() if sm else ""
        subject = re.sub(r"^\[PATCH[^\]]*\]\s*", "", subject)
        body = re.split(r"(?m)^---\s*$", rest, maxsplit=1)[0]
        if body.lstrip().startswith("diff --git"):
            body = ""
        message = subject + ("\n\n" + body.strip() if body.strip() else "")
        commits.append({"sha": sha, "message": message.strip()})
    return commits


# ---------------------------------------------------------------- data

def compute_totals(data):
    files = data.get("files", [])
    return {
        "files": len(files),
        "additions": sum(f.get("additions", 0) for f in files),
        "deletions": sum(f.get("deletions", 0) for f in files),
        "commits": len(data.get("commits", [])),
    }


def finalize(data):
    """Fill in totals from the data itself (never typed by hand)."""
    data["totals"] = compute_totals(data)
    return data


def is_large(data):
    t = data.get("totals") or compute_totals(data)
    return t["files"] > LARGE_FILES or (t["additions"] + t["deletions"]) > LARGE_LINES


def group_by_dir(data, depth=2):
    """{directory: {files, changed_lines}} for the theme-grouping step."""
    groups = {}
    for f in data.get("files", []):
        parts = f["path"].split("/")
        key = "/".join(parts[:depth]) if len(parts) > depth else ("/".join(parts[:-1]) or ".")
        g = groups.setdefault(key, {"files": 0, "changed_lines": 0})
        g["files"] += 1
        g["changed_lines"] += f.get("additions", 0) + f.get("deletions", 0)
    return groups


def load_pr_data(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def pr_text(data):
    """All PR text a quoted phrase may legitimately come from."""
    parts = [data.get("title") or "", data.get("body") or ""]
    parts += [c.get("message") or "" for c in data.get("commits", [])]
    parts += [f.get("patch") or "" for f in data.get("files", [])]
    return "\n".join(parts)


# ----------------------------------------------------------- profile

def load_topics(path=PROFILE_MD):
    """The eight topics every walkthrough covers, the opening line and the banned absolute
    phrases: a second ```json topics block in references/review-lead.md."""
    with open(path, encoding="utf-8") as f:
        text = f.read()
    m = re.search(r"```json topics\s*\n(.*?)```", text, re.S)
    if not m:
        raise ValueError("%s has no ```json topics block." % path)
    return json.loads(m.group(1))


def opening_line(number, path=PROFILE_MD):
    return load_topics(path)["opening"].replace("{number}", str(number))


def load_profile(path=PROFILE_MD):
    """The one review-lead profile: a ```json profile block in references/review-lead.md
    (word range, 60 s audio limit, page-beat range)."""
    with open(path, encoding="utf-8") as f:
        text = f.read()
    m = re.search(r"```json profile\s*\n(.*?)```", text, re.S)
    if not m:
        raise ValueError("%s has no ```json profile block." % path)
    return json.loads(m.group(1))


def estimate_seconds(words, profile=None):
    """Spoken seconds for a word count, at the pace measured with the default voice."""
    return words / (profile or load_profile())["words_per_minute"] * 60
