"""Interactive terminal wizard for vid2notebooklm."""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from vid2notebooklm import __version__
from vid2notebooklm.cli import discover_videos, resolve_out_dir
from vid2notebooklm.config import NOTEBOOKLM_MAX_SOURCES, Options, parse_region, validate_bitrate

InputFn = Callable[[str], str]

_WEBCAM_PRESETS: dict[str, str] = {
    "top-right": "0.72,0.0,0.28,0.30",
    "top-left": "0.0,0.0,0.28,0.30",
    "bottom-right": "0.72,0.70,0.28,0.30",
    "bottom-left": "0.0,0.70,0.28,0.30",
}


def _enable_windows_vt() -> bool:
    """Enable ANSI VT100 escape sequences on Windows 10+ console hosts."""
    if os.name != "nt":
        return True
    if os.environ.get("WT_SESSION") or os.environ.get("ANSICON"):
        return True
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        mode = ctypes.c_uint32()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        enable_vt = 0x0004  # ENABLE_VIRTUAL_TERMINAL_PROCESSING
        if mode.value & enable_vt:
            return True
        return bool(kernel32.SetConsoleMode(handle, mode.value | enable_vt))
    except Exception:  # noqa: BLE001
        return False


def _use_color() -> bool:
    if (
        not sys.stdout.isatty()
        or bool(os.environ.get("NO_COLOR"))
        or os.environ.get("TERM") == "dumb"
    ):
        return False
    return _enable_windows_vt()


def _quote_cli_arg(value: str) -> str:
    if os.name == "nt":
        return subprocess.list2cmdline([value])
    return shlex.quote(value)


def clean_user_path(raw: str) -> str:
    """Clean a pasted or dragged-and-dropped file/folder path."""
    s = raw.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"'):
        s = s[1:-1].strip()
    if not s:
        return ""
    candidate = Path(s).expanduser()
    if not candidate.exists() and "\\" in s and os.name != "nt":
        unescaped = re.sub(r"\\([ ()&'\"\[\]!$;])", r"\1", s)
        if Path(unescaped).expanduser().exists():
            return unescaped
    return s


