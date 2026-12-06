"""FFmpeg / FFprobe wrappers for audio extraction and frame sampling."""

from __future__ import annotations

import contextlib
import math
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
from functools import lru_cache
from pathlib import Path

from vid2notebooklm.config import Options


class FFmpegError(RuntimeError):
    """Raised when ffmpeg or ffprobe is missing or exits with an error."""


class CancelledError(RuntimeError):
    """Raised when a conversion job is cancelled while running."""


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


def _unique_tmp(out_dir: Path, name: str) -> Path:
    return out_dir / f".tmp-{os.getpid()}-{uuid.uuid4().hex[:8]}-{name}"


def run_cancellable(
    cmd: list[str],
    verbose: bool = False,
    cancel_event: threading.Event | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run a subprocess with UTF-8 decoding and immediate cancel_event termination."""
    if cancel_event is not None and cancel_event.is_set():
        raise CancelledError("Cancelled")
    if verbose:
        print(f"  $ {' '.join(cmd)}", file=sys.stderr)

    popen_kwargs: dict[str, object] = {}
    if sys.platform == "win32":
        popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        **popen_kwargs,  # type: ignore[arg-type]
    )
    done = threading.Event()
    watcher: threading.Thread | None = None

    if cancel_event is not None:

        def _watch_cancel() -> None:
            while not done.is_set():
                if cancel_event.wait(0.1):
                    if sys.platform == "win32":
                        with contextlib.suppress(OSError):
                            subprocess.run(
                                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                                stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
                                check=False,
                            )
                    with contextlib.suppress(OSError):
                        proc.terminate()
                    if not done.wait(2.0):
                        with contextlib.suppress(OSError):
                            proc.kill()
                    break

        watcher = threading.Thread(target=_watch_cancel, daemon=True)
        watcher.start()

    try:
        stdout, stderr = proc.communicate()
    finally:
        done.set()
        if watcher is not None:
            watcher.join(timeout=0.5)

    if cancel_event is not None and cancel_event.is_set():
        raise CancelledError("Cancelled")

    return subprocess.CompletedProcess(
        args=cmd,
        returncode=proc.returncode,
        stdout=stdout,
        stderr=stderr,
    )


def _run(
    cmd: list[str],
    verbose: bool = False,
    cancel_event: threading.Event | None = None,
) -> subprocess.CompletedProcess[str]:
    return run_cancellable(cmd, verbose=verbose, cancel_event=cancel_event)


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


def replace_with_retry(src: Path, dst: Path, attempts: int = 5, delay: float = 0.1) -> None:
    """Atomically move `src` to `dst`, retrying transient Windows AV/indexer locks."""
    for idx in range(attempts):
        try:
            src.replace(dst)
            return
        except PermissionError:
            if idx == attempts - 1:
                _cleanup_temp(src)
                raise
            time.sleep(delay * (idx + 1))


def extract_audio(
    video_path: Path,
    out_dir: Path,
    stem: str,
    opts: Options,
    cancel_event: threading.Event | None = None,
) -> list[Path]:
    """Extract mono speech-optimized audio, splitting if output exceeds `opts.max_mb`."""
    if cancel_event is not None and cancel_event.is_set():
        raise CancelledError("Cancelled")
    if not has_audio_stream(video_path):
        return []

    ext = opts.audio_format
    codec = "libmp3lame" if ext == "mp3" else "aac"
    muxer = "mp3" if ext == "mp3" else "mp4"
    final_path = out_dir / f"{stem}.{ext}"
    token = uuid.uuid4().hex[:8]
    tmp_path = out_dir / f".tmp-{os.getpid()}-{token}.{ext}"
    part_prefix = f".tmp-{os.getpid()}-{token}-part-"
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
    try:
        proc = _run(cmd, verbose=opts.verbose, cancel_event=cancel_event)
    except CancelledError:
        _cleanup_temp(tmp_path)
        raise
    if proc.returncode != 0 or not tmp_path.is_file():
        _cleanup_temp(tmp_path)
        raise FFmpegError(
            f"Audio extraction failed for {video_path.name}: {proc.stderr.strip()}"
        )

    max_bytes = opts.max_mb * 1_000_000
    size = tmp_path.stat().st_size
    if size <= max_bytes:
        replace_with_retry(tmp_path, final_path)
        return [final_path]

    duration = probe_duration(tmp_path) or probe_duration(video_path)
    n_parts = max(2, math.ceil(size / (max_bytes * 0.90)))
    chunk_sec = max(30, int(math.ceil(duration / n_parts))) if duration > 0 else 1800
    part_pattern = out_dir / f"{part_prefix}%03d.{ext}"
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
    try:
        split_proc = _run(split_cmd, verbose=opts.verbose, cancel_event=cancel_event)
    except CancelledError:
        _cleanup_temp(tmp_path)
        for stale_part in out_dir.glob(f"{part_prefix}*.{ext}"):
            _cleanup_temp(stale_part)
        raise
    _cleanup_temp(tmp_path)
    if split_proc.returncode != 0:
        for stale_part in out_dir.glob(f"{part_prefix}*.{ext}"):
            _cleanup_temp(stale_part)
        raise FFmpegError(
            f"Audio splitting failed for {video_path.name}: {split_proc.stderr.strip()}"
        )

    tmp_parts = sorted(out_dir.glob(f"{part_prefix}*.{ext}"))
    if not tmp_parts:
        raise FFmpegError(f"Audio splitting produced no files for {video_path.name}")

    outputs: list[Path] = []
    try:
        for idx, tmp_part in enumerate(tmp_parts, start=1):
            dest = out_dir / f"{stem} - part {idx}.{ext}"
            replace_with_retry(tmp_part, dest)
            outputs.append(dest)
    except Exception:
        for rem in tmp_parts:
            _cleanup_temp(rem)
        raise
    return outputs


def sample_frames(
    video_path: Path,
    frames_dir: Path,
    opts: Options,
    cancel_event: threading.Event | None = None,
) -> list[tuple[float, Path]]:
    """Sample frames every `opts.interval` seconds and return `(timestamp, path)` pairs."""
    if cancel_event is not None and cancel_event.is_set():
        raise CancelledError("Cancelled")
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
        proc = _run(cmd, verbose=opts.verbose, cancel_event=cancel_event)
        last_stderr = proc.stderr.strip()
        frame_paths = sorted(frames_dir.glob("frame_*.jpg"))
        if proc.returncode == 0 and frame_paths:
            break
    else:
        raise FFmpegError(f"Frame sampling failed for {video_path.name}: {last_stderr}")

    return [((idx - 1) * opts.interval, path) for idx, path in enumerate(frame_paths, start=1)]
