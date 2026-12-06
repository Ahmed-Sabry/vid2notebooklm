"""Zero-dependency local Web GUI for vid2notebooklm using Python's stdlib HTTP server."""

from __future__ import annotations

import argparse
import hmac
import importlib.resources
import json
import os
import secrets
import shutil
import subprocess
import sys
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from vid2notebooklm import __version__
from vid2notebooklm.cli import (
    VideoResult,
    _configure_stdio_utf8,
    _result_to_dict,
    discover_videos,
    process_batch,
    resolve_out_dir,
)
from vid2notebooklm.config import (
    NOTEBOOKLM_MAX_SOURCES,
    VIDEO_EXTENSIONS,
    Options,
    parse_region,
    validate_bitrate,
)
from vid2notebooklm.ffmpeg import FFmpegError, check_ffmpeg


class GuiState:
    """Thread-safe conversion job state held per GUI server instance."""

    def __init__(self, csrf_token: str) -> None:
        self.csrf_token = csrf_token
        self.lock = threading.Lock()
        self.state = "idle"
        self.completed = 0
        self.total = 0
        self.out_dir = ""
        self.error = ""
        self.results: list[dict[str, object]] = []
        self.failures: list[dict[str, str]] = []
        self.active_stages: dict[str, str] = {}
        self.cancel_event = threading.Event()
        self.worker: threading.Thread | None = None
        self.server: ThreadingHTTPServer | None = None

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            total_bytes = sum(
                int(r.get("output_bytes", 0)) for r in self.results  # type: ignore[arg-type]
            )
            total_files = sum(
                len(r.get("audio_files", []))  # type: ignore[arg-type]
                + len(r.get("pdf_files", []))  # type: ignore[arg-type]
                + len(r.get("md_files", []))  # type: ignore[arg-type]
                for r in self.results
            )
            return {
                "version": __version__,
                "state": self.state,
                "completed": self.completed,
                "total": self.total,
                "out_dir": self.out_dir,
                "error": self.error,
                "total_files": total_files,
                "total_mb": round(total_bytes / 1_000_000, 2),
                "notebooklm_max_sources": NOTEBOOKLM_MAX_SOURCES,
                "notebooklm_limit_exceeded": total_files > NOTEBOOKLM_MAX_SOURCES,
                "active_stages": dict(self.active_stages),
                "results": list(self.results),
                "failures": list(self.failures),
            }


def load_gui_html() -> str:
    """Load the packaged `gui.html` template."""
    return (
        importlib.resources.files("vid2notebooklm")
        .joinpath("gui.html")
        .read_text(encoding="utf-8")
    )


def _clean_gui_path(raw: object) -> str:
    s = str(raw or "").strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"'):
        s = s[1:-1].strip()
    if os.name == "nt" and len(s) == 2 and s[1] == ":" and s[0].isalpha():
        s += "\\"
    return s


def _folder_shortcuts() -> list[dict[str, str]]:
    home = Path.home()
    candidates = [
        ("Home", home),
        ("Downloads", home / "Downloads"),
        ("Desktop", home / "Desktop"),
        ("Movies", home / "Movies"),
        ("Videos", home / "Videos"),
        ("Documents", home / "Documents"),
    ]
    shortcuts: list[dict[str, str]] = []
    for label, path in candidates:
        if path.is_dir():
            shortcuts.append({"label": label, "path": str(path)})
    if os.name == "nt":
        import string

        for letter in string.ascii_uppercase:
            drive = Path(f"{letter}:\\")
            if drive.exists():
                shortcuts.append({"label": f"{letter}:\\", "path": str(drive)})
    return shortcuts


