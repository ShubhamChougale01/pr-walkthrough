# Writing for the ear

Narration is heard once, at about 150 words per minute. Write it to be understood on first listen.

## Narration rules
1. **One idea per sentence,** ideally under 25 words. Prefer short sentences with plain verbs.
2. **Prose, not bullets.** Turn lists into a sentence ("First... Second... And finally...").
3. **No tables or code blocks.** Describe them: "If the problem is X, use Y."
4. **Say numbers the way you would speak them:** "forty percent", "about two minutes". Keep exact figures only where they matter ("52.8 percent"). Avoid symbols that read oddly aloud (`#`, `->`, `/`).
5. **Define jargon at first use,** in the same sentence if possible.
6. **Attribute quotes and statistics** to a named source, or paraphrase without quotation marks. Never write "the guide says" without naming it.
7. **No production labels** in the text: no `Slide 2.1:`, `(table slide)`, `Scenario:`, `Note:`, source footers, TODOs or "gaps" sections. Those are not narration.
8. **One spelling variant,** matched to the voice (US voice: summarize, color; UK or India voice: summarise, colour).
9. **Spell out acronyms once** if the audience may not know them; code identifiers (`CLAUDE.md`) are read as written, so keep them rare.

## Structure
- **Intro slide:** what the video covers and why it matters (30-60 words).
- **One topic per slide,** 60-160 words each (about 25-65 seconds). Longer: split. Shorter than ~40 words: merge with a neighbor.
- **Bridges** between major sections: one or two sentences saying where we are going.
- **Outro slide:** a short recap and a single takeaway.
- Order: problem, then fix, then a concrete example, then the principle.

## Markdown layout the tools expect
```
# Document title                    (not narrated)
# Topic name                        (optional; shown as the small label)
## Slide title                      (one slide per ## heading)
Narration paragraphs...
```
If the file uses `###` for slides nested under `##`, the tools use `###` as slides automatically.

## Generated scripts
Applies when a script is written from research or a repo (see `modes/`), not from a user's file. A generator must also:
- Start with `# Title`, then an **intro** `##` slide and end with an **outro** `##` slide (recap plus one takeaway).
- Use one `##` heading per slide, and 60-160 words of narration per slide.
- Write only facts that have an id in the claims or sources file. Anything unconfirmed is left out and listed under "To verify" there.
- Keep sources, claims, file references and "To verify" lists **out** of the script file (rule 7). They live in the separate `_sources.md` or `_claims.md`.
- Describe code in words; the lines themselves go on screen through the `code` field, never into the narration.
- Not overwrite an existing file: use `_2`, `_3`.

## On-screen `points`
The narration carries the detail; the screen carries the skeleton.
- 2-4 points per slide, each a short phrase or one short sentence (under ~110 characters).
- Use the key terms the narrator says, so viewers can match words to the screen.
- Prefer contrast or sequence: "Vague: be conservative / Explicit: flag bugs, skip style", "Measure, calibrate, set thresholds, sample".
- No filler such as "Here is a scenario" or "One more point".
- Numbers that matter belong on screen: "97% overall, 45.2% on international formats".
- Intro and outro slides: points can be the section names or the single takeaway.
