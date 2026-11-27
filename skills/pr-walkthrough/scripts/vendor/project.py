#!/usr/bin/env python3
"""Project folder layout shared by all md-to-video scripts.

Every video gets one project folder:

    <out root>/<name>/
        final/vN/    deliverables: <name>.mp4, <name>.srt, <name>_subs.mp4
        history/     snapshots of slides.json + theme per version
        work/        slides.json, points.json, slides/, audio/, timeline.json,
                     voice_samples/, preview/   (safe to delete after delivery)

The out root defaults to `output/` next to the source markdown. Pass
`--out ROOT` to `init` to put projects somewhere else (e.g. one central folder).

Usage:
    python project.py init INPUT.md [--out ROOT] [--name NAME]
        Create the folders and print the project folder path (last line).
    python project.py show PROJECT_DIR
        Print every path in the layout and the latest final version.
    python project.py prune PROJECT_DIR [--keep 3]
        Delete all but the newest N final/vN folders (history/ is kept). This is the
        only thing that deletes old versions, apart from an explicit assemble --keep N.
    python project.py renumber PROJECT_DIR
        After adding, removing or reordering slides in work/slides.json, number them
        1..N in file order. Audio and images that did not change are reused.
    python project.py index OUT_ROOT
        Write OUT_ROOT/README.md: a table of every project's latest video
        (name, version, duration, voice, date, link). Run after each delivery.
"""
import argparse
import json
import os
import re
import sys


def join_rate_arg(argv):
    """Make `--rate -5%` work. argparse reads "-5%" as another option, so a negative
    (slower) rate must be written `--rate=-5%`; this rewrites the space form."""
    out, i = [], 0
    while i < len(argv):
        if (argv[i] == "--rate" and i + 1 < len(argv)
                and re.fullmatch(r"[+-]\d+%", argv[i + 1])):
            out.append("--rate=" + argv[i + 1])
            i += 2
        else:
            out.append(argv[i])
            i += 1
    return out


def default_name(input_path):
    """Project name from the markdown file name ('notes_video.md' -> 'notes')."""
    stem = os.path.splitext(os.path.basename(input_path))[0]
    stem = re.sub(r"_video$", "", stem)
    return stem


def project_root(input_path, out=None, name=None):
    base = out or os.path.join(os.path.dirname(os.path.abspath(input_path)), "output")
    return os.path.join(os.path.abspath(base), name or default_name(input_path))


def paths(root):
    """All standard paths for a project folder."""
    root = os.path.abspath(root)
    work = os.path.join(root, "work")
    return {
        "root": root,
        "name": os.path.basename(root),
        "work": work,
        "final": os.path.join(root, "final"),
        "history": os.path.join(root, "history"),
        "slides_json": os.path.join(work, "slides.json"),
        "theme": os.path.join(work, "theme.json"),
        "points_json": os.path.join(work, "points.json"),
        "slides_dir": os.path.join(work, "slides"),
        "audio_dir": os.path.join(work, "audio"),
        "timeline": os.path.join(work, "timeline.json"),
        "samples_dir": os.path.join(work, "voice_samples"),
        "preview_dir": os.path.join(work, "preview"),
        "preview_slides": os.path.join(work, "preview", "slides"),
        "preview_audio": os.path.join(work, "preview", "audio"),
        "preview_mp4": os.path.join(work, "preview", "preview.mp4"),
    }


def init(root):
    p = paths(root)
    for key in ("work", "final", "history"):
        os.makedirs(p[key], exist_ok=True)
    return p


def versions(root):
    """Final version numbers, ascending. A vN folder counts only if it holds an
    MP4, so an empty folder left by a failed build is not a version."""
    final = paths(root)["final"]
    if not os.path.isdir(final):
        return []
    found = []
    for d in os.listdir(final):
        m = re.fullmatch(r"v(\d+)", d)
        vdir = os.path.join(final, d)
        if m and os.path.isdir(vdir) and any(f.lower().endswith(".mp4") for f in os.listdir(vdir)):
            found.append(int(m.group(1)))
    return sorted(found)


def latest_version(root):
    v = versions(root)
    return v[-1] if v else 0


def version_dir(root, n):
    return os.path.join(paths(root)["final"], "v%d" % n)


def new_version_dir(root):
    """Create and return the next final/vN folder."""
    d = version_dir(root, latest_version(root) + 1)
    os.makedirs(d, exist_ok=True)
    return d


DEFAULT_KEEP = 3


def numbering_problem(slides):
    """None if slide_num runs 1..N in list order, else a message saying what is wrong.
    Files are named and ordered by slide_num, so a reordered or duplicated number would
    be silently ignored or overwrite another slide."""
    for i, s in enumerate(slides, 1):
        if s.get("slide_num") != i:
            return ("slides.json numbering is out of order or duplicated: position %d holds "
                    "slide_num %r. Run `python project.py renumber PROJECT_DIR` to number the "
                    "slides 1..N in the order they appear in the file." % (i, s.get("slide_num")))
    return None


