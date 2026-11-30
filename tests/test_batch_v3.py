import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from bitequiv.batch import run_corpus, solve_case
from bitequiv.language import InvalidProblem

ROOT = Path(__file__).resolve().parents[1]


class BatchV3Tests(unittest.TestCase):
    def run_cli(self, cwd, *args, timeout=30):
        env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
        return subprocess.run([sys.executable, "-m", "bitequiv", *args], cwd=cwd,
                              env=env, capture_output=True, text=True, encoding="utf-8",
                              timeout=timeout)

    def problem(self, left="x", right="x", **changes):
        data = dict(width=8, variables=["x"], left=left, right=right)
        data.update(changes)
        return data

    def write(self, folder, name, data):
        path = Path(folder) / name
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def mixed_corpus(self, folder):
        corpus = Path(folder) / "corpus"
        corpus.mkdir()
        self.write(corpus, "01-equivalent.json", self.problem())
        self.write(corpus, "02-different.json", self.problem(right="x+1"))
        self.write(corpus, "03-invalid.json", {"width": False})
        self.write(corpus, "04-timeout.json", dict(
            id="04-timeout", timeout_ms=1,
            problem=dict(width=64, variables=list("abcdefgh"),
                         left="a*b*c*d*e*f*g*h", right="a+b+c+d+e+f+g+h")))
        return corpus

    def test_jobs_option_defaults_to_one_and_is_bounded(self):
        with tempfile.TemporaryDirectory() as tmp:
            help_result = self.run_cli(tmp, "run", "--help")
            self.assertEqual(help_result.returncode, 0, help_result.stderr)
            self.assertIn("--jobs", help_result.stdout)
            self.assertIn("default: 1", help_result.stdout)
            for value in ("0", "65", "-1", "abc"):
                result = self.run_cli(tmp, "run", "missing", "--evidence-dir", "evidence",
                                      "--jobs", value)
                self.assertEqual(result.returncode, 3, (value, result.stderr))
                self.assertEqual(json.loads(result.stdout)["status"], "invalid")
                self.assertFalse((Path(tmp) / "evidence").exists())

    def test_one_and_many_jobs_produce_byte_identical_summary_and_junit(self):
        with tempfile.TemporaryDirectory() as tmp:
            corpus = self.mixed_corpus(tmp)
            outputs = []
            for jobs in (1, 4):
                command = ("run", str(corpus), "--evidence-dir", f"evidence-{jobs}",
                           "--json", f"summary-{jobs}.json", "--junit", f"junit-{jobs}.xml",
                           "--jobs", str(jobs))
                result = self.run_cli(tmp, *command)
                self.assertEqual(result.returncode, 3, result.stderr)
                outputs.append((result.stdout,
                                (Path(tmp) / f"summary-{jobs}.json").read_bytes(),
                                (Path(tmp) / f"junit-{jobs}.xml").read_bytes()))
            self.assertEqual(outputs[0], outputs[1])
            summary = json.loads(outputs[0][0])
            self.assertEqual([c["status"] for c in summary["cases"]],
                             ["equivalent", "different", "invalid", "unknown"])
            self.assertEqual(summary["counts"],
                             {"equivalent": 1, "different": 1, "unknown": 1, "invalid": 1})
            root = ET.fromstring(outputs[0][2])
            self.assertEqual(root.attrib["tests"], "4")
            self.assertEqual(root.attrib["failures"], "2")
            self.assertEqual(root.attrib["errors"], "1")

    def test_scheduler_is_bounded_and_preserves_case_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            corpus = Path(tmp) / "corpus"
            corpus.mkdir()
            for index in range(7):
                self.write(corpus, f"{index}.json", self.problem())
            lock = threading.Lock()
            active = 0
            maximum = 0
            seen = []

            def fake_solve(case, **kwargs):
                nonlocal active, maximum
                with lock:
                    active += 1
                    maximum = max(maximum, active)
                    seen.append(case.id)
                time.sleep(0.03 if case.id == "0" else 0.005)
                with lock:
                    active -= 1
                return dict(schema_version=1, status="equivalent")

            with patch("bitequiv.batch.solve_case", side_effect=fake_solve):
                summary, serialized, code = run_corpus(corpus, Path(tmp) / "evidence", jobs=3)
            self.assertEqual(code, 0)
            self.assertEqual(maximum, 3)
            self.assertEqual([c["id"] for c in summary["cases"]], [f"{i}" for i in range(7)])
            self.assertEqual(json.loads(serialized), summary)

    def test_default_scheduler_is_serial(self):
        with tempfile.TemporaryDirectory() as tmp:
            corpus = Path(tmp) / "corpus"
            corpus.mkdir()
            for index in range(3):
                self.write(corpus, f"{index}.json", self.problem())
            lock = threading.Lock()
            active = 0
            maximum = 0

            def fake_solve(case, **kwargs):
                nonlocal active, maximum
                with lock:
                    active += 1
                    maximum = max(maximum, active)
                time.sleep(0.01)
                with lock:
                    active -= 1
                return dict(schema_version=1, status="equivalent")

            with patch("bitequiv.batch.solve_case", side_effect=fake_solve):
                run_corpus(corpus, Path(tmp) / "evidence")
            self.assertEqual(maximum, 1)

    def test_crash_timeout_invalid_and_counterexample_keep_severity_and_no_clobber(self):
        with tempfile.TemporaryDirectory() as tmp:
            corpus = Path(tmp) / "corpus"
            corpus.mkdir()
            self.write(corpus, "01-equivalent.json", self.problem())
            self.write(corpus, "02-different.json", self.problem(right="x+1"))
            self.write(corpus, "03-invalid.json", {"width": False})
            self.write(corpus, "04-crash.json", self.problem())
            real_solve = solve_case

            def mixed(case, **kwargs):
                if case.id == "04-crash":
                    return dict(schema_version=1, status="unknown", reason="Solver worker crashed.")
                if case.id == "03-invalid":
                    return real_solve(case, **kwargs)
                if case.id == "02-different":
                    return dict(schema_version=1, status="different", reason="counterexample")
                return dict(schema_version=1, status="unknown", reason="Solver worker exceeded its outer wall-clock deadline.")

            with patch("bitequiv.batch.solve_case", side_effect=mixed):
                summary, _, code = run_corpus(corpus, Path(tmp) / "evidence", jobs=4)
            self.assertEqual(code, 3)
            self.assertEqual([c["status"] for c in summary["cases"]],
                             ["unknown", "different", "invalid", "unknown"])
            self.assertEqual(summary["counts"],
                             {"equivalent": 0, "different": 1, "unknown": 2, "invalid": 1})
            self.assertEqual((Path(tmp) / "evidence" / "03-invalid" / "report.json").is_file(), True)
            evidence = Path(tmp) / "evidence"
            before = {p.relative_to(evidence): p.read_bytes() for p in evidence.rglob("*") if p.is_file()}
            with self.assertRaises(InvalidProblem):
                run_corpus(corpus, evidence, jobs=2)
            after = {p.relative_to(evidence): p.read_bytes() for p in evidence.rglob("*") if p.is_file()}
            self.assertEqual(after, before)

    def test_nonzero_worker_exit_becomes_unknown(self):
        case = type("Case", (), dict(id="crash", error=None, timeout_ms=100, rlimit=100,
                                     problem=type("Problem", (), dict(to_dict=lambda self: self.data))()))()
        case.problem.data = self.problem()
        result = subprocess.CompletedProcess([], 11, stdout="", stderr="segfault")
        with patch("bitequiv.batch.subprocess.run", return_value=result):
            report = solve_case(case)
        self.assertEqual(report["status"], "unknown")
        self.assertIn("11", report["reason"])
        self.assertIn("segfault", report["reason"])

    def test_invalid_jobs_rejected_before_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            corpus = Path(tmp) / "corpus"
            corpus.mkdir()
            for jobs in (0, 65, True):
                with self.assertRaises(InvalidProblem):
                    run_corpus(corpus, Path(tmp) / f"evidence-{jobs}", jobs=jobs)
                self.assertFalse((Path(tmp) / f"evidence-{jobs}").exists())


if __name__ == "__main__":
    unittest.main()
