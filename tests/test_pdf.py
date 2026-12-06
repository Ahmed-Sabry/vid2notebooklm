"""Tests for timestamp stamping and PDF generation."""

from __future__ import annotations

from pathlib import Path

from PIL import Image

from vid2notebooklm.config import Options
from vid2notebooklm.pdf import build_slides_pdf, format_timestamp, stamp_frame, write_ocr_markdown


def test_format_timestamp() -> None:
    assert format_timestamp(0) == "00:00"
    assert format_timestamp(65) == "01:05"
    assert format_timestamp(3661) == "1:01:01"


def test_stamp_frame_adds_banner_without_cropping() -> None:
    img = Image.new("RGB", (640, 360), (40, 80, 120))
    stamped = stamp_frame(img, 125.0, index=2, total=10)
    assert stamped.size[0] == 640
    assert stamped.size[1] > 360
    assert stamped.getpixel((10, 10)) == (40, 80, 120)


def test_build_slides_pdf_empty_and_valid_output(tmp_path: Path) -> None:
    opts = Options()
    assert build_slides_pdf([], tmp_path, "empty", opts) == []

    frames: list[tuple[float, Path]] = []
    for idx, color in enumerate([(220, 40, 40), (40, 180, 60)]):
        p = tmp_path / f"page_{idx}.jpg"
        Image.new("RGB", (400, 240), color).save(p, "JPEG")
        frames.append((idx * 10.0, p))

    pdfs = build_slides_pdf(
        frames,
        tmp_path,
        "lesson",
        opts,
        ocr_texts=["Außenspiegel und Verkehrsbeobachtung", "Abbiegen (Step 2)"],
    )
    assert len(pdfs) == 1
    assert pdfs[0].name == "lesson - slides.pdf"
    raw = pdfs[0].read_bytes()
    assert raw.startswith(b"%PDF-1.4")
    assert b"/BaseFont /Helvetica" in raw
    assert b"/Encoding /WinAnsiEncoding" in raw
    assert b"Timestamp  00:00" in raw
    assert b"3 Tr" in raw
    assert "Außenspiegel und Verkehrsbeobachtung".encode("cp1252") in raw
    assert b"Abbiegen \\(Step 2\\)" in raw

    md_path = write_ocr_markdown(
        frames,
        ["الانعطاف يمينا - Rechts abbiegen", "Check mirrors & blind spot"],
        tmp_path,
        "lesson",
    )
    assert md_path is not None
    assert md_path.name == "lesson - slides.md"
    md_text = md_path.read_text(encoding="utf-8")
    assert "الانعطاف يمينا - Rechts abbiegen" in md_text
    assert "## Slide 2 / 2 (00:10)" in md_text
