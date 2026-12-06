"""Tests for the zero-dependency local Web GUI server."""

from __future__ import annotations

import json
import re
import shutil
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from vid2notebooklm.gui import create_server


def _http(
    url: str,
    body: dict[str, object] | None = None,
    csrf: str | None = None,
) -> tuple[int, str]:
    headers: dict[str, str] = {}
    data: bytes | None = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if csrf is not None:
        headers["X-CSRF-Token"] = csrf
    req = urllib.request.Request(
        url,
        data=data,
        headers=headers,
        method="POST" if body is not None else "GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8")


def test_gui_endpoints_and_csrf_protection(tmp_path: Path) -> None:
    video = tmp_path / "lesson.mp4"
    video.write_bytes(b"0")
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    (out_dir / "lesson.mp3").write_bytes(b"ID3cached")
    (out_dir / "lesson - slides.pdf").write_bytes(b"%PDF-cached")

    server, state = create_server(port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"

        # GET / serves HTML containing the CSRF token and XSS escaping helper
        status, html = _http(f"{base}/")
        assert status == 200
        assert "vid2notebooklm" in html
        assert "function escapeHtml" in html
        match = re.search(r'const CSRF = "([^"]+)"', html)
        assert match is not None
        token = match.group(1)
        assert token == state.csrf_token

        # POST without CSRF token is rejected with 403
        st_403, _ = _http(f"{base}/api/browse", body={"path": str(tmp_path)})
        assert st_403 == 403

        # POST /api/browse lists video file and quick shortcuts
        st_browse, raw_browse = _http(
            f"{base}/api/browse", body={"path": str(tmp_path)}, csrf=token
        )
        assert st_browse == 200
        browse_data = json.loads(raw_browse)
        assert [v["name"] for v in browse_data["videos"]] == ["lesson.mp4"]
        assert isinstance(browse_data["shortcuts"], list)

        # POST /api/inspect counts videos
        st_ins, raw_ins = _http(f"{base}/api/inspect", body={"input": str(tmp_path)}, csrf=token)
        assert st_ins == 200
        ins_data = json.loads(raw_ins)
        assert ins_data["count"] == 1

        # /api/open must refuse paths outside the active output folder
        st_open_403, _ = _http(
            f"{base}/api/open", body={"path": str(tmp_path)}, csrf=token
        )
        assert st_open_403 == 403

        if shutil.which("ffmpeg") and shutil.which("ffprobe"):
            st_start, raw_start = _http(
                f"{base}/api/start",
                body={
                    "input": str(video),
                    "out_dir": str(out_dir),
                    "mode": "both",
                    "width": 1024,
                    "jpeg_quality": 80,
                },
                csrf=token,
            )
            assert st_start == 202
            assert json.loads(raw_start)["started"] is True

            deadline = time.monotonic() + 5.0
            final_status: dict[str, object] = {}
            while time.monotonic() < deadline:
                _, raw_st = _http(f"{base}/api/status")
                final_status = json.loads(raw_st)
                if final_status["state"] != "running":
                    break
                time.sleep(0.05)

            assert final_status["state"] == "done"
            assert final_status["total_files"] == 2
            assert "active_stages" in final_status
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_gui_shutdown_endpoint() -> None:
    server, state = create_server(port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        st, body = _http(f"{base}/api/shutdown", body={}, csrf=state.csrf_token)
        assert st == 200
        assert json.loads(body)["shutting_down"] is True
        thread.join(timeout=3)
        assert not thread.is_alive()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
