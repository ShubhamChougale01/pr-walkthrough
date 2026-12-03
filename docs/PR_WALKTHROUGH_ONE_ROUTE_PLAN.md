# pr-walkthrough: one fast route (plan)

Goal: a walkthrough for a manager, team lead or senior developer reviewing a PR. **One route, under 60 seconds spoken, fast to produce.** Replaces the three-audience flow of `PR_WALKTHROUGH_PLAN.md` for the skill's user-facing path. **Status: implemented (v1.0.0).** Kept as design history; `SKILL.md` is the source of truth for current behaviour.

## Decisions (confirmed)
| Topic | Decision |
|---|---|
| Audiences | Remove Reviewer, Stakeholder and Teammate. One review-lead profile. Old ones stay in git history. |
| Length | 60 seconds of audio is a **hard gate** (error, not warning). Target 100-135 words (Phase 0 measured 136 words a minute with Aria). |
| Context | **Diff only by default.** `fetch_context.py` becomes an optional deep mode (parallel, small file cap). "Fit" says it only saw the changed lines. |
| Playback | **Autoplay after approval.** Approval means go. No test-play and no review prompts; fixes are asked for only if the user says something was off. |
| Voice | Default `en-US-AriaNeural`, remembered in `~/.pr-walkthrough/config.json`. The online-voice notice (text goes to Microsoft) is shown once. No voice samples. |
| Topics | All eight stay, each in one short clause. A topic with nothing flagged collapses into one clause ("scanned N lines, nothing flagged in security or performance"). Cited findings and the absolute-phrase ban stay. |

## The route
1. **PR link** (the only question; public or private is detected, not asked).
2. `prepare <PR>`: fetch, scan, and print a short fact sheet (totals, top 3 ranked findings, a draft of the Coverage lines, the scan limits). One command, step timings printed.
3. Claude writes `pr_script.md` (about 120 words), `plan.json` (3-5 beats), `pr_claims.md` (claims plus Coverage).
4. **Approval** (the second and last question): script, the eight cited lines, scan limits, To verify, estimated seconds.
5. `finish`: run the checks, build beats (`--approved`), make audio with the remembered voice, write the package, play. If audio is over 60 s the package is not written; trim and retry.

## Work
| Phase | What | Done when |
|---|---|---|
| 0. Measure | A timer around each step (fetch, scan, checks, audio, package, window start); a baseline run on a private PR | Baseline numbers recorded; speed targets set from them |
| 1. One route | `audiences.md`: single profile (words 100-135, `max_seconds` 60, 3-5 beats, depth brief); `validate_plan.py` and `write_package.py` enforce 60 s and the word range as errors; remove audience arguments from the scripts and `SKILL.md` | Over-length plan or audio is refused; no audience parameter left |
| 2. Fewer steps | `prepare` and `finish` commands; `scan_pr_risks.py --brief` (top 3 ranked, Coverage draft); remembered voice config; autoplay | A run is: link, approve, plays. About two questions instead of eight |
| 3. Context optional | `fetch_context.py` off by default, `--deep` with parallel requests and a cap of about 8 files; "fit" wording when diff-only | Default run makes no extra file requests |
| 4. Tests and docs | Replace three-audience tests with 60 s gate, word range, remembered-voice, brief-scan and prepare/finish tests; update `SKILL.md`, README, flow doc | Full suite passes; safety scan clean |
| 5. Verify live | Re-run the private PR and one public PR; compare timings with the Phase 0 baseline | Spoken under 60 s; faster than baseline; checks pass |

## Phase 0 baseline (measured 2026-11-26, a private PR, 24 files, +1895 -19, old stakeholder flow, Aria online voice)
| Step | Seconds | Note |
|---|---|---|
| fetch (browser source, private) | 13.6 | public API 404 first, then browser profile |
| fetch_context | 19.3 | 24 changed files fetched one by one, imports guessed |
| scan | 0.2 | |
| checks (claims + plan) | 0.3 | |
| build beats + package | 0.2 | |
| audio (4 beats, 165 words) | 12.4 | sequential per beat |
| window start (headless: head check 1.9, launch 0.8, page 5.3, first audio at 8.3) | 8.3 | |
| **Machine time, link to first audio** | **about 54** | plus about 8 questions and approvals |

Measured speech pace with Aria: **136 words a minute** (118 to 169 per beat; file names and numbers are slower), not 157. 60 s therefore holds about 136 words, so the word range is **100-135**, and the audio length stays the hard gate.

### Speed targets
| Step | Baseline | Target |
|---|---|---|
| prepare (fetch + scan, no context) | 33 s | 15 s or less (private), 5 s or less (public) |
| context | 19 s | 0 s by default; `--deep` 8 s or less (parallel, 8 files) |
| finish (checks + audio + package) | 13 s | 10 s or less for 60 s of audio |
| window start | 8 s | hidden: the window opens while the audio is generated |
| approval to playing | about 21 s | 12 s or less |
| questions | about 8 | 2 |

## Out of scope
A deeper mode for more detail, other audiences, a different host than GitHub, and any change to the read-only guarantees (URL allow-list, non-GET abort, no generic click or fill).

## Risks
- **Shallow by design.** Under a minute means only the top findings and a diff-only "fit". Mitigation: scan limits are always spoken or shown, and a deep mode can be added later.
- **60 s gate can loop.** If a script keeps running over, trimming repeats. Mitigation: the fact sheet gives a word budget per topic.
- **Autoplay.** Approval is the only gate before audio and a window; keep the approval screen complete and short.
