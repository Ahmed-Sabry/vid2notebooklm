"""Tests for the interactive terminal wizard."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from vid2notebooklm.interactive import clean_user_path, parse_user_paths, run_interactive


def test_clean_user_path_quotes(tmp_path: Path) -> None:
    folder = tmp_path / "My Course (1)"
    folder.mkdir()
    assert clean_user_path(f"  '{folder}'  ") == str(folder)
    assert clean_user_path(f'"{folder}"') == str(folder)


@pytest.mark.skipif(os.name == "nt", reason="Backslash shell escapes are POSIX-only")
def test_clean_user_path_posix_finder_escapes(tmp_path: Path) -> None:
    folder = tmp_path / "My Course (1)"
    folder.mkdir()
    escaped = str(folder).replace(" ", "\\ ").replace("(", "\\(").replace(")", "\\)")
    assert clean_user_path(escaped) == str(folder)


def test_parse_user_paths_multi_file_drag_and_drop(tmp_path: Path) -> None:
    v1 = tmp_path / "01 intro.mp4"
    v2 = tmp_path / "02 slides.mp4"
    v1.write_bytes(b"0")
    v2.write_bytes(b"0")
    combined = f'"{v1}" "{v2}"'
    assert parse_user_paths(combined) == [str(v1), str(v2)]


def test_run_interactive_default_mode(tmp_path: Path) -> None:
    video = tmp_path / "lesson1.mp4"
    video.write_bytes(b"0")
    answers = iter([str(video), "1", "y"])

    result = run_interactive(input_fn=lambda _p: next(answers))
    assert result is not None
    inputs, opts = result
    assert inputs == [video]
    assert opts.max_slides == 120
    assert opts.audio_only is False
    assert opts.slides_only is False


def test_run_interactive_custom_mode(tmp_path: Path) -> None:
    video = tmp_path / "lesson1.mp4"
    video.write_bytes(b"0")
    custom_out = tmp_path / "custom_out"
    answers = iter(
        [
            str(video),
            "2",  # customize
            str(custom_out),
            "both",
            "45",  # max slides
            "3",  # interval
            "0",  # min stable
            "0.15",  # threshold
            "0.06",  # dedup threshold
            "1024",  # width
            "bad-region",  # re-prompts on invalid region
            "top-right",  # valid ignore region
            "y",  # ocr
            "en-US,de-DE",  # ocr langs
            "n",  # all frames
            "m4a",  # audio format
            "bad-br",  # re-prompts on invalid bitrate
            "48k",  # bitrate
            "180",  # max mb
            "4",  # jobs
            "y",  # overwrite
            "y",  # confirm
        ]
    )

    result = run_interactive(input_fn=lambda _p: next(answers))
    assert result is not None
    inputs, opts = result
    assert inputs == [video]
    assert opts.out_dir == custom_out.resolve()
    assert opts.max_slides == 45
    assert opts.interval == 3.0
    assert opts.min_stable_sec == 0.0
    assert opts.threshold == 0.15
    assert opts.dedup_threshold == 0.06
    assert opts.width == 1024
    assert opts.ignore_region is not None
    assert opts.ignore_region.x == 0.72
    assert opts.ocr is True
    assert opts.ocr_langs == "en-US,de-DE"
    assert opts.keyframes_only is True
    assert opts.audio_format == "m4a"
    assert opts.bitrate == "48k"
    assert opts.max_mb == 180
    assert opts.jobs == 4
    assert opts.overwrite is True


def test_run_interactive_warns_above_50_sources_and_can_switch_audio_only(tmp_path: Path) -> None:
    for i in range(26):
        (tmp_path / f"v_{i:02d}.mp4").write_bytes(b"0")
    answers = iter([str(tmp_path), "1", "y", "y"])
    result = run_interactive(input_fn=lambda _p: next(answers))
    assert result is not None
    _inputs, opts = result
    assert opts.audio_only is True


def test_run_interactive_cancel_returns_none(tmp_path: Path) -> None:
    video = tmp_path / "lesson1.mp4"
    video.write_bytes(b"0")
    answers = iter([str(video), "1", "n"])

    assert run_interactive(input_fn=lambda _p: next(answers)) is None
