#!/usr/bin/env python3
"""Check a plan's action times against the generated audio, and write timeline.json.

ERRORS (exit 1): a beat has no audio; a `sentence:N` that is not in the beat's
narration/manifest; an action time after the beat ends; two actions on the same
beat that conflict at the same moment (two cursor/scroll/highlight targets at once,
or a highlight and a clear together).

When the manifest has no sentence timings (the offline pyttsx3 voice), each
`sentence:N` is converted to a proportional time (by word count across the beat's
audio) and the beats converted are printed.

timeline.json (written next to plan.json) is what the player reads: per beat the
audio file, duration, sentences (for captions) and every action resolved to seconds.

Usage:
    python check_timing.py walkthrough/vN
    python check_timing.py --plan plan.json --manifest audio_manifest.json --script script.md [--out timeline.json]
"""
import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "vendor"))  # vendored from md-to-video

import split_slides  # noqa: E402
import pr_common as pc  # noqa: E402
from validate_plan import parse_at  # noqa: E402

LEAD = 0.4            # the player starts each action this many seconds early
END_SLACK = 0.05
EXCLUSIVE = ("scroll_to", "cursor_to", "highlight", "expand_diff")


def split_sentences(text):
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s.strip()]


def proportional_sentences(text, duration):
    """Sentence timings spread over the audio by word count (no pauses modelled)."""
    sents = split_sentences(text)
    total = sum(len(s.split()) for s in sents) or 1
    out, cursor = [], 0
    for s in sents:
        a = duration * cursor / total
        cursor += len(s.split())
        out.append({"start": round(a, 3), "end": round(duration * cursor / total, 3), "text": s})
    return out


def check(plan, manifest, script_text):
    """Returns (errors, warnings, notes, timeline)."""
    errors, warnings, notes = [], [], []
    slides = split_slides.split(script_text)["slides"]
    entries = manifest.get("slides", {})
    timeline = {"lead": LEAD, "engine": manifest.get("engine"), "voice": manifest.get("voice"),
                "rate": manifest.get("rate"), "beats": []}
    converted = []

    for beat in plan.get("beats", []):
        bid = beat["id"]
        entry = entries.get(str(bid))
        narration = slides[bid - 1]["narration"] if 0 < bid <= len(slides) else ""
        if entry is None:
            errors.append("beat %d has no audio in the manifest." % bid)
            continue
        duration = float(entry["duration"])
        real = entry.get("timings") or []
        n_text = len(split_sentences(narration))
        if real:
            sentences, timing = real, "manifest"
            if n_text != len(real):
                warnings.append("beat %d: the manifest has %d sentences but the script has %d; "
                                "sentence numbers follow the manifest." % (bid, len(real), n_text))
        else:
            sentences, timing = proportional_sentences(narration, duration), "proportional"

        resolved = []
        uses_sentence = False
        for i, a in enumerate(beat.get("actions") or [], 1):
            kind, val = parse_at(a.get("at"))
            if kind == "start":
                t = 0.0
            elif kind == "seconds":
                t = val
            else:
                uses_sentence = True
                if val >= len(sentences):
                    errors.append("beat %d action %d: sentence:%d does not exist (the beat has %d sentences)."
                                  % (bid, i, val, len(sentences)))
                    continue
                t = float(sentences[val]["start"])
            if t > duration + END_SLACK:
                errors.append("beat %d action %d: time %.2fs is after the beat ends (%.2fs)."
                              % (bid, i, t, duration))
                continue
            item = {"t": round(t, 3), "type": a["type"]}
            if "target" in a:
                item["target"] = a["target"]
            resolved.append(item)
        if uses_sentence and timing == "proportional":
            converted.append(bid)

        # conflicts: same moment, incompatible actions
        seen = {}
        for it in resolved:
            key = round(it["t"], 2)
            for other in seen.get(key, []):
                same = it["type"] == other["type"] and it["type"] in EXCLUSIVE
                clash = {it["type"], other["type"]} == {"highlight", "clear_highlight"}
                if (same and it.get("target") != other.get("target")) or clash:
                    errors.append("beat %d: %s and %s both happen at %.2fs and conflict." % (
                        bid, other["type"], it["type"], key))
            seen.setdefault(key, []).append(it)

        resolved.sort(key=lambda x: x["t"])      # stable: list order breaks ties
        tb = {"id": bid, "kind": beat.get("kind"), "audio": entry["file"], "duration": duration,
              "timing": timing, "sentences": sentences, "actions": resolved}
        for k in ("card", "page", "title", "lines"):
            if k in beat:
                tb[k] = beat[k]
        timeline["beats"].append(tb)

    if converted:
        notes.append("No sentence timings from the voice engine (%s): sentence:N converted to proportional "
                     "times in beat(s) %s. Captions and highlights may be a little off." % (
                         manifest.get("engine"), ", ".join(map(str, converted))))
    return errors, warnings, notes, timeline


def load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def main():
    pc.console_safe()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("package", nargs="?", help="walkthrough/vN folder")
    ap.add_argument("--plan")
    ap.add_argument("--manifest")
    ap.add_argument("--script")
    ap.add_argument("--out")
    args = ap.parse_args()
    if args.package:
        plan_p = os.path.join(args.package, "plan.json")
        man_p = os.path.join(args.package, "audio_manifest.json")
        script_p = os.path.join(args.package, "script.md")
        out_p = args.out or os.path.join(args.package, "timeline.json")
    elif args.plan and args.manifest and args.script:
        plan_p, man_p, script_p = args.plan, args.manifest, args.script
        out_p = args.out or os.path.join(os.path.dirname(os.path.abspath(args.plan)), "timeline.json")
    else:
        ap.error("give a package folder, or --plan, --manifest and --script")
    with open(script_p, encoding="utf-8") as f:
        script = f.read()
    errors, warnings, notes, timeline = check(load_json(plan_p), load_json(man_p), script)
    for n in notes:
        print("NOTE:", n)
    for w in warnings:
        print("WARNING:", w)
    for e in errors:
        print("ERROR:", e)
    if errors:
        print("FAILED: %d error(s)." % len(errors))
        return 1
    with open(out_p, "w", encoding="utf-8") as f:
        json.dump(timeline, f, indent=2, ensure_ascii=False)
    total = sum(b["duration"] for b in timeline["beats"])
    print("OK: timing checks out (%d beats, %.0fs of audio). Wrote %s" % (len(timeline["beats"]), total, out_p))
    return 0


if __name__ == "__main__":
    sys.exit(main())
