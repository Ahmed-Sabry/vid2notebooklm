"""FFmpeg / FFprobe wrappers for audio extraction and frame sampling."""

from __future__ import annotations

import contextlib
import math
import os
import shutil
import subprocess
import sys
from functools import lru_cache
from pathlib import Path

from vid2notebooklm.config import Options


class FFmpegError(RuntimeError):
    """Raised when ffmpeg or ffprobe is missing or exits with an error."""


def check_ffmpeg() -> None:
    """Ensure both `ffmpeg` and `ffprobe` are available on PATH."""
    missing = [tool for tool in ("ffmpeg", "ffprobe") if shutil.which(tool) is None]
    if missing:
        joined = ", ".join(missing)
        raise FFmpegError(
            f"Missing required tool(s): {joined}.\n"
            "Install FFmpeg and try again:\n"
            "  macOS:   brew install ffmpeg\n"
            "  Ubuntu:  sudo apt install ffmpeg\n"
            "  Windows: winget install Gyan.FFmpeg"
        )


def _run(cmd: list[str], verbose: bool = False) -> subprocess.CompletedProcess[str]:
    if verbose:
        print(f"  $ {' '.join(cmd)}", file=sys.stderr)
    return subprocess.run(cmd, capture_output=True, text=True, check=False)


def probe_duration(media_path: Path) -> float:
    """Return media duration in seconds using ffprobe (0.0 if unknown)."""
    proc = _run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=nw=1:nk=1",
            str(media_path),
        ]
    )
    if proc.returncode != 0:
        return 0.0
    try:
        return max(0.0, float(proc.stdout.strip()))
    except ValueError:
        return 0.0


def has_audio_stream(video_path: Path) -> bool:
    """Return True if the media file contains at least one audio stream."""
    proc = _run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "a",
            "-show_entries",
            "stream=index",
            "-of",
            "csv=p=0",
            str(video_path),
        ]
    )
    return proc.returncode == 0 and bool(proc.stdout.strip())


@lru_cache(maxsize=1)
def detect_hwaccel() -> tuple[str, ...]:
    """Return ffmpeg hardware decoding flags when supported on this platform."""
    if sys.platform != "darwin":
        return ()
    proc = _run(["ffmpeg", "-hide_banner", "-hwaccels"])
    if proc.returncode == 0 and "videotoolbox" in proc.stdout.lower():
        return ("-hwaccel", "videotoolbox")
    return ()


def _cleanup_temp(path: Path) -> None:
    with contextlib.suppress(OSError):
        path.unlink()


def extract_audio(video_path: Path, out_dir: Path, stem: str, opts: Options) -> list[Path]:
    """Extract mono speech-optimized audio, splitting if output exceeds `opts.max_mb`."""
    if not has_audio_stream(video_path):
        return []

    ext = opts.audio_format
    codec = "libmp3lame" if ext == "mp3" else "aac"
    muxer = "mp3" if ext == "mp3" else "mp4"
    final_path = out_dir / f"{stem}.{ext}"
    tmp_path = out_dir / f".tmp-{os.getpid()}-{stem}.{ext}"
    _cleanup_temp(tmp_path)

    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(video_path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "44100",
        "-c:a",
        codec,
        "-b:a",
        opts.bitrate,
        "-f",
        muxer,
        str(tmp_path),
    ]
    proc = _run(cmd, verbose=opts.verbose)
    if proc.returncode != 0 or not tmp_path.is_file():
        _cleanup_temp(tmp_path)
        raise FFmpegError(
            f"Audio extraction failed for {video_path.name}: {proc.stderr.strip()}"
        )

    max_bytes = opts.max_mb * 1_000_000
    size = tmp_path.stat().st_size
    if size <= max_bytes:
        tmp_path.replace(final_path)
        return [final_path]

    duration = probe_duration(tmp_path) or probe_duration(video_path)
    n_parts = max(2, math.ceil(size / (max_bytes * 0.90)))
    chunk_sec = max(30, int(math.ceil(duration / n_parts))) if duration > 0 else 1800
    part_pattern = out_dir / f".tmp-{os.getpid()}-{stem}-part-%03d.{ext}"
    split_cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(tmp_path),
        "-f",
        "segment",
        "-segment_time",
        str(chunk_sec),
        "-c",
        "copy",
        "-reset_timestamps",
        "1",
        str(part_pattern),
    ]
    split_proc = _run(split_cmd, verbose=opts.verbose)
    _cleanup_temp(tmp_path)
    if split_proc.returncode != 0:
        raise FFmpegError(
            f"Audio splitting failed for {video_path.name}: {split_proc.stderr.strip()}"
        )

    tmp_parts = sorted(out_dir.glob(f".tmp-{os.getpid()}-{stem}-part-*.{ext}"))
    if not tmp_parts:
        raise FFmpegError(f"Audio splitting produced no files for {video_path.name}")

    outputs: list[Path] = []
    for idx, tmp_part in enumerate(tmp_parts, start=1):
        dest = out_dir / f"{stem} - part {idx}.{ext}"
        tmp_part.replace(dest)
        outputs.append(dest)
    return outputs


def sample_frames(
    video_path: Path, frames_dir: Path, opts: Options
) -> list[tuple[float, Path]]:
    """Sample frames every `opts.interval` seconds and return `(timestamp, path)` pairs."""
    frames_dir.mkdir(parents=True, exist_ok=True)
    vf = f"fps=1/{opts.interval:g},scale='min({opts.width},iw)':-2:flags=fast_bilinear"
    out_pattern = frames_dir / "frame_%06d.jpg"

    attempts: list[list[str]] = []
    if opts.keyframes_only:
        attempts.append(["-skip_frame", "nokey"])
    hwaccel_args = list(detect_hwaccel()) if opts.hwaccel else []
    if hwaccel_args:
        attempts.append(hwaccel_args)
    attempts.append([])

    frame_paths: list[Path] = []
    last_stderr = ""
    for attempt_args in attempts:
        for stale in frames_dir.glob("frame_*.jpg"):
            _cleanup_temp(stale)
        cmd = [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            *attempt_args,
            "-i",
            str(video_path),
            "-an",
            "-sn",
            "-dn",
            "-vf",
            vf,
            "-q:v",
            "4",
            str(out_pattern),
        ]
        proc = _run(cmd, verbose=opts.verbose)
        last_stderr = proc.stderr.strip()
        frame_paths = sorted(frames_dir.glob("frame_*.jpg"))
        if proc.returncode == 0 and frame_paths:
            break
    else:
        raise FFmpegError(f"Frame sampling failed for {video_path.name}: {last_stderr}")

    return [((idx - 1) * opts.interval, path) for idx, path in enumerate(frame_paths, start=1)]