def parse_user_paths(raw: str) -> list[str]:
    """Parse single or multi-file drag-and-drop input into cleaned path strings."""
    stripped = raw.strip()
    if os.name == "nt" and stripped.startswith("& "):
        candidate = stripped[2:].lstrip()
        if candidate.startswith(("'", '"')):
            stripped = candidate
    single = clean_user_path(stripped)
    if single and Path(single).expanduser().exists():
        return [single]
    if not stripped:
        return []
    try:
        tokens = shlex.split(stripped, posix=(os.name != "nt"))
    except ValueError:
        tokens = [stripped]
    parsed = [clean_user_path(tok) for tok in tokens]
    return [p for p in parsed if p]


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
    parts = ["vid2notebooklm", *(_quote_cli_arg(str(p)) for p in inputs)]
    default_out = resolve_out_dir(inputs, None)
    if out_dir != default_out:
        parts.extend(["-o", _quote_cli_arg(str(out_dir))])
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
    if opts.dedup_threshold != 0.08:
        parts.extend(["--dedup-threshold", f"{opts.dedup_threshold:g}"])
    if opts.width != 1280:
        parts.extend(["--width", str(opts.width)])
    if opts.jpeg_quality != 82:
        parts.extend(["--jpeg-quality", str(opts.jpeg_quality)])
    if opts.ignore_region is not None:
        r = opts.ignore_region
        parts.extend(["--ignore-region", f"{r.x:g},{r.y:g},{r.w:g},{r.h:g}"])
    if opts.audio_format != "mp3":
        parts.extend(["--audio-format", opts.audio_format])
    if opts.bitrate != "64k":
        parts.extend(["--bitrate", opts.bitrate])
    if opts.max_mb != 190:
        parts.extend(["--max-mb", str(opts.max_mb)])
    if opts.jobs != 2:
        parts.extend(["-j", str(opts.jobs)])
    if opts.overwrite:
        parts.append("--overwrite")
    if not opts.keyframes_only:
        parts.append("--all-frames")
    if opts.ocr:
        parts.append("--ocr")
        if opts.ocr_langs != "auto":
            parts.extend(["--ocr-langs", _quote_cli_arg(opts.ocr_langs)])
        if opts.ocr_md:
            parts.append("--ocr-md")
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
    yellow = "\033[33m" if color else ""
    off = "\033[0m" if color else ""

    opts = replace(base_opts) if base_opts is not None else Options()

    print(
        f"\n{bold}vid2notebooklm v{__version__}{off}  "
        f"{dim}Video -> NotebookLM Audio & Slides PDF{off}"
    )
    print(f"{dim}Tip: Drag and drop one or more video files/folders into the terminal.{off}\n")

    try:
        inputs = list(initial_inputs) if initial_inputs else []
        videos: list[Path] = []
        while True:
            if not inputs:
                raw = _prompt("Video file(s) or folder path", input_fn=input_fn)
                cleaned_list = parse_user_paths(raw)
                if not cleaned_list:
                    print("  Please enter a file or folder path (Ctrl+C to cancel).")
                    continue
                inputs = [Path(p) for p in cleaned_list]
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
            f"{dim}- Choose max slides, interval, OCR, webcam mask, etc.{off}"
        )
        print(
            f"  {bold}3{off}. Open Web GUI           "
            f"{dim}- Launch local browser interface{off}"
        )
        mode_choice = _prompt("Select mode", "1", input_fn=input_fn).lower()

        if mode_choice in ("3", "g", "gui", "web"):
            from vid2notebooklm.gui import launch_gui

            launch_gui()
            return None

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
                opts.dedup_threshold = _prompt_float(
                    "Duplicate filter threshold (0.0-1.0)",
                    opts.dedup_threshold,
                    0.0,
                    1.0,
                    input_fn=input_fn,
                )
                opts.width = _prompt_int(
                    "Max slide width in pixels (>= 160)",
                    opts.width,
                    160,
                    input_fn=input_fn,
                )
                while True:
                    raw_reg = _prompt(
                        "Ignore webcam region (none / top-right / top-left / "
                        "bottom-right / bottom-left / x,y,w,h)",
                        "none",
                        input_fn=input_fn,
                    ).lower()
                    if raw_reg in ("", "none", "no"):
                        opts.ignore_region = None
                        break
                    if raw_reg in _WEBCAM_PRESETS:
                        opts.ignore_region = parse_region(_WEBCAM_PRESETS[raw_reg])
                        break
                    try:
                        opts.ignore_region = parse_region(raw_reg)
                        break
                    except ValueError as exc:
                        print(f"  Invalid region ({exc}). Try again or enter 'none'.")

                ocr_ans = _prompt(
                    "Embed searchable OCR text layer in PDF? (y/N)",
                    "y" if opts.ocr else "n",
                    input_fn=input_fn,
                ).lower()
                opts.ocr = ocr_ans.startswith("y")
                if opts.ocr:
                    langs = _prompt(
                        "OCR languages (auto or comma-separated tags, e.g. en-US,de-DE)",
                        opts.ocr_langs,
                        input_fn=input_fn,
                    )
                    opts.ocr_langs = langs or "auto"
                all_fr = _prompt(
                    "Decode all frames (slower, for sparse keyframes)? (y/N)",
                    "n" if opts.keyframes_only else "y",
                    input_fn=input_fn,
                ).lower()
                opts.keyframes_only = not all_fr.startswith("y")

            if not opts.slides_only:
                while True:
                    fmt = _prompt(
                        "Audio format (mp3 / m4a)", opts.audio_format, input_fn=input_fn
                    ).lower()
                    if fmt in ("mp3", "m4a"):
                        opts.audio_format = fmt
                        break
                    print("  Please enter 'mp3' or 'm4a'.")
                while True:
                    br = _prompt(
                        "Audio bitrate (e.g. 48k, 64k, 96k)", opts.bitrate, input_fn=input_fn
                    )
                    try:
                        opts.bitrate = validate_bitrate(br or opts.bitrate)
                        break
                    except ValueError as exc:
                        print(f"  {exc}")

            opts.max_mb = _prompt_int(
                "Max file size per part in MB (1-200)",
                opts.max_mb,
                1,
                200,
                input_fn=input_fn,
            )
            opts.jobs = _prompt_int("Parallel workers", opts.jobs, 1, 16, input_fn=input_fn)
            ov = _prompt("Overwrite existing outputs? (y/N)", "n", input_fn=input_fn).lower()
            opts.overwrite = ov.startswith("y")
        else:
            opts.out_dir = out_dir

        per_video_sources = 1 if (opts.audio_only or opts.slides_only) else 2
        est_sources = len(videos) * per_video_sources
        if est_sources > NOTEBOOKLM_MAX_SOURCES:
            print(
                f"\n{yellow}Note:{off} {len(videos)} videos x {per_video_sources} files "
                f"= ~{est_sources} sources, exceeding NotebookLM's "
                f"{NOTEBOOKLM_MAX_SOURCES}-source limit per notebook."
            )
            if (
                not opts.audio_only
                and not opts.slides_only
                and len(videos) <= NOTEBOOKLM_MAX_SOURCES
            ):
                switch = _prompt(
                    "Switch to audio-only so everything fits in 1 notebook? (y/N)",
                    "n",
                    input_fn=input_fn,
                ).lower()
                if switch.startswith("y"):
                    opts.audio_only = True

        print(f"\n{bold}Summary{off}")
        print(f"  Videos:     {len(videos)}")
        print(f"  Output dir: {out_dir}")
        if not opts.audio_only:
            cap = "unlimited" if opts.max_slides == 0 else str(opts.max_slides)
            ocr_tag = f", OCR={opts.ocr_langs}" if opts.ocr else ""
            print(
                f"  Slides PDF: max {cap} slides, interval {opts.interval:g}s, "
                f"stable {opts.min_stable_sec:g}s{ocr_tag}"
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
