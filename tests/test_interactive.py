"""Tests for the interactive terminal wizard."""

from __future__ import annotations

from pathlib import Path

from vid2notebooklm.interactive import clean_user_path, run_interactive


def test_clean_user_path_quotes_and_finder_escapes(tmp_path: Path) -> None:
    folder = tmp_path / "My Course (1)"
    folder.mkdir()
    escaped = str(folder).replace(" ", "\\ ").replace("(", "\\(").replace(")", "\\)")
    assert clean_user_path(f"  '{folder}'  ") == str(folder)
    assert clean_user_path(f'"{folder}"') == str(folder)
    assert clean_user_path(escaped) == str(folder)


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
            "top-right",  # ignore region
            "m4a",  # audio format
            "48k",  # bitrate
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
    assert opts.ignore_region is not None
    assert opts.ignore_region.x == 0.72
    assert opts.audio_format == "m4a"
    assert opts.bitrate == "48k"
    assert opts.jobs == 4
    assert opts.overwrite is True


def test_run_interactive_cancel_returns_none(tmp_path: Path) -> None:
    video = tmp_path / "lesson1.mp4"
    video.write_bytes(b"0")
    answers = iter([str(video), "1", "n"])

    assert run_interactive(input_fn=lambda _p: next(answers)) is None