def _build_options_from_payload(data: dict[str, Any]) -> tuple[list[Path], Options]:
    raw_input = _clean_gui_path(data.get("input", ""))
    if not raw_input:
        raise ValueError("Please enter or select a video file or folder path.")
    inputs = [Path(raw_input)]

    mode = str(data.get("mode", "both"))
    out_raw = _clean_gui_path(data.get("out_dir", ""))
    reg_raw = str(data.get("ignore_region", "")).strip()
    region = parse_region(reg_raw) if reg_raw else None

    max_slides = int(data.get("max_slides", 120))
    interval = float(data.get("interval", 5.0))
    min_stable = float(data.get("min_stable_sec", 5.0))
    threshold = float(data.get("threshold", 0.20))
    dedup = float(data.get("dedup_threshold", 0.08))
    width = int(data.get("width", 1280))
    jpeg_quality = int(data.get("jpeg_quality", 82))
    max_mb = int(data.get("max_mb", 190))
    jobs = int(data.get("jobs", 2))
    audio_format = str(data.get("audio_format", "mp3"))
    bitrate = validate_bitrate(str(data.get("bitrate", "64k") or "64k"))
    ocr_langs = str(data.get("ocr_langs", "auto")).strip() or "auto"

    if interval <= 0:
        raise ValueError("Sample interval must be > 0")
    if min_stable < 0:
        raise ValueError("Min stable seconds must be >= 0")
    if not (0.0 < threshold <= 1.0):
        raise ValueError("Threshold must be in (0, 1]")
    if not (0.0 <= dedup <= 1.0):
        raise ValueError("Duplicate filter threshold must be in [0, 1]")
    if width < 160:
        raise ValueError("Width must be >= 160")
    if not (1 <= jpeg_quality <= 95):
        raise ValueError("JPEG quality must be in [1, 95]")
    if max_slides < 0:
        raise ValueError("Max slides must be >= 0")
    if not (1 <= max_mb <= 200):
        raise ValueError("Max MB must be in [1, 200]")
    if jobs < 1:
        raise ValueError("Parallel workers must be >= 1")
    if audio_format not in ("mp3", "m4a"):
        raise ValueError("Audio format must be mp3 or m4a")

    opts = Options(
        out_dir=Path(out_raw) if out_raw else None,
        audio_only=(mode == "audio"),
        slides_only=(mode == "slides"),
        bitrate=bitrate,
        audio_format=audio_format,
        interval=interval,
        width=width,
        threshold=threshold,
        min_stable_sec=min_stable,
        dedup_threshold=dedup,
        max_slides=max_slides,
        ignore_region=region,
        jpeg_quality=jpeg_quality,
        ocr=bool(data.get("ocr", False)),
        ocr_langs=ocr_langs,
        ocr_md=bool(data.get("ocr_md", False)),
        max_mb=max_mb,
        jobs=jobs,
        overwrite=bool(data.get("overwrite", False)),
        keyframes_only=not bool(data.get("all_frames", False)),
    )
    return inputs, opts


def _is_path_within(target: Path, allowed_root: Path) -> bool:
    try:
        resolved_target = target.resolve()
        resolved_root = allowed_root.resolve()
        return resolved_target == resolved_root or resolved_root in resolved_target.parents
    except OSError:
        return False


