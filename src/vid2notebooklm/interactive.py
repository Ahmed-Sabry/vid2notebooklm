"""Interactive terminal wizard for vid2notebooklm."""

from __future__ import annotations

import os
import re
import shlex
import sys
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from vid2notebooklm import __version__
from vid2notebooklm.cli import discover_videos, resolve_out_dir
from vid2notebooklm.config import Options, parse_region

InputFn = Callable[[str], str]

_WEBCAM_PRESETS: dict[str, str] = {
    "top-right": "0.72,0.0,0.28,0.30",
    "top-left": "0.0,0.0,0.28,0.30",
    "bottom-right": "0.72,0.70,0.28,0.30",
    "bottom-left": "0.0,0.70,0.28,0.30",
}


def _use_color() -> bool:
    return (
        sys.stdout.isatty()
        and not os.environ.get("NO_COLOR")
        and os.environ.get("TERM") != "dumb"
    )


def clean_user_path(raw: str) -> str:
    """Clean a pasted or dragged-and-dropped file/folder path."""
    s = raw.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"'):
        s = s[1:-1].strip()
    if not s:
        return ""
    candidate = Path(s).expanduser()
    if not candidate.exists() and "\\" in s:
        unescaped = re.sub(r"\\([ ()&'\"\[\]!$;])", r"\1", s)
        if Path(unescaped).expanduser().exists():
            return unescaped
    return s


def _prompt(
    label: str,
    default: str | None = None,
    input_fn: InputFn = input,
) -> str:
    suffix = f" [{default}]" if default is not None else ""
    return input_fn(f"{label}{suffix}: ").strip()


def _prompt_int(
    label: str,
    default: int,
    min_val: int,
    max_val: int | None = None,
    input_fn: InputFn = input,
) -> int:
    while True:
        raw = _prompt(label, str(default), input_fn=input_fn)
        if not raw:
            return default
        try:
            val = int(raw)
        except ValueError:
            print("  Please enter a whole number.")
            continue
        if val < min_val or (max_val is not None and val > max_val):
            bound = f"{min_val}..{max_val}" if max_val is not None else f">= {min_val}"
            print(f"  Value must be {bound}.")
            continue
        return val


def _prompt_float(
    label: str,
    default: float,
    min_val: float,
    max_val: float | None = None,
    strict_min: bool = False,
    input_fn: InputFn = input,
) -> float:
    while True:
        raw = _prompt(label, f"{default:g}", input_fn=input_fn)
        if not raw:
            return default
        try:
            val = float(raw)
        except ValueError:
            print("  Please enter a number.")
            continue
        too_low = val <= min_val if strict_min else val < min_val
        too_high = max_val is not None and val > max_val
        if too_low or too_high:
            print("  Value out of allowed range.")
            continue
        return val


def _format_cli_command(inputs: list[Path], out_dir: Path, opts: Options) -> str:
    parts = ["vid2notebooklm", *(shlex.quote(str(p)) for p in inputs)]
    default_out = resolve_out_dir(inputs, None)
    if out_dir != default_out:
        parts.extend(["-o", shlex.quote(str(out_dir))])
    if opts.audio_only:
        parts.append("--audio-only")
    elif opts.slides_only:
        parts.append("--slides-only")
    if opts.max_slides != 120:
        parts.extend(["--max-slides", str(opts.max_slides)])
    if opts.interval != 5.0:
        parts.extend(["--interval", f"{opts.interval:g}"])
    if opts.min_stable_sec != 5.0:
        parts.extend(["--min-stable-sec", f"{opts.min_stable_sec:g}"])
    if opts.threshold != 0.20:
        parts.extend(["--threshold", f"{opts.threshold:g}"])
    if opts.ignore_region is not None:
        r = opts.ignore_region
        parts.extend(["--ignore-region", f"{r.x:g},{r.y:g},{r.w:g},{r.h:g}"])
    if opts.audio_format != "mp3":
        parts.extend(["--audio-format", opts.audio_format])
    if opts.bitrate != "64k":
        parts.extend(["--bitrate", opts.bitrate])
    if opts.jobs != 2:
        parts.extend(["-j", str(opts.jobs)])
    if opts.overwrite:
        parts.append("--overwrite")
    return " ".join(parts)


