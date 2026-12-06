# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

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