def _make_handler(gui_state: GuiState) -> type[BaseHTTPRequestHandler]:
    class GuiHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self) -> dict[str, Any]:
            token = self.headers.get("X-CSRF-Token", "")
            if not hmac.compare_digest(token, gui_state.csrf_token):
                raise PermissionError("Invalid or missing CSRF token.")
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("Expected JSON object.")
            return data

        def do_GET(self) -> None:
            if self.path == "/" or self.path.startswith("/?"):
                has_ffmpeg = (
                    shutil.which("ffmpeg") is not None
                    and shutil.which("ffprobe") is not None
                )
                html = (
                    load_gui_html()
                    .replace("__CSRF_TOKEN__", gui_state.csrf_token)
                    .replace("__VERSION__", __version__)
                    .replace("__IS_MAC__", "true" if sys.platform == "darwin" else "false")
                    .replace("__HAS_FFMPEG__", "true" if has_ffmpeg else "false")
                ).encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(html)
                return

            if self.path == "/api/status":
                self._send_json(HTTPStatus.OK, gui_state.snapshot())
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

        def do_POST(self) -> None:
            try:
                data = self._read_json()
            except PermissionError as exc:
                self._send_json(HTTPStatus.FORBIDDEN, {"error": str(exc)})
                return
            except (ValueError, json.JSONDecodeError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return

            if self.path == "/api/browse":
                raw = _clean_gui_path(data.get("path", ""))
                target = Path(raw).expanduser() if raw else Path.home()
                if target.is_file():
                    target = target.parent
                if not target.is_dir():
                    target = Path.home()
                resolved = target.resolve()
                dirs = []
                videos = []
                try:
                    for entry in sorted(resolved.iterdir(), key=lambda p: p.name.lower()):
                        if entry.name.startswith("."):
                            continue
                        try:
                            if entry.is_dir():
                                dirs.append({"name": entry.name, "path": str(entry)})
                            elif entry.is_file() and entry.suffix.lower() in VIDEO_EXTENSIONS:
                                size_mb = round(entry.stat().st_size / 1_000_000, 1)
                                videos.append(
                                    {
                                        "name": entry.name,
                                        "path": str(entry),
                                        "mb": size_mb,
                                    }
                                )
                        except OSError:
                            continue
                except OSError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "current": str(resolved),
                        "parent": str(resolved.parent),
                        "shortcuts": _folder_shortcuts(),
                        "dirs": dirs,
                        "videos": videos,
                    },
                )
                return

            if self.path == "/api/pick-native":
                if sys.platform != "darwin":
                    self._send_json(HTTPStatus.OK, {"supported": False, "path": ""})
                    return
                kind = str(data.get("kind", "folder")).lower()
                script = (
                    'POSIX path of (choose file of type {"public.movie"} '
                    'with prompt "Select a lecture or course video")'
                    if kind == "file"
                    else 'POSIX path of (choose folder with prompt "Select course video folder")'
                )
                proc = subprocess.run(
                    ["osascript", "-e", script],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    check=False,
                )
                picked = proc.stdout.strip() if proc.returncode == 0 else ""
                self._send_json(HTTPStatus.OK, {"supported": True, "path": picked})
                return

            if self.path == "/api/inspect":
                raw = _clean_gui_path(data.get("input", ""))
                if not raw:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "No path provided."})
                    return
                try:
                    inputs = [Path(raw)]
                    videos = discover_videos(inputs)
                except FileNotFoundError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                if not videos:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "No video files found."})
                    return
                out_dir = resolve_out_dir(inputs, None)
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "count": len(videos),
                        "videos": [str(v) for v in videos],
                        "default_out_dir": str(out_dir),
                    },
                )
                return

            if self.path == "/api/start":
                try:
                    inputs, opts = _build_options_from_payload(data)
                    videos = discover_videos(inputs)
                    if not videos:
                        raise ValueError("No video files found.")
                    check_ffmpeg()
                except (ValueError, FileNotFoundError, FFmpegError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return

                out_dir = resolve_out_dir(inputs, opts.out_dir)
                with gui_state.lock:
                    if gui_state.state == "running":
                        self._send_json(
                            HTTPStatus.CONFLICT, {"error": "A conversion job is already running."}
                        )
                        return
                    gui_state.state = "running"
                    gui_state.completed = 0
                    gui_state.total = len(videos)
                    gui_state.out_dir = str(out_dir)
                    gui_state.error = ""
                    gui_state.results = []
                    gui_state.failures = []
                    gui_state.active_stages = {}
                    gui_state.cancel_event.clear()

                def _on_stage(video: Path, stage: str) -> None:
                    with gui_state.lock:
                        gui_state.active_stages[str(video)] = stage

                def _on_progress(
                    _idx: int,
                    _total: int,
                    res: VideoResult | None,
                    video: Path,
                    err: str | None,
                ) -> None:
                    with gui_state.lock:
                        gui_state.active_stages.pop(str(video), None)
                        gui_state.completed += 1
                        if res is not None:
                            gui_state.results.append(_result_to_dict(res))
                        if err is not None:
                            gui_state.failures.append({"video": str(video), "error": err})

                def _worker() -> None:
                    try:
                        process_batch(
                            videos,
                            out_dir,
                            opts,
                            on_progress=_on_progress,
                            cancel_event=gui_state.cancel_event,
                            on_stage=_on_stage,
                        )
                        with gui_state.lock:
                            gui_state.active_stages.clear()
                            if gui_state.cancel_event.is_set():
                                gui_state.state = "error"
                                gui_state.error = "Cancelled."
                            else:
                                gui_state.state = "done"
                    except Exception as exc:  # noqa: BLE001
                        with gui_state.lock:
                            gui_state.active_stages.clear()
                            gui_state.state = "error"
                            gui_state.error = str(exc)

                t = threading.Thread(target=_worker, daemon=True)
                gui_state.worker = t
                t.start()
                self._send_json(HTTPStatus.ACCEPTED, {"started": True, "total": len(videos)})
                return

            if self.path == "/api/cancel":
                gui_state.cancel_event.set()
                self._send_json(HTTPStatus.OK, {"cancelling": True})
                return

            if self.path == "/api/open":
                raw = str(data.get("path", "")).strip()
                if not raw or not gui_state.out_dir:
                    self._send_json(
                        HTTPStatus.FORBIDDEN, {"error": "Output path is not available yet."}
                    )
                    return
                target = Path(raw)
                if not _is_path_within(target, Path(gui_state.out_dir)):
                    self._send_json(
                        HTTPStatus.FORBIDDEN,
                        {"error": "Refusing to open paths outside the active output directory."},
                    )
                    return
                if not target.exists():
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Path does not exist."})
                    return
                try:
                    if sys.platform == "darwin":
                        subprocess.Popen(["open", str(target)])
                    elif sys.platform == "win32":
                        os.startfile(str(target))  # type: ignore[attr-defined]
                    else:
                        opener = shutil.which("xdg-open")
                        if opener is None:
                            raise OSError("xdg-open was not found on PATH.")
                        subprocess.Popen([opener, str(target)])
                except OSError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                self._send_json(HTTPStatus.OK, {"opened": True})
                return

            if self.path == "/api/shutdown":
                gui_state.cancel_event.set()
                self._send_json(HTTPStatus.OK, {"shutting_down": True})
                srv = gui_state.server
                if srv is not None:
                    threading.Thread(target=srv.shutdown, daemon=True).start()
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

    return GuiHandler


def create_server(host: str = "127.0.0.1", port: int = 0) -> tuple[ThreadingHTTPServer, GuiState]:
    """Create a bound local GUI server and return `(server, state)`."""
    state = GuiState(csrf_token=secrets.token_urlsafe(24))
    handler = _make_handler(state)
    server = ThreadingHTTPServer((host, port), handler)
    state.server = server
    return server, state


def launch_gui(port: int = 0, open_browser: bool = True) -> int:
    """Start the local Web GUI server and block until stopped or Ctrl+C."""
    server, _state = create_server(port=port)
    actual_port = server.server_address[1]
    url = f"http://127.0.0.1:{actual_port}/"
    print(f"vid2notebooklm GUI running at {url}")
    print("Press Ctrl+C (or click Stop Server in the browser) to stop.")
    if open_browser:
        threading.Timer(0.25, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.shutdown()
        server.server_close()
    return 0


def main(argv: list[str] | None = None) -> int:
    """Entry point for `vid2notebooklm-gui`."""
    _configure_stdio_utf8()
    parser = argparse.ArgumentParser(
        prog="vid2notebooklm-gui",
        description="Launch the vid2notebooklm local Web GUI.",
    )
    parser.add_argument("--port", type=int, default=0, help="Port to listen on (default: auto)")
    parser.add_argument(
        "--no-browser", action="store_true", help="Do not automatically open browser"
    )
    ns = parser.parse_args(argv)
    return launch_gui(port=ns.port, open_browser=not ns.no_browser)
