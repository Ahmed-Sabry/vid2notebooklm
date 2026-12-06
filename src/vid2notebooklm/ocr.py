"""Cross-platform OCR helpers (Apple Vision on macOS, Tesseract fallback)."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

_SWIFT_VISION_SCRIPT = r"""
import Foundation
import Vision
import ImageIO

let args = CommandLine.arguments
guard args.count >= 2 else { exit(1) }
let manifestURL = URL(fileURLWithPath: args[1])
let data = try Data(contentsOf: manifestURL)
let paths = try JSONDecoder().decode([String].self, from: data)

let preferred = ["de-DE", "en-US", "ar-SA"]
let probeReq = VNRecognizeTextRequest()
let supported = Set((try? probeReq.supportedRecognitionLanguages()) ?? [])
let langs = preferred.filter { supported.contains($0) }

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
    if !langs.isEmpty {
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


def _ocr_with_swift_vision(frame_paths: list[Path], verbose: bool = False) -> list[str] | None:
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
        cmd = ["swift", str(script_path), str(manifest_path)]
        if verbose:
            print(f"  $ {' '.join(cmd)}", file=sys.stderr)
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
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


def _ocr_with_tesseract(frame_paths: list[Path], verbose: bool = False) -> list[str] | None:
    if shutil.which("tesseract") is None:
        return None
    results: list[str] = []
    for path in frame_paths:
        cmd = ["tesseract", str(path), "stdout", "--psm", "6"]
        if verbose:
            print(f"  $ {' '.join(cmd)}", file=sys.stderr)
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        results.append(proc.stdout.strip() if proc.returncode == 0 else "")
    return results


def extract_ocr_texts(frame_paths: list[Path], verbose: bool = False) -> list[str]:
    """Recognize text on each frame image, returning one string per frame."""
    if not frame_paths:
        return []
    vision_out = _ocr_with_swift_vision(frame_paths, verbose=verbose)
    if vision_out is not None:
        return vision_out
    tess_out = _ocr_with_tesseract(frame_paths, verbose=verbose)
    if tess_out is not None:
        return tess_out
    return [""] * len(frame_paths)
