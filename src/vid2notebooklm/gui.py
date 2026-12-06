"""Zero-dependency local Web GUI for vid2notebooklm using Python's stdlib HTTP server."""

from __future__ import annotations

import argparse
import hmac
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
    _result_to_dict,
    discover_videos,
    process_batch,
    resolve_out_dir,
)
from vid2notebooklm.config import NOTEBOOKLM_MAX_SOURCES, VIDEO_EXTENSIONS, Options, parse_region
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
        self.cancel_event = threading.Event()
        self.worker: threading.Thread | None = None

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            total_bytes = sum(
                int(r.get("output_bytes", 0)) for r in self.results  # type: ignore[arg-type]
            )
            total_files = sum(
                len(r.get("audio_files", [])) + len(r.get("pdf_files", []))  # type: ignore[arg-type]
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
                "results": list(self.results),
                "failures": list(self.failures),
            }


_HTML_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>vid2notebooklm</title>
<style>
  :root {
    --bg: #0f172a; --card: #1e293b; --muted: #94a3b8; --text: #f8fafc;
    --border: #334155; --accent: #38bdf8; --accent-fg: #082f49;
    --ok: #34d399; --err: #f87171; --warn: #fbbf24; --input: #0b1220;
  }
  @media (prefers-color-scheme: light) {
    :root {
      --bg: #f1f5f9; --card: #ffffff; --muted: #475569; --text: #0f172a;
      --border: #cbd5e1; --accent: #0284c7; --accent-fg: #ffffff;
      --ok: #059669; --err: #dc2626; --warn: #d97706; --input: #f8fafc;
    }
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; padding: 28px 16px; background: var(--bg); color: var(--text);
    font: 15px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  }
  .wrap { max-width: 880px; margin: 0 auto; display: grid; gap: 18px; }
  header {
    display: flex; justify-content: space-between; align-items: baseline; flex-wrap: wrap; gap: 8px;
  }
  h1 { margin: 0; font-size: 24px; letter-spacing: -0.02em; }
  .sub { color: var(--muted); font-size: 13px; }
  .card {
    background: var(--card); border: 1px solid var(--border);
    border-radius: 14px; padding: 20px; display: grid; gap: 14px;
  }
  .row { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
  label {
    font-size: 13px; font-weight: 600; display: block; margin-bottom: 4px; color: var(--muted);
  }
  input[type="text"], input[type="number"], select {
    width: 100%; padding: 9px 12px; border-radius: 8px; border: 1px solid var(--border);
    background: var(--input); color: var(--text); font: inherit;
  }
  .grow { flex: 1 1 260px; }
  button {
    padding: 9px 15px; border-radius: 8px; border: 1px solid var(--border);
    background: var(--input); color: var(--text); font: inherit; font-weight: 600;
    cursor: pointer;
  }
  button.primary { background: var(--accent); color: var(--accent-fg); border-color: transparent; }
  button.danger { border-color: var(--err); color: var(--err); }
  button:disabled { opacity: 0.5; cursor: not-allowed; }
  .pill-group { display: flex; gap: 8px; flex-wrap: wrap; }
  .pill {
    padding: 8px 14px; border-radius: 999px; border: 1px solid var(--border);
    background: var(--input); color: var(--text); cursor: pointer;
    font-weight: 600; font-size: 13px;
  }
  .pill.active { background: var(--accent); color: var(--accent-fg); border-color: transparent; }
  .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 12px; }
  .hidden { display: none !important; }
  .badge { font-size: 13px; color: var(--ok); font-weight: 600; }
  .badge.warn { color: var(--warn); }
  .badge.err { color: var(--err); }
  .cmd-box {
    background: var(--input); border: 1px solid var(--border); border-radius: 8px;
    padding: 10px 12px; font: 12px/1.4 ui-monospace, SFMono-Regular, Menlo, monospace;
    overflow-x: auto; white-space: nowrap; color: var(--muted);
  }
  .bar-wrap {
    height: 10px; background: var(--input); border-radius: 999px;
    overflow: hidden; border: 1px solid var(--border);
  }
  .bar { height: 100%; width: 0%; background: var(--accent); transition: width 0.25s ease; }
  table { width: 100%; border-collapse: collapse; font-size: 13px; }
  th, td { text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--border); }
  th { color: var(--muted); font-weight: 600; }
  .modal-bg {
    position: fixed; inset: 0; background: rgba(0,0,0,0.55);
    display: flex; align-items: center; justify-content: center; padding: 16px; z-index: 20;
  }
  .modal {
    width: 100%; max-width: 640px; max-height: 80vh; background: var(--card);
    border: 1px solid var(--border); border-radius: 14px; padding: 18px;
    display: grid; grid-template-rows: auto auto 1fr auto; gap: 12px;
  }
  .browse-list {
    overflow-y: auto; border: 1px solid var(--border);
    border-radius: 8px; background: var(--input);
  }
  .browse-item {
    display: flex; justify-content: space-between; padding: 8px 12px;
    border-bottom: 1px solid var(--border); cursor: pointer; font-size: 13px;
  }
  .browse-item:hover { background: rgba(56,189,248,0.12); }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>vid2notebooklm</h1>
      <div class="sub">
        Convert course videos into NotebookLM-ready MP3 audio + timestamped slide PDFs (&lt; 200 MB)
      </div>
    </div>
    <span class="sub">v__VERSION__</span>
  </header>

  <section id="ffmpegWarn" class="card hidden">
    <div class="badge err">
      FFmpeg was not detected on PATH. Install FFmpeg before converting videos.
    </div>
  </section>

  <section class="card">
    <div>
      <label for="inputPath">1. Video file or course folder</label>
      <div class="row">
        <div class="grow">
          <input id="inputPath" type="text" placeholder="/Users/you/Downloads/course-folder">
        </div>
        <button id="browseBtn" type="button">Browse...</button>
        <button id="nativeBtn" type="button" class="hidden">Pick Folder...</button>
      </div>
    </div>
    <div id="inspectMsg" class="sub">Choose a video file or folder to inspect.</div>
  </section>

  <section class="card">
    <div class="row" style="justify-content: space-between;">
      <div>
        <label style="margin:0;">2. Mode &amp; Configuration</label>
        <div class="sub" id="modeHint">
          Default: Mono MP3 (64k) + Slides PDF (up to 120 slides, 5s interval, &lt; 190 MB)
        </div>
      </div>
      <div class="pill-group">
        <button id="modeDefault" type="button" class="pill active">Default (Recommended)</button>
        <button id="modeCustom" type="button" class="pill">Customize Settings</button>
      </div>
    </div>

    <div id="customPanel" class="hidden"
         style="display:grid; gap:14px; border-top:1px solid var(--border); padding-top:14px;">
      <div class="grid">
        <div style="grid-column: 1 / -1;">
          <label for="outDir">Output folder (leave blank for &lt;input&gt;/notebooklm)</label>
          <input id="outDir" type="text" placeholder="Auto: <input folder>/notebooklm">
        </div>
        <div>
          <label for="outputMode">Outputs</label>
          <select id="outputMode">
            <option value="both">Audio (.mp3) + Slides (.pdf)</option>
            <option value="audio">Audio only</option>
            <option value="slides">Slides PDF only</option>
          </select>
        </div>
        <div>
          <label for="maxSlides">Max slides per PDF (0 = unlimited)</label>
          <input id="maxSlides" type="number" min="0" value="120">
        </div>
        <div>
          <label for="interval">Sample interval (seconds)</label>
          <input id="interval" type="number" min="0.5" step="0.5" value="5">
        </div>
        <div>
          <label for="minStable">Min stable seconds (0 = keep all)</label>
          <input id="minStable" type="number" min="0" step="0.5" value="5">
        </div>
        <div>
          <label for="threshold">Scene change threshold (0.05–1.0)</label>
          <input id="threshold" type="number" min="0.05" max="1" step="0.05" value="0.20">
        </div>
        <div>
          <label for="dedup">Duplicate filter threshold</label>
          <input id="dedup" type="number" min="0" max="1" step="0.02" value="0.08">
        </div>
        <div>
          <label for="webcamPreset">Ignore webcam corner</label>
          <select id="webcamPreset">
            <option value="">None</option>
            <option value="0.72,0.0,0.28,0.30">Top-right corner</option>
            <option value="0.0,0.0,0.28,0.30">Top-left corner</option>
            <option value="0.72,0.70,0.28,0.30">Bottom-right corner</option>
            <option value="0.0,0.70,0.28,0.30">Bottom-left corner</option>
            <option value="custom">Custom (x,y,w,h)</option>
          </select>
        </div>
        <div id="customRegionWrap" class="hidden">
          <label for="customRegion">Custom region (x,y,w,h)</label>
          <input id="customRegion" type="text" placeholder="0.72,0.0,0.28,0.30">
        </div>
        <div>
          <label for="audioFormat">Audio format</label>
          <select id="audioFormat">
            <option value="mp3">MP3</option>
            <option value="m4a">M4A (AAC)</option>
          </select>
        </div>
        <div>
          <label for="bitrate">Audio bitrate</label>
          <select id="bitrate">
            <option value="48k">48k (smallest)</option>
            <option value="64k" selected>64k (recommended)</option>
            <option value="96k">96k (high)</option>
          </select>
        </div>
        <div>
          <label for="maxMb">Max file size (MB)</label>
          <input id="maxMb" type="number" min="1" max="200" value="190">
        </div>
        <div>
          <label for="jobs">Parallel workers</label>
          <input id="jobs" type="number" min="1" max="16" value="2">
        </div>
      </div>
      <div class="row">
        <label style="display:flex;align-items:center;gap:6px;margin:0;cursor:pointer;">
          <input id="overwrite" type="checkbox"> Overwrite existing outputs
        </label>
        <label style="display:flex;align-items:center;gap:6px;margin:0;cursor:pointer;">
          <input id="allFrames" type="checkbox"> Decode all frames (slower, for sparse keyframes)
        </label>
        <label style="display:flex;align-items:center;gap:6px;margin:0;cursor:pointer;">
          <input id="ocr" type="checkbox"> Embed OCR text layer (for handwritten whiteboards)
        </label>
      </div>
    </div>

    <div class="row">
      <div id="cliPreview" class="cmd-box grow">vid2notebooklm &lt;path&gt;</div>
      <button id="copyCmdBtn" type="button">Copy CLI</button>
    </div>
  </section>

  <section class="card">
    <div class="row" style="justify-content: space-between;">
      <div class="row">
        <button id="startBtn" type="button" class="primary">Convert to NotebookLM</button>
        <button id="cancelBtn" type="button" class="danger hidden">Cancel</button>
      </div>
      <button id="openOutBtn" type="button" class="hidden">Open Output Folder</button>
    </div>

    <div id="progressWrap" class="hidden" style="display:grid; gap:10px;">
      <div class="bar-wrap"><div id="progressBar" class="bar"></div></div>
      <div id="statusLine" class="sub">Waiting...</div>
      <div id="limitWarn" class="badge warn hidden"></div>
      <table>
        <thead><tr><th>Video</th><th>Audio</th><th>Slides PDF</th><th>Time</th></tr></thead>
        <tbody id="resultsBody"></tbody>
      </table>
    </div>
  </section>
