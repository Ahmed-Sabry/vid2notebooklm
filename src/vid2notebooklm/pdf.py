"""Timestamp annotation and PDF assembly for selected slide/whiteboard frames."""

from __future__ import annotations

import contextlib
import math
import os
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from vid2notebooklm.config import Options

_BANNER_HEIGHT = 32
_BANNER_BG = (24, 24, 27)
_BANNER_FG = (244, 244, 245)


def format_timestamp(seconds: float) -> str:
    """Format seconds as `MM:SS` or `H:MM:SS`."""
    total = max(0, int(round(seconds)))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def _load_font(size: int = 16) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def stamp_frame(
    img: Image.Image, timestamp_sec: float, index: int, total: int
) -> Image.Image:
    """Append a bottom timestamp footer bar below `img` without covering its content."""
    rgb = img.convert("RGB")
    w, h = rgb.size
    canvas = Image.new("RGB", (w, h + _BANNER_HEIGHT), _BANNER_BG)
    canvas.paste(rgb, (0, 0))

    draw = ImageDraw.Draw(canvas)
    font = _load_font(16)
    label = f"Timestamp  {format_timestamp(timestamp_sec)}   |   Slide {index} / {total}"
    draw.text((14, h + 7), label, fill=_BANNER_FG, font=font)
    return canvas


def _save_pdf_chunk(
    slides: list[tuple[float, Path]],
    dest_path: Path,
    total_slides: int,
    start_index: int,
    jpeg_quality: int,
) -> None:
    tmp_path = dest_path.parent / f".tmp-{os.getpid()}-{dest_path.name}"
    pages: list[Image.Image] = []
    try:
        for offset, (ts, frame_path) in enumerate(slides):
            with Image.open(frame_path) as raw:
                pages.append(stamp_frame(raw, ts, start_index + offset, total_slides))
        pages[0].save(
            tmp_path,
            "PDF",
            save_all=True,
            append_images=pages[1:],
            resolution=100.0,
            quality=jpeg_quality,
        )
        tmp_path.replace(dest_path)
    finally:
        for page in pages:
            page.close()
        if tmp_path.exists():
            with contextlib.suppress(OSError):
                tmp_path.unlink()


def build_slides_pdf(
    slides: list[tuple[float, Path]],
    out_dir: Path,
    stem: str,
    opts: Options,
) -> list[Path]:
    """Assemble selected frames into one or more PDFs under `opts.max_mb`."""
    if not slides:
        return []

    total = len(slides)
    single_dest = out_dir / f"{stem} - slides.pdf"
    _save_pdf_chunk(slides, single_dest, total, 1, opts.jpeg_quality)

    max_bytes = opts.max_mb * 1_000_000
    size = single_dest.stat().st_size
    if size <= max_bytes or total == 1:
        return [single_dest]

    n_parts = max(2, math.ceil(size / (max_bytes * 0.90)))
    chunk_len = max(1, math.ceil(total / n_parts))
    single_dest.unlink(missing_ok=True)

    outputs: list[Path] = []
    for part_idx, start in enumerate(range(0, total, chunk_len), start=1):
        chunk = slides[start : start + chunk_len]
        part_dest = out_dir / f"{stem} - slides part {part_idx}.pdf"
        _save_pdf_chunk(chunk, part_dest, total, start + 1, opts.jpeg_quality)
        outputs.append(part_dest)
    return outputs
