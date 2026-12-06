# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.3.1] - 2026-12-06

### Changed
- **Warm Editorial Studio Web GUI**: Redesigned the browser studio with an archival warm-paper light palette, an instant **Dark Studio / Light Studio** switcher (`localStorage` persisted), custom SVG brand emblem, serif header typography, organized setting subsections with pill switches, miniature 16:9 slide mask preview, and clean SVG browse icons.
- Updated `docs/assets/gui.png` screenshot to showcase the new interface.

## [0.3.0] - 2026-12-06

### Added
- **Live stage progress & instant Cancel**: `ffmpeg` and OCR subprocesses run with cancellable `Popen` handles so clicking **Cancel** aborts active work immediately, while the CLI, interactive wizard, and Web GUI display live per-video stages (`Extracting audio`, `Sampling frames`, `Detecting slides`, `Running OCR`, `Building PDF`).
- **Auto-language OCR + Unicode Markdown notes**: `--ocr-langs` (`auto` by default using Apple Vision automatic language detection on macOS 13+, or Tesseract `-l`) and `--ocr-md` to export full-Unicode Markdown slide/whiteboard notes alongside PDFs.
- **Upgraded Web GUI (`gui.html`)**: Packaged external HTML asset featuring a visual 16:9 webcam-mask preview, Pick Video + Pick Folder buttons, quick directory shortcuts, separate Audio/PDF size columns with one-click file open, `width`/`jpeg_quality`/`ocr_langs`/`ocr_md` controls, and a **Stop Server** button.
- **Upgraded Interactive Wizard**: Multi-file drag-and-drop parsing, `[3] Open Web GUI` shortcut, all custom flags (`--ocr`, `--width`, `--dedup-threshold`, `--max-mb`, `--all-frames`), strict validation re-prompts, Windows CLI quoting, and a 50-source NotebookLM limit warning.

### Fixed
- **XSS & path security in Web GUI**: Eliminated raw `innerHTML` interpolation of filenames/paths/errors, restricted `/api/open` strictly to files inside the active output directory, handled broken symlinks in `/api/browse`, and fixed empty-input coercion bugs (`minStable`, `dedup`).
- **Improved whiteboard & webcam detection**: Active-region blank check ignores masked webcam corners, while per-cell changed-pixel fraction catches thin whiteboard pen strokes more reliably.
- **Parallel safety & validation**: Added unique per-task temp file tokens, duplicate input stem disambiguation across directories, upfront `--bitrate` validation, UTF-8 subprocess decoding on Windows, and green FFmpeg provisioning in Windows CI.

## [0.2.1] - 2026-12-06

### Fixed
- Wrote slides PDFs with a real selectable PDF 1.4 text layer (timestamp footer + optional OCR layer) instead of image-only bitmaps, preventing Google NotebookLM from rejecting sparse or handwritten slide PDFs as empty/unreadable.

### Added
- `--ocr` flag (and GUI checkbox) to embed an invisible searchable OCR text layer via Apple Vision on macOS or Tesseract on Linux/Windows.

## [0.2.0] - 2026-12-06

### Added
- **Interactive terminal wizard** (`vid2notebooklm` with no arguments or `-i`/`--interactive`) with Default vs Customize setup and drag-and-drop path cleanup.
- **Zero-dependency local Web GUI** (`vid2notebooklm --gui` or `vid2notebooklm-gui`) served on `127.0.0.1` with file/folder browser, Default vs Customize controls, live progress, and copyable CLI command preview.
- **Agent-ready support**: `--json` structured output, `--print-skill` flag, `.agents/skills/vid2notebooklm/SKILL.md`, and `AGENTS.md`.

## [0.1.0] - 2026-12-06

### Added
- Cross-platform CLI (`vid2notebooklm`) for converting local videos into NotebookLM-ready `.mp3`/`.m4a` audio and timestamped slide/whiteboard `.pdf` files.
- Grid-based perceptual slide & completed-whiteboard detector using Pillow (`8x6` grid cells, blank-frame filtering, stability window to skip continuous motion, and deduplication).
- Automatic `--max-mb` splitting for both audio and PDF outputs to stay safely under NotebookLM's 200 MB per-source limit.
- Optional `--ignore-region x,y,w,h` mask to ignore moving talking-head webcams when detecting slide transitions.
- Automatic Apple Silicon VideoToolbox hardware decoding fallback on macOS.
- Parallel batch processing (`--jobs`), resume/skip of existing outputs (`--overwrite` to rebuild), and `--dry-run`.
- Automated `pytest` test suite and GitHub Actions CI matrix across Linux, macOS, and Windows.
