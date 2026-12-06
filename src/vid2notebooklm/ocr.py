"""Cross-platform OCR helpers (Apple Vision on macOS, Tesseract fallback)."""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import threading
from pathlib import Path

from vid2notebooklm.ffmpeg import CancelledError, run_cancellable

_SWIFT_VISION_SCRIPT = r"""
import Foundation
import Vision
import ImageIO

let args = CommandLine.arguments
guard args.count >= 2 else { exit(1) }
let manifestURL = URL(fileURLWithPath: args[1])
let langsArg = args.count >= 3 ? args[2] : "auto"
let data = try Data(contentsOf: manifestURL)
let paths = try JSONDecoder().decode([String].self, from: data)

let requested = langsArg
    .split(separator: ",")
    .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
    .filter { !$0.isEmpty && $0.lowercased() != "auto" }

let probeReq = VNRecognizeTextRequest()
let supported = Set((try? probeReq.supportedRecognitionLanguages()) ?? [])
let langs = requested.filter { supported.contains($0) }

var results: [String] = []
for path in paths {
    let url = URL(fileURLWithPath: path)
    guard let src = CGImageSourceCreateWithURL(url as CFURL, nil),
          let cgImg = CGImageSourceCreateImageAtIndex(src, 0, nil) else {
        results.append("")
        continue
    }
    let req = VNRecognizeTextRequest()
    req.recognitionLevel = .accurate
    req.usesLanguageCorrection = true
    if langs.isEmpty {
        if #available(macOS 13.0, *) {
            req.automaticallyDetectsLanguage = true
        }
    } else {
        req.recognitionLanguages = langs
    }
    let handler = VNImageRequestHandler(cgImage: cgImg, options: [:])
    do {
        try handler.perform([req])
        let lines = (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }
        results.append(lines.joined(separator: "\n"))
    } catch {
        results.append("")
    }
}
let outData = try JSONEncoder().encode(results)
FileHandle.standardOutput.write(outData)
"""


def _ocr_with_swift_vision(
    frame_paths: list[Path],
    ocr_langs: str = "auto",
    verbose: bool = False,
    cancel_event: threading.Event | None = None,
) -> list[str] | None:
    if sys.platform != "darwin" or shutil.which("swift") is None:
        return None
    with tempfile.TemporaryDirectory(prefix="v2nlm-ocr-") as tmp_dir:
        td = Path(tmp_dir)
        script_path = td / "ocr.swift"
        manifest_path = td / "frames.json"
        script_path.write_text(_SWIFT_VISION_SCRIPT, encoding="utf-8")
        manifest_path.write_text(
            json.dumps([str(p) for p in frame_paths], ensure_ascii=False),
            encoding="utf-8",
        )
        cmd = ["swift", str(script_path), str(manifest_path), ocr_langs or "auto"]
        proc = run_cancellable(cmd, verbose=verbose, cancel_event=cancel_event)
        if proc.returncode != 0:
            if verbose:
                print(f"  Vision OCR fallback: {proc.stderr.strip()}", file=sys.stderr)
            return None
        try:
            decoded = json.loads(proc.stdout)
        except json.JSONDecodeError:
            return None
        if isinstance(decoded, list) and len(decoded) == len(frame_paths):
            return [str(x) for x in decoded]
        return None


_TESSERACT_LANG_MAP: dict[str, str] = {
    "ar": "ara",
    "de": "deu",
    "en": "eng",
    "es": "spa",
    "fr": "fra",
    "it": "ita",
    "ja": "jpn",
    "ko": "kor",
    "nl": "nld",
    "pl": "pol",
    "pt": "por",
    "ru": "rus",
    "tr": "tur",
    "uk": "ukr",
    "zh": "chi_sim",
    "zh-cn": "chi_sim",
    "zh-hans": "chi_sim",
    "zh-tw": "chi_tra",
    "zh-hant": "chi_tra",
}


def to_tesseract_langs(ocr_langs: str) -> str:
    """Convert comma-separated BCP-47 or ISO tags (e.g. `en-US,de-DE`) to Tesseract codes."""
    cleaned = ocr_langs.strip()
    if not cleaned or cleaned.lower() == "auto":
        return ""
    mapped: list[str] = []
    for raw_tok in cleaned.replace("+", ",").split(","):
        tok = raw_tok.strip()
        if not tok:
            continue
        low = tok.lower()
        if low in _TESSERACT_LANG_MAP:
            code = _TESSERACT_LANG_MAP[low]
        elif "-" in low:
            prefix = low.split("-", 1)[0]
            code = _TESSERACT_LANG_MAP.get(prefix, tok)
        elif "_" in low and len(tok) <= 5:
            prefix = low.split("_", 1)[0]
            code = _TESSERACT_LANG_MAP.get(prefix, tok)
        else:
            code = tok
        if code not in mapped:
            mapped.append(code)
    return "+".join(mapped)


def _ocr_with_tesseract(
    frame_paths: list[Path],
    ocr_langs: str = "auto",
    verbose: bool = False,
    cancel_event: threading.Event | None = None,
) -> list[str] | None:
    if shutil.which("tesseract") is None:
        return None
    tess_langs = to_tesseract_langs(ocr_langs)
    lang_args = ["-l", tess_langs] if tess_langs else []

    results: list[str] = []
    for path in frame_paths:
        if cancel_event is not None and cancel_event.is_set():
            raise CancelledError("Cancelled")
        cmd = ["tesseract", str(path), "stdout", *lang_args, "--psm", "6"]
        proc = run_cancellable(cmd, verbose=verbose, cancel_event=cancel_event)
        if proc.returncode != 0 and verbose:
            print(f"  Tesseract OCR warning: {proc.stderr.strip()}", file=sys.stderr)
        results.append(proc.stdout.strip() if proc.returncode == 0 else "")
    return results


def extract_ocr_texts(
    frame_paths: list[Path],
    ocr_langs: str = "auto",
    verbose: bool = False,
    cancel_event: threading.Event | None = None,
) -> list[str]:
    """Recognize text on each frame image, returning one string per frame."""
    if not frame_paths:
        return []
    vision_out = _ocr_with_swift_vision(
        frame_paths, ocr_langs=ocr_langs, verbose=verbose, cancel_event=cancel_event
    )
    if vision_out is not None:
        return vision_out
    tess_out = _ocr_with_tesseract(
        frame_paths, ocr_langs=ocr_langs, verbose=verbose, cancel_event=cancel_event
    )
    if tess_out is not None:
        return tess_out
    return [""] * len(frame_paths)
