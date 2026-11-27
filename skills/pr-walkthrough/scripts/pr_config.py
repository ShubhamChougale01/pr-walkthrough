#!/usr/bin/env python3
"""The remembered voice: ~/.pr-walkthrough/config.json.

Holds only the voice choice (voice name, engine, rate) and whether the online-voice notice
was already shown. Never a token, a password or any PR content. The default voice is
en-US-AriaNeural with edge-tts, which sends the narration text to Microsoft's online speech
service; the notice says so once, and `--engine pyttsx3` is the offline choice.

Usage:
    python pr_config.py            # show the saved settings
    python pr_config.py --reset    # forget them (asks nothing: the file only holds a voice name)
"""
import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pr_common as pc  # noqa: E402

DEFAULTS = {"voice": "en-US-AriaNeural", "engine": "edge", "rate": "+0%", "online_notice_shown": False}
ENGINES = ("edge", "pyttsx3")

NOTICE = ("Voice: %s. This voice (edge-tts) sends the narration text to Microsoft's online speech service. "
          "This notice is shown once. For a private repository you can use the offline voice instead: "
          "add --engine pyttsx3 (it is remembered).")


def config_path():
    env = os.environ.get("PR_WALKTHROUGH_CONFIG")
    return Path(env) if env else Path.home() / ".pr-walkthrough" / "config.json"


def load(path=None):
    """The saved settings merged over the defaults. A missing or damaged file gives the defaults."""
    cfg = dict(DEFAULTS)
    try:
        with open(path or config_path(), encoding="utf-8") as f:
            saved = json.load(f)
    except (OSError, ValueError):
        return cfg
    if isinstance(saved, dict):
        for k in DEFAULTS:
            if k in saved and isinstance(saved[k], type(DEFAULTS[k])):
                cfg[k] = saved[k]
    if cfg["engine"] not in ENGINES:
        cfg["engine"] = DEFAULTS["engine"]
    return cfg


def save(cfg, path=None):
    path = Path(path or config_path())
    path.parent.mkdir(parents=True, exist_ok=True)
    clean = {k: cfg.get(k, DEFAULTS[k]) for k in DEFAULTS}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(clean, f, indent=2)
    return clean


def resolve(voice=None, engine=None, rate=None, path=None):
    """Settings for this run: explicit arguments win and are remembered; otherwise the saved
    ones. Choosing the offline engine without a voice drops the edge voice name (it would not
    exist there). Returns (cfg, changed)."""
    cfg = load(path)
    before = dict(cfg)
    if engine:
        cfg["engine"] = engine
        if engine != "edge" and not voice and before["engine"] == "edge":
            cfg["voice"] = ""
        if engine == "edge" and not voice and not cfg["voice"]:
            cfg["voice"] = DEFAULTS["voice"]
    if voice:
        cfg["voice"] = voice
    if rate:
        cfg["rate"] = rate
    return cfg, cfg != before


def needs_notice(cfg):
    return cfg["engine"] == "edge" and not cfg["online_notice_shown"]


def notice_text(cfg):
    return NOTICE % (cfg["voice"] or DEFAULTS["voice"])


def mark_notice_shown(cfg, path=None):
    cfg["online_notice_shown"] = True
    return save(cfg, path)


def main():
    pc.console_safe()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--reset", action="store_true", help="delete the saved settings")
    args = ap.parse_args()
    p = config_path()
    if args.reset:
        try:
            os.remove(p)
            print("Removed", p)
        except OSError:
            print("Nothing saved at", p)
        return 0
    print("Settings file:", p, "(exists)" if Path(p).is_file() else "(not created yet: defaults apply)")
    for k, v in load().items():
        print("  %-20s %s" % (k, v))
    return 0


if __name__ == "__main__":
    sys.exit(main())
