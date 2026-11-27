#!/usr/bin/env python3
"""Turn the approved pr_script.md into the project's work/slides.json so that
the vendored scripts/vendor/make_audio.py (from md-to-video) can make the narration audio.

One `##` section = one beat = slide N (beat id N). Beat kind and page are copied
from plan.json into each slide (extra keys are ignored by make_audio.py).

Creates only the folders this skill needs:
    <out>/pr-<owner>-<repo>-<N>/work/          scratch: slides.json, audio/
    <out>/pr-<owner>-<repo>-<N>/walkthrough/   replay packages (never deleted by md-to-video)

Usage:
    python build_beats.py pr_script.md --pr-data pr_data.json [--plan plan.json] [--out output]
The last line printed is the project folder, for `make_audio.py --project`.
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "vendor"))  # vendored from md-to-video

import pr_common as pc  # noqa: E402
import project  # noqa: E402
import split_slides  # noqa: E402


def build(script_text, plan=None):
    """Returns (slides_data, errors). slides_data is split_slides output plus beat info."""
    data = split_slides.split(script_text)
    errors = []
    for s in data["slides"]:
        if not s["narration"].strip():
            errors.append("Beat %d ('%s') has no narration." % (s["slide_num"], s["title"]))
    if plan is not None:
        beats = plan.get("beats", [])
        if len(beats) != data["slide_count"]:
            errors.append("The script has %d '##' sections but plan.json has %d beats."
                          % (data["slide_count"], len(beats)))
        else:
            for s, b in zip(data["slides"], beats):
                s["beat"] = b["id"]
                s["kind"] = b.get("kind")
                if b.get("page"):
                    s["page"] = b["page"]
                if b.get("card"):
                    s["card"] = b["card"]
    return data, errors


def create_project(script_path, pr_data_path, plan_path=None, out_root="output", echo=print):
    """The approved-run body of main(): split the script, write work/slides.json and the approval
    record. Returns (project_root, data, errors); nothing is written when there are errors."""
    pr = pc.load_pr_data(pr_data_path)
    name = pc.project_name(pr["owner"], pr["repo"], pr["number"])
    root = os.path.join(os.path.abspath(out_root), name)
    p = project.paths(root)
    plan = None
    if plan_path:
        with open(plan_path, encoding="utf-8") as f:
            plan = json.load(f)
    with open(script_path, encoding="utf-8") as f:
        script_text = f.read()
    data, errors = build(script_text, plan)
    for w in data["warnings"]:
        echo("WARNING: %s" % w)
    if errors or not data["slide_count"]:
        return root, data, errors or ["The script has no beats."]
    os.makedirs(p["work"], exist_ok=True)
    os.makedirs(os.path.join(root, "walkthrough"), exist_ok=True)
    with open(p["slides_json"], "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    pc.write_approval(p["work"], script_text)
    return root, data, []


def main():
    pc.console_safe()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("script")
    ap.add_argument("--pr-data", required=True)
    ap.add_argument("--plan")
    ap.add_argument("--out", default="output", help="out root (default: ./output)")
    ap.add_argument("--approved", action="store_true",
                    help="pass only after the user approved the script and plan (SKILL.md step 7); "
                         "without it nothing is created, so no audio or package can follow")
    args = ap.parse_args()
    if not args.approved:
        print("ERROR: not approved. This step starts the audio work, so it runs only after the user "
              "approved the script and plan (SKILL.md step 7). Re-run with --approved after their yes.")
        return 2

    root, data, errors = create_project(args.script, args.pr_data, args.plan, args.out)
    p = project.paths(root)
    for e in errors:
        print("ERROR:", e)
    if errors:
        return 1
    secs = round(pc.estimate_seconds(data["total_words"]))
    print("Beats: %d | words: %d | est. length: %d s (limit %d s)" % (
        data["slide_count"], data["total_words"], secs, pc.load_profile()["max_seconds"]))
    print("Wrote", p["slides_json"])
    print(root)
    return 0


if __name__ == "__main__":
    sys.exit(main())
