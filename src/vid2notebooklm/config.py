"""Configuration models and constants for vid2notebooklm."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

VIDEO_EXTENSIONS: frozenset[str] = frozenset(
    {".mp4", ".mkv", ".mov", ".webm", ".m4v", ".avi", ".flv", ".ts"}
)
NOTEBOOKLM_MAX_MB = 200
NOTEBOOKLM_MAX_SOURCES = 50
BITRATE_PATTERN = re.compile(r"^\d+[kKmM]$")


def validate_bitrate(raw: str) -> str:
    """Validate and normalize an FFmpeg audio bitrate string like `64k`."""
    cleaned = raw.strip()
    if not BITRATE_PATTERN.match(cleaned) or int(cleaned[:-1]) <= 0:
        raise ValueError(
            f"Invalid bitrate {raw!r}. Expected format like '48k', '64k', or '96k'."
        )
    return cleaned.lower()


@dataclass(frozen=True)
class Region:
    """Normalized [0.0, 1.0] rectangle (x, y, width, height) to mask during diffing."""

    x: float
    y: float
    w: float
    h: float


def parse_region(raw: str) -> Region:
    """Parse a comma-separated normalized region string `x,y,w,h`."""
    parts = [p.strip() for p in raw.split(",")]
    if len(parts) != 4:
        raise ValueError(f"Expected 4 comma-separated floats 'x,y,w,h', got {raw!r}")
    try:
        x, y, w, h = (float(p) for p in parts)
    except ValueError as exc:
        raise ValueError(f"Region values must be numbers, got {raw!r}") from exc
    if not (0.0 <= x < 1.0 and 0.0 <= y < 1.0 and 0.0 < w <= 1.0 and 0.0 < h <= 1.0):
        raise ValueError(
            f"Region values must satisfy 0 <= x,y < 1 and 0 < w,h <= 1, got {raw!r}"
        )
    return Region(x=x, y=y, w=w, h=h)


@dataclass
class Options:
    """Runtime options controlling audio extraction, slide selection, and PDF export."""

    out_dir: Path | None = None
    audio_only: bool = False
    slides_only: bool = False
    bitrate: str = "64k"
    audio_format: str = "mp3"
    interval: float = 5.0
    width: int = 1280
    threshold: float = 0.20
    min_stable_sec: float = 5.0
    dedup_threshold: float = 0.08
    max_slides: int = 120
    ignore_region: Region | None = None
    jpeg_quality: int = 82
    ocr: bool = False
    ocr_langs: str = "auto"
    ocr_md: bool = False
    max_mb: int = 190
    jobs: int = 2
    overwrite: bool = False
    hwaccel: bool = True
    keyframes_only: bool = True
    dry_run: bool = False
    json_output: bool = False
    verbose: bool = False
