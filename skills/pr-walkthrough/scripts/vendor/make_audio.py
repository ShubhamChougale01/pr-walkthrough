#!/usr/bin/env python3
"""Generate one narration audio file per slide from slides.json.

Engines:
  edge    (default) edge-tts: free, natural voices, needs internet. Output .mp3
  pyttsx3 offline fallback using the system voices. Output .wav

Writes audio_manifest.json next to the audio files with, for each slide, the
file name, duration in seconds, sentence-level timings (used for subtitles)
and word-level timings (used to sync animations to the narration).

Only slides whose narration, voice, rate or engine changed are regenerated: each
manifest entry stores a hash of those, and a slide whose audio already exists
(even under another slide number, after a reorder) is reused. `--force`
regenerates everything. (Audio made before hashes existed is adopted if its text and
voice match; its speaking rate was not recorded, so use --force if the rate changed.)
A slide can override the voice with a "voice" field in
slides.json, e.g. {"slide_num": 4, "voice": "en-GB-SoniaNeural", ...}.

Usage:
    python make_audio.py SLIDES.json OUT_DIR [--engine edge|pyttsx3]
                         [--voice en-US-AriaNeural] [--rate +0%] [--slides 1,2] [--force]
    python make_audio.py --list-voices [--locale en-IN]
"""
import argparse
import asyncio
import json
import difflib
import hashlib
import os
import re
import sys
import wave

# Make sibling modules importable even under `python -I` (isolated mode).
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import project  # noqa: E402

TICKS_PER_SECOND = 10_000_000  # edge-tts offsets are in 100-nanosecond units


def _norm(s):
    return re.sub(r"[^\w]", "", s.lower())


def sentences_from_words(text, words):
    """Derive sentence-level timings from word-level timings.

    Word events (punctuation stripped) are aligned to the whitespace tokens of
    the original text, then tokens are grouped into sentences. Unmatched tokens
    are interpolated between matched neighbours.
    """
    if not words:
        return []
    tokens = text.split()
    tok_norm = [_norm(t) for t in tokens]
    ev_norm = [_norm(w["text"]) for w in words]
    matcher = difflib.SequenceMatcher(None, tok_norm, ev_norm, autojunk=False)
    tok_to_ev = {}
    for a, b, size in matcher.get_matching_blocks():
        for k in range(size):
            tok_to_ev[a + k] = b + k

    def event_for(i, prefer_next):
        if i in tok_to_ev:
            return tok_to_ev[i]
        # interpolate: nearest matched token on the preferred side, else the other
        order = range(i + 1, len(tokens)) if prefer_next else range(i - 1, -1, -1)
        for j in order:
            if j in tok_to_ev:
                return tok_to_ev[j]
        other = range(i - 1, -1, -1) if prefer_next else range(i + 1, len(tokens))
        for j in other:
            if j in tok_to_ev:
                return tok_to_ev[j]
        return None

    sentences = re.split(r"(?<=[.!?])\s+", text.strip())
    out, cursor = [], 0
    for s in sentences:
        n = len(s.split())
        if n == 0:
            continue
        first, last = cursor, cursor + n - 1
        cursor += n
        e0, e1 = event_for(first, True), event_for(last, False)
        if e0 is None or e1 is None:
            continue
        e1 = max(e0, e1)
        out.append({"start": words[e0]["start"], "end": words[e1]["end"], "text": s})
    return out


