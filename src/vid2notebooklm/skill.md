---
name: vid2notebooklm
description: >-
  Convert local lecture, course, or tutorial videos into Google NotebookLM-ready
  audio (.mp3/.m4a) and timestamped slide/whiteboard PDFs under the 200 MB limit.
  Use when a user wants to study videos with NotebookLM, shrink large videos for
  NotebookLM upload, or extract audio and slides/whiteboards from local videos.
---

# vid2notebooklm Agent Guide

Use `vid2notebooklm` whenever a user wants to prepare local video files (lectures, courses, webinars, tutorials) for **Google NotebookLM**.

## Why this workflow works for NotebookLM

1. NotebookLM enforces a **200 MB per-file limit** and **50 sources per notebook**.
2. NotebookLM discards video frames inside `.mp4` files (audio transcription only), **but** applies multimodal vision to `.pdf` files.
3. `vid2notebooklm` produces:
   - `<name>.mp3` (`64k` mono speech audio, ~13–48 MB/hr) for full transcription.
   - `<name> - slides.pdf` (unique slides + settled/completed whiteboard drawings, stamped with video timestamps `MM:SS | Slide X / N`).

## Step 1: Check prerequisites

```bash
vid2notebooklm --version
ffmpeg -version
```

If `vid2notebooklm` is not on `PATH`, check for a local `.venv/bin/vid2notebooklm` (`.venv\Scripts\vid2notebooklm.exe` on Windows) or install it with `pipx install git+https://github.com/Ahmed-Sabry/vid2notebooklm.git`.

## Step 2: Inspect first with `--dry-run --json`

Always inspect the user's input folder or file before converting so you know the video count and whether `2 × videos` fits inside NotebookLM's 50-source notebook limit:

```bash
vid2notebooklm "<path-to-videos>" --dry-run --json
```

Look at `total_videos`, `estimated_max_sources`, `notebooklm_max_sources`, and `out_dir`.

## Step 3: Choose default mode or tune options

Start with **default mode** unless the user specifies constraints or the video type calls for tuning:

| Scenario | Recommended flags |
|---|---|
| General course / mixed camera + slides | *(defaults)* — `--max-slides 120 --interval 5 --min-stable-sec 5` |
| Pure slide deck / screen recording (fast flips) | `--min-stable-sec 0 --interval 3` |
| User wants a shorter slide PDF | `--max-slides 40` (or user's requested count) |
| Heavy whiteboard drawing / subtle changes | `--threshold 0.14 --interval 6` |
| Handwritten whiteboard slides / NotebookLM PDF rejection | `--ocr` (auto-language Vision OCR on macOS or Tesseract) |
| Specific OCR languages or Arabic/CJK/Cyrillic notes | `--ocr --ocr-langs en-US,de-DE --ocr-md` (exports Unicode `.md` alongside PDF) |
| Talking-head webcam in corner causing extra slides | `--ignore-region 0.72,0.0,0.28,0.30` (top-right; adjust `x,y,w,h`) |
| Speech only / >25 videos needing 1 notebook | `--audio-only` |
| Fast batch on multi-core machine | `-j 4` |
| Sparse-keyframe screen recording captured 0 slides | `--all-frames --min-stable-sec 0` |

## Step 4: Run conversion with `--json`

Always pass `--json` so stdout returns structured JSON for reliable parsing:

```bash
vid2notebooklm "<path-to-videos>" -j 4 --json
```

If `-o <dir>` is omitted, outputs are written to `<input_folder>/notebooklm/`. Existing outputs are cached/skipped unless `--overwrite` is passed.

## Step 5: Parse JSON and report to the user

Check the JSON output fields:
- `succeeded`, `failed`, `failures`: report any failed video and its `error`.
- `total_files`, `total_mb`, `out_dir`: report exact count, total size, and output directory.
- `results[]`: per-video `audio_files`, `pdf_files`, `slide_count`, and `output_bytes`.
- `notebooklm_limit_exceeded`: if `true` (`> 50` files), advise splitting into two NotebookLM notebooks or re-running with `--audio-only`.

If a video produced `0` slides (`slide_count == 0` and `pdf_files == []`) even though the user expects slides, suggest retrying that file with `--min-stable-sec 0` (or `--all-frames`).
