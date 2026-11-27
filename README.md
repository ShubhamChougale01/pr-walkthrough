# pr-walkthrough

A Claude Code plugin that explains a GitHub pull request **live** in a Playwright browser window: a narrator voice plays, captions show at the bottom, a visible cursor moves to each change and a box highlights it. No video file is made. Each run is saved as a replay package that plays again without regenerating anything.

> Walk me through https://github.com/owner/repo/pull/123

## Install

From inside Claude Code, install straight from GitHub:

```
/plugin install pr-walkthrough --marketplace ShubhamChougale01/pr-walkthrough
```

To try it from a local folder instead, start Claude Code with:

```
claude --plugin-dir <path to this folder>
```

### Setup
Install into a virtual environment, not the system Python:

```
python -m venv .venv
.venv\Scripts\python -m pip install -r skills\pr-walkthrough\requirements.txt     # Windows
.venv/bin/python -m pip install -r skills/pr-walkthrough/requirements.txt         # macOS / Linux
python -m playwright install chromium                                             # about 150 MB
python skills/pr-walkthrough/scripts/check_env_pr.py                              # checks, never installs
```

GitHub only. The narration scripts come from the [md-to-video](https://github.com/ShubhamChougale01/md-to-video) project and are bundled in `skills/pr-walkthrough/scripts/vendor/`, so this plugin runs on its own.

## How it works
- **One route, under a minute:** it is for a manager, team lead or senior developer. There is no audience or length question: you give the PR link, approve once, and it plays. The narration is 100-135 words and **60 seconds of audio is a hard limit** (a longer package is refused with the number of words to cut).
- **What it explains:** it opens with "I've analyzed PR #N. Let me walk you through it." and answers eight questions in order, each in one short clause: what the PR is about, why it was needed, which files changed and why, how the new code fits the existing system, what could break, security and exposed secrets, latency/memory/database/scalability, and what is tested and what is missing. Findings are cited with file and line, and the scripts reject absolute claims such as "no vulnerabilities". By default it reads **the diff only** (and says "from the changed lines only" about fit); `prepare.py --deep` also reads up to 8 changed files in full, in parallel. It scans the changed lines for candidate risks (`scan_pr_risks.py`); a secret value is never spoken or written.
- **Two commands:** `prepare.py <PR link>` fetches, scans and prints a short fact sheet (top 3 findings, a Coverage draft, the scan limits, seconds per step). After you approve, `finish.py <draft> --approved` checks, makes the audio (several beats at once), writes the package and starts the player. `finish.py <draft> --check` runs the checks before the approval screen.
- **Approval first:** you approve the script and plan once, before any audio is made or the browser opens; on approval it plays (no test-play, no review questions). The "why" of a change comes only from the PR's own text; if it is missing it is listed under "To verify", not guessed.
- **Read-only, enforced in code:** only GitHub PR URLs are allowed, every non-GET request is aborted, and the player has no generic click, type or fill. `python skills/pr-walkthrough/scripts/safety.py` scans the player for forbidden calls.
- **Private repositories:** a one-time manual sign-in with `login.py` in a saved browser profile (`~/.pr-walkthrough/profile`, outside the repo). The skill never sees your password. `login.py --logout --yes` deletes the profile.
- **Controls:** `Space` pause, `Right`/`n` next, `Left`/`p` previous, `r` restart, `c` captions, `q`/`Esc` quit, plus a small toolbar.
- **Replay:** `play_walkthrough.py output/pr-<owner>-<repo>-<N>` plays the latest package; if the PR's head commit changed since, you get a warning.
- **Privacy:** the PR is analysed locally and never sent to web search. The default voice (`en-US-AriaNeural`, `edge-tts`) sends the narration text to Microsoft; that notice is shown once, and the voice is remembered in `~/.pr-walkthrough/config.json` (there are no voice samples). Use the offline voice (`finish.py --engine pyttsx3`, remembered) for private repositories.

The full flow is in [`docs/pr-walkthrough-flow.md`](docs/pr-walkthrough-flow.md); Claude follows `skills/pr-walkthrough/SKILL.md`. Output goes to `output/pr-<owner>-<repo>-<N>/walkthrough/vN/` (git-ignored; it holds PR content).

## Tests

```
python -m pytest tests -q
```

## License
MIT. See [LICENSE](LICENSE).
