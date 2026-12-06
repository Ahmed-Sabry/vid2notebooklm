# Contributing to vid2notebooklm

Thank you for your interest in contributing to `vid2notebooklm`!

## Development Setup

Make sure `ffmpeg` and `ffprobe` are installed and available on your `PATH`, then set up a local virtual environment:

```bash
git clone https://github.com/<your-username>/vid2notebooklm.git
cd vid2notebooklm
python3 -m venv .venv
source .venv/bin/activate   # On Windows: .venv\Scripts\activate
pip install -e ".[dev]"
```

## Checks Before Opening a Pull Request

Please run linting and the test suite locally:

```bash
ruff check src tests
pytest -v
```

## Guidelines

- Keep runtime dependencies minimal (currently only `Pillow`, plus `ffmpeg` on `PATH`).
- Ensure code works across **macOS, Linux, and Windows** (use `pathlib.Path`, avoid shell-specific assumptions).
- Add or update unit tests in `tests/` for any bug fix or new feature.
- Update `README.md` and `CHANGELOG.md` if your change alters CLI options or behavior.