# --------------------------------------------------------------------- edge
async def edge_synthesize(text, voice, rate, out_path):
    """Synthesize to out_path. Returns (duration, sentence_timings, words).

    Word-level timings come from edge-tts WordBoundary events; sentence timings
    (for subtitles) are derived from them.
    """
    import edge_tts

    try:
        comm = edge_tts.Communicate(text, voice, rate=rate, boundary="WordBoundary")
    except TypeError:  # older edge-tts without the boundary argument
        comm = edge_tts.Communicate(text, voice, rate=rate)

    words, sentences, end_ticks = [], [], 0
    with open(out_path, "wb") as f:
        async for chunk in comm.stream():
            kind = chunk.get("type")
            if kind == "audio":
                f.write(chunk["data"])
            elif kind in ("WordBoundary", "SentenceBoundary"):
                start = chunk["offset"]
                dur = chunk["duration"]
                end_ticks = max(end_ticks, start + dur)
                item = {
                    "start": round(start / TICKS_PER_SECOND, 3),
                    "end": round((start + dur) / TICKS_PER_SECOND, 3),
                    "text": chunk.get("text", ""),
                }
                (words if kind == "WordBoundary" else sentences).append(item)
    if words and not sentences:
        sentences = sentences_from_words(text, words)
    if not sentences and not words:
        sentences = []
    return round(end_ticks / TICKS_PER_SECOND, 3), sentences, words


async def edge_list_voices(locale):
    import edge_tts

    voices = await edge_tts.list_voices()
    for v in sorted(voices, key=lambda x: (x["Locale"], x["ShortName"])):
        if locale and v["Locale"].lower() != locale.lower():
            continue
        if not locale and not v["Locale"].lower().startswith("en-"):
            continue
        print("%-28s %-7s %s" % (v["ShortName"], v["Gender"], v["Locale"]))


# ------------------------------------------------------------------ pyttsx3
def pyttsx3_synthesize(text, voice, rate, out_path):
    import pyttsx3

    engine = pyttsx3.init()
    if voice:
        for v in engine.getProperty("voices"):
            if voice.lower() in (v.name or "").lower() or voice == v.id:
                engine.setProperty("voice", v.id)
                break
    engine.save_to_file(text, out_path)
    engine.runAndWait()
    with wave.open(out_path, "rb") as w:
        duration = w.getnframes() / float(w.getframerate())
    return round(duration, 3), []


# ------------------------------------------------------ change detection
def slide_hash(slide, engine, voice, rate):
    """Identity of a slide's audio: what is said, by which voice, how fast."""
    text = " ".join(slide["narration"].split())          # whitespace-only edits don't count
    payload = json.dumps([engine, voice, rate, text], ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def plan_audio(slides, old_manifest, out_dir, engine, default_voice, rate, wanted, force):
    """Decide per slide: keep, reuse an existing file, or generate.

    Returns (plan, stale). plan maps slide_num -> {"action", "hash", "voice", and for
    reuse also "entry" and "src"}; stale lists slides that were not selected with
    --slides but whose audio is out of date. Entries made before hashes existed are
    adopted when their stored sentence text still matches the narration and the
    voice is the same.
    """
    def voice_of(sl):
        return sl.get("voice") or default_voice

    hashes = {sl["slide_num"]: slide_hash(sl, engine, voice_of(sl), rate) for sl in slides}
    old = old_manifest.get("slides", {}) if old_manifest.get("engine") == engine else {}

    def entry_hash(entry):
        if entry.get("hash"):
            return entry["hash"]
        old_voice = entry.get("voice") or old_manifest.get("voice")
        text = _norm("".join(t.get("text", "") for t in entry.get("timings") or []))
        if not text:
            return None
        for sl in slides:
            if _norm(sl["narration"]) == text and voice_of(sl) == old_voice:
                return hashes[sl["slide_num"]]
        return None

    by_hash = {}
    for entry in old.values():
        h = entry_hash(entry)
        src = os.path.join(out_dir, entry.get("file", ""))
        if h and os.path.isfile(src):
            by_hash.setdefault(h, (entry, src))

    plan, stale = {}, []
    for sl in slides:
        n, h = sl["slide_num"], hashes[sl["slide_num"]]
        if not sl["narration"].strip():
            plan[n] = {"action": "skip"}
            continue
        cur = old.get(str(n))
        cur_ok = (cur is not None and entry_hash(cur) == h
                  and os.path.isfile(os.path.join(out_dir, cur.get("file", ""))))
        if wanted and n not in wanted:
            if cur is not None:
                plan[n] = {"action": "keep", "hash": entry_hash(cur) or h, "voice": voice_of(sl)}
                if not cur_ok:
                    stale.append(n)
            continue
        if cur_ok and not force:
            plan[n] = {"action": "keep", "hash": h, "voice": voice_of(sl)}
        elif h in by_hash and not force:
            plan[n] = {"action": "reuse", "hash": h, "voice": voice_of(sl),
                       "entry": by_hash[h][0], "src": by_hash[h][1]}
        else:
            plan[n] = {"action": "generate", "hash": h, "voice": voice_of(sl)}
    return plan, stale


def save_manifest(path, manifest):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)


