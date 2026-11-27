# plan.json and the replay package

`plan.json` says what happens on screen. The narration is in `pr_script.md`: **beat N is the Nth `##` section** (beat id = slide number = audio file `slide_NN`). Check it with `validate_plan.py`; resolve it to times with `check_timing.py`.

```json
{
  "pr": {"url": "https://github.com/acme/uploader/pull/123", "head_sha": "<40 hex>"},
  "beats": [
    {"id": 1, "kind": "card", "card": "title", "title": "Add retry to upload",
     "lines": ["acme/uploader #123", "3 files, +43 -2"]},
    {"id": 2, "kind": "page", "page": "description", "text_ref": "script:2",
     "actions": [{"at": "start", "type": "scroll_to", "target": {"section": "description"}},
                 {"at": "sentence:0", "type": "highlight", "target": {"section": "description"}}]},
    {"id": 3, "kind": "page", "page": "files", "text_ref": "script:3",
     "actions": [{"at": "start", "type": "scroll_to", "target": {"file": "src/upload.py"}},
                 {"at": "sentence:0", "type": "cursor_to", "target": {"file": "src/upload.py", "lines": [43, 61], "side": "R"}},
                 {"at": "sentence:0", "type": "highlight", "target": {"file": "src/upload.py", "lines": [43, 61], "side": "R"}},
                 {"at": "sentence:2", "type": "clear_highlight"}]},
    {"id": 4, "kind": "card", "card": "summary", "lines": ["Check the retry limit first", "3 files, +43 -2"]}
  ]
}
```

## Rules
- Beat ids are 1..N in order. The first beat is the title card, the last is the summary card. Cards have no actions.
- Card numbers (`N files`, `+N`, `-N`, `N commits`) must equal the totals in `pr_data.json`; take them from the data, never type them.
- `page`: `description` (the PR description) or `files` (Files changed). A `section` target (`description`) goes on description beats, a `file` target on files beats.
- Action types (allow-list): `scroll_to`, `cursor_to`, `highlight`, `clear_highlight`, `expand_diff`. `clear_highlight` takes no target; `expand_diff` needs a file and clicks that file's "Load Diff" control. The player also does this by itself when a highlight needs lines from a collapsed file (GitHub hides large diffs, unpredictably), so plans rarely need it.
- `target.file` is the full path as in the PR. `lines` is `[start, end]` and `side` is `R` (new) or `L` (old, default `R`). Lines outside the changed hunks are a warning: the player falls back to the whole file block.
- `at`: `start`, `sentence:N` (0-based, in the beat's audio) or seconds. The player starts each action 0.4 s early (`lead` in `timeline.json`).
- Page beats: 1 to 3 (see `review-lead.md`), so a plan has 3 to 5 beats in all. The script is 100-135 words and the audio is at most 60 seconds (hard limit, checked by `write_package.py`).
- Two actions at the same moment must not conflict: two cursor/scroll/highlight targets at once, or a highlight and a clear together.

## Replay package: `<project>/walkthrough/vN/`
```
package.json         pr url, head sha, profile, voice, engine, rate, beats, duration, created, tool version
pr_data.json         the PR as fetched (title, body, commits, files, totals)
pr_claims.md         claims with refs, plus "To verify"
script.md            the narration (one ## per beat)
plan.json            the plan above
audio/               slide_01.mp3 ... (wav for the offline voice)
audio_manifest.json  durations and sentence/word timings from make_audio.py
timeline.json        every action resolved to seconds; captions come from its sentences
```
`timeline.json` per beat: `audio`, `duration`, `timing` (`manifest` or `proportional`), `sentences` (`start`, `end`, `text`) and `actions` (`t` in seconds, `type`, `target`). The offline voice (pyttsx3) gives no sentence timings, so `check_timing.py` spreads sentences over the audio by word count and says so.

Each run makes the next `vN`; `write_package.py` never overwrites or deletes a version. The folder holds PR content (private repos too); `output/` is git-ignored.

## Commands (after the approval checkpoint and voice choice)
```
python build_beats.py pr_script.md --pr-data pr_data.json --plan plan.json --out output   # prints <proj>
python <skill>/scripts/vendor/make_audio.py --project <proj> --voice <voice> [--engine pyttsx3]
python write_package.py --project <proj> --script pr_script.md --claims pr_claims.md \
       --plan plan.json --pr-data pr_data.json
```
`write_package.py` runs `validate_plan` and `check_timing` first and writes nothing if either fails.
