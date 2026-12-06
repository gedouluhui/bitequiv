"""Targeted falsification in isolated source copies; never patches the live project."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CASES = [
    ("arithmetic-right-shift", "solver.py", "return z3.LShR(a, b)", "return a >> b",
     "test_solver.SolverTests.test_symbolic_lowering_against_concrete_exhaustive_operator_tables"),
    ("missing-intermediate-wrap", "evaluate.py", "result &= mask", "result = int(result)",
     "test_language.LanguageTests.test_wrap_at_every_node"),
    ("signed-range-constraints", "solver.py", "solver.add(z3.UGE(symbols[name], low), z3.ULE(symbols[name], high))",
     "solver.add(symbols[name] >= low, symbols[name] <= high)",
     "test_solver.SolverTests.test_overflow_mean_has_replayed_witness"),
    ("unknown-as-equivalent", "solver.py", 'report["reason"] = solver.reason_unknown() or "Z3 returned unknown."',
     'report["status"] = "equivalent"; report["reason"] = solver.reason_unknown() or "Z3 returned unknown."',
     "test_solver.SolverTests.test_actual_resource_limit_has_unknown_outcome"),
    ("replay-gate-disabled", "solver.py", 'if (lvalue["value"] == rvalue["value"] or',
     'if False and (lvalue["value"] == rvalue["value"] or',
     "test_solver.SolverTests.test_replay_disagreement_is_not_a_counterexample_claim"),
    ("booleans-as-integers", "language.py", "if type(value) is not int or not low <= value <= high:",
     "if not isinstance(value, int) or not low <= value <= high:",
     "test_language.LanguageTests.test_strict_schema"),
    ("stdout-failure-as-counterexample", "cli.py", '        return 3\n    return exit_code',
     '        return 1\n    return exit_code',
     "test_cli.CliTests.test_real_broken_pipe_is_not_reported_as_counterexample"),
    ("stale-ast-trusted", "evaluate.py", "    problem = Problem.from_dict(problem.to_dict())", "    problem = problem",
     "test_regressions.ReviewRegressions.test_replaced_problem_replays_the_same_expression_as_check"),
    ("source-lexical-guard-disabled", "language.py", '    if not re.fullmatch(r"[A-Za-z0-9_ \\t()+*\\-&|^~<>]+", source):',
     '    if False and not re.fullmatch(r"[A-Za-z0-9_ \\t()+*\\-&|^~<>]+", source):',
     "test_regressions.ReviewRegressions.test_lexical_normalization_is_not_accepted_as_declared_input"),
    ("broken-stderr-not-drained", "cli.py", "        _silence_failed_stream(sys.stderr)", "        pass",
     "test_regressions.ReviewRegressions.test_broken_stderr_preserves_invalid_json_and_exit_three"),
    ("export-arithmetic-right-shift", "smtlib.py", '\">>\": \"bvlshr\"', '\">>\": \"bvashr\"',
     "test_smtlib.SmtlibTests.test_logical_shift_with_known_singleton_answer"),
    ("export-lower-bound-omitted", "smtlib.py", 'lines.append(f"(assert (bvuge {symbol} (_ bv{low} {p.width})))")',
     'lines.append("(assert true)")', "test_smtlib.SmtlibTests.test_ranges_are_present_and_unsigned"),
    ("report-identity-unchecked", "evidence.py", "            if not _same(supplied, expected):", "            if False:",
     "test_evidence.EvidenceTests.test_identity_and_domain_claims_are_not_trusted"),
    ("report-trace-unchecked", "evidence.py", '        if not _same(r["witness"], expected):', "        if False:",
     "test_evidence.EvidenceTests.test_both_values_every_step_and_bit_positions_are_recomputed"),
    ("report-bool-int-confusion", "evidence.py", "    if type(left) is not type(right):", "    if False:",
     "test_evidence.EvidenceTests.test_bool_and_float_cannot_match_integer_evidence"),
    ("universal-report-claimed-verified", "evidence.py", 'return answer("unverifiable", "Only concrete counterexamples',
     'return answer("verified_counterexample", "Only concrete counterexamples',
     "test_evidence.EvidenceTests.test_no_universal_or_unknown_claim_gets_verified"),
    ("native-json-coercion-restored", "evidence.py", "        _validate_native_json(report)", "        pass",
     "test_evidence.EvidenceTests.test_native_assignment_keys_are_not_coerced_into_valid_json_keys"),
    ("duplicate-raw-range-hidden", "language.py", "            if low > high or name in names:", "            if False:",
     "test_regressions.ReviewRegressions.test_duplicate_or_missing_raw_ranges_cannot_be_lost_in_serialization"),
    ("replay-parse-error-protocol-lost", "cli.py", '    result_key = "verification_status" if raw_args and raw_args[0] in ("replay", "verify-proof") else "status"',
     '    result_key = "status"', "test_workflow.EvidenceWorkflowTests.test_replay_argument_errors_keep_replay_result_key"),
    ("stdin-bound-disabled", "cli.py", "            content = sys.stdin.buffer.read(limit + 1)",
     "            content = sys.stdin.buffer.read(limit)", "test_cli_v2.CliV2Tests.test_check_reads_bounded_stdin"),
    ("version-metadata-wrong", "cli.py", 'version=f"bitequiv {__version__}"', 'version="bitequiv 0.0.0"',
     "test_cli_v2.CliV2Tests.test_version_works_without_a_command_or_solver"),
    ("proof-identity-unchecked", "verify.py", "            if not _same(supplied, expected):", "            if False:",
     "test_cli_v2.CliV2Tests.test_verify_proof_rejects_problem_hash_and_assertion_tampering"),
    ("proof-query-tampering-unchecked", "verify.py", '        if (r["proof"]["declarations"] != expected_declarations or',
     '        if False and (r["proof"]["declarations"] != expected_declarations or',
     "test_cli_v2.CliV2Tests.test_verify_proof_rejects_problem_hash_and_assertion_tampering"),
    ("batch-fail-fast", "batch.py", "    for case, report in zip(cases, reports, strict=False):\n        status = report[\"status\"]",
     '    for case, report in zip(cases, reports, strict=False):\n        if counts["invalid"]:\n            break\n        status = report["status"]',
     "test_cli_v2.CliV2Tests.test_malformed_case_does_not_stop_later_cases"),
    ("batch-jobs-ignored", "batch.py", "    if jobs == 1 or len(cases) <= 1:", "    if True:",
     "test_batch_v3.BatchV3Tests.test_scheduler_is_bounded_and_preserves_case_order"),
    ("batch-jobs-bound-disabled", "batch.py", '    _integer(jobs, "jobs", 1, 64)', "    pass",
     "test_batch_v3.BatchV3Tests.test_invalid_jobs_rejected_before_outputs"),
    ("benchmark-expectations-ignored", "benchmark.py", "    matched = operational_ok and status == case.expected",
     "    matched = operational_ok", "test_benchmark.BenchmarkTests.test_benchmark_mismatch_is_visible_and_raw_is_retained"),
    ("benchmark-budget-default-ignored", "benchmark.py", 'entry.get("timeout_ms", timeout_ms)',
     'entry.get("timeout_ms", 1)', "test_benchmark.BenchmarkTests.test_per_case_budget_does_not_leak_to_later_defaults"),
    ("benchmark-raw-results-dropped", "benchmark.py", '    _write_new(output / "raw.jsonl", raw)', "    pass",
     "test_benchmark.BenchmarkTests.test_benchmark_separates_startup_solve_and_retains_raw_results"),
    ("help-flush-unchecked", "cli.py", "            stream.flush()", "            pass",
     "test_workflow.EvidenceWorkflowTests.test_help_closed_stdout_pipe_returns_operational_error"),
]


def caught(returncode, output, test):
    name = test.rsplit(".", 1)[-1]
    # A crash, ImportError, output encoding failure or a different failing test is not evidence.
    named = re.search(r"^FAIL: " + re.escape(name) + r"(?:\s|\()", output, flags=re.M)
    return returncode == 1 and bool(named) and "AssertionError" in output and "\nERROR:" not in output


def self_test():
    t = "m.C.test_real"
    good = "\nFAIL: test_real (m.C.test_real)\nAssertionError: expected\n"
    controls = [(1, good, True), (0, good, False), (2, good, False),
                (1, "Traceback: SyntaxError", False), (1, good.replace("test_real", "test_other"), False),
                (1, good + "\nERROR: test_another\nImportError", False)]
    for code, output, expected in controls:
        if caught(code, output, t) is not expected:
            raise AssertionError("mutation classifier self-test failed")
    return len(controls)


def run_tests(folder, names):
    env = dict(os.environ, PYTHONPATH=str(folder / "src") + os.pathsep + str(folder / "tests"), PYTHONDONTWRITEBYTECODE="1")
    return subprocess.run([sys.executable, "-m", "unittest", "-v", *names], cwd=folder, env=env,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    parser = argparse.ArgumentParser()
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    controls = self_test()
    if args.self_test:
        print(json.dumps({"classifier_controls": controls, "status": "passed"}))
        return 0
    sources = {p.name: p.read_text("utf-8") for p in (ROOT / "src" / "bitequiv").glob("*.py")}
    before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (ROOT / "src" / "bitequiv").glob("*.py")}
    baseline = run_tests(ROOT, list(dict.fromkeys(c[4] for c in CASES)))
    if baseline.returncode != 0:
        print(baseline.stdout + baseline.stderr)
        print("BASELINE_FAILED: mutation evidence is invalid")
        return 1
    records = []
    for name, filename, old, new, test in CASES:
        source = sources[filename]
        if source.count(old) != 1 or old == new:
            raise AssertionError(f"{name}: mutation anchor is not unique or unchanged")
        mutated = source.replace(old, new, 1)
        if mutated == source:
            raise AssertionError(f"{name}: mutation was a no-op")
        with tempfile.TemporaryDirectory(prefix="bitequiv-mutation-") as tmp:
            folder = Path(tmp)
            shutil.copytree(ROOT / "src", folder / "src", ignore=shutil.ignore_patterns("__pycache__", "*.egg-info"))
            shutil.copytree(ROOT / "tests", folder / "tests", ignore=shutil.ignore_patterns("__pycache__"))
            path = folder / "src" / "bitequiv" / filename
            with path.open("w", encoding="utf-8", newline="\n") as stream:
                stream.write(mutated)
            run = run_tests(folder, [test])
            detected = caught(run.returncode, run.stdout + run.stderr, test)
            record = dict(name=name, caught=detected, assertion=test, returncode=run.returncode)
            records.append(record)
            print(json.dumps(record), flush=True)
            if not detected:
                print(run.stdout + run.stderr, flush=True)
    after = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (ROOT / "src" / "bitequiv").glob("*.py")}
    unchanged = before == after
    total = sum(item["caught"] is True for item in records)
    print(json.dumps(dict(caught=total, total=len(records), source_unchanged=unchanged,
                          classifier_controls=controls, source_sha256=before), indent=2))
    return 0 if total == len(records) and unchanged else 1


if __name__ == "__main__":
    raise SystemExit(main())
