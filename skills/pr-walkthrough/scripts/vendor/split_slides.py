#!/usr/bin/env python3
"""Split a markdown file into per-slide JSON for the video pipeline.

Conventions:
  - The first '# ' heading is the document title (not a slide).
  - Every '## ' heading starts a slide; its body becomes the narration text.
    Other '# ' headings are topic names attached to the slides below them.
  - If the file nests '### ' under '## ', then '### ' headings are the slides
    and the higher headings are topics.

Markdown is converted to plain speakable text: emphasis markers, backticks and
link syntax are removed, bullets become sentences, and tables are skipped with
a warning (tables narrate badly).

Usage:
    python split_slides.py INPUT.md OUTPUT.json
    python split_slides.py INPUT.md --project PROJECT_DIR     # -> PROJECT_DIR/work/slides.json
"""
import argparse
import json
import os
import re
import sys

# Make sibling modules importable even under `python -I` (isolated mode).
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import project  # noqa: E402

WORDS_PER_MINUTE = 150


def clean_inline(text):
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)          # images
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)      # links -> text
    text = re.sub(r"`([^`]*)`", r"\1", text)                  # inline code
    text = re.sub(r"(\*\*|__)(.*?)\1", r"\2", text)           # bold
    text = re.sub(r"(\*|_)(.*?)\1", r"\2", text)              # italic
    text = re.sub(r"\s+", " ", text).strip()
    return text


def body_to_narration(lines, warnings, slide_title):
    parts = []
    skipped_table = False
    in_code = False
    for raw in lines:
        line = raw.rstrip()
        if line.strip().startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            continue
        if not line.strip():
            parts.append("")
            continue
        if line.strip().startswith("|"):
            skipped_table = True
            continue
        if re.match(r"^\s*-{3,}\s*$", line):
            continue
        line = re.sub(r"^\s*([-*+]|\d+[.)])\s+", "", line)    # bullets / numbers
        line = re.sub(r"^>\s?", "", line)                      # blockquotes
        text = clean_inline(line)
        if text:
            parts.append(text)
    if skipped_table:
        warnings.append("Slide '%s': a table was skipped; rewrite it as prose." % slide_title)

    paragraphs, current = [], []
    for p in parts:
        if p == "":
            if current:
                paragraphs.append(" ".join(current))
                current = []
        else:
            current.append(p)
    if current:
        paragraphs.append(" ".join(current))
    return paragraphs


def split(markdown):
    lines = markdown.splitlines()
    # Slides are '##' headings, unless '###' is nested under '##' (then '###'
    # are slides and '##'/'#' headings are topics).
    level = 3 if re.search(r"^###\s+", markdown, re.M) else 2
    doc_title = None
    topic = None
    slides = []
    current = None
    warnings = []

    for line in lines:
        m = re.match(r"^(#{1,6})\s+(.*)$", line)
        if m and len(m.group(1)) == level:
            current = {"title": clean_inline(m.group(2)), "topic": topic, "lines": []}
            slides.append(current)
            continue
        if m and len(m.group(1)) < level:
            heading = clean_inline(m.group(2))
            if doc_title is None and len(m.group(1)) == 1:
                doc_title = heading
            else:
                topic = heading
            current = None
            continue
        if current is not None:
            current["lines"].append(line)

    result = []
    for i, s in enumerate(slides, 1):
        paragraphs = body_to_narration(s["lines"], warnings, s["title"])
        narration = " ".join(paragraphs)
        words = len(narration.split())
        if words == 0:
            warnings.append("Slide '%s' has no narration text." % s["title"])
        result.append({
            "slide_num": i,
            "title": s["title"],
            "topic": s["topic"],
            "narration": narration,
            "paragraphs": paragraphs,
            "word_count": words,
            "est_seconds": round(words / WORDS_PER_MINUTE * 60),
            "visual_note": "",
        })

    if not result:
        warnings.append("No slide headings found ('##', or '###' if nested), so no slides were created.")

    total_words = sum(s["word_count"] for s in result)
    return {
        "title": doc_title,
        "slide_count": len(result),
        "total_words": total_words,
        "est_total_seconds": round(total_words / WORDS_PER_MINUTE * 60),
        "slides": result,
        "warnings": warnings,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("input")
    parser.add_argument("output", nargs="?",
                        help="slides.json path (default: PROJECT/work/slides.json)")
    parser.add_argument("--project", help="project folder from project.py init")
    args = parser.parse_args()
    if not args.output:
        if not args.project:
            parser.error("give OUTPUT.json or --project")
        args.output = project.paths(args.project)["slides_json"]
    os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)

    with open(args.input, encoding="utf-8") as f:
        data = split(f.read())
    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)

    mins, secs = divmod(data["est_total_seconds"], 60)
    print("Slides: %d | words: %d | est. length: %dm %02ds"
          % (data["slide_count"], data["total_words"], mins, secs))
    for w in data["warnings"]:
        print("WARNING:", w)
    print("Wrote", args.output)
    return 0 if data["slide_count"] else 1


if __name__ == "__main__":
    sys.exit(main())