def renumber_slides(slides_json):
    """Rewrite slide_num as 1..N by list order (the order in the file is the truth).
    Returns {old_number: new_number} for slides that changed (duplicates map to the last)."""
    with open(slides_json, encoding="utf-8") as f:
        data = json.load(f)
    changed = {}
    for i, s in enumerate(data["slides"], 1):
        if s.get("slide_num") != i:
            changed[s.get("slide_num")] = i
            s["slide_num"] = i
    if "slide_count" in data:
        data["slide_count"] = len(data["slides"])
    with open(slides_json, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    return changed


def snapshot_history(root, n):
    """Copy the script (slides.json) and the theme a version was built from into
    history/vN/. They are tiny, so every version gets one. Returns the files copied."""
    import shutil
    p = paths(root)
    dest = os.path.join(p["history"], "v%d" % n)
    os.makedirs(dest, exist_ok=True)
    copied = []
    for key in ("slides_json", "theme"):
        if os.path.isfile(p[key]):
            shutil.copy2(p[key], os.path.join(dest, os.path.basename(p[key])))
            copied.append(os.path.basename(p[key]))
    return copied


def final_size_mb(root):
    """Disk space used by all final/vN folders, in MB."""
    total = 0
    for n in versions(root):
        for dirpath, _, files in os.walk(version_dir(root, n)):
            total += sum(os.path.getsize(os.path.join(dirpath, f)) for f in files)
    return total / 1e6


def prune_finals(root, keep=DEFAULT_KEEP, errors=None):
    """Delete all but the newest `keep` final/vN folders (keep <= 0 keeps all).
    history/ is never pruned. Returns the version numbers removed. A folder that
    cannot be deleted (on Windows, a video still open in a player) is skipped, and
    (number, message) is appended to `errors` if a list is given."""
    import shutil
    vs = versions(root)
    if keep <= 0 or len(vs) <= keep:
        return []
    removed = []
    for n in vs[:-keep]:
        try:
            shutil.rmtree(version_dir(root, n))
            removed.append(n)
        except OSError as e:
            if errors is not None:
                errors.append((n, str(e)))
    return removed


def _fmt_duration(seconds):
    m, s = divmod(int(round(seconds)), 60)
    return "%dm %02ds" % (m, s)


def write_index(out_root):
    """(Re)write OUT_ROOT/README.md from each project's final/vN/meta.json."""
    out_root = os.path.abspath(out_root)
    rows = []
    for name in sorted(os.listdir(out_root)):
        root = os.path.join(out_root, name)
        if not os.path.isdir(root):
            continue
        vs = versions(root)
        if not vs:
            continue
        vdir = version_dir(root, vs[-1])
        meta = {}
        try:
            with open(os.path.join(vdir, "meta.json"), encoding="utf-8") as f:
                meta = json.load(f)
        except (OSError, ValueError):
            pass
        link = "%s/final/v%d/" % (name, vs[-1])
        rows.append("| %s | v%d (%d kept) | %s | %s | %s | [%s](%s) |" % (
            name, vs[-1], len(vs),
            _fmt_duration(meta["duration_seconds"]) if "duration_seconds" in meta else "-",
            ((meta.get("voice") or "-") + (" (+%d)" % (len(meta["voices"]) - 1)
                                           if len(meta.get("voices", [])) > 1 else "")),
            meta.get("created", "-"), link, link))
    lines = ["# Videos", "",
             "Generated by `project.py index`; do not edit by hand.", "",
             "| Project | Latest | Duration | Voice | Built | Files |",
             "|---|---|---|---|---|---|"] + rows + [""]
    path = os.path.join(out_root, "README.md")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return path, len(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_init = sub.add_parser("init", help="create the project folders")
    p_init.add_argument("input", help="source markdown file")
    p_init.add_argument("--out", help="out root (default: output/ next to the markdown)")
    p_init.add_argument("--name", help="project name (default: from the file name)")
    p_prune = sub.add_parser("prune", help="delete old final/vN folders")
    p_prune.add_argument("project")
    p_prune.add_argument("--keep", type=int, default=DEFAULT_KEEP)
    p_renum = sub.add_parser("renumber", help="number slides 1..N in file order")
    p_renum.add_argument("project")
    p_index = sub.add_parser("index", help="write OUT_ROOT/README.md")
    p_index.add_argument("out_root")
    p_show = sub.add_parser("show", help="print the layout of a project folder")
    p_show.add_argument("project")
    args = parser.parse_args()

    if args.cmd == "init":
        p = init(project_root(args.input, args.out, args.name))
        print("work:   ", p["work"])
        print("final:  ", p["final"])
        print("history:", p["history"])
        print(p["root"])
        return 0

    if args.cmd == "renumber":
        sj = paths(args.project)["slides_json"]
        changed = renumber_slides(sj)
        print("Renumbered %d slide(s) in %s" % (len(changed), sj) if changed
              else "Numbering was already 1..N in %s" % sj)
        for old, new in sorted(changed.items(), key=lambda kv: kv[1]):
            print("  slide_num %s -> %d" % (old, new))
        return 0

    if args.cmd == "prune":
        errs = []
        gone = prune_finals(args.project, args.keep, errs)
        print("Removed %s; kept %s" % (", ".join("v%d" % n for n in gone) or "nothing",
                                        ", ".join("v%d" % n for n in versions(args.project)) or "none"))
        for n, msg in errs:
            print("WARNING: could not delete v%d (is it open in a player?): %s" % (n, msg))
        return 1 if errs else 0

    if args.cmd == "index":
        path, n = write_index(args.out_root)
        print("Wrote %s (%d project(s))" % (path, n))
        return 0

    p = paths(args.project)
    for k, v in p.items():
        print("%-15s %s" % (k, v))
    print("latest final version: v%d" % latest_version(args.project))
    return 0


if __name__ == "__main__":
    sys.exit(main())
