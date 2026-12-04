"""Reproducible local STT benchmark harness (stdlib-only, no downloads, no network).

Distinguishes verified caption importer coverage from unmeasured local STT runtime
and accuracy when local STT binaries/weights are absent.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path
import platform
import shutil
import sys
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from captionimport import import_file  # noqa: E402


def probe_local_stt() -> dict[str, bool]:
    """Check for pre-installed local STT tools without downloading anything."""
    return {
        "bin_whisper_cli": shutil.which("whisper-cli") is not None,
        "bin_whisper_cpp": shutil.which("whisper.cpp") is not None,
        "bin_whisper": shutil.which("whisper") is not None,
        "py_whisper": importlib.util.find_spec("whisper") is not None,
        "py_faster_whisper": importlib.util.find_spec("faster_whisper") is not None,
        "bin_ffmpeg": shutil.which("ffmpeg") is not None,
    }


def _tokenize_words(text: str) -> list[str]:
    return [tok for tok in text.lower().split() if tok]


def compute_wer(reference: str, hypothesis: str) -> float:
    """Compute word error rate (Levenshtein distance / reference word count)."""
    ref = _tokenize_words(reference)
    hyp = _tokenize_words(hypothesis)
    if not ref:
        return 0.0 if not hyp else 1.0

    prev = list(range(len(hyp) + 1))
    for i, r_tok in enumerate(ref, start=1):
        cur = [i] + [0] * len(hyp)
        for j, h_tok in enumerate(hyp, start=1):
            cost = 0 if r_tok == h_tok else 1
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
        prev = cur
    return round(prev[-1] / len(ref), 4)


def compute_timing_mae_ms(
    ref_segments: list[dict[str, Any]],
    hyp_segments: list[dict[str, Any]],
) -> float | None:
    """Mean absolute error (ms) across start_ms and end_ms when segment counts match."""
    if not ref_segments or len(ref_segments) != len(hyp_segments):
        return None
    diffs: list[int] = []
    for ref, hyp in zip(ref_segments, hyp_segments):
        diffs.append(abs(int(ref["start_ms"]) - int(hyp["start_ms"])))
        diffs.append(abs(int(ref["end_ms"]) - int(hyp["end_ms"])))
    return round(sum(diffs) / len(diffs), 2)


def build_unmeasured_report(
    probed: dict[str, bool],
    reason: str,
    model_path: str | None = None,
) -> dict[str, Any]:
    """Return a structured report distinguishing importer coverage from unmeasured STT."""
    has_stt = any(v for k, v in probed.items() if k != "bin_ffmpeg")
    return {
        "protocol_version": "1.0",
        "status": "unmeasured",
        "stt_runtime_available": has_stt,
        "model_weights_available": bool(model_path and Path(model_path).is_file()),
        "importer_coverage_status": "verified_separately",
        "reason": reason,
        "environment": {
            "python": platform.python_version(),
            "system": platform.system(),
            "machine": platform.machine(),
            "probed_runtimes": probed,
        },
        "metrics": {
            "wer": None,
            "timing_mae_ms": None,
            "real_time_factor": None,
        },
    }


def score_imported_pair(
    reference_file: str | Path,
    hypothesis_file: str | Path,
    source_id: str,
) -> dict[str, Any]:
    """Score an already-produced local Whisper JSON against a reference caption file."""
    ref_doc = import_file(reference_file, source_id=source_id)
    hyp_doc = import_file(hypothesis_file, source_id=source_id)
    ref_text = " ".join(seg["text"] for seg in ref_doc["segments"])
    hyp_text = " ".join(seg["text"] for seg in hyp_doc["segments"])
    return {
        "protocol_version": "1.0",
        "status": "scored_offline_artifacts",
        "source_id": source_id,
        "reference_format": ref_doc["provenance"]["input_format"],
        "hypothesis_format": hyp_doc["provenance"]["input_format"],
        "reference_segments": ref_doc["summary"]["segment_count"],
        "hypothesis_segments": hyp_doc["summary"]["segment_count"],
        "metrics": {
            "wer": compute_wer(ref_text, hyp_text),
            "timing_mae_ms": compute_timing_mae_ms(ref_doc["segments"], hyp_doc["segments"]),
            "real_time_factor": None,
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="stt_benchmark",
        description="Local STT benchmark protocol probe and offline artifact scorer (no downloads).",
    )
    parser.add_argument("--model-path", default=None, help="Path to existing local STT model weights")
    parser.add_argument("--reference", default=None, help="Reference SRT/VTT/JSON caption file (for --score-only)")
    parser.add_argument("--hypothesis", default=None, help="Hypothesis Whisper JSON file (for --score-only)")
    parser.add_argument("--source-id", default="src_bench-synthetic-1", help="BUO-90 source_id for scoring")
    parser.add_argument("--score-only", action="store_true", help="Score local reference vs hypothesis files")
    parser.add_argument("--output", default=None, help="Write JSON report to path instead of stdout")
    args = parser.parse_args(argv)

    if args.score_only:
        if not args.reference or not args.hypothesis:
            print("error: --score-only requires --reference and --hypothesis", file=sys.stderr)
            return 2
        report = score_imported_pair(args.reference, args.hypothesis, args.source_id)
    else:
        probed = probe_local_stt()
        has_stt = any(v for k, v in probed.items() if k != "bin_ffmpeg")
        has_weights = bool(args.model_path and Path(args.model_path).is_file())
        if not has_stt:
            reason = (
                "No pre-installed local STT runtime (whisper-cli, whisper.cpp, whisper, "
                "faster_whisper) detected; no unapproved downloads performed."
            )
        elif not has_weights:
            reason = (
                "Local STT runtime detected, but no local --model-path weights file was "
                "supplied; no unapproved downloads performed."
            )
        else:
            reason = (
                "Runtime and local weights detected; run local STT to emit Whisper JSON, "
                "then pass --score-only --reference <ref> --hypothesis <hyp>."
            )
        report = build_unmeasured_report(probed, reason, model_path=args.model_path)

    rendered = json.dumps(report, indent=2) + "\n"
    if args.output:
        Path(args.output).write_text(rendered, encoding="utf-8")
    else:
        sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
