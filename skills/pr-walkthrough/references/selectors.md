# GitHub selectors (verified 2026-11-25 on real PRs)

**Two diff views exist.** Signed in (and in the spike) GitHub served the newer React view; signed out, the same public PR served the classic view. The player supports both:

| | Classic view (signed out) | New view (signed in) |
|---|---|---|
| Line cell | `td[id="diff-<sha>R77"][data-line-number="77"].blob-num` (id ends in `R`/`L` + number); no `data-diff-side` | `td[data-line-number][data-diff-side=left or right]`; text cell `[data-line-anchor="diff-<sha>R77"]` |
| File block, table | `div[id="diff-<sha>"]`, `table[data-diff-anchor]` (same) | same |

Notes below were first written from the signed-in view.

The player's target-finding code reads this file; a GitHub redesign should be a one-file fix.

- `/pull/N/files` redirects to `/pull/N/changes`. Use `/changes` (allow both in the URL allow-list).
- Description body: `.markdown-body` (first match = PR description), also `.js-comment-body`. `[data-testid=...]` variants did NOT match.
- Page header is sticky: `[class*=stickyHeader]`, z-index 11, about 60 px tall after scroll. Scroll targets with a top offset of about 80 px.
- File block: `div[id="diff-<sha256(full repo path, utf-8)>"]` (verified: sha256(".claude-plugin/marketplace.json") equals the block id). This is the anchor, and it also works as `#diff-...` in the URL.
  - Its header text is the full path (wrapped in U+200E marks; strip them).
  - Basenames only appear in the file tree, so always hash the full path from `pr_data.json`.
- Diff table (only for files already rendered): `table[data-diff-anchor="diff-<sha>"]`.
  - Line cells: `td[data-line-number="N"][data-diff-side="left|right"]`.
  - Code text cell (right side): `td.diffTextCell[data-line-anchor="diff-<sha>R<N>"]` (L for left).
  - Highlight box for a range: union of `getBoundingClientRect()` over the cells with N in range (verified).
- Not present: `[data-tagsearch-path]` (old view), "Load diff" buttons (none on this PR; large-file case untested).
- Lazy rendering: only 4 of 43 file tables existed at load, so scroll to the block first, wait about 1 s, then query lines. Fall back to the whole block if the table is absent.
- Overlay: one shadow-DOM host with `position:fixed; z-index:2147483647; pointer-events:none`, plus `bypass_csp=True`. Cursor, highlight and caption bar all show over GitHub. GitHub pop-ups ("See what's new") appear at top right; ignore.

**Hydration timing (found on a private 43-file PR).** `[id^='diff-']` placeholders exist at once, but the diff tables only render after the page hydrates, and a jump to a far file *before* that never triggers its table. So the files page is ready only when a real `table[data-diff-anchor]` exists (`page_ready.files`); if a table still does not appear, the player nudges the scroll once to re-trigger rendering.

## Machine-readable copy (read by `pw_targets.py`; keep in step with the notes above)

`{sha}` is sha256 of the full repo path, `{n}` a line number, `{S}` is `R` or `L`, `{side}` is `right` or `left`. `line_cells` are alternatives joined with commas: GitHub serves **two diff DOMs**, so the list covers both. Offsets are CSS pixels.

```json selectors
{
  "description_body": ".markdown-body",
  "file_block": "div[id='diff-{sha}']",
  "file_table": "table[data-diff-anchor='diff-{sha}']",
  "line_cells": [
    "[id='diff-{sha}{S}{n}']",
    "[data-line-anchor='diff-{sha}{S}{n}']",
    "td[data-line-number='{n}'][data-diff-side='{side}']"
  ],
  "sides": {"R": "right", "L": "left"},
  "load_diff_text": "Load diff",
  "scroll_offset": 150,
  "settle_ms": 1200,
  "table_wait_ms": 3000,
  "row_height_guess": 20,
  "page_ready": {"description": ".markdown-body", "files": "table[data-diff-anchor]"}
}
```
