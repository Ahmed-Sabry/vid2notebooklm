"""Tests for CLI option parsing, video discovery, dry-run, and caching."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from vid2notebooklm import __version__
from vid2notebooklm.cli import discover_videos, main, parse_options


def test_parse_options_flags_and_region() -> None:
    inputs, opts = parse_options(
        [
            "course/",
            "--audio-only",
            "--bitrate",
            "48k",
            "--ignore-region",
            "0.7,0.0,0.3,0.3",
            "-j",
            "4",
        ]
    )
    assert inputs == [Path("course/")]
    assert opts.audio_only is True
    assert opts.slides_only is False
    assert opts.bitrate == "48k"
    assert opts.jobs == 4
    assert opts.ignore_region is not None
    assert opts.ignore_region.x == 0.7


def test_parse_options_invalid_region() -> None:
    with pytest.raises(SystemExit):
        parse_options(["video.mp4", "--ignore-region", "1.5,0,0.2,0.2"])


def test_discover_videos_natural_sort_and_dry_run(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "10 - Ten.mp4").write_bytes(b"0")
    (tmp_path / "2 - Two.mp4").write_bytes(b"0")
    (tmp_path / "notes.txt").write_text("ignore")

    found = discover_videos([tmp_path])
    assert [p.name for p in found] == ["2 - Two.mp4", "10 - Ten.mp4"]

    rc = main([str(tmp_path), "--dry-run"])
    assert rc == 0
    captured = capsys.readouterr()
    assert "Would process 2 video(s)" in captured.out
    assert not (tmp_path / "notebooklm").exists()


def test_skips_existing_outputs_without_overwrite(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    video = tmp_path / "lesson.mp4"
    video.write_bytes(b"not-a-real-mp4-needed-when-cached")
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    (out_dir / "lesson.mp3").write_bytes(b"ID3cached")
    (out_dir / "lesson - slides.pdf").write_bytes(b"%PDF-cached")

    rc = main([str(video), "-o", str(out_dir)])
    assert rc == 0
    captured = capsys.readouterr()
    assert "cached" in captured.out


def test_json_dry_run_and_cached_output(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    video = tmp_path / "lesson.mp4"
    video.write_bytes(b"0")
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    (out_dir / "lesson.mp3").write_bytes(b"ID3cached")
    (out_dir / "lesson - slides.pdf").write_bytes(b"%PDF-cached")

    assert main([str(tmp_path), "--dry-run", "--json"]) == 0
    dry = json.loads(capsys.readouterr().out)
    assert dry["dry_run"] is True
    assert dry["total_videos"] == 1
    assert dry["version"] == __version__

    assert main([str(video), "-o", str(out_dir), "--json"]) == 0
    done = json.loads(capsys.readouterr().out)
    assert done["succeeded"] == 1
    assert done["failed"] == 0
    assert done["total_files"] == 2
    assert done["notebooklm_limit_exceeded"] is False


def test_print_skill_outputs_valid_frontmatter(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--print-skill"]) == 0
    text = capsys.readouterr().out
    assert text.startswith("---\nname: vid2notebooklm\n")
    assert "vid2notebooklm" in text
    assert "--dry-run --json" in text
