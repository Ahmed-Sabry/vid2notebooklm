"""End-to-end integration test using real FFmpeg on a synthetic test video."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from vid2notebooklm.config import Options
from vid2notebooklm.ffmpeg import CancelledError, extract_audio, sample_frames
from vid2notebooklm.pdf import build_slides_pdf
from vid2notebooklm.slides import select_key_frames

pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg and ffprobe are required for integration tests",
)


def test_end_to_end_synthetic_video(tmp_path: Path) -> None:
    video_path = tmp_path / "sample.mp4"
    # 3s blue frame with white box + 3s green frame with dark box + 6s 440Hz sine tone
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "lavfi",
        "-i",
        "color=c=blue:s=320x180:d=3:r=2,drawbox=x=40:y=40:w=100:h=80:color=white:t=fill",
        "-f",
        "lavfi",
        "-i",
        "color=c=green:s=320x180:d=3:r=2,drawbox=x=180:y=40:w=100:h=80:color=black:t=fill",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:duration=6",
        "-filter_complex",
        "[0:v][1:v]concat=n=2:v=1:a=0[v]",
        "-map",
        "[v]",
        "-map",
        "2:a",
        "-c:v",
        "libx264",
        "-g",
        "2",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        str(video_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr

    out_dir = tmp_path / "out"
    out_dir.mkdir()
    frames_dir = tmp_path / "frames"

    opts = Options(interval=1.0, min_stable_sec=1.0, threshold=0.20, hwaccel=False)
    audio_files = extract_audio(video_path, out_dir, "sample", opts)
    assert len(audio_files) == 1
    assert audio_files[0].name == "sample.mp3"
    assert audio_files[0].stat().st_size > 1000

    frames = sample_frames(video_path, frames_dir, opts)
    assert len(frames) >= 4
    selected = select_key_frames(frames, opts)
    assert len(selected) == 2

    all_frames = sample_frames(
        video_path,
        tmp_path / "all_frames",
        Options(interval=1.0, hwaccel=False, keyframes_only=False),
    )
    assert len(all_frames) >= 4
    assert len(select_key_frames(all_frames, opts)) == 2

    pdfs = build_slides_pdf(selected, out_dir, "sample", opts)
    assert len(pdfs) == 1
    assert pdfs[0].read_bytes().startswith(b"%PDF-")


def test_cancel_event_aborts_immediately(tmp_path: Path) -> None:
    import threading

    cancel = threading.Event()
    cancel.set()
    with pytest.raises(CancelledError):
        extract_audio(tmp_path / "missing.mp4", tmp_path, "missing", Options(), cancel_event=cancel)
    with pytest.raises(CancelledError):
        sample_frames(tmp_path / "missing.mp4", tmp_path, Options(), cancel_event=cancel)
