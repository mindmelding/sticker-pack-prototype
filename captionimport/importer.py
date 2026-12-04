"""Normalize SRT, WebVTT, and local Whisper segment JSON into one deterministic format.

Caption text is treated strictly as untrusted data: never executed, rendered as HTML,
or passed to a shell, and never logged in error messages.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import hashlib
import json
import math
from pathlib import Path
import re
from typing import Any

SCHEMA_VERSION = "1.0"
IMPORTER_VERSION = "1.0"

SUPPORTED_FORMATS = ("srt", "webvtt", "whisper_json")
SOURCE_ID_RE = re.compile(r"^src_[a-z0-9][a-z0-9-]{2,39}$")
PRIVATE_REF_RE = re.compile(r"^private://[a-z0-9][a-z0-9/_.-]{2,120}$")

SRT_TS_RE = re.compile(r"^(\d{2,}):([0-5]\d):([0-5]\d),(\d{3})$")
VTT_TS_RE = re.compile(r"^(?:(\d{2,}):)?([0-5]\d):([0-5]\d)\.(\d{3})$")
VTT_VOICE_RE = re.compile(r"^<v(?:\.[^>\s]+)*\s+([^>]+)>(.+?)(?:</v>)?$", re.DOTALL)
SRT_SPEAKER_RE = re.compile(r"^>>\s+([^:\n]{1,64}):\s*(.+)$", re.DOTALL)
UNCERTAIN_TEXT_RE = re.compile(
    r"(\[(?:inaudible|unclear|unintelligible|\?)\]|\((?:inaudible|unclear|unintelligible)\)|\?\?\?)",
    re.IGNORECASE,
)

LOW_CONFIDENCE_LOGPROB = -1.0
HIGH_NO_SPEECH_PROB = 0.6
HIGH_COMPRESSION_RATIO = 2.4
LOW_CONFIDENCE_SCORE = 0.5


class CaptionImportError(Exception):
    """Structured import error that never embeds raw caption text."""

    def __init__(self, code: str, message: str, location: str | None = None) -> None:
        self.code = code
        self.message = message
        self.location = location
        prefix = f"{code} ({location})" if location else code
        super().__init__(f"{prefix}: {message}")


def _validate_source_id(source_id: str) -> None:
    if not isinstance(source_id, str) or not SOURCE_ID_RE.match(source_id):
        raise CaptionImportError(
            "invalid_source_id",
            "source_id must match BUO-90 pattern ^src_[a-z0-9][a-z0-9-]{2,39}$",
        )


def _validate_input_ref(input_ref: str | None) -> None:
    if input_ref is not None and (
        not isinstance(input_ref, str) or not PRIVATE_REF_RE.match(input_ref)
    ):
        raise CaptionImportError(
            "invalid_input_ref",
            "input_ref must be an opaque private:// pointer",
        )


def _detect_format(text: str, filename: str | None) -> str:
    if filename:
        suffix = Path(filename).suffix.lower()
        if suffix == ".srt":
            return "srt"
        if suffix == ".vtt":
            return "webvtt"
        if suffix == ".json":
            return "whisper_json"
    stripped = text.lstrip()
    if stripped.startswith("WEBVTT"):
        return "webvtt"
    if stripped.startswith("{"):
        return "whisper_json"
    if "-->" in text:
        return "srt"
    raise CaptionImportError(
        "unsupported_format",
        "could not determine input format; specify srt, webvtt, or whisper_json",
    )


def _normalize_text(raw: str, location: str) -> str:
    unified = raw.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.strip(" \t") for line in unified.split("\n")]
    while lines and lines[0] == "":
        lines.pop(0)
    while lines and lines[-1] == "":
        lines.pop()
    text = "\n".join(lines)
    if not text:
        raise CaptionImportError("empty_segment_text", "segment text is empty", location)
    return text


def _parse_srt_ts(token: str, location: str) -> int:
    m = SRT_TS_RE.match(token)
    if not m:
        raise CaptionImportError("malformed_syntax", "invalid SRT timestamp", location)
    h, mn, s, ms = (int(part) for part in m.groups())
    return ((h * 3600) + (mn * 60) + s) * 1000 + ms


def _parse_vtt_ts(token: str, location: str) -> int:
    m = VTT_TS_RE.match(token)
    if not m:
        raise CaptionImportError("malformed_syntax", "invalid WebVTT timestamp", location)
    h = int(m.group(1)) if m.group(1) is not None else 0
    mn, s, ms = int(m.group(2)), int(m.group(3)), int(m.group(4))
    return ((h * 3600) + (mn * 60) + s) * 1000 + ms


def _seconds_to_ms(value: Any, field: str, location: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CaptionImportError(
            "malformed_schema", f"field '{field}' must be a finite number", location
        )
    if not math.isfinite(value):
        raise CaptionImportError(
            "malformed_schema", f"field '{field}' must be finite", location
        )
    try:
        dec = Decimal(str(value))
    except InvalidOperation as exc:
        raise CaptionImportError(
            "malformed_schema", f"field '{field}' is not a valid decimal number", location
        ) from exc
    if dec < 0:
        raise CaptionImportError(
            "invalid_time_range", f"field '{field}' must be >= 0", location
        )
    return int((dec * Decimal(1000)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _check_range(start_ms: int, end_ms: int, location: str) -> None:
    if start_ms < 0 or end_ms <= start_ms:
        raise CaptionImportError(
            "invalid_time_range",
            f"end_ms ({end_ms}) must be greater than start_ms ({start_ms})",
            location,
        )


def _iter_blocks(text: str) -> list[tuple[int, list[str]]]:
    """Split normalized LF text into (1-based start_line, non-empty lines) blocks."""
    blocks: list[tuple[int, list[str]]] = []
    cur: list[str] = []
    start_line = 0
    for lineno, line in enumerate(text.split("\n"), start=1):
        if line.strip(" \t") == "":
            if cur:
                blocks.append((start_line, cur))
                cur = []
        else:
            if not cur:
                start_line = lineno
            cur.append(line)
    if cur:
        blocks.append((start_line, cur))
    return blocks


def _parse_srt(text: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    blocks = _iter_blocks(text)
    if not blocks:
        raise CaptionImportError("empty_input", "SRT input contains no cue blocks")

    raw_segments: list[dict[str, Any]] = []
    for start_line, lines in blocks:
        loc = f"line {start_line}"
        idx = 0
        if "-->" not in lines[0]:
            if not lines[0].strip().isdigit():
                raise CaptionImportError(
                    "malformed_syntax",
                    "SRT cue must begin with a numeric index or timestamp line",
                    loc,
                )
            idx = 1
        if idx >= len(lines) or "-->" not in lines[idx]:
            raise CaptionImportError(
                "malformed_syntax", "missing SRT timestamp arrow line", f"line {start_line + idx}"
            )
        ts_loc = f"line {start_line + idx}"
        parts = [p.strip() for p in lines[idx].split("-->")]
        if len(parts) != 2:
            raise CaptionImportError("malformed_syntax", "malformed SRT timestamp line", ts_loc)
        start_ms = _parse_srt_ts(parts[0], ts_loc)
        end_ms = _parse_srt_ts(parts[1], ts_loc)
        _check_range(start_ms, end_ms, ts_loc)

        payload_lines = lines[idx + 1 :]
        if not payload_lines:
            raise CaptionImportError("empty_segment_text", "SRT cue has no text lines", ts_loc)
        cue_text = _normalize_text("\n".join(payload_lines), ts_loc)

        speaker: str | None = None
        m = SRT_SPEAKER_RE.match(cue_text)
        if m:
            speaker = m.group(1).strip()
            cue_text = _normalize_text(m.group(2), ts_loc)

        raw_segments.append(
            {
                "start_ms": start_ms,
                "end_ms": end_ms,
                "text": cue_text,
                "speaker": speaker,
                "review_flags": [],
            }
        )
    return raw_segments, {}


def _parse_webvtt(text: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    blocks = _iter_blocks(text)
    if not blocks:
        raise CaptionImportError("empty_input", "WebVTT input is empty")

    header_line_no, header_lines = blocks[0]
    first_line = header_lines[0]
    if not (
        first_line == "WEBVTT"
        or first_line.startswith("WEBVTT ")
        or first_line.startswith("WEBVTT\t")
    ):
        raise CaptionImportError(
            "malformed_syntax",
            "WebVTT input must start with a WEBVTT header",
            f"line {header_line_no}",
        )
    if any("-->" in line for line in header_lines[1:]):
        raise CaptionImportError(
            "malformed_syntax",
            "blank line required between WebVTT header and first cue",
            f"line {header_line_no + 1}",
        )

    notes_ignored = 0
    raw_segments: list[dict[str, Any]] = []
    for start_line, lines in blocks[1:]:
        head = lines[0]
        if head == "NOTE" or head.startswith("NOTE ") or head.startswith("NOTE\t"):
            notes_ignored += 1
            continue
        if head in ("STYLE", "REGION") or head.startswith(("STYLE ", "REGION ")):
            continue

        idx = 0
        if "-->" not in lines[0]:
            idx = 1
        if idx >= len(lines) or "-->" not in lines[idx]:
            raise CaptionImportError(
                "malformed_syntax",
                "missing WebVTT timestamp arrow line",
                f"line {start_line}",
            )
        ts_loc = f"line {start_line + idx}"
        parts = lines[idx].split("-->")
        if len(parts) != 2:
            raise CaptionImportError("malformed_syntax", "malformed WebVTT timestamp line", ts_loc)
        left = parts[0].strip()
        right_tokens = parts[1].strip().split()
        if not right_tokens:
            raise CaptionImportError("malformed_syntax", "missing WebVTT end timestamp", ts_loc)
        start_ms = _parse_vtt_ts(left, ts_loc)
        end_ms = _parse_vtt_ts(right_tokens[0], ts_loc)
        _check_range(start_ms, end_ms, ts_loc)

        payload_lines = lines[idx + 1 :]
        if not payload_lines:
            raise CaptionImportError("empty_segment_text", "WebVTT cue has no text lines", ts_loc)
        cue_text = _normalize_text("\n".join(payload_lines), ts_loc)

        speaker: str | None = None
        m = VTT_VOICE_RE.match(cue_text)
        if m:
            speaker = m.group(1).strip()
            cue_text = _normalize_text(m.group(2), ts_loc)

        raw_segments.append(
            {
                "start_ms": start_ms,
                "end_ms": end_ms,
                "text": cue_text,
                "speaker": speaker,
                "review_flags": [],
            }
        )

    metadata: dict[str, Any] = {}
    if notes_ignored:
        metadata["note_blocks_ignored"] = notes_ignored
    return raw_segments, metadata


def _optional_finite_number(seg: dict[str, Any], key: str, loc: str) -> float | None:
    if key not in seg or seg[key] is None:
        return None
    val = seg[key]
    if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val):
        raise CaptionImportError(
            "malformed_schema", f"field '{key}' must be a finite number", loc
        )
    return float(val)


def _parse_whisper_json(text: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise CaptionImportError(
            "malformed_syntax",
            f"invalid JSON at line {exc.lineno}, column {exc.colno}",
            f"line {exc.lineno}",
        ) from exc

    if not isinstance(payload, dict):
        raise CaptionImportError("malformed_schema", "Whisper JSON root must be an object")

    segments_in = payload.get("segments")
    if not isinstance(segments_in, list):
        raise CaptionImportError(
            "malformed_schema", "Whisper JSON must contain a 'segments' list"
        )

    metadata: dict[str, Any] = {}
    for meta_key in ("language", "model"):
        val = payload.get(meta_key)
        if val is not None:
            if not isinstance(val, str):
                raise CaptionImportError(
                    "malformed_schema", f"root field '{meta_key}' must be a string"
                )
            metadata[meta_key] = val

    raw_segments: list[dict[str, Any]] = []
    for i, seg in enumerate(segments_in):
        loc = f"segments[{i}]"
        if not isinstance(seg, dict):
            raise CaptionImportError("malformed_schema", "segment must be an object", loc)
        for req in ("start", "end", "text"):
            if req not in seg:
                raise CaptionImportError(
                    "malformed_schema", f"missing required field '{req}'", loc
                )
        if not isinstance(seg["text"], str):
            raise CaptionImportError("malformed_schema", "field 'text' must be a string", loc)

        start_ms = _seconds_to_ms(seg["start"], "start", loc)
        end_ms = _seconds_to_ms(seg["end"], "end", loc)
        _check_range(start_ms, end_ms, loc)
        seg_text = _normalize_text(seg["text"], loc)

        speaker = seg.get("speaker")
        if speaker is not None:
            if not isinstance(speaker, str) or not speaker.strip():
                raise CaptionImportError(
                    "malformed_schema", "field 'speaker' must be a non-empty string or null", loc
                )
            speaker = speaker.strip()

        flags: list[str] = []
        avg_logprob = _optional_finite_number(seg, "avg_logprob", loc)
        if avg_logprob is not None and avg_logprob < LOW_CONFIDENCE_LOGPROB:
            flags.append("low_confidence")

        confidence = _optional_finite_number(seg, "confidence", loc)
        if confidence is not None and confidence < LOW_CONFIDENCE_SCORE:
            flags.append("low_confidence")

        if "uncertain" in seg and seg["uncertain"] is not None:
            if not isinstance(seg["uncertain"], bool):
                raise CaptionImportError(
                    "malformed_schema", "field 'uncertain' must be a boolean", loc
                )
            if seg["uncertain"]:
                flags.append("low_confidence")

        no_speech_prob = _optional_finite_number(seg, "no_speech_prob", loc)
        if no_speech_prob is not None and no_speech_prob > HIGH_NO_SPEECH_PROB:
            flags.append("high_no_speech_prob")

        compression_ratio = _optional_finite_number(seg, "compression_ratio", loc)
        if compression_ratio is not None and compression_ratio > HIGH_COMPRESSION_RATIO:
            flags.append("high_compression_ratio")

        raw_segments.append(
            {
                "start_ms": start_ms,
                "end_ms": end_ms,
                "text": seg_text,
                "speaker": speaker,
                "review_flags": flags,
            }
        )

    return raw_segments, metadata


def _stable_segment_id(
    source_id: str,
    start_ms: int,
    end_ms: int,
    text: str,
    speaker: str | None,
    occurrence: int,
) -> str:
    canonical = json.dumps(
        [source_id, start_ms, end_ms, text, speaker, occurrence],
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return f"seg_{hashlib.sha256(canonical).hexdigest()[:12]}"


def import_bytes(
    raw: bytes,
    *,
    source_id: str,
    input_format: str = "auto",
    filename: str | None = None,
    input_ref: str | None = None,
    max_duration_ms: int | None = None,
) -> dict[str, Any]:
    """Normalize raw caption/transcript bytes into the deterministic BUO-93 document."""
    _validate_source_id(source_id)
    _validate_input_ref(input_ref)
    if max_duration_ms is not None and (
        isinstance(max_duration_ms, bool)
        or not isinstance(max_duration_ms, int)
        or max_duration_ms <= 0
    ):
        raise CaptionImportError(
            "invalid_duration_bound", "max_duration_ms must be a positive integer"
        )
    if not raw:
        raise CaptionImportError("empty_input", "input contains zero bytes")

    input_sha256 = hashlib.sha256(raw).hexdigest()
    has_bom = raw.startswith(b"\xef\xbb\xbf")
    payload_bytes = raw[3:] if has_bom else raw
    try:
        decoded = payload_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise CaptionImportError(
            "invalid_encoding", f"input is not valid UTF-8 (byte offset {exc.start})"
        ) from exc

    normalized_text = decoded.replace("\r\n", "\n").replace("\r", "\n")
    if input_format == "auto":
        resolved_format = _detect_format(normalized_text, filename)
    elif input_format in SUPPORTED_FORMATS:
        resolved_format = input_format
    else:
        raise CaptionImportError(
            "unsupported_format",
            f"unsupported format '{input_format}'; expected auto, srt, webvtt, or whisper_json",
        )

    if resolved_format == "srt":
        raw_segments, source_metadata = _parse_srt(normalized_text)
    elif resolved_format == "webvtt":
        raw_segments, source_metadata = _parse_webvtt(normalized_text)
    else:
        raw_segments, source_metadata = _parse_whisper_json(normalized_text)

    if not raw_segments:
        raise CaptionImportError("empty_input", "input contains zero caption segments")

    segments: list[dict[str, Any]] = []
    seen_keys: dict[tuple[int, int, str, str | None], int] = {}
    prev_start: int | None = None
    prev_end: int | None = None

    for idx, seg in enumerate(raw_segments):
        start_ms = seg["start_ms"]
        end_ms = seg["end_ms"]
        text = seg["text"]
        speaker = seg["speaker"]
        flags = set(seg["review_flags"])

        if max_duration_ms is not None and end_ms > max_duration_ms:
            raise CaptionImportError(
                "exceeds_source_duration",
                f"end_ms ({end_ms}) exceeds max_duration_ms ({max_duration_ms})",
                f"segments[{idx}]",
            )

        if prev_start is not None and prev_end is not None:
            if start_ms < prev_start:
                flags.add("non_monotonic_start")
            elif start_ms < prev_end:
                flags.add("overlap_with_previous")

        if UNCERTAIN_TEXT_RE.search(text):
            flags.add("uncertain_text_marker")

        key = (start_ms, end_ms, text, speaker)
        occ = seen_keys.get(key, 0)
        seen_keys[key] = occ + 1

        segments.append(
            {
                "segment_id": _stable_segment_id(
                    source_id, start_ms, end_ms, text, speaker, occ
                ),
                "start_ms": start_ms,
                "end_ms": end_ms,
                "text": text,
                "speaker": speaker,
                "review_flags": sorted(flags),
            }
        )
        prev_start, prev_end = start_ms, end_ms

    flagged_count = sum(1 for seg in segments if seg["review_flags"])
    duration_ms = max(seg["end_ms"] for seg in segments)

    return {
        "schema_version": SCHEMA_VERSION,
        "source_id": source_id,
        "provenance": {
            "input_format": resolved_format,
            "input_sha256": input_sha256,
            "input_ref": input_ref,
            "byte_order_mark": has_bom,
            "source_metadata": source_metadata,
            "importer_version": IMPORTER_VERSION,
        },
        "segments": segments,
        "summary": {
            "segment_count": len(segments),
            "flagged_segment_count": flagged_count,
            "duration_ms": duration_ms,
        },
    }


def import_file(
    path: str | Path,
    *,
    source_id: str,
    input_format: str = "auto",
    input_ref: str | None = None,
    max_duration_ms: int | None = None,
) -> dict[str, Any]:
    """Read a local caption or Whisper JSON file and normalize it."""
    p = Path(path)
    if not p.exists() or not p.is_file():
        raise CaptionImportError("missing_file", "input file does not exist or is not a regular file")
    return import_bytes(
        p.read_bytes(),
        source_id=source_id,
        input_format=input_format,
        filename=p.name,
        input_ref=input_ref,
        max_duration_ms=max_duration_ms,
    )


def segment_to_evidence(source_id: str, segment: dict[str, Any]) -> dict[str, Any]:
    """Convert a normalized segment to a BUO-90 candidate evidence span (seconds)."""
    _validate_source_id(source_id)
    return {
        "source_id": source_id,
        "start_s": segment["start_ms"] / 1000,
        "end_s": segment["end_ms"] / 1000,
    }