</div>

<div id="browseModal" class="modal-bg hidden">
  <div class="modal">
    <div class="row" style="justify-content: space-between;">
      <strong>Select a video file or folder</strong>
      <button id="closeModalBtn" type="button">Close</button>
    </div>
    <div class="row">
      <button id="upDirBtn" type="button">Up</button>
      <div id="browseCur" class="cmd-box grow"></div>
      <button id="chooseDirBtn" type="button" class="primary">Use This Folder</button>
    </div>
    <div id="browseList" class="browse-list"></div>
  </div>
</div>

<script>
const CSRF = "__CSRF_TOKEN__";
const IS_MAC = __IS_MAC__;
const HAS_FFMPEG = __HAS_FFMPEG__;
let isCustom = false;
let pollTimer = null;
let lastOutDir = "";
let browseCurDir = "";

const $ = (id) => document.getElementById(id);
if (!HAS_FFMPEG) $("ffmpegWarn").classList.remove("hidden");
if (IS_MAC) $("nativeBtn").classList.remove("hidden");

async function api(path, body = null) {
  const opts = body === null
    ? { method: "GET" }
    : {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": CSRF },
        body: JSON.stringify(body),
      };
  const res = await fetch(path, opts);
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || ("HTTP " + res.status));
  return data;
}

