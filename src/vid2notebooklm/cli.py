"""Command-line interface and parallel batch runner for vid2notebooklm."""

from __future__ import annotations

import argparse
import contextlib
import glob
import importlib.resources
import json
import re
import shutil
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path

from vid2notebooklm import __version__
from vid2notebooklm.config import (
    NOTEBOOKLM_MAX_SOURCES,
    VIDEO_EXTENSIONS,
    Options,
    parse_region,
    validate_bitrate,
)
from vid2notebooklm.ffmpeg import (
    CancelledError,
    FFmpegError,
    check_ffmpeg,
    extract_audio,
    sample_frames,
)
from vid2notebooklm.ocr import extract_ocr_texts
from vid2notebooklm.pdf import build_slides_pdf, write_ocr_markdown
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
    md_files: list[Path] = field(default_factory=list)


ProgressCallback = Callable[[int, int, VideoResult | None, Path, str | None], None]
StageCallback = Callable[[Path, str], None]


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
    escaped = glob.escape(stem)
    parts = sorted(
        (
            p
            for p in out_dir.glob(f"{escaped} - part *.{ext}")
            if p.is_file() and p.stat().st_size > 0
        ),
        key=_natural_key,
    )
    return parts


def _existing_pdfs(out_dir: Path, stem: str) -> list[Path]:
    single = out_dir / f"{stem} - slides.pdf"
    if single.is_file() and single.stat().st_size > 0:
        return [single]
    escaped = glob.escape(stem)
    parts = sorted(
        (
            p
            for p in out_dir.glob(f"{escaped} - slides part *.pdf")
            if p.is_file() and p.stat().st_size > 0
        ),
        key=_natural_key,
    )
    return parts


def _human_mb(paths: list[Path]) -> str:
    total = sum(p.stat().st_size for p in paths if p.is_file())
    return f"{total / 1_000_000:.1f} MB"


def _assign_unique_stems(videos: list[Path]) -> dict[Path, str]:
    """Ensure distinct videos from different directories never collide case-insensitively."""
    stems: dict[Path, str] = {}
    used: dict[str, int] = {}
    for video in videos:
        base = video.stem
        key = base.casefold()
        count = used.get(key, 0) + 1
        used[key] = count
        stems[video] = base if count == 1 else f"{base} ({count})"
    return stems


