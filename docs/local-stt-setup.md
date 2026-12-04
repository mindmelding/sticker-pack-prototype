# Local STT Setup and Benchmark Protocol (BUO-93)

This document separates **local speech-to-text (STT) execution** from the **caption importer (`captionimport`)**.

## Policy Guardrails

- **Authorized local media only:** Run local STT only on creator-supplied or explicitly authorized local audio/video files. Do not scrape public handles or integrate with YouTube endpoints.
- **No hosted STT uploads:** Do not send creator media or transcripts to third-party hosted transcription APIs.
- **No unapproved downloads:** CI and this repo never download STT binaries or model weights automatically.
- **Privacy:** Store raw audio and generated Whisper JSON in a private local directory outside the public git checkout.

## Local STT Setup (Offline Workflow)

1. Install a local Whisper runtime on an authorized workstation (for example, `whisper.cpp` providing `whisper-cli`, or Python `faster-whisper` / `openai-whisper`) using your organization's approved package source.
2. Place approved local model weights (for example, `ggml-base.en.bin`) in a local directory outside this repository.
3. Extract mono 16 kHz WAV from an authorized local media file if required by your runtime:
   ```sh
   ffmpeg -i /private/media/source.mp4 -ar 16000 -ac 1 -c:a pcm_s16le /private/tmp/source.wav
   ```
4. Run local STT to emit Whisper segment JSON (example with `whisper-cli`):
   ```sh
   whisper-cli -m /private/models/ggml-base.en.bin -f /private/tmp/source.wav -oj -of /private/tmp/source
   ```
5. Normalize the resulting Whisper JSON with `captionimport`:
   ```sh
   python3 -m captionimport \
     --source-id src_example-1 \
     --format whisper_json \
     --input-ref private://transcripts/src_example-1 \
     /private/tmp/source.json \
     --output /private/normalized/src_example-1.json
   ```

## Reproducible Benchmark Protocol

Use `tools/stt_benchmark.py` (stdlib-only, zero network calls) to probe runtime availability and score local STT output against a synthetic reference caption file.

### Step 1: Probe environment (no downloads)

```sh
python3 tools/stt_benchmark.py
```

If no local STT runtime or weights are present, the harness outputs `"status": "unmeasured"` with `"importer_coverage_status": "verified_separately"` and `null` metrics.

### Step 2: Run local STT on a synthetic local WAV (when runtime + weights exist)

1. Generate or supply a short (10–30 s) synthetic speech WAV fixture with a known reference transcript (`reference.srt` or `reference.vtt`).
2. Transcribe the WAV offline with the pinned local runtime and model weights, recording wall-clock runtime (`real_time_factor = elapsed_s / audio_duration_s`).
3. Score the resulting Whisper JSON against the reference:
   ```sh
   python3 tools/stt_benchmark.py \
     --score-only \
     --source-id src_bench-synthetic-1 \
     --reference /private/bench/reference.srt \
     --hypothesis /private/bench/output.whisper.json
   ```
4. Record the metrics (`wer`, `timing_mae_ms`, `real_time_factor`), runtime version, model filename + SHA-256, and hardware profile in a private benchmark note.

## Coverage Status: Importer vs. Local STT

| Area | Status in Clean Checkout / CI | Evidence |
|---|---|---|
| **Caption & Whisper JSON Importer (`captionimport`)** | **Verified** | CI unit tests (`python3 -m unittest discover -s tests -v`) across 20 synthetic fixtures (SRT, WebVTT, Whisper JSON, BOM/CRLF, multiline, uncertainty flags, untrusted text, malformed inputs) |
| **Benchmark Scoring Math (`tools/stt_benchmark.py`)** | **Verified** | CI unit tests for `compute_wer`, `compute_timing_mae_ms`, and `--score-only` offline scoring |
| **Local STT Runtime & Accuracy (WER / RTF / Timing MAE)** | **Unmeasured** | No local Whisper runtime or model weights are pre-installed in this environment; no unapproved downloads were performed |