function setMode(custom) {
  isCustom = custom;
  $("modeDefault").classList.toggle("active", !custom);
  $("modeCustom").classList.toggle("active", custom);
  $("customPanel").classList.toggle("hidden", !custom);
  updatePreview();
}
$("modeDefault").onclick = () => setMode(false);
$("modeCustom").onclick = () => setMode(true);
$("webcamPreset").onchange = () => {
  $("customRegionWrap").classList.toggle("hidden", $("webcamPreset").value !== "custom");
  updatePreview();
};

function currentPayload() {
  if (!isCustom) {
    return { input: $("inputPath").value.trim(), mode: "both", max_slides: 120, jobs: 2 };
  }
  let region = $("webcamPreset").value;
  if (region === "custom") region = $("customRegion").value.trim();
  return {
    input: $("inputPath").value.trim(),
    out_dir: $("outDir").value.trim(),
    mode: $("outputMode").value,
    max_slides: Number($("maxSlides").value || 120),
    interval: Number($("interval").value || 5),
    min_stable_sec: Number($("minStable").value ?? 5),
    threshold: Number($("threshold").value || 0.2),
    dedup_threshold: Number($("dedup").value ?? 0.08),
    ignore_region: region,
    audio_format: $("audioFormat").value,
    bitrate: $("bitrate").value,
    max_mb: Number($("maxMb").value || 190),
    jobs: Number($("jobs").value || 2),
    overwrite: $("overwrite").checked,
    all_frames: $("allFrames").checked,
    ocr: $("ocr").checked,
  };
}