# --------------------------------------------------------------------- main
def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("slides_json", nargs="?")
    parser.add_argument("out_dir", nargs="?")
    parser.add_argument("--project", help="project folder from project.py init "
                        "(slides: work/slides.json, audio: work/audio)")
    parser.add_argument("--preview", action="store_true",
                        help="with --project: write audio to work/preview/audio")
    parser.add_argument("--engine", choices=["edge", "pyttsx3"], default="edge")
    parser.add_argument("--voice", default=None,
                        help="edge: e.g. en-US-AriaNeural, en-IN-NeerjaNeural; "
                             "pyttsx3: part of a system voice name")
    parser.add_argument("--rate", default="+0%", help="edge speaking rate, e.g. -10%% or +10%%")
    parser.add_argument("--slides", help="comma-separated slide numbers (default: all)")
    parser.add_argument("--force", action="store_true",
                        help="regenerate audio even for unchanged slides")
    parser.add_argument("--parallel", type=int, default=1, metavar="N",
                        help="edge only: synthesize up to N slides at once (default 1, one after another)")
    parser.add_argument("--list-voices", action="store_true")
    parser.add_argument("--locale", help="with --list-voices, e.g. en-IN")
    args = parser.parse_args(project.join_rate_arg(sys.argv[1:]))

    if args.list_voices:
        asyncio.run(edge_list_voices(args.locale))
        return 0
    if args.project:
        p = project.paths(args.project)
        args.slides_json = args.slides_json or p["slides_json"]
        args.out_dir = args.out_dir or (p["preview_audio"] if args.preview else p["audio_dir"])
    if not args.slides_json or not args.out_dir:
        parser.error("give SLIDES_JSON and OUT_DIR, or --project")

    with open(args.slides_json, encoding="utf-8") as f:
        slides = json.load(f)["slides"]
    problem = project.numbering_problem(slides)
    if problem:
        print("ERROR:", problem)
        return 1
    wanted = {int(x) for x in args.slides.split(",") if x.strip()} if args.slides else None

    os.makedirs(args.out_dir, exist_ok=True)
    voice = args.voice or ("en-US-AriaNeural" if args.engine == "edge" else None)
    ext = "mp3" if args.engine == "edge" else "wav"
    manifest_path = os.path.join(args.out_dir, "audio_manifest.json")

    old_manifest = {}
    if os.path.exists(manifest_path):
        try:
            with open(manifest_path, encoding="utf-8") as f:
                old_manifest = json.load(f)
        except (OSError, ValueError):
            old_manifest = {}

    plan, stale = plan_audio(slides, old_manifest, args.out_dir, args.engine, voice,
                             args.rate, wanted, args.force)
    old_entries = old_manifest.get("slides", {}) if old_manifest.get("engine") == args.engine else {}

    # Read reusable files into memory first: a reorder can overwrite a file that
    # another slide still needs (e.g. slides 3 and 5 swapping places).
    reuse_bytes = {}
    for n, step in plan.items():
        if step["action"] == "reuse":
            with open(step["src"], "rb") as f:
                reuse_bytes[n] = f.read()

    manifest = {"engine": args.engine, "voice": voice, "rate": args.rate, "slides": {}}
    for s in slides:                                  # carry over unchanged slides
        n = s["slide_num"]
        step = plan.get(n)
        if step and step["action"] == "keep":
            entry = dict(old_entries[str(n)])
            entry.update(hash=step["hash"], voice=step["voice"])
            manifest["slides"][str(n)] = entry

    pre = {}                                          # slide -> (result, error) when run in parallel
    if args.parallel > 1 and args.engine == "edge":
        from concurrent.futures import ThreadPoolExecutor
        todo = [(s["slide_num"], s["narration"].strip(), plan[s["slide_num"]]) for s in slides
                if plan.get(s["slide_num"]) and plan[s["slide_num"]]["action"] == "generate"]

        def synth(item):
            n, text, step = item
            path = os.path.join(args.out_dir, "slide_%02d.%s" % (n, ext))
            try:
                return n, asyncio.run(edge_synthesize(text, step["voice"], args.rate, path)), None
            except Exception as e:                # reported in order below, like the one-at-a-time path
                return n, None, e
        with ThreadPoolExecutor(max_workers=min(args.parallel, max(1, len(todo)))) as pool:
            for n, res, err in pool.map(synth, todo):
                pre[n] = (res, err)

    counts = {"keep": 0, "reuse": 0, "generate": 0}
    for s in slides:
        n = s["slide_num"]
        step = plan.get(n)
        if step is None:
            continue
        if step["action"] == "skip":
            print("skip slide %d: no narration text" % n)
            continue
        name = "slide_%02d.%s" % (n, ext)
        out_path = os.path.join(args.out_dir, name)
        if step["action"] == "keep":
            counts["keep"] += 1
            print("slide %2d  unchanged" % n)
            continue
        if step["action"] == "reuse":
            with open(out_path, "wb") as f:
                f.write(reuse_bytes[n])
            e = step["entry"]
            manifest["slides"][str(n)] = {
                "file": name, "duration": e["duration"], "timings": e.get("timings", []),
                "words": e.get("words", []), "hash": step["hash"], "voice": step["voice"]}
            counts["reuse"] += 1
            print("slide %2d  reused existing audio (%s)" % (n, e.get("file")))
            save_manifest(manifest_path, manifest)
            continue
        text = s["narration"].strip()
        try:
            if args.engine == "edge" and n in pre:
                if pre[n][1] is not None:
                    raise pre[n][1]
                duration, timings, words = pre[n][0]
            elif args.engine == "edge":
                duration, timings, words = asyncio.run(
                    edge_synthesize(text, step["voice"], args.rate, out_path))
            else:
                duration, timings = pyttsx3_synthesize(text, step["voice"], args.rate, out_path)
                words = []
        except ImportError as e:
            save_manifest(manifest_path, manifest)
            print("ERROR: engine '%s' is not installed (%s). Run check_env.py." % (args.engine, e))
            return 1
        except Exception as e:  # network or service failure
            save_manifest(manifest_path, manifest)    # keep what finished; a re-run resumes
            print("ERROR on slide %d: %s" % (n, e))
            if args.engine == "edge":
                print("Hint: edge-tts needs internet. Retry, or use --engine pyttsx3 (offline).")
            return 1
        manifest["slides"][str(n)] = {
            "file": name, "duration": duration, "timings": timings, "words": words,
            "hash": step["hash"], "voice": step["voice"],
        }
        counts["generate"] += 1
        print("slide %2d  %6.1fs  %s  (%s)" % (n, duration, name, step["voice"]))
        save_manifest(manifest_path, manifest)

    save_manifest(manifest_path, manifest)
    for n in stale:
        print("WARNING: slide %d audio is out of date but was not selected with --slides." % n)
    known = {"slide_%02d.%s" % (s["slide_num"], ext) for s in slides}
    orphans = [f for f in os.listdir(args.out_dir)
               if re.fullmatch(r"slide_\d+\.(mp3|wav)", f) and f not in known]
    if orphans:
        print("Note: %d audio file(s) no longer match any slide and are not used: %s"
              % (len(orphans), ", ".join(sorted(orphans))))
    print("Audio: %d generated, %d reused from existing files, %d unchanged. Manifest: %s"
          % (counts["generate"], counts["reuse"], counts["keep"], manifest_path))
    return 0


if __name__ == "__main__":
    sys.exit(main())
