import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

from bitequiv.benchmark import distribution, load_benchmark_corpus, run_benchmark
from bitequiv.language import InvalidProblem

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks" / "corpus.json"
GENERATOR = ROOT / "scripts" / "generate_benchmark_corpus.py"


class BenchmarkTests(unittest.TestCase):
    def problem(self, left="x", right="x"):
        return dict(width=8, variables=["x"], left=left, right=right)

    def corpus(self, folder, expected="equivalent"):
        path = Path(folder) / "corpus.json"
        path.write_text(json.dumps(dict(schema_version=1, cases=[
            dict(id="identity", expected=expected, shape="identity", problem=self.problem())
        ])), encoding="utf-8")
        return path

    def test_published_corpus_covers_sat_unsat_unknown_shapes_and_sizes(self):
        corpus = load_benchmark_corpus(CORPUS)
        self.assertGreaterEqual(len(corpus), 12)
        self.assertEqual({case.expected for case in corpus}, {"equivalent", "different", "unknown"})
        self.assertTrue({case.problem.width for case in corpus} >= {1, 8, 32, 64})
        self.assertGreaterEqual(max(len(case.problem.variables) for case in corpus), 8)
        self.assertGreaterEqual(len({case.shape for case in corpus}), 5)
        self.assertEqual(len({case.id for case in corpus}), len(corpus))
        for case in corpus:
            self.assertRegex(case.fingerprint, r"^[0-9a-f]{64}$")

    def test_corpus_generator_check_is_reproducible(self):
        result = subprocess.run([sys.executable, str(GENERATOR), "--check"], cwd=ROOT,
                                capture_output=True, text=True, encoding="utf-8", timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("corpus: OK", result.stdout)

    def test_per_case_budget_does_not_leak_to_later_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "corpus.json"
            path.write_text(json.dumps(dict(schema_version=1, cases=[
                dict(id="limited", expected="unknown", shape="resource-limit",
                     problem=self.problem(), timeout_ms=1, rlimit=1),
                dict(id="default", expected="equivalent", shape="identity", problem=self.problem()),
            ])), encoding="utf-8")
            cases = load_benchmark_corpus(path, timeout_ms=1234, rlimit=5678)
            self.assertEqual(cases[0].timeout_ms, 1)
            self.assertEqual(cases[0].rlimit, 1)
            self.assertEqual(cases[1].timeout_ms, 1234)
            self.assertEqual(cases[1].rlimit, 5678)

    def test_invalid_expected_type_is_a_corpus_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "corpus.json"
            path.write_text(json.dumps(dict(schema_version=1, cases=[
                dict(id="bad", expected=[], shape="identity", problem=self.problem())
            ])), encoding="utf-8")
            with self.assertRaises(InvalidProblem):
                load_benchmark_corpus(path)

    def test_distribution_reports_median_and_retains_samples(self):
        stats = distribution([4.0, 1.0, 3.0, 2.0])
        self.assertEqual(stats["median"], 2.5)
        self.assertEqual(stats["min"], 1.0)
        self.assertEqual(stats["max"], 4.0)
        self.assertEqual(stats["samples"], [1.0, 2.0, 3.0, 4.0])
        self.assertIn("p90", stats)

    def test_benchmark_separates_startup_solve_and_retains_raw_results(self):
        with tempfile.TemporaryDirectory() as tmp:
            corpus = self.corpus(tmp)
            summary, serialized, code = run_benchmark(corpus, Path(tmp) / "results", repeat=2,
                                                       timeout_ms=1000, rlimit=2000000)
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(serialized), summary)
            self.assertEqual(summary["corpus"]["sha256"], hashlib.sha256(corpus.read_bytes()).hexdigest())
            self.assertRegex(summary["hardware"]["sha256"], r"^[0-9a-f]{64}$")
            self.assertRegex(summary["solver"]["sha256"], r"^[0-9a-f]{64}$")
            case = summary["cases"][0]
            self.assertEqual(case["budgets"], {"timeout_ms": 1000, "rlimit": 2000000})
            self.assertEqual(case["matched_runs"], 2)
            for metric in ("startup_ms", "solve_ms", "total_ms"):
                self.assertEqual(len(case[metric]["samples"]), 2)
                self.assertGreaterEqual(case[metric]["min"], 0)
            raw_path = Path(tmp) / "results" / "raw.jsonl"
            self.assertTrue(raw_path.is_file())
            raw = raw_path.read_text("utf-8").splitlines()
            self.assertEqual(len(raw), 2)
            rows = [json.loads(line) for line in raw]
            self.assertEqual([row["repetition"] for row in rows], [1, 2])
            self.assertTrue(all(row["status"] == "equivalent" for row in rows))
            self.assertTrue(all(row["startup_ms"] >= 0 and row["solve_ms"] >= 0 for row in rows))
            self.assertTrue((Path(tmp) / "results" / "summary.json").is_file())
            self.assertTrue((Path(tmp) / "results" / "metadata.json").is_file())

    def test_benchmark_mismatch_is_visible_and_raw_is_retained(self):
        with tempfile.TemporaryDirectory() as tmp:
            corpus = self.corpus(tmp, expected="different")
            summary, _, code = run_benchmark(corpus, Path(tmp) / "results", repeat=1)
            self.assertEqual(code, 1)
            self.assertEqual(summary["matched_runs"], 0)
            self.assertEqual(summary["cases"][0]["matched_runs"], 0)
            self.assertTrue((Path(tmp) / "results" / "raw.jsonl").is_file())

    def test_benchmark_refuses_existing_output_and_invalid_repeat(self):
        with tempfile.TemporaryDirectory() as tmp:
            corpus = self.corpus(tmp)
            existing = Path(tmp) / "results"
            existing.mkdir()
            (existing / "KEEP").write_text("KEEP", encoding="utf-8")
            with self.assertRaises(InvalidProblem):
                run_benchmark(corpus, existing, repeat=1)
            self.assertEqual((existing / "KEEP").read_text("utf-8"), "KEEP")
            with self.assertRaises(InvalidProblem):
                run_benchmark(corpus, Path(tmp) / "new", repeat=0)
            self.assertFalse((Path(tmp) / "new").exists())

    def test_benchmark_cli_is_public(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
            result = subprocess.run([sys.executable, "-m", "bitequiv", "benchmark", "--help"],
                                    cwd=tmp, env=env, capture_output=True, text=True,
                                    encoding="utf-8", timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("--repeat", result.stdout)
            self.assertIn("--output", result.stdout)
            self.assertNotIn("_benchmark-case", result.stdout)


if __name__ == "__main__":
    unittest.main()