function updatePreview() {
  const p = currentPayload();
  const q = (s) => /\\s/.test(s) ? '"' + s + '"' : (s || "<path>");
  const parts = ["vid2notebooklm", q(p.input)];
  if (isCustom) {
    if (p.out_dir) parts.push("-o", q(p.out_dir));
    if (p.mode === "audio") parts.push("--audio-only");
    if (p.mode === "slides") parts.push("--slides-only");
    if (p.max_slides !== 120) parts.push("--max-slides", p.max_slides);
    if (p.interval !== 5) parts.push("--interval", p.interval);
    if (p.min_stable_sec !== 5) parts.push("--min-stable-sec", p.min_stable_sec);
    if (p.threshold !== 0.2) parts.push("--threshold", p.threshold);
    if (p.ignore_region) parts.push("--ignore-region", p.ignore_region);
    if (p.audio_format !== "mp3") parts.push("--audio-format", p.audio_format);
    if (p.bitrate !== "64k") parts.push("--bitrate", p.bitrate);
    if (p.jobs !== 2) parts.push("-j", p.jobs);
    if (p.overwrite) parts.push("--overwrite");
    if (p.all_frames) parts.push("--all-frames");
    if (p.ocr) parts.push("--ocr");
  }
  $("cliPreview").textContent = parts.join(" ");
}

for (const el of document.querySelectorAll("#inputPath, #customPanel input, #customPanel select")) {
  el.addEventListener("input", updatePreview);
  el.addEventListener("change", updatePreview);
}

let inspectTimer = null;
async function inspectInput() {
  const val = $("inputPath").value.trim();
  if (!val) { $("inspectMsg").textContent = "Choose a video file or folder to inspect."; return; }
  try {
    const info = await api("/api/inspect", { input: val });
    $("inspectMsg").innerHTML =
      `<span class="badge">Found ${info.count} video(s)</span> — output: ${info.default_out_dir}`;
  } catch (err) {
    $("inspectMsg").innerHTML = `<span class="badge err">${err.message}</span>`;
  }
}
$("inputPath").addEventListener("input", () => {
  clearTimeout(inspectTimer);
  inspectTimer = setTimeout(inspectInput, 300);
});

$("copyCmdBtn").onclick = async () => {
  await navigator.clipboard.writeText($("cliPreview").textContent);
  $("copyCmdBtn").textContent = "Copied!";
  setTimeout(() => $("copyCmdBtn").textContent = "Copy CLI", 1200);
};

