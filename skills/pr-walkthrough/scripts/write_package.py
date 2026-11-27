#!/usr/bin/env python3
"""Write the replay package <project>/walkthrough/vN/ after the audio is made.

Runs validate_plan and check_timing first; if either fails nothing is written. Each
run makes the next vN. Existing versions are never touched or deleted.

    package.json         pr url, head sha, profile, voice, engine, rate, created, tool version
    pr_data.json  pr_claims.md  script.md  plan.json
    audio/               one file per beat
    audio_manifest.json  durations and sentence/word timings (from make_audio.py)
    timeline.json        every action resolved to seconds (from check_timing.py)

Usage:
    python write_package.py --project PROJ --script pr_script.md --claims pr_claims.md \\
        --plan plan.json --pr-data pr_data.json
"""
import argparse
import json
import os
import re
import shutil
import sys
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "vendor"))  # vendored from md-to-video

import check_timing  # noqa: E402
import pr_common as pc  # noqa: E402
import project  # noqa: E402
import validate_plan  # noqa: E402

TOOL_VERSION = "0.1"


def versions(walkthrough_dir):
    if not os.path.isdir(walkthrough_dir):
        return []
    return sorted(int(m.group(1)) for d in os.listdir(walkthrough_dir)
                  if (m := re.fullmatch(r"v(\d+)", d)) and os.path.isdir(os.path.join(walkthrough_dir, d)))


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def write_package(proj, script_p, claims_p, plan_p, data_p):
    """Returns (package_dir or None, messages). Nothing is written on any error."""
    msgs = []
    p = project.paths(proj)
    audio_dir = p["audio_dir"]
    if not pc.is_approved(p["work"]):
        return None, ["ERROR: no approval recorded for this project (work/%s). The package is written only "
                      "after the user approved the script and plan: run build_beats.py --approved." % pc.APPROVAL_FILE]
    manifest_p = os.path.join(audio_dir, "audio_manifest.json")
    if not os.path.isfile(manifest_p):
        return None, ["ERROR: no audio manifest at %s. Run make_audio.py --project first." % manifest_p]
    script, plan, data = read(script_p), json.loads(read(plan_p)), pc.load_pr_data(data_p)
    manifest = json.loads(read(manifest_p))

    errs, warns = validate_plan.validate(plan, data, script)
    msgs += ["WARNING: " + w for w in warns] + ["ERROR: " + e for e in errs]
    terrs, twarns, notes, timeline = check_timing.check(plan, manifest, script)
    msgs += ["NOTE: " + n for n in notes] + ["WARNING: " + w for w in twarns] + ["ERROR: " + e for e in terrs]
    total = sum(b["duration"] for b in timeline["beats"])
    prof = pc.load_profile()
    if total > prof["max_seconds"]:
        over = total - prof["max_seconds"]
        terrs.append("The audio is %.1f s; the limit is %d s (over by %.1f s, about %d words). Trim the script and "
                     "make the audio again. No package was written." % (
                         total, prof["max_seconds"], over, round(over * prof["words_per_minute"] / 60) + 1))
        msgs.append("ERROR: " + terrs[-1])
    if errs or terrs:
        return None, msgs

    wdir = os.path.join(p["root"], "walkthrough")
    n = (versions(wdir) or [0])[-1] + 1
    pkg = os.path.join(wdir, "v%d" % n)
    os.makedirs(pkg)                                   # fails loudly if it already exists
    os.makedirs(os.path.join(pkg, "audio"))
    for entry in manifest["slides"].values():
        shutil.copy2(os.path.join(audio_dir, entry["file"]), os.path.join(pkg, "audio", entry["file"]))
    shutil.copy2(manifest_p, os.path.join(pkg, "audio_manifest.json"))
    shutil.copy2(script_p, os.path.join(pkg, "script.md"))
    shutil.copy2(plan_p, os.path.join(pkg, "plan.json"))
    shutil.copy2(data_p, os.path.join(pkg, "pr_data.json"))
    if claims_p and os.path.isfile(claims_p):
        shutil.copy2(claims_p, os.path.join(pkg, "pr_claims.md"))
    with open(os.path.join(pkg, "timeline.json"), "w", encoding="utf-8") as f:
        json.dump(timeline, f, indent=2, ensure_ascii=False)
    meta = {
        "version": n, "pr_url": data["url"], "head_sha": data.get("head_sha", ""),
        "profile": "review-lead", "voice": manifest.get("voice"), "engine": manifest.get("engine"),
        "rate": manifest.get("rate"), "beats": len(plan["beats"]),
        "duration_seconds": round(sum(b["duration"] for b in timeline["beats"]), 1),
        "private_content": True,
        "created": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "tool_version": TOOL_VERSION,
    }
    with open(os.path.join(pkg, "package.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2)
    return pkg, msgs


def main():
    pc.console_safe()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--project", required=True)
    ap.add_argument("--script", required=True)
    ap.add_argument("--claims")
    ap.add_argument("--plan", required=True)
    ap.add_argument("--pr-data", required=True)
    args = ap.parse_args()
    pkg, msgs = write_package(args.project, args.script, args.claims, args.plan, args.pr_data)
    for m in msgs:
        print(m)
    if pkg is None:
        print("FAILED: no package was written.")
        return 1
    print("Package:", pkg)
    print("Reminder: this folder holds PR content (private repos too). It is git-ignored under output/.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
