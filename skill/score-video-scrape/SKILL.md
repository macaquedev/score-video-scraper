---
name: score-video-scrape
description: Turn a YouTube sheet-music / score-follower video into a clean PDF saved in ~/Shared/Sheet Music/ and opened in sioyek. Use whenever the user pastes a YouTube link to a score video, or asks to scrape, grab, or make a PDF of sheet music from a video.
---

# Sheet music from YouTube

Pipeline lives in `/home/macaque/github/score-video-scraper`. Always run commands from there:

```bash
cd /home/macaque/github/score-video-scraper
H="uv run sheet_music.py"
W=<scratchpad>/sheet-<video-id>   # use the session scratchpad, not /tmp
```

Work autonomously from link to opened PDF. Only ask the user something if the video is genuinely ambiguous (e.g. several unrelated pieces and no hint which one they want).

## 1. Metadata and filename

`$H info "<url>"` → title, uploader, duration, chapters, description.

Derive the filename `Composer - Title` to match the library's convention (look at `ls ~/Shared/"Sheet Music"` for style):
- Composer surname only when well known (`Bach`, `Vierne`, `Alain`), full name otherwise (`Ad Wammes`, `Arvo Part`).
- Include the catalogue number when the title has one (`Bach - Prelude and Fugue in C BWV545`).
- Drop channel junk: "Score", "Sheet Music", "[Organ]", "(audio + sheet)", performer names, emoji.
- ASCII-transliterate diacritics only if the existing library does so for that composer; otherwise keep them.
- If a piece with that name already exists in the library, tell the user rather than silently creating `(2)`.

If chapters or the description show the score starts late or the video ends with credits, note the times for `--start`/`--end`.

## 2. Extract frames

`$H extract "<url>" --workdir $W [--start S] [--end E]`

Defaults (SSIM 0.95, 1.5 s sampling) suit page-turn videos. For scrolling score-followers where the sheet moves continuously, expect many near-duplicate frames; re-run with `--threshold 0.85 --interval 3` (the video is cached, so re-running is cheap). If frames are missing (fast page turns), use `--interval 0.5`.

## 3. Inspect

`$H sheet $W/frames --output $W/sheet0.png` then Read the PNG. Use `--offset 24` etc. for more frames. Look for:
- **Non-score frames** to `--drop`: intro title cards, performer/organ shots, blank frames, end credits, subscribe screens.
- **Duplicates**: the same systems appearing twice (partial-turn transitions, highlight cursor moving). Drop the worse copy.
- **Overlays** in a consistent position (channel watermark, logo, progress bar, piano roll at bottom, performer caption): measure with a full-resolution Read of one frame and remove with `--crop top,bottom,left,right` (pixels, applied to every frame after automatic black/white border trimming). Don't crop into staves.
- `$H bounds $W/frames` gives per-frame margins around dark content; useful to pick crop values precisely.
- **Shape**: judge by how big the staves end up, not by frame count. Compute the median frame aspect (width/height) of the score frames:
  - aspect ≥ ~3.5 (long, thin system strips, typical of modern/dense scores or videos that zoom out to fit a whole system) → `landscape`. On portrait A4 these shrink to ~28% of their pixel width and become hard to read.
  - aspect ~1.8–3.5 (normal system strips, e.g. 1920×500–1000) → `portrait`.
  - frames that are whole portrait pages → `portrait` (one per page); two pages side-by-side → `landscape`.
  When in doubt, prefer landscape for organ/ensemble scores with 3+ staves per system.
- **Section/movement starts**: systems flow continuously and a heading stays attached to the system below it, so variations/short sections need no break. Use `--break-after` (frame *before* the heading) only for separate movements of a multi-movement work.

## 4. Build and check the PDF

`$H pdf $W/frames --output $W/out.pdf [--orientation portrait] [--crop t,b,l,r] [--drop 0,1,57-60] [--break-after 22,41]`

Indices are the original frame numbers shown on the contact sheet. By default each frame is cleaned (scan/gutter shadows and yellowed paper flattened to white, stray spine lines at the edges removed, converted to greyscale) and embedded as JPEG (`--quality 85`). Use `--no-clean` for colour scores or if cleaning damages faint markings.

Layout is engraving-style: every frame is rescaled so staff-line spacing matches the median, split into systems at blank bands (titles/registrations attach to the next system, footnotes and detached pedal staves to the previous one), left-aligned on the staff start, flowed onto pages sized to fit `--systems-per-page` (default 4) and vertically justified, with page numbers from page 2. Escape hatches: `--no-split` (keep frames whole, e.g. if splitting separates staves of one system across pages), `--no-normalize` (keep each frame's scale), `--no-page-numbers`.

Then Read `$W/out.pdf` (a few pages) to verify: no clipped staves, no leftover overlays, no duplicate systems, sensible page fill. Iterate until it's clean.

## 5. Publish

`$H publish $W/out.pdf --name "Composer - Title"`

Copies to `~/Shared/Sheet Music/` (never overwrites; pass `--overwrite` only if the user asked to replace) and opens it in sioyek, detached.

Reply with just the saved path plus anything the user should know (e.g. dropped frames you were unsure about, or a gap in the score).
