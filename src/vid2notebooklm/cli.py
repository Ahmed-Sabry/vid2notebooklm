"""Command-line interface and parallel batch runner for vid2notebooklm."""

from __future__ import annotations

import argparse
import re
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

from vid2notebooklm import __version__
from vid2notebooklm.config import (
    NOTEBOOKLM_MAX_SOURCES,
    VIDEO_EXTENSIONS,
    Options,
    parse_region,
)
from vid2notebooklm.ffmpeg import FFmpegError, check_ffmpeg, extract_audio, sample_frames
from vid2notebooklm.pdf import build_slides_pdf
from vid2notebooklm.slides import select_key_frames


@dataclass(frozen=True)
class VideoResult:
    """Result summary for one processed video."""

    video: Path
    audio_files: list[Path]
    pdf_files: list[Path]
    slide_count: int
    skipped_audio: bool
    skipped_pdf: bool
    elapsed_sec: float


def _natural_key(path: Path) -> list[int | str]:
    parts = re.split(r"(\d+)", path.name.lower())
    return [int(p) if p.isdigit() else p for p in parts]


def discover_videos(inputs: list[Path]) -> list[Path]:
    """Resolve file and directory arguments into a deduplicated, naturally sorted video list."""
    found: list[Path] = []
    seen: set[Path] = set()
    for item in inputs:
        resolved = item.expanduser().resolve()
        if resolved.is_file():
            if resolved.suffix.lower() in VIDEO_EXTENSIONS and resolved not in seen:
                seen.add(resolved)
                found.append(resolved)
        elif resolved.is_dir():
            children = sorted(
                (
                    p
                    for p in resolved.iterdir()
                    if p.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS
                ),
                key=_natural_key,
            )
            for child in children:
                if child not in seen:
                    seen.add(child)
                    found.append(child)
        else:
            raise FileNotFoundError(f"Input path not found: {item}")
    return found


def resolve_out_dir(inputs: list[Path], out_arg: Path | None) -> Path:
    """Pick the default output directory `<first_input_dir>/notebooklm` if not supplied."""
    if out_arg is not None:
        return out_arg.expanduser().resolve()
    first = inputs[0].expanduser().resolve()
    base = first if first.is_dir() else first.parent
    return base / "notebooklm"


def _existing_audio(out_dir: Path, stem: str, ext: str) -> list[Path]:
    single = out_dir / f"{stem}.{ext}"
    if single.is_file() and single.stat().st_size > 0:
        return [single]
    parts = sorted(
        (p for p in out_dir.glob(f"{stem} - part *.{ext}") if p.is_file() and p.stat().st_size > 0),
        key=_natural_key,
    )
    return parts


def _existing_pdfs(out_dir: Path, stem: str) -> list[Path]:
    single = out_dir / f"{stem} - slides.pdf"
    if single.is_file() and single.stat().st_size > 0:
        return [single]
    parts = sorted(
        (
            p
            for p in out_dir.glob(f"{stem} - slides part *.pdf")
            if p.is_file() and p.stat().st_size > 0
        ),
        key=_natural_key,
    )
    return parts


def _human_mb(paths: list[Path]) -> str:
    total = sum(p.stat().st_size for p in paths if p.is_file())
    return f"{total / 1_000_000:.1f} MB"


def process_video(video_path: Path, out_dir: Path, opts: Options) -> VideoResult:
    """Convert one video into audio and/or slide PDF outputs."""
    started = time.monotonic()
    stem = video_path.stem
    audio_files: list[Path] = []
    pdf_files: list[Path] = []
    slide_count = 0
    skipped_audio = False
    skipped_pdf = False

    if not opts.slides_only:
        existing = [] if opts.overwrite else _existing_audio(out_dir, stem, opts.audio_format)
        if existing:
            audio_files = existing
            skipped_audio = True
        else:
            audio_files = extract_audio(video_path, out_dir, stem, opts)

    if not opts.audio_only:
        existing_pdf = [] if opts.overwrite else _existing_pdfs(out_dir, stem)
        if existing_pdf:
            pdf_files = existing_pdf
            skipped_pdf = True
        else:
            with tempfile.TemporaryDirectory(prefix="v2nlm-") as tmp_str:
                frames = sample_frames(video_path, Path(tmp_str), opts)
                selected = select_key_frames(frames, opts)
                slide_count = len(selected)
                if selected:
                    pdf_files = build_slides_pdf(selected, out_dir, stem, opts)

    return VideoResult(
        video=video_path,
        audio_files=audio_files,
        pdf_files=pdf_files,
        slide_count=slide_count,
        skipped_audio=skipped_audio,
        skipped_pdf=skipped_pdf,
        elapsed_sec=time.monotonic() - started,
    )


