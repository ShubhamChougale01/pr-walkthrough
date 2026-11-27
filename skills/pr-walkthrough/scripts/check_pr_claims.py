#!/usr/bin/env python3
"""Check a PR walkthrough script against its claims file and the PR data.

Exit 1 (with ERROR lines) when:
  - a claim ref names a file not in the PR, a line range outside the file's hunks,
    or a commit not in the PR;
  - a claim has no ref, or an id is used twice;
  - a number of files, additions, deletions or commits in the script does not
    match the totals in pr_data.json;
  - a sentence that gives a reason has no matching claim, or its claim has no
    reason source (description, commit message, linked issue, code comment);
  - a quoted phrase in the script is not in the PR text.

Usage:
    python check_pr_claims.py pr_script.md pr_claims.md pr_data.json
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
import split_slides  # noqa: E402  (reused from md-to-video: markdown -> speakable text)

MATCH = 0.6   # share of a script sentence's content words that a claim must contain

# ------------------------------------------------------------ numbers in words

_UNITS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen".split())}
_TENS = {w: 10 * (i + 2) for i, w in enumerate(
    "twenty thirty forty fifty sixty seventy eighty ninety".split())}
_NUMWORDS = list(_UNITS) + list(_TENS) + ["hundred", "thousand"]
_WORDALT = "|".join(sorted(_NUMWORDS, key=len, reverse=True))
NUM = r"(?:\d[\d,]*|(?:%s)(?:[ -](?:%s|and))*)" % (_WORDALT, _WORDALT)


def to_int(token):
    token = token.strip().lower()
    if re.fullmatch(r"\d[\d,]*", token):
        return int(token.replace(",", ""))
    total = cur = 0
    for w in re.split(r"[ -]+", token):
        if w in _UNITS:
            cur += _UNITS[w]
        elif w in _TENS:
            cur += _TENS[w]
        elif w == "hundred":
            cur = max(cur, 1) * 100
        elif w == "thousand":
            total += max(cur, 1) * 1000
            cur = 0
    return total + cur


_I = re.I
COUNT_PATTERNS = {
    "files": [re.compile(r"\b(%s)\s+(?:(?:changed|modified|different|new|updated|touched)\s+)?files?\b" % NUM, _I)],
    "commits": [re.compile(r"\b(%s)\s+commits?\b" % NUM, _I)],
    "additions": [
        re.compile(r"\b(%s)\s+(?:lines?\s+)?(?:added|additions?|insertions?)\b" % NUM, _I),
        re.compile(r"\badded\s+(%s)\s+lines?\b" % NUM, _I)],
    "deletions": [
        re.compile(r"\b(%s)\s+(?:lines?\s+)?(?:removed|deleted|deletions?)\b" % NUM, _I),
        re.compile(r"\b(?:removed|deleted)\s+(%s)\s+lines?\b" % NUM, _I)],
}

WHY = re.compile(
    r"\b(because|so that|in order to|the reason|reason for|reasons?|why|motivat\w*|to fix|to avoid|"
    r"to prevent|to make sure|due to|that way|which lets|this lets|so it|so they|so we|so this|so the)\b", _I)

STOP = set("that this with from have been were will would their there which when what into also "
           "more than then them they your about over such only some each other these those while "
           "does done make made like just very".split())


def stems(text):
    words = re.findall(r"[a-z0-9]+", text.lower())
    return {w[:5] for w in words if len(w) >= 4 and w not in STOP}


def overlap(sentence, claim):
    s = stems(sentence)
    if not s:
        return 0.0
    return len(s & stems(claim)) / len(s)


def sentences(text):
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]


# ----------------------------------------------------------------- claims file

CLAIM_LINE = re.compile(r"^\s*-\s*\[([CW]\d+)\]\s*(.+?)\s*$")
WHY_SOURCES = ("description", "commit-message", "issue", "comment")


def parse_claims(text):
    claims, to_verify, section, errors, has_tv = [], [], None, [], False
    for n, line in enumerate(text.splitlines(), 1):
        h = re.match(r"^#{1,6}\s+(.*)$", line)
        if h:
            section = h.group(1).strip().lower()
            has_tv = has_tv or section == "to verify"
            continue
        if section == "to verify":
            if CLAIM_LINE.match(line):
                errors.append("line %d: a claim sits under '## To verify'; claims go above it." % n)
                continue
            m = re.match(r"^\s*[-*]\s+(.*\S)", line)
            if m:
                to_verify.append(m.group(1))
            continue
        m = CLAIM_LINE.match(line)
        if not m:
            continue
        parts = [p.strip() for p in m.group(2).split(" | ")]
        claim = {"id": m.group(1), "text": parts[0], "refs": [], "commit": None, "line": n}
        for p in parts[1:]:
            k, _, v = p.partition(":")
            k, v = k.strip().lower(), v.strip()
            if k == "ref":
                claim["refs"] += [r.strip() for r in v.split(",") if r.strip()]
            elif k == "commit":
                claim["commit"] = v
            else:
                errors.append("%s: unknown field %r (use 'ref:' or 'commit:')." % (claim["id"], k))
        claims.append(claim)
    return claims, to_verify, has_tv, errors


def _range(spec):
    m = re.fullmatch(r"(\d+)(?:-(\d+))?", spec)
    if not m:
        return None
    a = int(m.group(1))
    b = int(m.group(2)) if m.group(2) else a
    return (a, b) if a <= b else None


def _in_hunks(f, a, b):
    for h in f.get("hunks", []):
        if h["new_start"] <= a and b <= h["new_start"] + max(h["new_lines"], 1) - 1:
            return True
        if h["old_start"] <= a and b <= h["old_start"] + max(h["old_lines"], 1) - 1:
            return True
    return False


def _hunk_text(f):
    return ", ".join("%d-%d" % (h["new_start"], h["new_start"] + max(h["new_lines"], 1) - 1)
                     for h in f.get("hunks", [])) or "none"


def check_ref(cid, ref, claim, data, errors, warnings):
    """Validate one ref. Returns the ref kind: description|commit-message|issue|comment|code."""
    files = {}
    for f in data.get("files", []):
        files[f["path"]] = f
        if f.get("old_path"):
            files.setdefault(f["old_path"], f)

    def check_path(spec):
        path, _, rng = spec.rpartition(":") if re.search(r":\d+(-\d+)?$", spec) else (spec, "", "")
        f = files.get(path)
        if f is None:
            errors.append("%s: ref '%s' names a file that is not in the PR." % (cid, path))
            return
        if rng:
            r = _range(rng)
            if r is None:
                errors.append("%s: ref '%s' has a bad line range." % (cid, spec))
            elif not f.get("hunks"):
                warnings.append("%s: no hunk data for %s, cannot check lines %s." % (cid, path, rng))
            elif not _in_hunks(f, *r):
                errors.append("%s: lines %s of %s are outside the changed hunks (new-side hunks: %s)."
                              % (cid, rng, path, _hunk_text(f)))

    low = ref.lower()
    if low == "description":
        if not (data.get("body") or "").strip():
            errors.append("%s: ref 'description' but the PR has no description." % cid)
        return "description"
    if low == "commit-message":
        if not claim["commit"]:
            errors.append("%s: ref 'commit-message' needs '| commit: <sha>'." % cid)
        return "commit-message"
    if low.startswith("issue:"):
        num = ref.split(":", 1)[1].strip()
        hay = (data.get("body") or "") + "\n" + "\n".join(c.get("message", "") for c in data.get("commits", []))
        if not re.fullmatch(r"#\d+", num) or not re.search(re.escape(num) + r"\b", hay):
            errors.append("%s: ref '%s' is not mentioned in the description or commit messages." % (cid, ref))
        return "issue"
    if low.startswith("comment:"):
        check_path(ref.split(":", 1)[1].strip())
        return "comment"
    check_path(ref)
    return "code"


def check_commit(cid, sha, data, errors):
    if len(sha) < 7 or not any(c["sha"].startswith(sha.lower()) for c in data.get("commits", [])):
        errors.append("%s: commit '%s' is not a commit in this PR (need at least 7 characters)." % (cid, sha))


# ------------------------------------------------------------------ the checks

def narration_text(script_text):
    parsed = split_slides.split(script_text)
    return " ".join(s["narration"] for s in parsed["slides"]), parsed["warnings"]


def norm(text):
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", text.lower())).strip()


COVERAGE_LINE = re.compile(r"^\s*-\s*topic:\s*([A-Za-z]+)\b\s*(.*)$")


def parse_coverage(text):
    """The '## Coverage' section: {topic: {"checked", "not_checked", "found": [ids] | "none", "line"}}.
    Lines look like: - topic: security | checked: <what was scanned> | found: none  (or found: C3, C4)."""
    cov, errors, section = {}, [], None
    for n, line in enumerate(text.splitlines(), 1):
        h = re.match(r"^#{1,6}\s+(.*)$", line)
        if h:
            section = h.group(1).strip().lower()
            continue
        if section != "coverage":
            continue
        m = COVERAGE_LINE.match(line)
        if not m:
            continue
        tid = m.group(1).lower()
        entry = {"checked": "", "not_checked": "", "found": None, "line": n}
        for part in [p.strip() for p in m.group(2).split("|") if p.strip()]:
            k, _, v = part.partition(":")
            k, v = k.strip().lower().replace(" ", "_").replace("-", "_"), v.strip()
            if k == "checked":
                entry["checked"] = v
            elif k == "not_checked":
                entry["not_checked"] = v
            elif k == "found":
                entry["found"] = "none" if v.lower() in ("none", "nothing", "") else [x.strip() for x in re.split(r"[,\s]+", v) if x.strip()]
            else:
                errors.append("line %d: unknown coverage field %r (use checked:, not-checked: or found:)." % (n, k))
        if tid in cov:
            errors.append("line %d: topic %r is listed twice under '## Coverage'." % (n, tid))
        cov[tid] = entry
    return cov, errors


def check_coverage(script_text, claims_text, claims, to_verify, data, narration, risks=None):
    """The AI-reviewer rules: the opening line, all eight topics, cited findings, no absolute claims,
    no secret read aloud. Returns (errors, warnings)."""
    errors, warnings = [], []
    spec = pc.load_topics()
    topics = {t["id"]: t for t in spec["topics"]}
    low = narration.lower()

    # 1. the opening line
    slides = split_slides.split(script_text)["slides"]
    first = slides[0]["narration"] if slides else ""
    want = r"I(?:'|’)ve analy[sz]ed (?:PR|pull request) #?%d\b" % data["number"]
    if not re.search(want, first[:200]):
        errors.append("The first beat must open with \"%s\" (the PR number comes from the PR data)." %
                      pc.opening_line(data["number"]))
    elif "walk you through" not in first[:300].lower():
        errors.append("The opening must continue \"Let me walk you through it.\"")

    # 2. the coverage section lists every topic once
    cov, cerrs = parse_coverage(claims_text)
    errors += cerrs
    if not cov:
        errors.append("The claims file has no '## Coverage' section. List every topic: %s." % ", ".join(topics))
    claim_by_id = {c["id"]: c for c in claims}
    tv_text = " ".join(to_verify).lower()
    for tid, t in topics.items():
        e = cov.get(tid)
        if cov and e is None:
            errors.append("Coverage is missing the topic '%s' (%s)." % (tid, t["question"]))
            continue
        if e is None:
            continue
        if not e["checked"] and not e["not_checked"]:
            errors.append("Coverage '%s': say what was checked ('checked: ...') or why it was not ('not-checked: ...')." % tid)
        elif len(e["checked"] or e["not_checked"]) < 8:
            errors.append("Coverage '%s': the 'checked:' text is too short to say what was looked at." % tid)
        if e["found"] is None:
            errors.append("Coverage '%s': add 'found: none' or 'found: <claim ids>'." % tid)
            continue
        if e["not_checked"]:
            warnings.append("Coverage '%s' was not checked: %s" % (tid, e["not_checked"]))
        if e["found"] != "none":
            for cid in e["found"]:
                c = claim_by_id.get(cid)
                if c is None:
                    errors.append("Coverage '%s' names %s, which is not a claim in the file." % (tid, cid))
                elif t["needs_code_ref"] and "code" not in c.get("kinds", []) and "comment" not in c.get("kinds", []):
                    errors.append("Coverage '%s': %s is a finding, so it needs a file and line ref, not only the description." % (tid, cid))
        elif tid == "why" and "why" not in tv_text and not e["not_checked"]:
            errors.append("Coverage 'why' says none was found: list \"the PR does not state why\" under '## To verify'.")
        # 3. the script must actually talk about the topic
        if not any(k in low for k in t["keywords"]):
            errors.append("The script never covers '%s' (%s). Say what was found, or what was checked and found nothing." %
                          (tid, t["question"]))

    # 4. no absolute claims
    for phrase in spec["absolute_phrases"]:
        if phrase in low:
            errors.append("The script says \"%s...\": an absolute claim. Say what was checked, for example "
                          "\"I scanned the added lines for secrets and found none\"." % phrase)

    # 5. never read a secret aloud, and every serious scanner finding must be dealt with
    import scan_pr_risks
    for raw in scan_pr_risks.secret_values(data):
        if raw in narration or raw in script_text or raw in claims_text:      # narration drops markdown such as _x_
            errors.append("The script or claims file contains a secret value from the PR (starts '%s'). "
                          "Never quote it; say that a secret-looking value was found at file:line." % raw[:4])
    if risks:
        sec_claims = []
        if cov.get("security") and cov["security"]["found"] not in (None, "none"):
            sec_claims = [claim_by_id[i] for i in cov["security"]["found"] if i in claim_by_id]
        for f in risks.get("findings", []):
            if f["severity"] != "high":
                continue
            covered = any(any(r.split(":")[0] == f["file"] for r in c["refs"]) for c in sec_claims) or f["file"].lower() in tv_text
            if not covered:
                errors.append("The scan found a high-severity candidate (%s at %s:%s) that the script does not "
                              "address. Confirm it and cite it under topic 'security', or list it under '## To verify'." %
                              (f["rule"], f["file"], f["line"] or "-"))
    return errors, warnings


def run_checks(script_text, claims_text, data, coverage=False, risks=None):
    errors, warnings = [], []
    narration, split_warnings = narration_text(script_text)
    warnings += split_warnings
    if not narration.strip():
        errors.append("The script has no narration text (need '##' sections with text).")

    # claims
    claims, to_verify, has_tv, cerrs = parse_claims(claims_text)
    errors += cerrs
    if not claims:
        errors.append("The claims file has no claim lines ('- [C1] text | ref: ...').")
    if not has_tv:
        warnings.append("The claims file has no '## To verify' section (add it, even if empty).")
    seen = set()
    for c in claims:
        if c["id"] in seen:
            errors.append("%s: claim id used twice." % c["id"])
        seen.add(c["id"])
        if not c["refs"]:
            errors.append("%s: claim has no ref." % c["id"])
        kinds = [check_ref(c["id"], r, c, data, errors, warnings) for r in c["refs"]]
        c["kinds"] = kinds
        if c["commit"]:
            check_commit(c["id"], c["commit"], data, errors)
        if c["id"].startswith("W") and c["refs"] and not any(k in WHY_SOURCES for k in kinds):
            errors.append("%s: a reason must come from the description, a commit message, a linked "
                          "issue or a code comment, not from code alone." % c["id"])

    # numbers
    totals = data.get("totals") or pc.compute_totals(data)
    for key, pats in COUNT_PATTERNS.items():
        for pat in pats:
            for m in pat.finditer(narration):
                said = to_int(m.group(1))
                if said != totals[key]:
                    errors.append("The script says %d %s ('%s') but the PR has %d."
                                  % (said, key, m.group(0).strip(), totals[key]))

    # reasons need a claim with a reason source
    for sent in sentences(narration):
        if not WHY.search(sent):
            continue
        matched = [c for c in claims if overlap(sent, c["text"]) >= MATCH]
        if not matched:
            errors.append("This sentence gives a reason but matches no claim: \"%s\" (add a [W] claim "
                          "with a ref, or remove the reason; if the PR does not say why, list it under "
                          "To verify and do not narrate it)." % sent[:110])
        elif not any(k in WHY_SOURCES for c in matched for k in c.get("kinds", [])):
            errors.append("This sentence gives a reason, but its claim has no reason source "
                          "(description, commit message, issue, code comment): \"%s\"" % sent[:110])

    # quoted phrases
    haystack = norm(pc.pr_text(data))
    for m in re.finditer(r"[\"“]([^\"”]{3,200})[\"”]", narration):
        phrase = norm(m.group(1))
        if phrase and phrase not in haystack:
            errors.append("The quoted phrase \"%s\" is not in the PR text." % m.group(1)[:80])

    if coverage:
        cerr, cwarn = check_coverage(script_text, claims_text, claims, to_verify, data, narration, risks)
        errors += cerr
        warnings += cwarn
    return errors, warnings


def main():
    pc.console_safe()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("script")
    ap.add_argument("claims")
    ap.add_argument("pr_data")
    ap.add_argument("--risks", help="pr_risks.json from scan_pr_risks.py: high-severity candidates must be addressed")
    ap.add_argument("--no-coverage", action="store_true",
                    help="skip the opening-line, eight-topic and absolute-claim checks (the default is to run them)")
    args = ap.parse_args()
    with open(args.script, encoding="utf-8") as f:
        script = f.read()
    with open(args.claims, encoding="utf-8") as f:
        claims = f.read()
    risks = None
    if args.risks:
        with open(args.risks, encoding="utf-8") as f:
            risks = json.load(f)
    errors, warnings = run_checks(script, claims, pc.load_pr_data(args.pr_data),
                                  coverage=not args.no_coverage, risks=risks)
    for w in warnings:
        print("WARNING:", w)
    for e in errors:
        print("ERROR:", e)
    if errors:
        print("FAILED: %d error(s)." % len(errors))
        return 1
    print("OK: claims, numbers, reasons and quotes check out.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
