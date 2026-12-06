"""Grid-based perceptual slide & completed-whiteboard frame selection."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from vid2notebooklm.config import Options, Region

_THUMB_W = 64
_THUMB_H = 36
_GRID_COLS = 8
_GRID_ROWS = 6
_CELL_W = _THUMB_W // _GRID_COLS
_CELL_H = _THUMB_H // _GRID_ROWS


@dataclass(frozen=True)
class FrameSig:
    """Compact grayscale grid signature of a video frame."""

    cells: tuple[bytes, ...]
    active_indices: tuple[int, ...]
    is_blank: bool


def _cell_overlaps_region(col: int, row: int, region: Region) -> bool:
    cx0 = col / _GRID_COLS
    cx1 = (col + 1) / _GRID_COLS
    cy0 = row / _GRID_ROWS
    cy1 = (row + 1) / _GRID_ROWS
    rx0, ry0 = region.x, region.y
    rx1, ry1 = region.x + region.w, region.y + region.h
    return cx0 < rx1 and cx1 > rx0 and cy0 < ry1 and cy1 > ry0


def compute_signature(
    image_or_path: Path | Image.Image, ignore_region: Region | None = None
) -> FrameSig:
    """Compute a compact 8x6 grid signature for a frame image."""
    if isinstance(image_or_path, Image.Image):
        gray = image_or_path.convert("L").resize((_THUMB_W, _THUMB_H), Image.Resampling.BILINEAR)
    else:
        with Image.open(image_or_path) as img:
            gray = img.convert("L").resize((_THUMB_W, _THUMB_H), Image.Resampling.BILINEAR)

    raw = gray.tobytes()

    cells: list[bytes] = []
    active: list[int] = []
    for row in range(_GRID_ROWS):
        for col in range(_GRID_COLS):
            idx = row * _GRID_COLS + col
            x0 = col * _CELL_W
            y0 = row * _CELL_H
            cell_bytes = bytearray()
            for dy in range(_CELL_H):
                start = (y0 + dy) * _THUMB_W + x0
                cell_bytes.extend(raw[start : start + _CELL_W])
            cells.append(bytes(cell_bytes))
            if ignore_region is None or not _cell_overlaps_region(col, row, ignore_region):
                active.append(idx)

    if not active:
        active = list(range(len(cells)))
    lo = min(min(cells[i]) for i in active)
    hi = max(max(cells[i]) for i in active)
    is_blank = (hi - lo) < 12
    return FrameSig(cells=tuple(cells), active_indices=tuple(active), is_blank=is_blank)


def changed_cell_ratio(
    a: FrameSig,
    b: FrameSig,
    pixel_tol: int = 18,
    stroke_pixel_tol: int = 24,
    stroke_pixel_frac: float = 0.12,
) -> float:
    """Return the fraction of unmasked grid cells with significant scene or stroke change."""
    active = a.active_indices
    if not active:
        return 0.0
    changed = 0
    for idx in active:
        ca = a.cells[idx]
        cb = b.cells[idx]
        total_diff = 0
        stroke_pixels = 0
        for p, q in zip(ca, cb, strict=True):
            diff = abs(p - q)
            total_diff += diff
            if diff >= stroke_pixel_tol:
                stroke_pixels += 1
        n = len(ca)
        if (total_diff / n) > pixel_tol or (stroke_pixels / n) >= stroke_pixel_frac:
            changed += 1
    return changed / len(active)


def _subsample(
    items: list[tuple[float, Path]], max_items: int
) -> list[tuple[float, Path]]:
    """Evenly subsample `items` down to `max_items`, keeping first and last."""
    if max_items <= 0 or len(items) <= max_items:
        return items
    if max_items == 1:
        return [items[0]]
    step = (len(items) - 1) / (max_items - 1)
    indices = [round(i * step) for i in range(max_items)]
    return [items[idx] for idx in indices]


def select_key_frames(
    frames: list[tuple[float, Path]], opts: Options
) -> list[tuple[float, Path]]:
    """Select settled slides and completed whiteboard frames from sampled frames."""
    if not frames:
        return []

    non_blank: list[tuple[float, Path, FrameSig]] = []
    for ts, path in frames:
        sig = compute_signature(path, ignore_region=opts.ignore_region)
        if not sig.is_blank:
            non_blank.append((ts, path, sig))

    if not non_blank:
        return []

    if opts.min_stable_sec > 0 and opts.interval > 0:
        min_frames = max(1, int(round(opts.min_stable_sec / opts.interval)) + 1)
    else:
        min_frames = 1

    candidates: list[tuple[float, Path, FrameSig]] = []
    last_emitted_ts: float | None = None

    def emit(item: tuple[float, Path, FrameSig]) -> None:
        nonlocal last_emitted_ts
        if last_emitted_ts != item[0]:
            candidates.append(item)
            last_emitted_ts = item[0]

    seg_anchor = non_blank[0]
    seg_last = non_blank[0]
    prev_item = non_blank[0]
    seg_count = 1
    board_checkpoint = max(opts.threshold * 1.6, 0.35)

    for curr in non_blank[1:]:
        diff_from_last = changed_cell_ratio(curr[2], seg_last[2])
        if diff_from_last >= opts.threshold:
            if seg_count >= min_frames:
                emit(seg_last)
            seg_anchor = curr
            seg_last = curr
            prev_item = curr
            seg_count = 1
        else:
            seg_last = curr
            seg_count += 1
            diff_from_anchor = changed_cell_ratio(curr[2], seg_anchor[2])
            diff_from_prev = changed_cell_ratio(curr[2], prev_item[2])
            if (
                seg_count >= min_frames
                and diff_from_anchor >= board_checkpoint
                and diff_from_prev < 0.05
            ):
                emit(curr)
                seg_anchor = curr
            prev_item = curr

    if seg_count >= min_frames:
        emit(seg_last)

    # Deduplicate repeated slides (e.g. presenter flipping back to an earlier slide).
    kept: list[tuple[float, Path, FrameSig]] = []
    for cand in candidates:
        if any(changed_cell_ratio(cand[2], k[2]) < opts.dedup_threshold for k in kept):
            continue
        kept.append(cand)

    selected = [(ts, path) for ts, path, _sig in kept]
    return _subsample(selected, opts.max_slides)