async function openBrowse(dir = "") {
  try {
    const data = await api("/api/browse", { path: dir });
    browseCurDir = data.current;
    $("browseCur").textContent = data.current;
    const list = $("browseList");
    list.innerHTML = "";
    for (const d of data.dirs) {
      const div = document.createElement("div");
      div.className = "browse-item";
      div.innerHTML = `<span>📁 ${d.name}</span><span class="sub">folder</span>`;
      div.onclick = () => openBrowse(d.path);
      list.appendChild(div);
    }
    for (const f of data.videos) {
      const div = document.createElement("div");
      div.className = "browse-item";
      div.innerHTML = `<span>🎬 ${f.name}</span><span class="sub">${f.mb} MB</span>`;
      div.onclick = () => {
        $("inputPath").value = f.path;
        $("browseModal").classList.add("hidden");
        updatePreview();
        inspectInput();
      };
      list.appendChild(div);
    }
    $("upDirBtn").onclick = () => openBrowse(data.parent);
    $("browseModal").classList.remove("hidden");
  } catch (err) {
    alert(err.message);
  }
}
$("browseBtn").onclick = () => openBrowse($("inputPath").value.trim());
$("closeModalBtn").onclick = () => $("browseModal").classList.add("hidden");
$("chooseDirBtn").onclick = () => {
  $("inputPath").value = browseCurDir;
  $("browseModal").classList.add("hidden");
  updatePreview();
  inspectInput();
};
$("nativeBtn").onclick = async () => {
  try {
    const res = await api("/api/pick-native", {});
    if (res.path) {
      $("inputPath").value = res.path;
      updatePreview();
      inspectInput();
    }
  } catch (err) {
    alert(err.message);
  }
};

function renderStatus(st) {
  $("progressWrap").classList.remove("hidden");
  const pct = st.total > 0 ? Math.round((st.completed / st.total) * 100) : 0;
  $("progressBar").style.width = pct + "%";
  if (st.out_dir) lastOutDir = st.out_dir;

  if (st.state === "running") {
    $("startBtn").disabled = true;
    $("cancelBtn").classList.remove("hidden");
    $("statusLine").textContent = `Processing ${st.completed} / ${st.total} videos...`;
  } else {
    $("startBtn").disabled = false;
    $("cancelBtn").classList.add("hidden");
    if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
    if (st.state === "done") {
      $("statusLine").innerHTML =
        `<span class="badge">Done: ${st.results.length} / ${st.total} video(s)` +
        ` -> ${st.total_files} file(s) (${st.total_mb} MB)</span>`;
      if (lastOutDir) $("openOutBtn").classList.remove("hidden");
    } else if (st.state === "error") {
      $("statusLine").innerHTML = `<span class="badge err">${st.error}</span>`;
    }
  }

  if (st.notebooklm_limit_exceeded) {
    $("limitWarn").classList.remove("hidden");
    $("limitWarn").textContent =
      `Note: ${st.total_files} files exceeds NotebookLM's ` +
      `${st.notebooklm_max_sources}-source limit per notebook; split across 2 notebooks.`;
  } else {
    $("limitWarn").classList.add("hidden");
  }

  const tbody = $("resultsBody");
  tbody.innerHTML = "";
  for (const r of st.results) {
    const name = r.video.split(/[\\\\/]/).pop();
    const aud = r.audio_files.length
      ? `${r.audio_files.length} (${
          r.skipped_audio ? "cached" : (r.output_bytes / 1e6).toFixed(1) + " MB total"
        })`
      : "—";
    const pdf = r.pdf_files.length
      ? (r.skipped_pdf ? "cached" : `${r.slide_count} pages`)
      : "0 slides";
    const tr = document.createElement("tr");
    tr.innerHTML = `<td>${name}</td><td>${aud}</td><td>${pdf}</td><td>${r.elapsed_sec}s</td>`;
    tbody.appendChild(tr);
  }
  for (const f of st.failures) {
    const name = f.video.split(/[\\\\/]/).pop();
    const tr = document.createElement("tr");
    tr.innerHTML = `<td>${name}</td><td colspan="3" class="badge err">${f.error}</td>`;
    tbody.appendChild(tr);
  }
}

