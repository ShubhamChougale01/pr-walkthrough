# The review-lead profile

One route, one reader: a manager, team lead or senior developer who wants to know what a PR does and where to look, in **under 60 seconds**. The scripts read the JSON blocks below (`pr_common.load_profile()`, `pr_common.load_topics()`); change a number here and the checks follow.

```json profile
{"label": "PR review lead", "min_words": 100, "max_words": 135, "max_seconds": 60, "words_per_minute": 136,
 "min_page_beats": 1, "max_page_beats": 3, "highlights": "broad"}
```

| | |
|---|---|
| Goal after watching | Knows what changed, why, what to check first, and what was not looked at |
| Length | **60 seconds of audio is a hard gate** (`write_package.py` refuses a longer package). 100-135 words; Aria speaks about 136 words a minute, measured on a real PR |
| Beats | 3 to 5: title card, 1 to 3 page beats, summary card |
| Detail | One short clause per topic; file names only where the listener must look; no code identifiers unless needed |
| Highlights | Broad: the description section or a whole file, or a narrow range for the one riskiest spot |

## What every explanation covers

The walkthrough answers eight questions, in this order, **each in one short clause**, and opens with the same line. A topic with nothing flagged collapses into one clause with the others ("I scanned 214 added lines and flagged nothing in security or performance"). `check_pr_claims.py` checks the opening and that every topic is covered.

```json topics
{
  "opening": "I've analyzed PR #{number}. Let me walk you through it.",
  "topics": [
    {"id": "about",    "question": "What is this PR about?",
     "keywords": ["this pr", "pull request", "introduces", "adds", "changes", "fixes", "replaces", "removes", "updates", "moves"],
     "needs_code_ref": false},
    {"id": "why",      "question": "Why was this change needed?",
     "keywords": ["why", "reason", "because", "needed", "motivat", "does not state", "doesn't state", "so that", "in order to"],
     "needs_code_ref": false},
    {"id": "files",    "question": "Which files were changed and why?",
     "keywords": ["file", "files", "module", "component", "folder", "directory"],
     "needs_code_ref": true},
    {"id": "fit",      "question": "How does the new code fit into the existing system?",
     "keywords": ["existing", "fit", "fits", "integrat", "caller", "calls", "plugs", "sits", "wired", "registered", "depends", "connects", "context"],
     "needs_code_ref": true},
    {"id": "break",    "question": "What could break?",
     "keywords": ["break", "breaking", "compatib", "regress", "risk", "removed", "renamed", "migration", "required", "nothing in the changed lines"],
     "needs_code_ref": true},
    {"id": "security", "question": "Any security vulnerabilities or exposed secrets?",
     "keywords": ["secur", "secret", "credential", "vulnerab", "password", "injection", "scanned"],
     "needs_code_ref": true},
    {"id": "perf",     "question": "Any latency, memory, database or scalability concerns?",
     "keywords": ["latency", "memory", "database", "query", "queries", "scal", "performance", "slow", "load", "index"],
     "needs_code_ref": true},
    {"id": "tests",    "question": "What has been tested, and what is missing?",
     "keywords": ["test", "tests", "tested", "coverage", "untested", "no test"],
     "needs_code_ref": true}
  ],
  "absolute_phrases": [
    "no vulnerabilit", "no security issue", "no security problem", "no security risk", "is secure", "is safe",
    "safe to merge", "nothing can break", "nothing could break", "nothing will break", "no risk",
    "no performance issue", "no performance concern", "no performance problem", "no latency concern",
    "fully tested", "well tested", "completely tested", "no secrets in", "free of vulnerab", "free of bugs"
  ]
}
```

- **Word budget (about 125 words):** opening and size 25, why 15, files 15, fit 10, break 10, security 15, perf 10, tests 10, where to look first 15. Over 135 words the plan is refused; trim the longest clause first.
- Topics are required coverage, not one beat each: put several in one beat.
- **Opening (first beat, spoken):** the opening line above, then one sentence saying what the PR does and its size (the file count comes from the PR data).
- **Fit** says what the walkthrough saw. Without `--deep` it saw only the changed lines, so say so: "from the changed lines only".
- **Findings are cited, never absolute.** `fit`, `break`, `security`, `perf` and `tests` are judgments, so each is backed by a claim with a file and line and says what was checked and what was not. The words in `absolute_phrases` are rejected by the checker. A search that finds nothing is "found nothing in X", never "there is nothing".
- The "why" comes only from the PR itself (description, commit messages, a linked issue, code comments). If the PR does not state why, say "the PR does not state why" and list it under To verify. Numbers for files, additions, deletions and commits come from `pr_data.json` totals only.
- Spoken style follows `script-style.md` (in this folder) (link, never copy).
- Both cards (title and summary) are beats in the plan and have `##` sections in the script like any other beat.
