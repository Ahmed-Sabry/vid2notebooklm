# vid2notebooklm

[![CI](https://github.com/Ahmed-Sabry/vid2notebooklm/actions/workflows/ci.yml/badge.svg)](https://github.com/Ahmed-Sabry/vid2notebooklm/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

Convert lecture, course, and tutorial videos into **Google NotebookLM-ready** sources — compact spoken **audio (`.mp3`)** and **timestamped slide/whiteboard PDFs (`.pdf`)** — automatically kept under NotebookLM's **200 MB** per-file limit.

---

## Why?

Google NotebookLM has two constraints when studying from local videos:
1. **200 MB per-file upload cap** — 1080p/4K course videos are often 500 MB–3 GB+.
2. **Video visuals are ignored** — when you upload an `.mp4`, NotebookLM only transcribes the audio track and discards the video frames. However, **NotebookLM uses multimodal vision on PDFs**, so it *can* read slides, diagrams, road signs, and whiteboard drawings inside a `.pdf`.

`vid2notebooklm` solves both automatically by producing two lightweight files per video:
- **`<lesson>.mp3`**: Clean mono audio (`64 kbps`, ~13–48 MB per hour of speech) for accurate transcription.
- **`<lesson> - slides.pdf`**: Compact PDF containing only unique slides and **completed whiteboard frames**, each stamped with its video timestamp (`14:25  |  Slide 4 / 28`).

---

## Features

- **Cross-platform**: Works on macOS, Linux, and Windows (`Python >= 3.10`, `ffmpeg`, and `Pillow`).
- **Smart slide & completed whiteboard detection**:
  - Uses fast `8x6` grid-cell perceptual diffing to segment stable scenes.
  - Emits the **settled frame right before a transition**, capturing finished whiteboard drawings instead of blank starts.
  - Rejects continuous live-action/driving motion via `--min-stable-sec` while capturing whiteboard pauses.
  - Deduplicates repeated slides when the presenter flips back and forth.
- **Ignore webcam overlay (`--ignore-region`)**: Mask out a corner talking-head webcam (e.g., `0.72,0.0,0.28,0.30`) so presenter movement doesn't trigger duplicate slides.
- **Searchable OCR PDFs (`--ocr`, `--ocr-langs`, `--ocr-md`)**: Embed invisible searchable OCR text inside the PDF (Apple Vision auto-language detection on macOS or Tesseract on Linux/Windows) plus optional full-Unicode `.md` whiteboard notes.
- **Guaranteed `< 200 MB` outputs**: Automatically splits any oversized audio or PDF file into `part 1`, `part 2`, etc. (`--max-mb 190` by default).
- **Instant Cancel & live stage progress**: Both CLI/interactive mode and the Web GUI show active stage progress (`Extracting audio`, `Sampling frames`, `Running OCR`, `Building PDF`) and abort active FFmpeg/OCR subprocesses immediately on cancel.
- **Hardware-accelerated & parallel**: Uses Apple Silicon `videotoolbox` on macOS when available (with automatic software fallback) and processes multiple videos in parallel (`--jobs`).
- **Safe to re-run**: Skips already-converted outputs unless `--overwrite` is passed, and warns if total generated files exceed NotebookLM's 50-source-per-notebook limit.

---

## Requirements

- **Python** `>= 3.10`
- **FFmpeg** (`ffmpeg` and `ffprobe` on `PATH`):
  - **macOS**: `brew install ffmpeg`
  - **Ubuntu/Debian**: `sudo apt install ffmpeg`
  - **Windows**: `winget install Gyan.FFmpeg`

---

## Installation

```bash
# Install directly from GitHub with pipx (recommended for CLI tools)
pipx install git+https://github.com/Ahmed-Sabry/vid2notebooklm.git

# Or with pip
pip install git+https://github.com/Ahmed-Sabry/vid2notebooklm.git

# Or from a local clone for development
git clone https://github.com/Ahmed-Sabry/vid2notebooklm.git
cd vid2notebooklm
python3 -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
```

---

## Quickstart

### 1. Local Web GUI (easiest)
```bash
vid2notebooklm --gui
# or
vid2notebooklm-gui
```
Opens a clean local browser interface (`127.0.0.1`) with:
- File/folder browser with quick shortcuts and live video count check
- **Default (Recommended)** one-click mode vs expandable **Customize Settings** (max slides, interval, OCR + languages, visual 16:9 webcam mask preview, bitrate, etc.)
- Live per-video stage progress bar, separate Audio/PDF size table with one-click file open, copyable CLI command, and **Stop Server** button

![vid2notebooklm Web GUI](docs/assets/gui.png)

### 2. Interactive Terminal Wizard
Run with no arguments (or `-i` / `--interactive`):
```bash
vid2notebooklm
```
Drag and drop a video or course folder, pick **Default (Recommended)** or **Customize settings**, and confirm.

### 3. Direct CLI

Convert a single video:
```bash
vid2notebooklm "lecture-01.mp4"
```

Convert an entire folder of course videos into `./notebooklm/` using 4 parallel workers:
```bash
vid2notebooklm ~/Downloads/my-course -o ~/Downloads/my-course/notebooklm -j 4
```

Ignore a talking-head webcam in the top-right corner (`x=72%, y=0%, width=28%, height=30%`):
```bash
vid2notebooklm ~/Downloads/my-course --ignore-region 0.72,0.0,0.28,0.30
```

Preview discovered files without processing (`--dry-run`):
```bash
vid2notebooklm ~/Downloads/my-course --dry-run
```

---

## AI Agent Integration (`SKILL.md`, `AGENTS.md`, `--json`)

`vid2notebooklm` is **agent-ready** out of the box:
- **Repository discovery**: Includes [`.agents/skills/vid2notebooklm/SKILL.md`](.agents/skills/vid2notebooklm/SKILL.md) and [`AGENTS.md`](AGENTS.md).
- **Install the skill globally** for any agent framework:
  ```bash
  mkdir -p ~/.agents/skills/vid2notebooklm
  vid2notebooklm --print-skill > ~/.agents/skills/vid2notebooklm/SKILL.md
  ```
- **Machine-readable output**: Pass `--json` (optionally with `--dry-run`) for structured JSON output with file paths, sizes, slide counts, and NotebookLM source-limit status:
  ```bash
  vid2notebooklm ~/Downloads/my-course --json
  ```

---

## CLI Reference

| Option | Default | Description |
|---|---|---|
| `inputs` | *(optional)* | Video file(s) or folders (omit to launch interactive wizard) |
| `-o, --out DIR` | `<input>/notebooklm` | Output directory for generated `.mp3` and `.pdf` files |
| `-i, --interactive` | `false` | Launch interactive terminal wizard |
| `--gui` | `false` | Launch local Web GUI in your browser |
| `--port PORT` | `0` (auto) | Port for `--gui` |
| `--no-browser` | `false` | With `--gui`, do not auto-open browser |
| `--print-skill` | `false` | Print bundled agent `SKILL.md` instructions and exit |
| `--json` | `false` | Emit machine-readable JSON output to stdout |
| `--audio-only` | `false` | Extract audio only (skip slide/whiteboard PDF generation) |
| `--slides-only` | `false` | Generate slide/whiteboard PDF only (skip audio extraction) |
| `--bitrate RATE` | `64k` | Audio bitrate (e.g., `48k`, `64k`, `96k`) |
| `--audio-format FMT` | `mp3` | Audio format: `mp3` or `m4a` |
| `--interval SEC` | `5.0` | Sample one frame every `SEC` seconds |
| `--width PX` | `1280` | Max slide image width in pixels |
| `--threshold F` | `0.20` | Fraction of grid cells (`0.0–1.0`) changed to mark a new segment |
| `--min-stable-sec SEC` | `5.0` | Minimum stable duration before keeping a segment (`0` keeps all changes) |
| `--dedup-threshold F` | `0.08` | Similarity threshold (`0.0–1.0`) below which repeated slides are dropped |
| `--max-slides N` | `120` | Maximum slides per PDF (`0` = unlimited) |
| `--ignore-region X,Y,W,H` | `none` | Normalized `0.0–1.0` rectangle to ignore (e.g., webcam overlay) |
| `--jpeg-quality Q` | `82` | JPEG compression quality inside the PDF (`1–95`) |
| `--ocr` | `false` | Embed searchable OCR text layer in PDF (Apple Vision on macOS or Tesseract) |
| `--ocr-langs LANGS` | `auto` | OCR language codes (comma-separated, e.g. `en-US,de-DE` or `auto`) |
| `--ocr-md` | `false` | With `--ocr`, also export a full-Unicode `.md` whiteboard notes file |
| `--max-mb MB` | `190` | Max size per output file in MB before auto-splitting |
| `-j, --jobs N` | `2` | Number of videos to process in parallel |
| `--overwrite` | `false` | Re-generate outputs even if they already exist |
| `--no-hwaccel` | `false` | Disable hardware video decoding |
| `--all-frames` | `false` | Decode all frames instead of keyframes only (slower, for sparse-keyframe videos) |
| `--dry-run` | `false` | Show discovered videos without processing |
| `-v, --verbose` | `false` | Print detailed progress and diagnostic output |
| `--version` | — | Show version and exit |

---

## Tuning Tips

- **Pure slide lectures / screen recordings**: `--min-stable-sec 0 --interval 3` catches even brief slide flips.
- **Mixed driving / camera footage + occasional slides or whiteboard**: keep the defaults (`--interval 5 --min-stable-sec 5 --threshold 0.20`) and add `--ignore-region` around any persistent instructor webcam box.
- **Heavy whiteboard courses where the teacher draws slowly**: lower `--threshold 0.14` or increase `--interval 6` so each completed drawing is captured clearly.

---

## Contributing

Contributions are welcome! See [CONTRIBUTING.md](CONTRIBUTING.md) and [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).

## License

[MIT](LICENSE)
