# Private repos, login and replay

## One-time login (private repos only)
```
python scripts/check_env_pr.py --login      # what is installed, and is a login saved?
python scripts/login.py                     # opens a plain window at GitHub's login page
python scripts/login.py --status            # signed in? (no window)
python scripts/login.py --logout            # shows what would be deleted
python scripts/login.py --logout --yes      # deletes it; only after the user says yes
```
- The login window runs **no automation and no request guard**. The user types the password, passkey, Google or 2FA themselves; the skill never sees credentials.
- `login.py` prints `Signed in. Wait a few seconds, then you can close the window.` once the `user_session` cookie exists. **Close the window only after that line** (the first attempt in the spike lost the session by closing too early). `--auto-close` closes it for you.
- The profile (`<home>/.pr-walkthrough/profile`) holds the session **like a password**. It is outside the repo; `login.py` refuses a profile path inside any git repository. Never copy, commit or share it. The player only reads it, with the read-only guard on.
- Private repos: recommend the offline voice (`--engine pyttsx3`) so narration text is not sent to Microsoft.

## What happens without a login
Signed out, GitHub answers a private PR with a plain 404. The player stops with `GitHub answered 404 ... For a private repo run login.py once, then play again.` (exit code 2). If GitHub redirects to its login page, the guard refuses that page and the same hint is shown.

## Replay
```
python scripts/play_walkthrough.py output/pr-<owner>-<repo>-<N>                 # latest walkthrough/vN
python scripts/play_walkthrough.py output/pr-<owner>-<repo>-<N> --version 2     # a specific one
python scripts/play_walkthrough.py output/pr-<owner>-<repo>-<N>/walkthrough/v1  # a package folder
```
Nothing is regenerated. Before the window opens, the player looks up the PR's current head commit (`gh`, then the public API, then the saved login) and compares it with the one saved in `package.json`:

| Result | What is shown |
|---|---|
| same | `The PR is unchanged since this walkthrough was made.` |
| changed | `WARNING: the PR has new commits ... Highlights may be off`, printed and shown in the window next to the controls. A fix makes a new version. |
| unknown | `NOTE: could not check ...` (offline, rate limit, no login). Playback goes ahead. |

`--no-head-check` skips the lookup. `replay_check.py <path>` does only the check (exit 2 when changed).

## Controls
Space pause/resume, Right or n next beat, Left or p previous (before 2 s in: the beat before; after: this one again), r restart, c captions, q or Esc quit. The toolbar at the top right does the same and fades when idle. Keys typed into a page field (search, comment box) are ignored.

## Large files on GitHub
GitHub collapses large diffs behind **Load Diff**, and which files get collapsed depends on a render budget, so it cannot be predicted from the PR data. When a planned highlight needs lines from a collapsed file, the player clicks that one file's Load Diff control (the only click it can make) and says so in its notes. A plan may also include an explicit `expand_diff` action.
