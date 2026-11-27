#!/usr/bin/env python3
"""Validate plan.json against the PR data (and the script, when given).

ERRORS (exit 1): an action type outside the allow-list or a malformed action; a
target file that is not in the PR; a beat with no narration; no title card first or
summary card last; beat ids that are not 1..N; page-beat count outside 1 to 3; card
numbers (files, additions, deletions) that do not match the PR totals; a script over
135 words (the 60 second audio limit) or under 100 words.
WARNINGS: target lines outside the changed hunks, head sha differs from the PR data.

Usage:
    python validate_plan.py plan.json pr_data.json [--script pr_script.md]
"""
import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "vendor"))  # vendored from md-to-video

import pr_common as pc  # noqa: E402
import split_slides  # noqa: E402

ACTION_TYPES = ("scroll_to", "cursor_to", "highlight", "clear_highlight", "expand_diff")
NEEDS_TARGET = ("scroll_to", "cursor_to", "highlight", "expand_diff")
CARDS = ("title", "summary")
PAGES = ("description", "files")
WORDS_PER_MINUTE = split_slides.WORDS_PER_MINUTE


def parse_at(at):
    """('start', 0.0) | ('sentence', N) | ('seconds', x), or None when malformed."""
    if at == "start":
        return ("start", 0.0)
    if isinstance(at, bool):
        return None
    if isinstance(at, (int, float)) and at >= 0:
        return ("seconds", float(at))
    m = re.fullmatch(r"sentence:(\d+)", at) if isinstance(at, str) else None
    return ("sentence", int(m.group(1))) if m else None


def file_index(data):
    idx = {}
    for f in data.get("files", []):
        idx[f["path"]] = f
        if f.get("old_path"):
            idx.setdefault(f["old_path"], f)
    return idx


def check_target(label, target, page, files, errors, warnings):
    if not isinstance(target, dict):
        errors.append("%s: target must be an object." % label)
        return
    if "section" in target:
        if target["section"] != "description":
            errors.append("%s: unknown section %r (only 'description')." % (label, target["section"]))
        elif page != "description":
            errors.append("%s: a section target belongs on a description page beat." % label)
        return
    path = target.get("file")
    if not path:
        errors.append("%s: target needs 'section' or 'file'." % label)
        return
    if page != "files":
        errors.append("%s: a file target belongs on a files page beat." % label)
    f = files.get(path)
    if f is None:
        errors.append("%s: target file %r is not in the PR." % (label, path))
        return
    lines = target.get("lines")
    if lines is not None:
        ok = (isinstance(lines, list) and len(lines) == 2 and all(isinstance(x, int) for x in lines)
              and 1 <= lines[0] <= lines[1])
        if not ok:
            errors.append("%s: 'lines' must be [start, end] with start <= end." % label)
        elif f.get("hunks"):
            a, b = lines
            side = target.get("side", "R")
            key = ("new_start", "new_lines") if side == "R" else ("old_start", "old_lines")
            if not any(h[key[0]] <= a and b <= h[key[0]] + max(h[key[1]], 1) - 1 for h in f["hunks"]):
                warnings.append("%s: lines %d-%d of %s are outside the changed hunks (the player will "
                                "highlight the whole file block)." % (label, a, b, path))
    if target.get("side") not in (None, "R", "L"):
        errors.append("%s: side must be 'R' or 'L'." % label)


def card_number_errors(beat, totals, errors):
    for line in beat.get("lines", []):
        for pat, key in ((r"(\d[\d,]*)\s+files?\b", "files"), (r"\+\s?(\d[\d,]*)", "additions"),
                         (r"(?<![\w+])[-−]\s?(\d[\d,]*)\b", "deletions"),
                         (r"(\d[\d,]*)\s+commits?\b", "commits")):
            for m in re.finditer(pat, line):
                said = int(m.group(1).replace(",", ""))
                if said != totals[key]:
                    errors.append("beat %s: card says %d %s ('%s') but the PR has %d." % (
                        beat.get("id"), said, key, line, totals[key]))


