# Caption and Local Transcription Import (BUO-93)

Dependency-free Python importer (`captionimport`) that normalizes creator-supplied **SRT**, **WebVTT**, and **local Whisper segment JSON** into one deterministic, timestamped JSON format for candidate ranking (BUO-94) and editorial review (BUO-96 / Theo release workflow).

## Usage

```sh
python3 -m captionimport --source-id src_ember-video-1 path/to/captions.srt
python3 -m captionimport --source-id src_ember-video-1 --format webvtt --input-ref private://captions/ember-1 path/to/captions.vtt --output out.json
python3 -m captionimport --source-id src_ember-video-1 --duration-ms 600000 path/to/whisper.json
```

In Python:

```python
from captionimport import import_file, segment_to_evidence

doc = import_file("captions.vtt", source_id="src_ember-video-1")
evidence = segment_to_evidence(doc["source_id"], doc["segments"][0])
```

## Normalized Output Format

| Field | Type | Description |
|---|---|---|
| `schema_version` | `"1.0"` | Importer output schema version |
| `source_id` | `string` | BUO-90 source ID (`^src_[a-z0-9][a-z0-9-]{2,39}$`) |
| `provenance.input_format` | `"srt" \| "webvtt" \| "whisper_json"` | Resolved input format |
| `provenance.input_sha256` | `string` | SHA-256 hex digest of raw input bytes (before BOM stripping) |
| `provenance.input_ref` | `string \| null` | Optional opaque `private://...` pointer |
| `provenance.byte_order_mark` | `bool` | `true` if a UTF-8 BOM (`0xEF 0xBB 0xBF`) was present |
| `provenance.source_metadata` | `object` | Non-sensitive format metadata (e.g. Whisper `language`/`model`, WebVTT `note_blocks_ignored`) |
| `provenance.importer_version` | `"1.0"` | Importer version |
| `segments[].segment_id` | `string` | Deterministic `seg_<12-hex>` derived from SHA-256 of canonical `[source_id, start_ms, end_ms, text, speaker, occurrence]` |
| `segments[].start_ms` | `int` | Segment start offset in integer milliseconds (`>= 0`) |
| `segments[].end_ms` | `int` | Segment end offset in integer milliseconds (`> start_ms`) |
| `segments[].text` | `string` | UTF-8 plain text (CRLF/CR normalized to LF, multiline preserved, leading/trailing spaces per line trimmed) |
| `segments[].speaker` | `string \| null` | Optional speaker label (`>> Speaker:` in SRT, `<v Speaker>...</v>` in WebVTT, `"speaker"` in Whisper JSON) |
| `segments[].review_flags` | `list[string]` | Sorted, deduplicated uncertainty/review flags (`[]` when clean) |
| `summary` | `object` | `segment_count`, `flagged_segment_count`, and `duration_ms` (max `end_ms`) |

## Timing Semantics

- All normalized bounds use **integer milliseconds** (`start_ms`, `end_ms`) as offsets from the start of the source media (`0`).
- **SRT** parses `HH:MM:SS,mmm`. **WebVTT** parses both `HH:MM:SS.mmm` and `MM:SS.mmm`, ignoring trailing cue settings on the timestamp line.
- **Whisper JSON** converts float/int seconds (`start`, `end`) to integer milliseconds using `decimal.Decimal` with `ROUND_HALF_UP` to avoid binary floating-point drift (for example, `1.15` seconds always becomes `1150` ms).
- Every segment must satisfy `0 <= start_ms < end_ms`. Zero-length (`end_ms == start_ms`) and reversed (`end_ms < start_ms`) spans are rejected with `invalid_time_range`.
- If `--duration-ms` (matching BUO-90 `source.duration_s * 1000`) is supplied, any segment with `end_ms > max_duration_ms` is rejected with `exceeds_source_duration`.
- Overlapping cues (`prev.start_ms <= start_ms < prev.end_ms`) and out-of-order starts (`start_ms < prev.start_ms`) are **not** silently discarded; they are preserved and flagged (`overlap_with_previous` / `non_monotonic_start`).

