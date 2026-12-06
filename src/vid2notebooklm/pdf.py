"""Timestamp annotation and PDF assembly for selected slide/whiteboard frames."""

from __future__ import annotations

import contextlib
import io
import math
import os
import uuid
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from vid2notebooklm.config import Options
from vid2notebooklm.ffmpeg import replace_with_retry

_BANNER_HEIGHT = 32
_BANNER_BG = (24, 24, 27)
_BANNER_FG = (244, 244, 245)
_PT_PER_PX = 0.72  # 72 pt/in at 100 DPI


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


def _pdf_winansi_literal(text: str) -> bytes:
    """Encode `text` as a PDF literal string in WinAnsiEncoding (cp1252)."""
    cleaned = text.replace("\r", " ").replace("\n", " ")
    raw = cleaned.encode("cp1252", errors="ignore")
    escaped = raw.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")
    return b"(" + escaped + b")"


def _encode_jpeg(frame_path: Path, quality: int) -> tuple[bytes, int, int]:
    with Image.open(frame_path) as raw:
        rgb = raw.convert("RGB")
        w, h = rgb.size
        buf = io.BytesIO()
        rgb.save(buf, format="JPEG", quality=quality, optimize=True)
        return buf.getvalue(), w, h


def _build_page_stream(
    pw: float,
    ph: float,
    bh: float,
    footer_text: str,
    ocr_text: str,
) -> bytes:
    img_h = ph - bh
    lines: list[bytes] = [
        f"q {pw:.2f} 0 0 {img_h:.2f} 0 {bh:.2f} cm /Im1 Do Q".encode("ascii"),
        b"0.094 0.094 0.106 rg",
        f"0 0 {pw:.2f} {bh:.2f} re f".encode("ascii"),
        b"BT /F1 11 Tf 0.957 0.957 0.961 rg 12 7.5 Td "
        + _pdf_winansi_literal(footer_text)
        + b" Tj ET",
    ]
    ocr_lines = [ln.strip() for ln in ocr_text.splitlines() if ln.strip()]
    winansi_lines = [ln for ln in ocr_lines if ln.encode("cp1252", errors="ignore").strip()]
    if winansi_lines:
        top_y = max(bh + 12.0, ph - 16.0)
        lines.append(f"BT /F1 9 Tf 3 Tr 12 {top_y:.2f} Td 12 TL".encode("ascii"))
        for ln in winansi_lines:
            lines.append(_pdf_winansi_literal(ln) + b" Tj T*")
        lines.append(b"ET")
    return b"\n".join(lines)


