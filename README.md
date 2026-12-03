# 🧭 pr-walkthrough

> **A Claude Code plugin that explains a GitHub pull request live in your browser — a narrator voice, captions, a moving cursor and highlights on every change. Read-only, free, local tools.**

[![Claude Code](https://img.shields.io/badge/Claude%20Code-Plugin-blue?style=flat-square)](https://claude.com/claude-code)
[![Python](https://img.shields.io/badge/Python-3.10%2B-blue?style=flat-square)](https://www.python.org/)
[![Playwright](https://img.shields.io/badge/Browser-Playwright-green?style=flat-square)](https://playwright.dev/python/)
[![Read-only](https://img.shields.io/badge/GitHub-Read--only-purple?style=flat-square)](#-read-only-by-design)
[![Tests](https://img.shields.io/badge/Tests-272%20passing-brightgreen?style=flat-square)](tests)
[![License](https://img.shields.io/badge/License-MIT-yellow?style=flat-square)](LICENSE)
[![Version](https://img.shields.io/badge/Version-1.0.0-orange?style=flat-square)](https://github.com/ShubhamChougale01/pr-walkthrough)

```
PR link  ->  fetch + scan  ->  fact sheet  ->  your approval  ->  audio  ->  live narrated walkthrough in the browser
```

---

## What Is pr-walkthrough?

Reviewing a pull request someone else wrote means reading the description, opening every file and piecing together why it changed and what could break.

**pr-walkthrough** does that reading for you and then **shows** you the PR: a Playwright browser window opens on the PR, a narrator explains it, captions appear at the bottom, and a visible cursor moves to each change while a box highlights it. No video file is made. Each run is saved as a replay package that plays again without regenerating anything.

```
> Walk me through https://github.com/owner/repo/pull/123
```

---

## Why Use It?

| Problem | What pr-walkthrough Does |
|---------|--------------------------|
| Long PRs take ages to understand | A walkthrough under a minute, on the PR page itself |
| Reviews miss the "why" | The "why" comes only from the PR's own text; if it's missing, it is listed under "To verify", not guessed |
| Risky changes slip through | Scans the changed lines for candidate risks in security, performance and breakage, cited by file and line |
| Overconfident summaries | The scripts reject absolute claims such as "no vulnerabilities" |
| Tools that can change your repo | Read-only, enforced in code: only GET requests, no clicking, typing or filling |
| Re-explaining the same PR | Every run is saved as a replay package |

---

## Features

- **One route, under a minute** — for a manager, team lead or senior developer. No audience or length questions: give the PR link, approve once, and it plays. Narration is 100-135 words, and **60 seconds of audio is a hard limit** (a longer package is refused with the number of words to cut).
- **Eight questions, in order** — it opens with "I've analyzed PR #N. Let me walk you through it." and covers, each in one short clause: what the PR is about, why it was needed, which files changed and why, how the new code fits the existing system, what could break, security and exposed secrets, latency/memory/database/scalability, and what is tested and what is missing.
- **Diff-first analysis** — by default it reads **the diff only** (and says "from the changed lines only" about fit). `prepare.py --deep` also reads up to 8 changed files in full, in parallel.
- **Risk scan** — `scan_pr_risks.py` flags candidate risks in the changed lines; a secret value is never spoken or written.
- **Approval first** — you approve the script and plan once, before any audio is made or the browser opens. On approval it plays.
- **Private repositories** — a one-time manual sign-in with `login.py` in a saved browser profile (`~/.pr-walkthrough/profile`, outside the repo). The skill never sees your password.
- **Replay** — `play_walkthrough.py output/pr-<owner>-<repo>-<N>` plays the latest package; if the PR's head commit has changed since, you get a warning.
- **Standalone** — the narration scripts come from [md-to-video](https://github.com/ShubhamChougale01/md-to-video) and are bundled in `scripts/vendor/`, so nothing else needs installing.

---

## ⚡ Quick Setup (2 Steps)

### Step 1 — Install the plugin

From inside Claude Code:

```
/plugin install pr-walkthrough --marketplace ShubhamChougale01/pr-walkthrough
```

Or try it from a local clone:

```bash
git clone https://github.com/ShubhamChougale01/pr-walkthrough.git
claude --plugin-dir pr-walkthrough
```

### Step 2 — Install the Python packages and Chromium into a virtual environment

```bash
python -m venv .venv

# Windows
.venv\Scripts\python -m pip install -r skills\pr-walkthrough\requirements.txt
.venv\Scripts\python -m playwright install chromium

# Mac / Linux
.venv/bin/python -m pip install -r skills/pr-walkthrough/requirements.txt
.venv/bin/python -m playwright install chromium
```

That's it. `python skills/pr-walkthrough/scripts/check_env_pr.py` checks everything and never installs; the skill runs it for you and asks before installing anything.

> **Tip:** Chromium is about 150 MB. GitHub is the only supported host.

---

## Usage

Open Claude Code in any folder and ask:

```
> Walk me through https://github.com/owner/repo/pull/123
```

Behind the scenes it runs two commands:

| Command | What it does |
|---|---|
| `prepare.py <PR link>` | fetches the PR, scans it and prints a short fact sheet: top 3 findings, a coverage draft, the scan limits, seconds per step |
| `finish.py <draft> --check` | runs the checks before the approval screen |
| `finish.py <draft> --approved` | after you approve: checks, makes the audio (several beats at once), writes the package and starts the player |

### Player Controls

| Key | Action |
|---|---|
| `Space` | pause / resume |
| `Right` / `n` | next beat |
| `Left` / `p` | previous beat |
| `r` | restart |
| `c` | captions on / off |
| `q` / `Esc` | quit |

A small toolbar in the window does the same.

### Private Repositories

```bash
python skills/pr-walkthrough/scripts/login.py               # one-time manual sign-in
python skills/pr-walkthrough/scripts/login.py --logout --yes # delete the saved profile
```

The saved profile holds a signed-in session like a password: keep it out of any repo. Use the offline voice (`finish.py --engine pyttsx3`, remembered) for private repositories.

---

## 🔒 Read-only by Design

- Only GitHub PR URLs are allowed (`github.com/<owner>/<repo>/pull/<N>`, `/files`, `/commits`); anything else stops the run.
- Every non-GET/HEAD request is aborted.
- The player has no generic click, type or fill.
- `python skills/pr-walkthrough/scripts/safety.py` scans the player for forbidden calls.

---

## How It Works

```
prepare.py ──> fetch_pr.py ──> scan_pr_risks.py ──> fact sheet ──> you approve
                                                                       │
play_walkthrough.py <── write_package.py <── make_audio.py <── build_beats.py
        │
        └── live browser: narration + captions + cursor + highlights
```

The full flow is in [`docs/pr-walkthrough-flow.md`](docs/pr-walkthrough-flow.md); Claude follows `skills/pr-walkthrough/SKILL.md`. Output goes to `output/pr-<owner>-<repo>-<N>/walkthrough/vN/` (git-ignored; it holds PR content, so don't share or commit it).

---

## Project Structure

```
pr-walkthrough/
├── .claude-plugin/            plugin.json, marketplace.json
├── skills/pr-walkthrough/
│   ├── SKILL.md               the workflow Claude follows
│   ├── requirements.txt       playwright, edge-tts, pyttsx3
│   ├── references/            analysis, plan schema, review lead, script style, selectors, login and replay
│   └── scripts/
│       ├── prepare.py         step 1: fetch, scan, fact sheet
│       ├── finish.py          step 2: check, audio, package, play
│       ├── fetch_pr.py        PR data via the public API, gh CLI or saved login
│       ├── scan_pr_risks.py   candidate risks in the changed lines
│       ├── play_walkthrough.py the live player (+ pw_overlay.js / .css)
│       ├── safety.py          URL allow-list and forbidden-call scan
│       ├── login.py           one-time sign-in for private repos
│       ├── check_env_pr.py    reports what's missing; never installs
│       ├── ...                validation, timing and packaging helpers
│       └── vendor/            narration scripts bundled from md-to-video
├── tests/                     unit tests, a mock PR site, fixtures/pr/
├── docs/                      flow and design plans
├── README.md
├── LICENSE
└── .gitignore
```

---

## Requirements

| Need | Why | Install |
|---|---|---|
| Python 3.10+ | runs the scripts | [python.org](https://www.python.org/) |
| `playwright` + Chromium | the live browser walkthrough | `pip install playwright` then `python -m playwright install chromium` |
| `edge-tts` | natural voice (needs internet) | `pip install edge-tts` |
| `pyttsx3` *(optional)* | offline voice, recommended for private repos | `pip install pyttsx3` |
| `gh` CLI *(optional)* | another fetch path for private repos | Windows: `winget install GitHub.cli` · macOS: `brew install gh` |

---

## Tests

```bash
python -m pytest tests -q
```

272 tests run offline against a mock PR site and fixtures; tests that need a real browser are skipped when Chromium is missing.

---

## Team Usage Guidelines

- **Company or private code:** use the offline voice (`finish.py --engine pyttsx3`, remembered). The default online voice sends the narration text to Microsoft's speech service.
- **Private repositories:** sign in once with `login.py`. The saved profile (`~/.pr-walkthrough/profile`) is like a password: never copy, commit or share it, and run `login.py --logout --yes` when you are done.
- **Never commit or share `output/`:** it holds PR content, including private repos.
- **Read-only:** do not change the player to click, type or send requests. Run `safety.py` and the tests before any change.
- **Platforms:** developed on Windows 11; CI runs the unit tests on Windows, macOS and Linux (Python 3.10 and 3.13). The live browser player itself is only manually tested on Windows.
- **Versions:** dependencies are pinned to compatible ranges in `skills/pr-walkthrough/requirements.txt`.

---

## FAQ

**Does it change anything on GitHub?**
No. Only GET/HEAD requests are allowed, the player can't click, type or fill, and `safety.py` checks this.

**Where does my PR content go?**
It is analysed locally and never sent to web search. The default voice (`en-US-AriaNeural`, edge-tts) sends the narration text to Microsoft; you're told once, and the voice is remembered in `~/.pr-walkthrough/config.json`. Use `--engine pyttsx3` to keep everything offline.

**Does it support GitLab or Bitbucket?**
Not yet — GitHub only.

**Do I need md-to-video installed?**
No. The scripts it needs are bundled in `scripts/vendor/`.

**Can I watch a walkthrough again?**
Yes. `play_walkthrough.py output/pr-<owner>-<repo>-<N>` replays the latest package without regenerating anything.

---

## Contributing

Open an issue or PR. Keep the read-only guarantees intact: run `safety.py` and the tests before opening a PR.

---

## License

MIT — see [LICENSE](LICENSE).

---

<p align="center">Built for reviewers who'd rather be shown a PR than read it line by line.</p>
