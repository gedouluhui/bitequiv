import copy
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from bitequiv import __version__, check

ROOT = Path(__file__).resolve().parents[1]


class CliV2Tests(unittest.TestCase):
    def run_cli(self, cwd, *args, stdin=None, without_solvers=False, timeout=30):
        env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
        command = [sys.executable, "-m", "bitequiv", *args]
        if without_solvers:
            code = ("import sys\nclass Block:\n def find_spec(self,name,*args):\n"
                    "  if name.split('.')[0] in ('z3','cvc5'): raise ModuleNotFoundError('solver forbidden')\n"
                    "sys.meta_path.insert(0,Block())\nfrom bitequiv.cli import main\nraise SystemExit(main(sys.argv[1:]))")
            command = [sys.executable, "-c", code, *args]
        return subprocess.run(command, cwd=cwd, capture_output=True, text=True,
                              encoding="utf-8", env=env, input=stdin, timeout=timeout)

    def problem(self, left="x", right="x", **changes):
        data = dict(width=8, variables=["x"], left=left, right=right)
        data.update(changes)
        return data

    def write_problem(self, folder, name, data):
        path = Path(folder) / name
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def test_version_works_without_a_command_or_solver(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self.run_cli(tmp, "--version", without_solvers=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), f"bitequiv {__version__}")
            self.assertEqual(result.stderr, "")

    def test_internal_worker_is_not_advertised(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self.run_cli(tmp, "--help")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("verify-proof", result.stdout)
            self.assertNotIn("_solve-case", result.stdout)
            self.assertNotIn("SUPPRESS", result.stdout)

    def test_check_reads_bounded_stdin(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = json.dumps(self.problem(right="x+1"))
            result = self.run_cli(tmp, "check", "-", stdin=source)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertEqual(json.loads(result.stdout)["status"], "different")
            result = self.run_cli(tmp, "check", "-", stdin=" " * 65537)
            self.assertEqual(result.returncode, 3, result.stderr)
            self.assertEqual(json.loads(result.stdout)["status"], "invalid")
            self.assertIn("65536 bytes", result.stdout)

    def test_replay_reads_bounded_stdin_without_solver(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = json.dumps(check(self.problem(right="x+1")))
            result = self.run_cli(tmp, "replay", "-", stdin=report, without_solvers=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)["verification_status"], "verified_counterexample")
            result = self.run_cli(tmp, "replay", "-", stdin=" " * 1048577, without_solvers=True)
            self.assertEqual(result.returncode, 3, result.stderr)
            self.assertIn("1048576 bytes", result.stdout)

    def make_mixed_corpus(self, folder):
        corpus = Path(folder) / "corpus"
        corpus.mkdir()
        self.write_problem(corpus, "01-equivalent.json", self.problem())
        self.write_problem(corpus, "02-different.json", self.problem(right="x+1"))
        self.write_problem(corpus, "03-timeout.json", dict(
            id="03-timeout", timeout_ms=1,
            problem=dict(width=64, variables=list("abcdefgh"), left="a*b*c*d*e*f*g*h",
                         right="a+b+c+d+e+f+g+h")))
        return corpus

    def test_mixed_corpus_isolated_deterministic_reports_and_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            corpus = self.make_mixed_corpus(tmp)
            command = ("run", str(corpus), "--evidence-dir", "evidence",
                       "--json", "summary.json", "--junit", "results.xml")
            first = self.run_cli(tmp, *command)
            self.assertEqual(first.returncode, 2, first.stderr)
            summary = json.loads(first.stdout)
            self.assertEqual(summary["schema_version"], 1)
            self.assertEqual(summary["counts"], {"equivalent": 1, "different": 1, "unknown": 1, "invalid": 0})
            self.assertEqual([c["status"] for c in summary["cases"]], ["equivalent", "different", "unknown"])
            self.assertEqual([c["exit_code"] for c in summary["cases"]], [0, 1, 2])
            self.assertEqual([c["engine"]["rlimit"] for c in summary["cases"]], [2000000, 2000000, 2000000])
            self.assertEqual([c["engine"]["timeout_ms"] for c in summary["cases"]], [5000, 5000, 1])
            self.assertIn("timeout", summary["cases"][2]["reason"].lower())
            self.assertEqual((Path(tmp) / "summary.json").read_text("utf-8"), first.stdout)
            evidence = Path(tmp) / "evidence"
            self.assertEqual(sorted(p.name for p in evidence.iterdir()), ["01-equivalent", "02-different", "03-timeout"])
            for case in summary["cases"]:
                saved = json.loads((evidence / case["id"] / "report.json").read_text("utf-8"))
                self.assertEqual(saved["status"], case["status"])
                self.assertTrue((evidence / case["id"] / "problem.json").is_file())
                self.assertTrue((evidence / case["id"] / "query.smt2").is_file())
                saved_problem = json.loads((evidence / case["id"] / "problem.json").read_text("utf-8"))
                self.assertEqual(saved["problem"], saved_problem)
                original = corpus / case["source"]
                self.assertEqual(case["source_sha256"], hashlib.sha256(original.read_bytes()).hexdigest())
            root = ET.parse(Path(tmp) / "results.xml").getroot()
            suite = root.find("testsuite") if root.tag == "testsuites" else root
            self.assertEqual(suite.attrib["tests"], "3")
            self.assertEqual(suite.attrib["failures"], "1")
            self.assertEqual(suite.attrib["errors"], "1")
            outcomes = [("pass" if c.find("failure") is None and c.find("error") is None else
                         "error" if c.find("error") is not None else "failure") for c in suite.findall("testcase")]
            self.assertEqual(outcomes, ["pass", "failure", "error"])
            replay = self.run_cli(tmp, "replay", str(evidence / "02-different" / "report.json"), without_solvers=True)
            self.assertEqual(replay.returncode, 0, replay.stderr)
            proof = self.run_cli(tmp, "verify-proof", str(evidence / "01-equivalent" / "report.json"))
            self.assertEqual(proof.returncode, 0, proof.stderr)
            self.assertEqual(json.loads(proof.stdout)["verification_status"], "verified_unsat")
            second = self.run_cli(tmp, "run", str(corpus), "--evidence-dir", "evidence-2",
                                  "--json", "summary-2.json", "--junit", "results-2.xml")
            self.assertEqual(second.returncode, 2, second.stderr)
            self.assertEqual(second.stdout, first.stdout)
            self.assertEqual((Path(tmp) / "results-2.xml").read_bytes(), (Path(tmp) / "results.xml").read_bytes())

    def test_malformed_case_does_not_stop_later_cases(self):
        with tempfile.TemporaryDirectory() as tmp:
            corpus = Path(tmp) / "corpus"
            corpus.mkdir()
            (corpus / "01-bad.json").write_text('{"width":false}', encoding="utf-8")
            self.write_problem(corpus, "02-good.json", self.problem())
            result = self.run_cli(tmp, "run", str(corpus), "--evidence-dir", "evidence", "--junit", "junit.xml")
            self.assertEqual(result.returncode, 3, result.stderr)
            summary = json.loads(result.stdout)
            self.assertEqual([c["status"] for c in summary["cases"]], ["invalid", "equivalent"])
            self.assertEqual(summary["counts"]["invalid"], 1)
            self.assertTrue((Path(tmp) / "evidence" / "02-good" / "report.json").is_file())
            suite = ET.parse(Path(tmp) / "junit.xml").getroot()
            self.assertEqual(suite.attrib["failures"], "1")

    def test_corpus_manifest_has_explicit_ids_and_global_budget_overrides(self):
        with tempfile.TemporaryDirectory() as tmp:
            corpus = Path(tmp) / "corpus"
            corpus.mkdir()
            (corpus / "corpus.json").write_text(json.dumps({"cases": [
                dict(id="identity", problem=self.problem(), timeout_ms=100),
                dict(id="overflow", problem=self.problem(right="x+1")),
            ]}), encoding="utf-8")
            result = self.run_cli(tmp, "run", str(corpus), "--evidence-dir", "evidence",
                                  "--timeout-ms", "200", "--rlimit", "100")
            self.assertEqual(result.returncode, 1, result.stderr)
            summary = json.loads(result.stdout)
            self.assertEqual([c["id"] for c in summary["cases"]], ["identity", "overflow"])
            self.assertEqual([c["engine"]["timeout_ms"] for c in summary["cases"]], [100, 200])
            self.assertTrue(all(c["engine"]["rlimit"] == 100 for c in summary["cases"]))

    def test_duplicate_explicit_case_ids_are_rejected_before_writing_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            corpus = Path(tmp) / "corpus"
            corpus.mkdir()
            (corpus / "corpus.json").write_text(json.dumps({"cases": [
                dict(id="same", problem=self.problem()),
                dict(id="same", problem=self.problem(right="x+1")),
            ]}), encoding="utf-8")
            result = self.run_cli(tmp, "run", str(corpus), "--evidence-dir", "evidence")
            self.assertEqual(result.returncode, 3, result.stderr)
            self.assertEqual(json.loads(result.stdout)["status"], "invalid")
            self.assertIn("duplicate case id", result.stdout)
            self.assertFalse((Path(tmp) / "evidence").exists())

    def test_existing_evidence_and_reports_are_not_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            corpus = self.make_mixed_corpus(tmp)
            evidence = Path(tmp) / "evidence"
            evidence.mkdir()
            (evidence / "KEEP").write_text("KEEP", encoding="utf-8")
            result = self.run_cli(tmp, "run", str(corpus), "--evidence-dir", str(evidence))
            self.assertEqual(result.returncode, 3, result.stderr)
            self.assertEqual((evidence / "KEEP").read_text(), "KEEP")
            self.assertEqual(list(evidence.iterdir()), [evidence / "KEEP"])

    def test_verify_proof_rejects_tampering_and_reports_missing_solver(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = check(self.problem(ranges={"x": [128, 255]}))
            path = self.write_problem(tmp, "proof.json", report)
            good = self.run_cli(tmp, "verify-proof", str(path))
            self.assertEqual(good.returncode, 0, good.stderr)
            self.assertEqual(json.loads(good.stdout)["verification_status"], "verified_unsat")
            tampered = copy.deepcopy(report)
            tampered["proof"]["assertions"][-1] = "(= v0 v0)"
            path.write_text(json.dumps(tampered), encoding="utf-8")
            bad = self.run_cli(tmp, "verify-proof", str(path))
            self.assertEqual(bad.returncode, 1, bad.stderr)
            self.assertEqual(json.loads(bad.stdout)["verification_status"], "mismatch")
            path.write_text(json.dumps(report), encoding="utf-8")
            missing = self.run_cli(tmp, "verify-proof", str(path), without_solvers=True)
            self.assertEqual(missing.returncode, 2, missing.stderr)
            result = json.loads(missing.stdout)
            self.assertEqual(result["verification_status"], "unknown")
            self.assertIn("Z3 is unavailable", result["reason"])
            replay = self.run_cli(tmp, "replay", str(path), without_solvers=True)
            self.assertEqual(replay.returncode, 2, replay.stderr)
            self.assertEqual(json.loads(replay.stdout)["verification_status"], "unverifiable")

    def test_verify_proof_rejects_problem_hash_and_assertion_tampering(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = check(self.problem(ranges={"x": [128, 255]}))
            path = Path(tmp) / "proof.json"
            for field in ("hash", "bounds", "redundant_bound", "equivalent_assertion"):
                tampered = copy.deepcopy(report)
                if field == "hash":
                    tampered["proof"]["problem_sha256"] = "0" * 64
                elif field == "bounds":
                    tampered["proof"]["assertions"] = tampered["proof"]["assertions"][:1]
                elif field == "redundant_bound":
                    # Width 8 plus x >= 128 already implies x <= 255: still UNSAT,
                    # but no longer the exact canonical evidence promised by the report.
                    del tampered["proof"]["assertions"][1]
                else:
                    tampered["proof"]["assertions"][-1] = "(not (= v0 v0))"
                path.write_text(json.dumps(tampered), encoding="utf-8")
                with self.subTest(field=field):
                    result = self.run_cli(tmp, "verify-proof", str(path))
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertEqual(json.loads(result.stdout)["verification_status"], "mismatch")

    def test_verify_proof_non_equivalence_is_unverifiable(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.write_problem(tmp, "different.json", check(self.problem(right="x+1")))
            result = self.run_cli(tmp, "verify-proof", str(path), without_solvers=True)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertEqual(json.loads(result.stdout)["verification_status"], "unverifiable")


if __name__ == "__main__":
    unittest.main()