def validate(plan, data, script_text=None):
    errors, warnings = [], []
    prof = pc.load_profile()
    head = (plan.get("pr") or {}).get("head_sha")
    if head and data.get("head_sha") and head != data["head_sha"]:
        warnings.append("plan head_sha %s differs from the PR data (%s): the PR changed since the plan."
                        % (head[:7], data["head_sha"][:7]))

    beats = plan.get("beats")
    if not isinstance(beats, list) or not beats:
        return errors + ["plan.json has no beats."], warnings
    files = file_index(data)
    totals = data.get("totals") or pc.compute_totals(data)

    ids = [b.get("id") for b in beats]
    if ids != list(range(1, len(beats) + 1)):
        errors.append("Beat ids must be 1..N in order, got %r." % ids)

    first, last = beats[0], beats[-1]
    if not (first.get("kind") == "card" and first.get("card") == "title"):
        errors.append("The first beat must be the title card.")
    if not (last.get("kind") == "card" and last.get("card") == "summary"):
        errors.append("The last beat must be the summary card.")

    page_beats = 0
    for b in beats:
        bid = b.get("id")
        kind = b.get("kind")
        if kind == "card":
            if b.get("card") not in CARDS:
                errors.append("beat %s: card must be one of %s." % (bid, ", ".join(CARDS)))
            if b.get("actions"):
                errors.append("beat %s: a card beat has no actions." % bid)
            card_number_errors(b, totals, errors)
            continue
        if kind != "page":
            errors.append("beat %s: kind must be 'card' or 'page'." % bid)
            continue
        page_beats += 1
        page = b.get("page")
        if page not in PAGES:
            errors.append("beat %s: page must be one of %s." % (bid, ", ".join(PAGES)))
        for i, a in enumerate(b.get("actions") or [], 1):
            label = "beat %s action %d" % (bid, i)
            if not isinstance(a, dict) or a.get("type") not in ACTION_TYPES:
                errors.append("%s: type %r is not allowed (use %s)." % (
                    label, a.get("type") if isinstance(a, dict) else a, ", ".join(ACTION_TYPES)))
                continue
            if parse_at(a.get("at")) is None:
                errors.append("%s: 'at' must be 'start', 'sentence:N' or seconds, got %r." % (label, a.get("at")))
            if a["type"] in NEEDS_TARGET:
                if "target" not in a:
                    errors.append("%s: %s needs a target." % (label, a["type"]))
                else:
                    check_target(label, a["target"], page, files, errors, warnings)
            if a["type"] == "expand_diff" and isinstance(a.get("target"), dict) and "file" not in a["target"]:
                errors.append("%s: expand_diff needs a file target." % label)
            extra = set(a) - {"at", "type", "target"}
            if extra:
                warnings.append("%s: ignored keys %s." % (label, ", ".join(sorted(extra))))

    if not prof["min_page_beats"] <= page_beats <= prof["max_page_beats"]:
        errors.append("%d page beats, but the plan needs %d to %d (plus the title and summary cards)." % (
            page_beats, prof["min_page_beats"], prof["max_page_beats"]))

    # narration: one '##' section with text per beat, same order
    if script_text is None:
        warnings.append("No script given: narration and length were not checked.")
    else:
        parsed = split_slides.split(script_text)
        slides = parsed["slides"]
        if len(slides) != len(beats):
            errors.append("The script has %d '##' sections but the plan has %d beats." % (len(slides), len(beats)))
        for b, s in zip(beats, slides):
            if not s["narration"].strip():
                errors.append("beat %s ('%s') has no narration in the script." % (b.get("id"), s["title"]))
            ref = b.get("text_ref")
            if ref not in (None, "script:%s" % b.get("id")):
                errors.append("beat %s: text_ref %r must be 'script:%s'." % (b.get("id"), ref, b.get("id")))
        words = parsed["total_words"]
        if words > prof["max_words"]:
            errors.append("The script has %d words; the limit is %d (60 seconds of audio). Cut about %d words." % (
                words, prof["max_words"], words - prof["max_words"]))
        elif words < prof["min_words"]:
            errors.append("The script has %d words; the minimum is %d. Add about %d words (say what was checked)." % (
                words, prof["min_words"], prof["min_words"] - words))
    return errors, warnings


def main():
    pc.console_safe()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("plan")
    ap.add_argument("pr_data")
    ap.add_argument("--script")
    args = ap.parse_args()
    with open(args.plan, encoding="utf-8") as f:
        plan = json.load(f)
    script = None
    if args.script:
        with open(args.script, encoding="utf-8") as f:
            script = f.read()
    errors, warnings = validate(plan, pc.load_pr_data(args.pr_data), script)
    for w in warnings:
        print("WARNING:", w)
    for e in errors:
        print("ERROR:", e)
    if errors:
        print("FAILED: %d error(s)." % len(errors))
        return 1
    print("OK: plan is valid (%d beats)." % len(plan["beats"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
