#!/usr/bin/env python3
"""One command after the user approved: checks, audio, package, play.

    python finish.py <draft folder> --check                  # before the approval screen
    python finish.py <draft folder> --approved [--voice NAME] [--engine edge|pyttsx3] [--rate +0%]
                     [--no-play] [--out DIR]

`--check` only runs the claim and plan checks and prints the estimated seconds: no audio, no
window, no approval needed. Run it until it is clean, then show the approval screen.

The draft folder (from prepare.py) holds pr_script.md, plan.json, pr_claims.md, pr_data.json and
pr_risks.json. Pass --approved only after the user said yes to the approval screen: without it
nothing is checked, no audio is made and no browser opens.

Runs, with each step's seconds printed: the claim and plan checks (any error stops here), the
project, the audio with the remembered voice (several beats at once), the package (refused if the
audio is over 60 seconds, with the number of words to cut), and then the player.

The voice is remembered in ~/.pr-walkthrough/config.json (see pr_config.py). The notice that
edge-tts sends the narration text to Microsoft is printed once.
"""
import argparse
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
MD_SCRIPTS = os.path.join(HERE, "vendor")  # vendored from md-to-video
sys.path.insert(0, HERE)
sys.path.insert(0, MD_SCRIPTS)

import build_beats  # noqa: E402
import check_pr_claims  # noqa: E402
import pr_common as pc  # noqa: E402
import pr_config  # noqa: E402
import project  # noqa: E402
import validate_plan  # noqa: E402
import write_package  # noqa: E402

AUDIO_WORKERS = 4


def say(message):
    print(message, flush=True)


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def run_checks(draft, echo=say):
    """The claims and plan checks. Returns True when there is no error."""
    data = pc.load_pr_data(os.path.join(draft, "pr_data.json"))
    script = read(os.path.join(draft, "pr_script.md"))
    risks = None
    risks_p = os.path.join(draft, "pr_risks.json")
    if os.path.isfile(risks_p):
        risks = json.loads(read(risks_p))
    cerr, cwarn = check_pr_claims.run_checks(script, read(os.path.join(draft, "pr_claims.md")), data,
                                             coverage=True, risks=risks)
    perr, pwarn = validate_plan.validate(json.loads(read(os.path.join(draft, "plan.json"))), data, script)
    for w in cwarn + pwarn:
        echo("WARNING: %s" % w)
    for e in cerr + perr:
        echo("ERROR: %s" % e)
    return not (cerr or perr)


def audio_command(root, cfg):
    cmd = [sys.executable, os.path.join(MD_SCRIPTS, "make_audio.py"), "--project", root,
           "--engine", cfg["engine"], "--rate", cfg["rate"], "--parallel", str(AUDIO_WORKERS)]
    if cfg["voice"]:
        cmd += ["--voice", cfg["voice"]]
    return cmd


def estimate(draft):
    """(words, estimated seconds) of the script, at the pace measured with the default voice."""
    import split_slides
    words = split_slides.split(read(os.path.join(draft, "pr_script.md")))["total_words"]
    return words, pc.estimate_seconds(words)


def check_only(draft, echo=say):
    """The pre-approval checks. Returns an exit code: 0 clean, 1 errors."""
    for name in ("pr_script.md", "plan.json", "pr_claims.md", "pr_data.json"):
        if not os.path.isfile(os.path.join(draft, name)):
            echo("ERROR: %s is missing in %s (run prepare.py, then write the three files)." % (name, draft))
            return 1
    if not run_checks(draft, echo):
        echo("FAILED: fix the errors above and run --check again.")
        return 1
    words, secs = estimate(draft)
    echo("OK: checks pass. %d words, about %d s of audio (limit %d s)." % (words, round(secs), pc.load_profile()["max_seconds"]))
    return 0


def run(draft, approved=False, voice=None, engine=None, rate=None, play=True, out_root="output",
        config_file=None, echo=say, runner=subprocess.call):
    """Returns (exit_code, package_dir or None, timer). Exit codes: 0 ok, 1 a check or step failed,
    2 not approved."""
    timer = pc.StepTimer()
    if not approved:
        echo("ERROR: not approved. This step makes audio and opens a window, so it runs only after the user "
             "approved the script and plan. Re-run with --approved after their yes.")
        return 2, None, timer
    for name in ("pr_script.md", "plan.json", "pr_claims.md", "pr_data.json"):
        if not os.path.isfile(os.path.join(draft, name)):
            echo("ERROR: %s is missing in %s (run prepare.py, then write the three files)." % (name, draft))
            return 1, None, timer

    with timer.step("checks"):
        ok = run_checks(draft, echo)
    if not ok:
        echo("FAILED: fix the errors above and run finish again. No audio was made.")
        return 1, None, timer

    with timer.step("beats"):
        root, data, errors = build_beats.create_project(
            os.path.join(draft, "pr_script.md"), os.path.join(draft, "pr_data.json"),
            os.path.join(draft, "plan.json"), out_root, echo)
    if errors:
        for e in errors:
            echo("ERROR: %s" % e)
        return 1, None, timer

    cfg, changed = pr_config.resolve(voice, engine, rate, config_file)
    notice = pr_config.needs_notice(cfg)
    if notice:
        echo("NOTE: " + pr_config.notice_text(cfg))
    with timer.step("audio"):
        rc = runner(audio_command(root, cfg))
    if rc != 0:
        echo("FAILED: the audio step failed (see above). Nothing was packaged.")
        return 1, None, timer
    if changed or notice:
        cfg["online_notice_shown"] = cfg["online_notice_shown"] or notice
        pr_config.save(cfg, config_file)

    with timer.step("package"):
        pkg, msgs = write_package.write_package(
            root, os.path.join(draft, "pr_script.md"), os.path.join(draft, "pr_claims.md"),
            os.path.join(draft, "plan.json"), os.path.join(draft, "pr_data.json"))
    for m in msgs:
        echo(m)
    if pkg is None:
        echo("FAILED: no package was written. Trim the script (the message above says by how much) and run finish again.")
        return 1, None, timer
    timer.save(os.path.join(draft, "timings.json"), "finish")
    echo("Package: %s" % pkg)
    if play:
        runner([sys.executable, os.path.join(HERE, "play_walkthrough.py"), pkg, "--no-head-check"])
    return 0, pkg, timer


def main():
    pc.console_safe()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("draft", help="the folder prepare.py wrote (output/_drafts/<owner>-<repo>-<N>)")
    ap.add_argument("--check", action="store_true",
                    help="only run the checks and print the estimated seconds (no audio, no window)")
    ap.add_argument("--approved", action="store_true",
                    help="pass only after the user approved the script and plan; without it nothing runs")
    ap.add_argument("--voice", help="voice name; remembered for next time")
    ap.add_argument("--engine", choices=list(pr_config.ENGINES), help="edge (online) or pyttsx3 (offline); remembered")
    ap.add_argument("--rate", help="speaking rate such as -10%% or +10%%; remembered")
    ap.add_argument("--no-play", action="store_true", help="write the package but do not open the window")
    ap.add_argument("--out", default="output", help="out root (default: ./output)")
    args = ap.parse_args(project.join_rate_arg(sys.argv[1:]))
    if args.check:
        return check_only(args.draft)
    code, pkg, timer = run(args.draft, args.approved, args.voice, args.engine, args.rate,
                           not args.no_play, args.out)
    timer.report()
    return code


if __name__ == "__main__":
    sys.exit(main())