def build_parser() -> argparse.ArgumentParser:
    """Create the CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="vid2notebooklm",
        description=(
            "Convert course/lecture videos into NotebookLM-ready audio (.mp3) and "
            "timestamped slide/whiteboard PDFs under 200 MB."
        ),
        epilog=(
            "Examples:\n"
            "  vid2notebooklm lecture.mp4\n"
            "  vid2notebooklm ~/Downloads/course -o ~/Downloads/course/notebooklm -j 4\n"
            "  vid2notebooklm lecture.mp4 --ignore-region 0.72,0.0,0.28,0.30"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("inputs", nargs="+", type=Path, help="Video file(s) or folder(s)")
    parser.add_argument("-o", "--out", dest="out_dir", type=Path, help="Output folder")

    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--audio-only", action="store_true", help="Extract audio only")
    mode.add_argument("--slides-only", action="store_true", help="Build slide PDFs only")

    parser.add_argument("--bitrate", default="64k", help="Audio bitrate (default: 64k)")
    parser.add_argument(
        "--audio-format",
        choices=("mp3", "m4a"),
        default="mp3",
        help="Audio format (default: mp3)",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=5.0,
        help="Frame sample interval in seconds (default: 5.0)",
    )
    parser.add_argument(
        "--width", type=int, default=1280, help="Max slide width in px (default: 1280)"
    )
    parser.add_argument(
        "--threshold",
        type=float,
        default=0.20,
        help="Changed grid-cell ratio to trigger new segment (default: 0.20)",
    )
    parser.add_argument(
        "--min-stable-sec",
        type=float,
        default=5.0,
        help="Min stable seconds to keep a segment; 0 keeps all changes (default: 5.0)",
    )
    parser.add_argument(
        "--dedup-threshold",
        type=float,
        default=0.08,
        help="Diff ratio below which repeated slides are dropped (default: 0.08)",
    )
    parser.add_argument(
        "--max-slides",
        type=int,
        default=120,
        help="Max slides per PDF, 0 for unlimited (default: 120)",
    )
    parser.add_argument(
        "--ignore-region",
        default=None,
        help="Normalized 'x,y,w,h' box to ignore (e.g. webcam overlay)",
    )
    parser.add_argument(
        "--jpeg-quality",
        type=int,
        default=82,
        help="JPEG quality inside PDF 1-95 (default: 82)",
    )
    parser.add_argument(
        "--max-mb",
        type=int,
        default=190,
        help="Max output file size in MB before splitting (default: 190)",
    )
    parser.add_argument(
        "-j", "--jobs", type=int, default=2, help="Parallel worker count (default: 2)"
    )
    parser.add_argument(
        "--overwrite", action="store_true", help="Overwrite existing output files"
    )
    parser.add_argument(
        "--no-hwaccel", action="store_true", help="Disable hardware video decoding"
    )
    parser.add_argument(
        "--all-frames",
        action="store_true",
        help="Decode all frames instead of keyframes only (slower, for sparse-keyframe recordings)",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="List discovered videos without converting"
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="Verbose logging")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def parse_options(argv: list[str] | None = None) -> tuple[list[Path], Options]:
    """Parse CLI arguments into `(inputs, Options)` with validation."""
    parser = build_parser()
    ns = parser.parse_args(argv)

    if ns.interval <= 0:
        parser.error("--interval must be > 0")
    if ns.width < 160:
        parser.error("--width must be >= 160")
    if not (0.0 < ns.threshold <= 1.0):
        parser.error("--threshold must be in (0.0, 1.0]")
    if ns.min_stable_sec < 0:
        parser.error("--min-stable-sec must be >= 0")
    if not (0.0 <= ns.dedup_threshold <= 1.0):
        parser.error("--dedup-threshold must be in [0.0, 1.0]")
    if ns.max_slides < 0:
        parser.error("--max-slides must be >= 0")
    if not (1 <= ns.jpeg_quality <= 95):
        parser.error("--jpeg-quality must be in [1, 95]")
    if ns.max_mb < 1 or ns.max_mb > 200:
        parser.error("--max-mb must be in [1, 200]")
    if ns.jobs < 1:
        parser.error("--jobs must be >= 1")

    region = None
    if ns.ignore_region is not None:
        try:
            region = parse_region(ns.ignore_region)
        except ValueError as exc:
            parser.error(f"--ignore-region: {exc}")

    opts = Options(
        out_dir=ns.out_dir,
        audio_only=ns.audio_only,
        slides_only=ns.slides_only,
        bitrate=ns.bitrate,
        audio_format=ns.audio_format,
        interval=ns.interval,
        width=ns.width,
        threshold=ns.threshold,
        min_stable_sec=ns.min_stable_sec,
        dedup_threshold=ns.dedup_threshold,
        max_slides=ns.max_slides,
        ignore_region=region,
        jpeg_quality=ns.jpeg_quality,
        max_mb=ns.max_mb,
        jobs=ns.jobs,
        overwrite=ns.overwrite,
        hwaccel=not ns.no_hwaccel,
        keyframes_only=not ns.all_frames,
        dry_run=ns.dry_run,
        verbose=ns.verbose,
    )
    return ns.inputs, opts


def _format_result(res: VideoResult, idx: int, total: int) -> str:
    parts: list[str] = []
    if res.audio_files:
        tag = "cached" if res.skipped_audio else _human_mb(res.audio_files)
        parts.append(f"audio: {len(res.audio_files)} file(s) ({tag})")
    if res.pdf_files:
        if res.skipped_pdf:
            parts.append(f"slides: cached ({_human_mb(res.pdf_files)})")
        else:
            parts.append(f"slides: {res.slide_count} pages ({_human_mb(res.pdf_files)})")
    elif not res.skipped_pdf and res.slide_count == 0:
        parts.append("slides: 0 stable slides")
    return f"[{idx}/{total}] {res.video.name} -> {', '.join(parts)} ({res.elapsed_sec:.1f}s)"


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    try:
        inputs, opts = parse_options(argv)
        videos = discover_videos(inputs)
    except FileNotFoundError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    if not videos:
        print("No video files found.", file=sys.stderr)
        return 2

    out_dir = resolve_out_dir(inputs, opts.out_dir)

    if opts.dry_run:
        print(f"Would process {len(videos)} video(s) into {out_dir}:")
        for idx, video in enumerate(videos, start=1):
            print(f"  {idx:02d}. {video}")
        return 0

    try:
        check_ffmpeg()
    except FFmpegError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    out_dir.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    results: list[VideoResult] = []
    failures: list[tuple[Path, str]] = []
    total = len(videos)

    if opts.jobs == 1 or total == 1:
        for idx, video in enumerate(videos, start=1):
            try:
                res = process_video(video, out_dir, opts)
                results.append(res)
                print(_format_result(res, idx, total))
            except Exception as exc:  # noqa: BLE001
                failures.append((video, str(exc)))
                print(f"[{idx}/{total}] FAILED {video.name}: {exc}", file=sys.stderr)
    else:
        with ThreadPoolExecutor(max_workers=min(opts.jobs, total)) as pool:
            future_map = {
                pool.submit(process_video, video, out_dir, opts): (idx, video)
                for idx, video in enumerate(videos, start=1)
            }
            for fut in as_completed(future_map):
                idx, video = future_map[fut]
                try:
                    res = fut.result()
                    results.append(res)
                    print(_format_result(res, idx, total))
                except Exception as exc:  # noqa: BLE001
                    failures.append((video, str(exc)))
                    print(f"[{idx}/{total}] FAILED {video.name}: {exc}", file=sys.stderr)

    all_outputs = [p for r in results for p in (*r.audio_files, *r.pdf_files)]
    total_mb = sum(p.stat().st_size for p in all_outputs if p.is_file()) / 1_000_000
    elapsed = time.monotonic() - started

    print(
        f"\nDone: {len(results)}/{total} video(s) -> {len(all_outputs)} file(s) "
        f"({total_mb:.1f} MB) in {elapsed:.1f}s -> {out_dir}"
    )
    if len(all_outputs) > NOTEBOOKLM_MAX_SOURCES:
        print(
            f"Note: {len(all_outputs)} files exceeds NotebookLM's {NOTEBOOKLM_MAX_SOURCES}-source "
            "limit per notebook; split across 2 notebooks if needed."
        )
    return 1 if failures else 0
