"""Tests for slide and completed-whiteboard frame selection."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

from vid2notebooklm.config import Options, parse_region
from vid2notebooklm.slides import compute_signature, select_key_frames


def _save_slide(
    path: Path,
    bg: tuple[int, int, int],
    rects: list[tuple[tuple[int, int, int, int], tuple[int, int, int]]] | None = None,
) -> Path:
    img = Image.new("RGB", (320, 180), bg)
    if rects:
        draw = ImageDraw.Draw(img)
        for box, color in rects:
            draw.rectangle(box, fill=color)
    img.save(path, "JPEG")
    return path


def test_slide_transition_emits_settled_frame(tmp_path: Path) -> None:
    s1 = _save_slide(tmp_path / "f1.jpg", (20, 40, 120), [((20, 20, 280, 140), (240, 240, 240))])
    s2 = _save_slide(tmp_path / "f2.jpg", (20, 120, 40), [((30, 30, 290, 150), (255, 220, 100))])
    frames = [
        (0.0, s1),
        (5.0, s1),
        (10.0, s2),
        (15.0, s2),
    ]
    opts = Options(interval=5.0, min_stable_sec=5.0)
    selected = select_key_frames(frames, opts)
    assert [ts for ts, _ in selected] == [5.0, 15.0]


def test_gradual_whiteboard_captures_completed_drawing(tmp_path: Path) -> None:
    white = (245, 245, 245)
    black = (20, 20, 20)
    strokes = [
        [((20, 20, 70, 50), black)],
        [((20, 20, 70, 50), black), ((80, 20, 140, 50), black)],
        [((20, 20, 70, 50), black), ((80, 20, 140, 50), black), ((20, 70, 120, 100), black)],
        [
            ((20, 20, 70, 50), black),
            ((80, 20, 140, 50), black),
            ((20, 70, 120, 100), black),
            ((160, 20, 230, 80), black),
        ],
        [
            ((20, 20, 70, 50), black),
            ((80, 20, 140, 50), black),
            ((20, 70, 120, 100), black),
            ((160, 20, 230, 80), black),
            ((160, 100, 240, 155), black),
        ],
        [
            ((20, 20, 70, 50), black),
            ((80, 20, 140, 50), black),
            ((20, 70, 120, 100), black),
            ((160, 20, 230, 80), black),
            ((160, 100, 240, 155), black),
        ],
    ]
    next_slide = _save_slide(tmp_path / "next.jpg", (30, 30, 140), [((40, 40, 280, 140), white)])
    frames: list[tuple[float, Path]] = []
    for idx, rect_list in enumerate(strokes):
        p = _save_slide(tmp_path / f"wb_{idx}.jpg", white, rect_list)
        frames.append((idx * 5.0, p))
    frames.append((30.0, next_slide))
    frames.append((35.0, next_slide))

    opts = Options(interval=5.0, min_stable_sec=5.0, threshold=0.25)
    selected = select_key_frames(frames, opts)
    assert [p.name for _, p in selected] == ["wb_5.jpg", "next.jpg"]


def test_continuous_motion_filtered_out(tmp_path: Path) -> None:
    frames: list[tuple[float, Path]] = []
    for idx in range(6):
        rects = [
            ((idx * 40, 10, idx * 40 + 70, 170), (255, 255, 255)),
            ((260 - idx * 40, 30, 310 - idx * 40, 150), (200, 40, 40)),
        ]
        p = _save_slide(tmp_path / f"drive_{idx}.jpg", (30, 30, 30), rects)
        frames.append((idx * 5.0, p))

    opts = Options(interval=5.0, min_stable_sec=5.0, threshold=0.20)
    selected = select_key_frames(frames, opts)
    assert selected == []


def test_ignore_region_masks_webcam_motion(tmp_path: Path) -> None:
    base_rects = [((20, 20, 200, 150), (240, 240, 240))]
    f1 = _save_slide(
        tmp_path / "cam1.jpg",
        (30, 60, 90),
        [*base_rects, ((240, 10, 315, 80), (10, 10, 10))],
    )
    f2 = _save_slide(
        tmp_path / "cam2.jpg",
        (30, 60, 90),
        [*base_rects, ((240, 10, 315, 80), (250, 200, 180))],
    )
    frames = [(0.0, f1), (5.0, f2), (10.0, f1), (15.0, f2)]
    opts = Options(
        interval=5.0,
        min_stable_sec=5.0,
        threshold=0.05,
        ignore_region=parse_region("0.74,0.0,0.26,0.46"),
    )
    selected = select_key_frames(frames, opts)
    assert len(selected) == 1


def test_blank_frames_skipped_and_revisited_slides_deduplicated(tmp_path: Path) -> None:
    blank = _save_slide(tmp_path / "blank.jpg", (0, 0, 0))
    s1 = _save_slide(tmp_path / "s1.jpg", (240, 240, 240), [((20, 20, 150, 150), (10, 10, 200))])
    s2 = _save_slide(tmp_path / "s2.jpg", (240, 240, 240), [((170, 20, 300, 150), (200, 10, 10))])

    frames = [
        (0.0, blank),
        (5.0, s1),
        (10.0, s1),
        (15.0, s2),
        (20.0, s2),
        (25.0, s1),
        (30.0, s1),
    ]
    opts = Options(interval=5.0, min_stable_sec=5.0)
    selected = select_key_frames(frames, opts)
    assert [p.name for _, p in selected] == ["s1.jpg", "s2.jpg"]


def test_max_slides_cap_preserves_first_and_last(tmp_path: Path) -> None:
    frames: list[tuple[float, Path]] = []
    for i in range(6):
        # Distinct quadrant patterns so none are deduplicated.
        x = (i % 3) * 100 + 10
        y = (i // 3) * 85 + 10
        p = _save_slide(
            tmp_path / f"u_{i}.jpg", (240, 240, 240), [((x, y, x + 80, y + 70), (15, 15, 15))]
        )
        frames.append((i * 10.0, p))
        frames.append((i * 10.0 + 5.0, p))

    opts = Options(interval=5.0, min_stable_sec=5.0, max_slides=3)
    selected = select_key_frames(frames, opts)
    assert len(selected) == 3
    assert selected[0][1].name == "u_0.jpg"
    assert selected[-1][1].name == "u_5.jpg"


def test_blank_frame_ignores_webcam_corner_and_detects_thin_whiteboard_strokes(
    tmp_path: Path,
) -> None:
    region = parse_region("0.72,0.0,0.28,0.40")
    # Pure black main screen with bright webcam corner inside --ignore-region must be skipped.
    black_cam = _save_slide(
        tmp_path / "black_cam.jpg",
        (0, 0, 0),
        [((240, 10, 315, 70), (240, 220, 200))],
    )
    assert compute_signature(black_cam, ignore_region=None).is_blank is False
    assert compute_signature(black_cam, ignore_region=region).is_blank is True

    wb_title = _save_slide(
        tmp_path / "wb0.jpg",
        (245, 245, 245),
        [((20, 12, 160, 28), (30, 30, 30))],
    )
    # Add thin dark pen strokes across the whiteboard.
    wb_drawn_img = Image.open(wb_title).convert("RGB")
    draw = ImageDraw.Draw(wb_drawn_img)
    for y in (48, 76, 104, 132, 156):
        draw.line([(30, y), (210, y)], fill=(15, 15, 15), width=3)
    wb_drawn = tmp_path / "wb1.jpg"
    wb_drawn_img.save(wb_drawn, "JPEG")

    frames = [
        (0.0, black_cam),
        (5.0, black_cam),
        (10.0, wb_title),
        (15.0, wb_title),
        (20.0, wb_drawn),
        (25.0, wb_drawn),
    ]
    opts = Options(
        interval=5.0,
        min_stable_sec=5.0,
        threshold=0.18,
        ignore_region=region,
    )
    selected = select_key_frames(frames, opts)
    assert [p.name for _, p in selected] == ["wb0.jpg", "wb1.jpg"]
