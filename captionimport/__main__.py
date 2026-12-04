"""CLI for normalizing SRT, WebVTT, and local Whisper segment JSON."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from .importer import CaptionImportError, import_file


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="captionimport",
        description="Normalize SRT, WebVTT, and local Whisper segment JSON into one deterministic format.",
    )
    parser.add_argument("input_file", help="Path to local SRT, WebVTT, or Whisper JSON file")
    parser.add_argument(
        "--source-id",
        required=True,
        help="BUO-90 source ID (matches ^src_[a-z0-9][a-z0-9-]{2,39}$)",
    )
    parser.add_argument(
        "--format",
        default="auto",
        choices=("auto", "srt", "webvtt", "whisper_json"),
        help="Input format (default: auto)",
    )
    parser.add_argument(
        "--input-ref",
        default=None,
        help="Optional opaque private:// reference for provenance",
    )
    parser.add_argument(
        "--duration-ms",
        type=int,
        default=None,
        help="Optional source duration bound in integer milliseconds",
    )
    parser.add_argument(
        "--output",
        default=None,
        help="Write normalized JSON to this file instead of stdout",
    )
    args = parser.parse_args(argv)

    try:
        result = import_file(
            args.input_file,
            source_id=args.source_id,
            input_format=args.format,
            input_ref=args.input_ref,
            max_duration_ms=args.duration_ms,
        )
    except CaptionImportError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    rendered = json.dumps(result, indent=2, ensure_ascii=False) + "\n"
    if args.output:
        Path(args.output).write_text(rendered, encoding="utf-8")
    else:
        sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
