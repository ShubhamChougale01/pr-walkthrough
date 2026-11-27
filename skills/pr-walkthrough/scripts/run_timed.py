#!/usr/bin/env python3
"""Run one command and record how long it took: run_timed.py --log timings.json --step fetch -- <command...>

Used to time each step of a run (fetch, scan, checks, audio, package, window start) without
changing the scripts. The command's output and exit code pass through unchanged.
"""
import argparse
import subprocess
import sys

import pr_common


def main():
    pr_common.console_safe()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--log", required=True, help="timings.json to append to")
    ap.add_argument("--step", required=True)
    ap.add_argument("--label", default="")
    ap.add_argument("cmd", nargs=argparse.REMAINDER, help="-- then the command")
    a = ap.parse_args()
    cmd = a.cmd[1:] if a.cmd and a.cmd[0] == "--" else a.cmd
    if not cmd:
        ap.error("give the command after --")
    timer = pr_common.StepTimer()
    rc = 0
    with timer.step(a.step):
        rc = subprocess.call(cmd)
    timer.steps[-1]["ok"] = rc == 0
    timer.report()
    timer.save(a.log, a.label or a.step)
    return rc


if __name__ == "__main__":
    sys.exit(main())