$("startBtn").onclick = async () => {
  try {
    await api("/api/start", currentPayload());
    if (pollTimer) clearInterval(pollTimer);
    pollTimer = setInterval(async () => {
      renderStatus(await api("/api/status"));
    }, 600);
    renderStatus(await api("/api/status"));
  } catch (err) {
    alert(err.message);
  }
};
$("cancelBtn").onclick = () => api("/api/cancel", {});
$("openOutBtn").onclick = () => api("/api/open", { path: lastOutDir });
</script>
</body>
</html>
"""


def _build_options_from_payload(data: dict[str, Any]) -> tuple[list[Path], Options]:
    raw_input = str(data.get("input", "")).strip()
    if not raw_input:
        raise ValueError("Please enter or select a video file or folder path.")
    inputs = [Path(raw_input)]

    mode = str(data.get("mode", "both"))
    out_raw = str(data.get("out_dir", "")).strip()
    reg_raw = str(data.get("ignore_region", "")).strip()
    region = parse_region(reg_raw) if reg_raw else None

    max_slides = int(data.get("max_slides", 120))
    interval = float(data.get("interval", 5.0))
    min_stable = float(data.get("min_stable_sec", 5.0))
    threshold = float(data.get("threshold", 0.20))
    dedup = float(data.get("dedup_threshold", 0.08))
    max_mb = int(data.get("max_mb", 190))
    jobs = int(data.get("jobs", 2))
    audio_format = str(data.get("audio_format", "mp3"))
    bitrate = str(data.get("bitrate", "64k")).strip() or "64k"

    if interval <= 0:
        raise ValueError("Sample interval must be > 0")
    if min_stable < 0:
        raise ValueError("Min stable seconds must be >= 0")
    if not (0.0 < threshold <= 1.0):
        raise ValueError("Threshold must be in (0, 1]")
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
        threshold=threshold,
        min_stable_sec=min_stable,
        dedup_threshold=dedup,
        max_slides=max_slides,
        ignore_region=region,
        max_mb=max_mb,
        jobs=jobs,
        overwrite=bool(data.get("overwrite", False)),
        keyframes_only=not bool(data.get("all_frames", False)),
        ocr=bool(data.get("ocr", False)),
    )
    return inputs, opts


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
                    _HTML_TEMPLATE.replace("__CSRF_TOKEN__", gui_state.csrf_token)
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
                raw = str(data.get("path", "")).strip()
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
                        if entry.is_dir():
                            dirs.append({"name": entry.name, "path": str(entry)})
                        elif entry.is_file() and entry.suffix.lower() in VIDEO_EXTENSIONS:
                            videos.append(
                                {
                                    "name": entry.name,
                                    "path": str(entry),
                                    "mb": round(entry.stat().st_size / 1_000_000, 1),
                                }
                            )
                except OSError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "current": str(resolved),
                        "parent": str(resolved.parent),
                        "dirs": dirs,
                        "videos": videos,
                    },
                )
                return

            if self.path == "/api/pick-native":
                if sys.platform != "darwin":
                    self._send_json(HTTPStatus.OK, {"supported": False, "path": ""})
                    return
                proc = subprocess.run(
                    [
                        "osascript",
                        "-e",
                        'POSIX path of (choose folder with prompt "Select course video folder")',
                    ],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                picked = proc.stdout.strip() if proc.returncode == 0 else ""
                self._send_json(HTTPStatus.OK, {"supported": True, "path": picked})
                return

            if self.path == "/api/inspect":
                raw = str(data.get("input", "")).strip()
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
                    gui_state.cancel_event.clear()

                def _on_progress(
                    _idx: int,
                    _total: int,
                    res: VideoResult | None,
                    video: Path,
                    err: str | None,
                ) -> None:
                    with gui_state.lock:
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
                        )
                        with gui_state.lock:
                            if gui_state.cancel_event.is_set():
                                gui_state.state = "error"
                                gui_state.error = "Cancelled."
                            else:
                                gui_state.state = "done"
                    except Exception as exc:  # noqa: BLE001
                        with gui_state.lock:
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
                target = Path(raw)
                if not target.exists():
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Folder does not exist."})
                    return
                if sys.platform == "darwin":
                    subprocess.Popen(["open", str(target)])
                elif sys.platform == "win32":
                    os.startfile(str(target))  # type: ignore[attr-defined]
                else:
                    subprocess.Popen(["xdg-open", str(target)])
                self._send_json(HTTPStatus.OK, {"opened": True})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

    return GuiHandler


def create_server(host: str = "127.0.0.1", port: int = 0) -> tuple[ThreadingHTTPServer, GuiState]:
    """Create a bound local GUI server and return `(server, state)`."""
    state = GuiState(csrf_token=secrets.token_urlsafe(24))
    handler = _make_handler(state)
    server = ThreadingHTTPServer((host, port), handler)
    return server, state


def launch_gui(port: int = 0, open_browser: bool = True) -> int:
    """Start the local Web GUI server and block until Ctrl+C."""
    server, _state = create_server(port=port)
    actual_port = server.server_address[1]
    url = f"http://127.0.0.1:{actual_port}/"
    print(f"vid2notebooklm GUI running at {url}")
    print("Press Ctrl+C to stop.")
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
