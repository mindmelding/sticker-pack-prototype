import json
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.stt_benchmark import (  # noqa: E402
    build_unmeasured_report,
    compute_timing_mae_ms,
    compute_wer,
    score_imported_pair,
)

FIX = ROOT / "tests" / "fixtures" / "captions"


class TestSttBenchmarkHarness(unittest.TestCase):
    def test_compute_wer(self):
        self.assertEqual(compute_wer("hello world", "Hello world"), 0.0)
        self.assertEqual(compute_wer("one two three four", "one two five four"), 0.25)
        self.assertEqual(compute_wer("", ""), 0.0)

    def test_compute_timing_mae_ms(self):
        ref = [{"start_ms": 1000, "end_ms": 2000}]
        hyp = [{"start_ms": 1100, "end_ms": 1900}]
        self.assertEqual(compute_timing_mae_ms(ref, hyp), 100.0)
        self.assertIsNone(compute_timing_mae_ms(ref, []))

    def test_score_imported_pair_equivalent(self):
        report = score_imported_pair(
            FIX / "valid_equivalent.srt",
            FIX / "valid_equivalent.whisper.json",
            "src_bench-synthetic-1",
        )
        self.assertEqual(report["status"], "scored_offline_artifacts")
        self.assertEqual(report["metrics"]["wer"], 0.0)
        self.assertEqual(report["metrics"]["timing_mae_ms"], 0.0)

    def test_unmeasured_report_distinguishes_importer_coverage(self):
        report = build_unmeasured_report({"bin_whisper": False}, "No local runtime")
        self.assertEqual(report["status"], "unmeasured")
        self.assertEqual(report["importer_coverage_status"], "verified_separately")
        self.assertIsNone(report["metrics"]["wer"])

    def test_cli_probe_runs_without_downloads(self):
        proc = subprocess.run(
            [sys.executable, str(ROOT / "tools" / "stt_benchmark.py")],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["status"], "unmeasured")
        self.assertEqual(data["importer_coverage_status"], "verified_separately")


if __name__ == "__main__":
    unittest.main()