def run_interactive(
    initial_inputs: list[Path] | None = None,
    base_opts: Options | None = None,
    input_fn: InputFn = input,
) -> tuple[list[Path], Options] | None:
    """Run the interactive terminal setup wizard, returning `(inputs, Options)` or `None`."""
    color = _use_color()
    bold = "\033[1m" if color else ""
    dim = "\033[2m" if color else ""
    green = "\033[32m" if color else ""
    off = "\033[0m" if color else ""

    opts = replace(base_opts) if base_opts is not None else Options()

    print(
        f"\n{bold}vid2notebooklm v{__version__}{off}  "
        f"{dim}Video -> NotebookLM Audio & Slides PDF{off}"
    )
    print(f"{dim}Tip: Drag and drop a video file or course folder into the terminal.{off}\n")

    try:
        inputs = list(initial_inputs) if initial_inputs else []
        videos: list[Path] = []
        while True:
            if not inputs:
                raw = _prompt("Video file or folder path", input_fn=input_fn)
                cleaned = clean_user_path(raw)
                if not cleaned:
                    print("  Please enter a file or folder path (Ctrl+C to cancel).")
                    continue
                inputs = [Path(cleaned)]
            try:
                videos = discover_videos(inputs)
            except FileNotFoundError as exc:
                print(f"  Not found: {exc}")
                inputs = []
                continue
            if not videos:
                print("  No video files found at that path.")
                inputs = []
                continue
            break

        print(f"  {green}Found {len(videos)} video(s){off} (first: {videos[0].name})\n")

        print("Configuration mode:")
        print(
            f"  {bold}1{off}. Default (Recommended)  "
            f"{dim}- MP3 64k + Slides PDF (max {opts.max_slides} slides, 5s interval, <190 MB){off}"
        )
        print(
            f"  {bold}2{off}. Customize settings     "
            f"{dim}- Choose max slides, interval, webcam mask, etc.{off}"
        )
        mode_choice = _prompt("Select mode", "1", input_fn=input_fn).lower()

        out_dir = resolve_out_dir(inputs, opts.out_dir)

        if mode_choice in ("2", "c", "custom", "customize"):
            print()
            raw_out = _prompt("Output folder", str(out_dir), input_fn=input_fn)
            if raw_out:
                out_dir = Path(clean_user_path(raw_out)).expanduser().resolve()
            opts.out_dir = out_dir

            out_mode = _prompt(
                "Output type (both / audio / slides)",
                "audio" if opts.audio_only else ("slides" if opts.slides_only else "both"),
                input_fn=input_fn,
            ).lower()
            if out_mode.startswith("a"):
                opts.audio_only, opts.slides_only = True, False
            elif out_mode.startswith("s"):
                opts.audio_only, opts.slides_only = False, True
            else:
                opts.audio_only, opts.slides_only = False, False

            if not opts.audio_only:
                opts.max_slides = _prompt_int(
                    "Max slides per PDF (0 = unlimited)",
                    opts.max_slides,
                    0,
                    input_fn=input_fn,
                )
                opts.interval = _prompt_float(
                    "Frame sample interval (seconds)",
                    opts.interval,
                    0.0,
                    strict_min=True,
                    input_fn=input_fn,
                )
                opts.min_stable_sec = _prompt_float(
                    "Min stable seconds (0 = capture every change)",
                    opts.min_stable_sec,
                    0.0,
                    input_fn=input_fn,
                )
                opts.threshold = _prompt_float(
                    "Scene change threshold (0.05-1.0)",
                    opts.threshold,
                    0.0,
                    1.0,
                    strict_min=True,
                    input_fn=input_fn,
                )
                raw_reg = _prompt(
                    "Ignore webcam region (none / top-right / top-left / x,y,w,h)",
                    "none",
                    input_fn=input_fn,
                ).lower()
                if raw_reg in ("", "none", "no"):
                    opts.ignore_region = None
                elif raw_reg in _WEBCAM_PRESETS:
                    opts.ignore_region = parse_region(_WEBCAM_PRESETS[raw_reg])
                else:
                    try:
                        opts.ignore_region = parse_region(raw_reg)
                    except ValueError as exc:
                        print(f"  Ignoring invalid region ({exc}); using none.")
                        opts.ignore_region = None

            if not opts.slides_only:
                fmt = _prompt(
                    "Audio format (mp3 / m4a)", opts.audio_format, input_fn=input_fn
                ).lower()
                if fmt in ("mp3", "m4a"):
                    opts.audio_format = fmt
                br = _prompt("Audio bitrate (e.g. 48k, 64k, 96k)", opts.bitrate, input_fn=input_fn)
                if br:
                    opts.bitrate = br

            opts.jobs = _prompt_int("Parallel workers", opts.jobs, 1, 16, input_fn=input_fn)
            ov = _prompt("Overwrite existing outputs? (y/N)", "n", input_fn=input_fn).lower()
            opts.overwrite = ov.startswith("y")
        else:
            opts.out_dir = out_dir

        print(f"\n{bold}Summary{off}")
        print(f"  Videos:     {len(videos)}")
        print(f"  Output dir: {out_dir}")
        if not opts.audio_only:
            cap = "unlimited" if opts.max_slides == 0 else str(opts.max_slides)
            print(
                f"  Slides PDF: max {cap} slides, interval {opts.interval:g}s, "
                f"stable {opts.min_stable_sec:g}s"
            )
        if not opts.slides_only:
            print(f"  Audio:      {opts.audio_format} @ {opts.bitrate}")
        print(f"  CLI cmd:    {dim}{_format_cli_command(inputs, out_dir, opts)}{off}\n")

        confirm = _prompt("Start conversion? [Y/n]", "y", input_fn=input_fn).lower()
        if confirm and not confirm.startswith("y"):
            print("Cancelled.")
            return None
        return inputs, opts
    except (KeyboardInterrupt, EOFError):
        print("\nCancelled.")
        return None