def process_video(
    video_path: Path,
    out_dir: Path,
    opts: Options,
    stem: str | None = None,
    on_stage: StageCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> VideoResult:
    """Convert one video into audio and/or slide PDF outputs."""
    started = time.monotonic()
    effective_stem = stem or video_path.stem
    audio_files: list[Path] = []
    pdf_files: list[Path] = []
    md_files: list[Path] = []
    slide_count = 0
    skipped_audio = False
    skipped_pdf = False

    def _stage(label: str) -> None:
        if on_stage is not None:
            on_stage(video_path, label)

    if not opts.slides_only:
        existing = (
            [] if opts.overwrite else _existing_audio(out_dir, effective_stem, opts.audio_format)
        )
        if existing:
            audio_files = existing
            skipped_audio = True
        else:
            _stage("Extracting audio")
            audio_files = extract_audio(
                video_path, out_dir, effective_stem, opts, cancel_event=cancel_event
            )

    if not opts.audio_only:
        existing_pdf = [] if opts.overwrite else _existing_pdfs(out_dir, effective_stem)
        if existing_pdf:
            pdf_files = existing_pdf
            skipped_pdf = True
        else:
            with tempfile.TemporaryDirectory(
                prefix="v2nlm-", ignore_cleanup_errors=True
            ) as tmp_str:
                _stage("Sampling frames")
                frames = sample_frames(
                    video_path, Path(tmp_str), opts, cancel_event=cancel_event
                )
                _stage("Detecting slides")
                selected = select_key_frames(frames, opts)
                slide_count = len(selected)
                if selected:
                    ocr_texts: list[str] | None = None
                    if opts.ocr:
                        _stage("Running OCR")
                        ocr_texts = extract_ocr_texts(
                            [p for _, p in selected],
                            ocr_langs=opts.ocr_langs,
                            verbose=opts.verbose,
                            cancel_event=cancel_event,
                        )
                    _stage("Building PDF")
                    pdf_files = build_slides_pdf(
                        selected, out_dir, effective_stem, opts, ocr_texts=ocr_texts
                    )
                    if opts.ocr and opts.ocr_md and ocr_texts is not None:
                        md_path = write_ocr_markdown(selected, ocr_texts, out_dir, effective_stem)
                        if md_path is not None:
                            md_files.append(md_path)

    return VideoResult(
        video=video_path,
        audio_files=audio_files,
        pdf_files=pdf_files,
        slide_count=slide_count,
        skipped_audio=skipped_audio,
        skipped_pdf=skipped_pdf,
        elapsed_sec=time.monotonic() - started,
        md_files=md_files,
    )


def process_batch(
    videos: list[Path],
    out_dir: Path,
    opts: Options,
    on_progress: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
    on_stage: StageCallback | None = None,
) -> tuple[list[VideoResult], list[tuple[Path, str]]]:
    """Process a list of videos in parallel and report per-video progress."""
    out_dir.mkdir(parents=True, exist_ok=True)
    results: list[VideoResult] = []
    failures: list[tuple[Path, str]] = []
    total = len(videos)
    stem_map = _assign_unique_stems(videos)

    def _run_one(video: Path) -> VideoResult:
        if cancel_event is not None and cancel_event.is_set():
            raise CancelledError("Cancelled")
        return process_video(
            video,
            out_dir,
            opts,
            stem=stem_map[video],
            on_stage=on_stage,
            cancel_event=cancel_event,
        )

    if opts.jobs == 1 or total == 1:
        for idx, video in enumerate(videos, start=1):
            if cancel_event is not None and cancel_event.is_set():
                break
            try:
                res = _run_one(video)
                results.append(res)
                if on_progress is not None:
                    on_progress(idx, total, res, video, None)
            except CancelledError:
                break
            except Exception as exc:  # noqa: BLE001
                err = str(exc)
                failures.append((video, err))
                if on_progress is not None:
                    on_progress(idx, total, None, video, err)
    else:
        completed = 0
        with ThreadPoolExecutor(max_workers=min(opts.jobs, total)) as pool:
            future_map = {
                pool.submit(_run_one, video): video
                for video in videos
            }
            for fut in as_completed(future_map):
                video = future_map[fut]
                completed += 1
                try:
                    res = fut.result()
                    results.append(res)
                    if on_progress is not None:
                        on_progress(completed, total, res, video, None)
                except CancelledError:
                    continue
                except Exception as exc:  # noqa: BLE001
                    err = str(exc)
                    failures.append((video, err))
                    if on_progress is not None:
                        on_progress(completed, total, None, video, err)

    order = {v: i for i, v in enumerate(videos)}
    results.sort(key=lambda r: order.get(r.video, 0))
    return results, failures


def load_bundled_skill() -> str:
    """Return the bundled agent SKILL.md markdown text."""
    return (
        importlib.resources.files("vid2notebooklm")
        .joinpath("skill.md")
        .read_text(encoding="utf-8")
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
            "  vid2notebooklm                          # interactive terminal wizard\n"
            "  vid2notebooklm --gui                    # local web GUI in your browser\n"
            "  vid2notebooklm lecture.mp4              # convert with smart defaults\n"
            "  vid2notebooklm ~/Downloads/course -j 4 --max-slides 60\n"
            "  vid2notebooklm ~/Downloads/course --json"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "inputs",
        nargs="*",
        type=Path,
        help="Video file(s) or folder(s) (omit to launch interactive wizard)",
    )
    parser.add_argument("-o", "--out", dest="out_dir", type=Path, help="Output folder")

    launch = parser.add_mutually_exclusive_group()
    launch.add_argument(
        "-i", "--interactive", action="store_true", help="Launch interactive terminal wizard"
    )
    launch.add_argument("--gui", action="store_true", help="Launch local Web GUI in browser")
    launch.add_argument(
        "--print-skill",
        action="store_true",
        help="Print the bundled agent SKILL.md instructions and exit",
    )

    parser.add_argument("--port", type=int, default=0, help="Port for --gui (default: auto)")
    parser.add_argument(
        "--no-browser", action="store_true", help="With --gui, do not auto-open browser"
    )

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
        "--ocr",
        action="store_true",
        help="Embed searchable OCR text layer in slides PDF (Apple Vision on macOS or Tesseract)",
    )
    parser.add_argument(
        "--ocr-langs",
        default="auto",
        help="OCR language codes (comma-separated, e.g. en-US,de-DE or 'auto')",
    )
    parser.add_argument(
        "--ocr-md",
        action="store_true",
        help="With --ocr, also write a Unicode Markdown notes file alongside the PDF",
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
    parser.add_argument(
        "--json",
        dest="json_output",
        action="store_true",
        help="Emit machine-readable JSON output to stdout",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="Verbose logging")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def _parse_namespace(argv: list[str] | None = None) -> tuple[argparse.Namespace, Options]:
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
    if ns.port < 0 or ns.port > 65535:
        parser.error("--port must be in [0, 65535]")

    region = None
    if ns.ignore_region is not None:
        try:
            region = parse_region(ns.ignore_region)
        except ValueError as exc:
            parser.error(f"--ignore-region: {exc}")

    try:
        bitrate = validate_bitrate(ns.bitrate)
    except ValueError as exc:
        parser.error(str(exc))

    opts = Options(
        out_dir=ns.out_dir,
        audio_only=ns.audio_only,
        slides_only=ns.slides_only,
        bitrate=bitrate,
        audio_format=ns.audio_format,
        interval=ns.interval,
        width=ns.width,
        threshold=ns.threshold,
        min_stable_sec=ns.min_stable_sec,
        dedup_threshold=ns.dedup_threshold,
        max_slides=ns.max_slides,
        ignore_region=region,
        jpeg_quality=ns.jpeg_quality,
        ocr=ns.ocr,
        ocr_langs=ns.ocr_langs.strip() or "auto",
        ocr_md=ns.ocr_md,
        max_mb=ns.max_mb,
        jobs=ns.jobs,
        overwrite=ns.overwrite,
        hwaccel=not ns.no_hwaccel,
        keyframes_only=not ns.all_frames,
        dry_run=ns.dry_run,
        json_output=ns.json_output,
        verbose=ns.verbose,
    )
    return ns, opts


def parse_options(argv: list[str] | None = None) -> tuple[list[Path], Options]:
    """Parse CLI arguments into `(inputs, Options)` with validation."""
    ns, opts = _parse_namespace(argv)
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
    if res.md_files:
        parts.append(f"notes: {len(res.md_files)} md")
    return f"[{idx}/{total}] {res.video.name} -> {', '.join(parts)} ({res.elapsed_sec:.1f}s)"


def _result_to_dict(res: VideoResult) -> dict[str, object]:
    audio_bytes = sum(p.stat().st_size for p in res.audio_files if p.is_file())
    pdf_bytes = sum(p.stat().st_size for p in res.pdf_files if p.is_file())
    md_bytes = sum(p.stat().st_size for p in res.md_files if p.is_file())
    return {
        "video": str(res.video),
        "audio_files": [str(p) for p in res.audio_files],
        "pdf_files": [str(p) for p in res.pdf_files],
        "md_files": [str(p) for p in res.md_files],
        "slide_count": res.slide_count,
        "skipped_audio": res.skipped_audio,
        "skipped_pdf": res.skipped_pdf,
        "elapsed_sec": round(res.elapsed_sec, 2),
        "audio_bytes": audio_bytes,
        "pdf_bytes": pdf_bytes,
        "output_bytes": audio_bytes + pdf_bytes + md_bytes,
    }


def _configure_stdio_utf8() -> None:
    """Reconfigure stdout/stderr to UTF-8 on Windows pipes/consoles to prevent cp1252 crashes."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            with contextlib.suppress(OSError):
                reconfigure(encoding="utf-8", errors="replace")


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    _configure_stdio_utf8()
    ns, opts = _parse_namespace(argv)

    if ns.print_skill:
        print(load_bundled_skill(), end="")
        return 0

    if ns.gui:
        from vid2notebooklm.gui import launch_gui

        return launch_gui(port=ns.port, open_browser=not ns.no_browser)

    inputs: list[Path] = ns.inputs
    if ns.interactive or (not inputs and sys.stdin.isatty() and not opts.json_output):
        from vid2notebooklm.interactive import run_interactive

        chosen = run_interactive(initial_inputs=inputs or None, base_opts=opts)
        if chosen is None:
            return 0
        inputs, opts = chosen

    if not inputs:
        print(
            "Error: provide video file(s)/folder(s), or run interactively / with --gui.",
            file=sys.stderr,
        )
        return 2

    try:
        videos = discover_videos(inputs)
    except FileNotFoundError as exc:
        if opts.json_output:
            print(json.dumps({"error": str(exc)}))
        else:
            print(f"Error: {exc}", file=sys.stderr)
        return 2

    if not videos:
        if opts.json_output:
            print(json.dumps({"error": "No video files found."}))
        else:
            print("No video files found.", file=sys.stderr)
        return 2

    out_dir = resolve_out_dir(inputs, opts.out_dir)

    if opts.dry_run:
        if opts.json_output:
            payload = {
                "version": __version__,
                "out_dir": str(out_dir),
                "dry_run": True,
                "total_videos": len(videos),
                "estimated_max_sources": (
                    len(videos) * (1 if opts.audio_only or opts.slides_only else 2)
                ),
                "notebooklm_max_sources": NOTEBOOKLM_MAX_SOURCES,
                "videos": [str(v) for v in videos],
            }
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            print(f"Would process {len(videos)} video(s) into {out_dir}:")
            for idx, video in enumerate(videos, start=1):
                print(f"  {idx:02d}. {video}")
        return 0

    try:
        check_ffmpeg()
    except FFmpegError as exc:
        if opts.json_output:
            print(json.dumps({"error": str(exc)}))
        else:
            print(f"Error: {exc}", file=sys.stderr)
        return 1

    started = time.monotonic()
    tty_status = not opts.json_output and sys.stderr.isatty()
    status_lock = threading.Lock()
    last_status_len = 0

    def _clear_status_line() -> None:
        nonlocal last_status_len
        if tty_status and last_status_len > 0:
            sys.stderr.write("\r" + (" " * last_status_len) + "\r")
            sys.stderr.flush()
            last_status_len = 0

    def _cli_stage(video: Path, stage: str) -> None:
        nonlocal last_status_len
        if not tty_status:
            return
        max_cols = max(20, shutil.get_terminal_size((80, 24)).columns - 1)
        msg = f"  ... {video.name}: {stage}"
        if len(msg) > max_cols:
            msg = msg[: max_cols - 3] + "..."
        with status_lock:
            pad = max(0, last_status_len - len(msg))
            sys.stderr.write(f"\r{msg}{' ' * pad}")
            sys.stderr.flush()
            last_status_len = len(msg)

    def _cli_progress(
        idx: int,
        total: int,
        res: VideoResult | None,
        video: Path,
        err: str | None,
    ) -> None:
        with status_lock:
            _clear_status_line()
        if opts.json_output:
            if err is not None:
                print(f"[{idx}/{total}] FAILED {video.name}: {err}", file=sys.stderr)
            return
        if err is not None:
            print(f"[{idx}/{total}] FAILED {video.name}: {err}", file=sys.stderr)
        elif res is not None:
            print(_format_result(res, idx, total))

    results, failures = process_batch(
        videos,
        out_dir,
        opts,
        on_progress=_cli_progress,
        on_stage=_cli_stage if tty_status else None,
    )
    with status_lock:
        _clear_status_line()

    all_outputs = [p for r in results for p in (*r.audio_files, *r.pdf_files, *r.md_files)]
    total_bytes = sum(p.stat().st_size for p in all_outputs if p.is_file())
    elapsed = time.monotonic() - started

    if opts.json_output:
        payload = {
            "version": __version__,
            "out_dir": str(out_dir),
            "total_videos": len(videos),
            "succeeded": len(results),
            "failed": len(failures),
            "total_files": len(all_outputs),
            "total_bytes": total_bytes,
            "total_mb": round(total_bytes / 1_000_000, 2),
            "notebooklm_max_sources": NOTEBOOKLM_MAX_SOURCES,
            "notebooklm_limit_exceeded": len(all_outputs) > NOTEBOOKLM_MAX_SOURCES,
            "elapsed_sec": round(elapsed, 2),
            "results": [_result_to_dict(r) for r in results],
            "failures": [{"video": str(v), "error": e} for v, e in failures],
        }
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(
            f"\nDone: {len(results)}/{len(videos)} video(s) -> {len(all_outputs)} file(s) "
            f"({total_bytes / 1_000_000:.1f} MB) in {elapsed:.1f}s -> {out_dir}"
        )
        if len(all_outputs) > NOTEBOOKLM_MAX_SOURCES:
            print(
                f"Note: {len(all_outputs)} files exceeds NotebookLM's "
                f"{NOTEBOOKLM_MAX_SOURCES}-source limit per notebook; split across 2 notebooks "
                "if needed."
            )
    return 1 if failures else 0
