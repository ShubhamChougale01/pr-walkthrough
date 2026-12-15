# pr-walkthrough Phase 0 spike notes

Environment: Windows 11, Python 3.13, Playwright in the repo `.venv`, Chromium 159. Real PR: a large private-repo PR (about 40 files), tested signed in.

| # | Result | Notes |
|---|---|---|
| S1 | PASS | Headed window opened at 1600x900. |
| S2 | PASS | Data-URL `<audio>` plays with `--autoplay-policy=no-user-gesture-required`; pause/resume work; `currentTime` readable. First read lagged about 0.8 s, so the player must time from the `playing` event. No ffplay fallback needed. |
| S3 | PASS | See `selectors.md`. File block by sha256 of full path, line cells by `data-line-number` + `data-diff-side`. Tables render lazily, so scroll first and wait. "Load diff" case not exercised. |
| S4 | PASS | Overlay (cursor, highlight, caption bar) shows over GitHub with `bypass_csp=True`; sticky header is z-index 11 and does not cover the caption bar. |
| S5 | PASS (mock page) | `expose_binding` + init-script keydown works and survives navigation. Not re-tested on GitHub. |
| S6 | PASS | Aborting every non-GET/HEAD request let the PR and changes pages render, lazy-load and scroll. Only blocked: telemetry POSTs (`collector.github.com/github/collect`, `api.github.com/_private/browser/stats`) and two status POSTs (`/commits/badges`, `/commits/checks-statuses-rollups`) so CI badges may not show. Harmless. |
| S7 | PASS (after re-login) | First login saved only `logged_in` for headed launches (the `user_session` cookie was missing, though headless saw it); cause not identified. A second login, with `login.py` now printing which session cookies are visible, saved `user_session`, `__Host-user_session_same_site`, `logged_in` and `dotcom_user`. Headed launch with the GET-only guard then loaded the private PR, and the session survived a second launch. Likely the first sign-in was closed before the cookie was fully written; `login.py` now waits and prints the cookies, so the user can close the window only after `user_session` appears. |
| S8 | PASS | `mouse.move(steps=25)` 0.42 s; CSS-transition cursor 0.6 s. Use a CSS transition for the visible cursor. |

## Notes for Phase 4
- `login.py` should tell the user to close the window only once it prints `user_session`.
- Replay should verify `user_session` exists before a private PR run and say "log in again" if not.

## Phase 3 finding: two GitHub diff views
The spike ran signed in and saw the new React diff view. A signed-out run on a public PR served the **classic** view: line cells are `td[id="diff-<sha>R77"][data-line-number]` with no `data-diff-side`, so the first player build found no lines and fell back to the whole file block (a warning, no crash). `selectors.md` now lists alternatives for both views (`line_cells`), and the mock site and tests cover both. The file block, table and description selectors are the same in both. If GitHub ships a third layout, a line-range highlight will fall back to the whole file block with a warning; fix it by adding a selector to `line_cells`.

Live run (public PR, signed out, edge-tts package, headless): 19 actions, 0 warnings, each action fired at its planned time minus the 0.4 s lead, 33 non-GET requests blocked (telemetry and CI-badge posts).
