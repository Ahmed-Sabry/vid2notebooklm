# AGENTS.md

Instructions for AI coding/tool-use agents interacting with or contributing to `vid2notebooklm`.

## Using `vid2notebooklm` as a Tool

- **Inspect inputs first**:
  ```bash
  vid2notebooklm "<video-or-folder>" --dry-run --json
  ```
- **Convert with structured JSON output**:
  ```bash
  vid2notebooklm "<video-or-folder>" -j 4 --json
  ```
- **Full agent runbook**: See `.agents/skills/vid2notebooklm/SKILL.md` or run `vid2notebooklm --print-skill`.
- **Interactive / GUI modes for human users**:
  - Terminal wizard: `vid2notebooklm` (no arguments) or `vid2notebooklm -i`
  - Local Web GUI: `vid2notebooklm --gui` or `vid2notebooklm-gui`

## Contributing to This Repository

- **Run linter**: `ruff check src tests`
- **Run tests**: `pytest -v`
- Keep runtime dependencies limited to `Pillow` (plus `ffmpeg`/`ffprobe` on `PATH`) and stdlib so the GUI, interactive wizard, and core CLI remain zero-bloat and cross-platform (macOS, Linux, Windows).