## Uncertainty and Review Flags

Segments requiring editorial attention carry explicit `review_flags`:

- `low_confidence`: Whisper `avg_logprob < -1.0`, `confidence < 0.5`, or `uncertain: true`.
- `high_no_speech_prob`: Whisper `no_speech_prob > 0.6`.
- `high_compression_ratio`: Whisper `compression_ratio > 2.4`.
- `uncertain_text_marker`: Text contains `[inaudible]`, `[unclear]`, `[unintelligible]`, `(inaudible)`, `(unclear)`, `[?]`, or `???` (case-insensitive).
- `overlap_with_previous`: Segment begins before the previous segment ends.
- `non_monotonic_start`: Segment begins before the previous segment begins.

## Malformed and Missing Input Behavior

The importer fails closed with a structured `CaptionImportError` (CLI exit code `1`) on:

- `missing_file`: Input path does not exist or is not a regular file.
- `invalid_source_id` / `invalid_input_ref`: Fails BUO-90 ID or `private://` regex validation.
- `invalid_encoding`: Invalid UTF-8 byte sequence.
- `unsupported_format`: Unknown or undetectable format.
- `empty_input`: Zero bytes or zero segments.
- `malformed_syntax`: Missing `WEBVTT` header, broken timestamp arrow/format, or invalid JSON.
- `malformed_schema`: Whisper JSON missing `segments` list or required fields, non-finite numbers (`NaN`/`Infinity`), booleans in numeric fields, or invalid field types.
- `empty_segment_text`: Cue or segment with empty/whitespace-only text.
- `invalid_time_range` / `exceeds_source_duration`: Negative, zero-length, reversed, or out-of-bounds timestamps.

## Privacy and Untrusted Data Policy

- **No hosted upload:** All parsing and normalization happen strictly locally. There are no network calls and no YouTube endpoint integrations.
- **No raw private text in logs:** Error messages report only error codes and structural locations (line number or segment index), never raw caption text.
- **No private transcripts in public git:** Public fixtures in `tests/fixtures/captions/` are 100% synthetic. Creator transcripts and media live only in the private store referenced by `private://...`.
- **Untrusted caption text:** Caption text is treated strictly as inert data—never executed as shell commands, rendered as HTML, or interpreted as instructions. Arbitrary tags (such as `<script>`) and shell metacharacters are preserved verbatim in JSON strings rather than silently stripped or evaluated.

## Downstream Handoff (BUO-90, BUO-94, BUO-96)

- **BUO-90 (`docs/data-contract.md`):** `source_id` uses the exact `src_<slug>` identifier pattern, and `input_ref` uses the exact `private://...` pointer pattern. Keep normalized transcripts in the private store; never embed raw transcript text in BUO-90 public contract JSON.
- **BUO-94 (candidate ranking):** Consumes `segments[]` using stable `segment_id` keys, integer `start_ms`/`end_ms` bounds, and `review_flags` to rank candidate moments and down-rank or flag uncertain segments for human review.
- **BUO-96 (art & editorial review):** Converts selected segments to BUO-90 candidate evidence spans via `segment_to_evidence(source_id, segment)` (`start_s = start_ms / 1000`, `end_s = end_ms / 1000`), leaving `source.permission.status: "pending"` until private clearance exists.

## Documented Limitations

- Does not perform speech-to-text itself; see `docs/local-stt-setup.md` for local Whisper setup and benchmark status.
- Does not parse WebVTT inline cue styling (`<i>`, `<b>`, timestamp tags `<00:01.000>`) beyond `<v Speaker>...</v>` voice spans; inline tags are preserved verbatim as data to avoid silently discarding content.
- Does not infer speakers from plain `Name: text` colons in SRT (only explicit `>> Speaker: text`) to avoid false positives on timestamps or notes (`Note: 10:30`).
- Does not validate that `input_ref` resolves in the private store.