def _write_pdf_document(
    slides: list[tuple[float, Path]],
    ocr_chunk: list[str],
    dest_path: Path,
    total_slides: int,
    start_index: int,
    jpeg_quality: int,
) -> None:
    """Write a PDF 1.4 document containing JPEG slide images + selectable text."""
    objects: dict[int, bytes] = {}
    objects[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objects[3] = (
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
        b"/Encoding /WinAnsiEncoding >>"
    )

    page_ids: list[int] = []
    next_id = 4
    for offset, (ts, frame_path) in enumerate(slides):
        slide_num = start_index + offset
        jpg_bytes, img_w, img_h = _encode_jpeg(frame_path, jpeg_quality)
        pw = img_w * _PT_PER_PX
        bh = _BANNER_HEIGHT * _PT_PER_PX
        ph = img_h * _PT_PER_PX + bh

        footer = (
            f"Timestamp  {format_timestamp(ts)}   |   "
            f"Slide {slide_num} / {total_slides}   |   Video frame"
        )
        ocr_text = ocr_chunk[offset] if offset < len(ocr_chunk) else ""
        stream_bytes = _build_page_stream(pw, ph, bh, footer, ocr_text)

        img_id = next_id
        cont_id = next_id + 1
        page_id = next_id + 2
        next_id += 3

        objects[img_id] = (
            f"<< /Type /XObject /Subtype /Image /Width {img_w} /Height {img_h} "
            f"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode "
            f"/Length {len(jpg_bytes)} >>\nstream\n".encode("ascii")
            + jpg_bytes
            + b"\nendstream"
        )
        objects[cont_id] = (
            f"<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii")
            + stream_bytes
            + b"\nendstream"
        )
        objects[page_id] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {pw:.2f} {ph:.2f}] "
            f"/Resources << /Font << /F1 3 0 R >> /XObject << /Im1 {img_id} 0 R >> >> "
            f"/Contents {cont_id} 0 R >>"
        ).encode("ascii")
        page_ids.append(page_id)

    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects[2] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode("ascii")

    tmp_path = dest_path.parent / f".tmp-{os.getpid()}-{uuid.uuid4().hex[:8]}-{dest_path.name}"
    try:
        out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets: dict[int, int] = {}
        for obj_id in range(1, next_id):
            offsets[obj_id] = len(out)
            out.extend(f"{obj_id} 0 obj\n".encode("ascii"))
            out.extend(objects[obj_id])
            out.extend(b"\nendobj\n")

        xref_offset = len(out)
        out.extend(f"xref\n0 {next_id}\n".encode("ascii"))
        out.extend(b"0000000000 65535 f \n")
        for obj_id in range(1, next_id):
            out.extend(f"{offsets[obj_id]:010d} 00000 n \n".encode("ascii"))

        out.extend(
            (
                f"trailer\n<< /Size {next_id} /Root 1 0 R >>\n"
                f"startxref\n{xref_offset}\n%%EOF\n"
            ).encode("ascii")
        )
        tmp_path.write_bytes(out)
        replace_with_retry(tmp_path, dest_path)
    finally:
        if tmp_path.exists():
            with contextlib.suppress(OSError):
                tmp_path.unlink()


def build_slides_pdf(
    slides: list[tuple[float, Path]],
    out_dir: Path,
    stem: str,
    opts: Options,
    ocr_texts: list[str] | None = None,
) -> list[Path]:
    """Assemble selected frames into one or more searchable PDFs under `opts.max_mb`."""
    if not slides:
        return []

    total = len(slides)
    texts = ocr_texts if ocr_texts is not None else [""] * total
    single_dest = out_dir / f"{stem} - slides.pdf"
    _write_pdf_document(slides, texts, single_dest, total, 1, opts.jpeg_quality)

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
        text_chunk = texts[start : start + chunk_len]
        part_dest = out_dir / f"{stem} - slides part {part_idx}.pdf"
        _write_pdf_document(chunk, text_chunk, part_dest, total, start + 1, opts.jpeg_quality)
        outputs.append(part_dest)
    return outputs


def write_ocr_markdown(
    slides: list[tuple[float, Path]],
    ocr_texts: list[str],
    out_dir: Path,
    stem: str,
) -> Path | None:
    """Write a UTF-8 Markdown sidecar preserving Unicode OCR text across all scripts."""
    if not slides:
        return None
    total = len(slides)
    sections = [f"# {stem} — Slides & Whiteboard Notes\n"]
    has_text = False
    for idx, (ts, _path) in enumerate(slides, start=1):
        text = ocr_texts[idx - 1].strip() if idx - 1 < len(ocr_texts) else ""
        if text:
            has_text = True
        body = text if text else "_(no readable text detected)_"
        sections.append(f"## Slide {idx} / {total} ({format_timestamp(ts)})\n\n{body}\n")

    if not has_text:
        return None

    dest = out_dir / f"{stem} - slides.md"
    tmp_path = out_dir / f".tmp-{os.getpid()}-{uuid.uuid4().hex[:8]}-{dest.name}"
    try:
        tmp_path.write_text("\n".join(sections), encoding="utf-8")
        replace_with_retry(tmp_path, dest)
    finally:
        if tmp_path.exists():
            with contextlib.suppress(OSError):
                tmp_path.unlink()
    return dest
