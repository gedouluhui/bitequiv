"""Deterministic corpus execution with one solver subprocess per case."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from .language import InvalidProblem, Problem, _integer, load_json_object
from .smtlib import export_smt2

_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
EXIT_CODES = {"equivalent": 0, "different": 1, "unknown": 2, "invalid": 3}


@dataclass
class Case:
    id: str
    source: str
    source_sha256: str
    problem: Problem | None
    timeout_ms: int | None
    rlimit: int | None
    error: str | None = None


def _invalid(case_id, source, content, reason):
    return Case(case_id, source, hashlib.sha256(content).hexdigest(), None, None, None, reason)


def _identifier(value):
    if type(value) is not str or not _ID.fullmatch(value) or value in (".", ".."):
        raise InvalidProblem("case id must be 1–64 ASCII letters, digits, dots, underscores or hyphens")
    return value


def _case(entry, default_id, source, content, default_timeout, default_rlimit):
    case_id = default_id
    data = entry
    timeout_ms, rlimit = default_timeout, default_rlimit
    if type(entry) is dict and ("problem" in entry or "id" in entry):
        if entry.keys() - {"id", "problem", "timeout_ms", "rlimit"} or "problem" not in entry:
            raise InvalidProblem("case wrapper expects id, problem and optional timeout_ms/rlimit only")
        case_id = _identifier(entry.get("id", default_id))
        data = entry["problem"]
        timeout_ms = entry.get("timeout_ms", default_timeout)
        rlimit = entry.get("rlimit", default_rlimit)
    try:
        _integer(timeout_ms, "case timeout_ms", 1, 60000)
        _integer(rlimit, "case rlimit", 1, 20000000)
        problem = Problem.from_dict(data)
    except InvalidProblem as exc:
        return _invalid(case_id, source, content, str(exc))
    return Case(case_id, source, hashlib.sha256(content).hexdigest(), problem, timeout_ms, rlimit)


def discover_cases(corpus, *, timeout_ms=5000, rlimit=2000000):
    """Read immediate JSON files in lexical order; syntax errors become case outcomes."""
    _integer(timeout_ms, "timeout_ms", 1, 60000)
    _integer(rlimit, "rlimit", 1, 20000000)
    if not corpus.is_dir():
        raise InvalidProblem("corpus must be an existing directory")
    cases: list[Case] = []
    explicit_ids = set()
    for path in sorted(corpus.glob("*.json"), key=lambda p: p.name):
        source = path.name
        content = b""
        try:
            with path.open("rb") as stream:
                content = stream.read(65537)
            if len(content) > 65536:
                raise InvalidProblem("input exceeds 65536 bytes")
            data = load_json_object(content.decode("utf-8"))
        except (OSError, UnicodeError, InvalidProblem) as exc:
            fallback = path.stem if _ID.fullmatch(path.stem) else "file-" + str(len(cases) + 1)
            cases.append(_invalid(fallback, source, content, str(exc)))
            continue
        entries = data["cases"] if path.name == "corpus.json" and type(data) is dict and data.keys() == {"cases"} else data
        if type(entries) is not list:
            entries = [entries]
        for index, entry in enumerate(entries, 1):
            if type(entry) is dict and "problem" in entry and "id" in entry:
                explicit_id = _identifier(entry["id"])
                if explicit_id in explicit_ids:
                    raise InvalidProblem(f"duplicate case id: {explicit_id}")
                explicit_ids.add(explicit_id)
            stem = path.stem if _ID.fullmatch(path.stem) else "file-" + str(len(cases) + 1)
            default_id = stem if len(entries) == 1 else f"{stem}-{index}"
            try:
                cases.append(_case(entry, default_id, source, content, timeout_ms, rlimit))
            except InvalidProblem as exc:
                cases.append(_invalid(default_id, source, content, str(exc)))
    # Evidence directories are keyed by id. Never allow one case to overwrite another.
    seen = set()
    for case in cases:
        base = case.id
        suffix = 2
        while case.id in seen:
            case.id = f"{base}-{suffix}"
            suffix += 1
        seen.add(case.id)
    return cases


def _worker_env():
    env = dict(os.environ)
    package_parent = str(Path(__file__).resolve().parent.parent)
    env["PYTHONPATH"] = package_parent + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    return env


def solve_case(case, *, timeout_ms=5000, rlimit=2000000):
    if case.error:
        return dict(schema_version=1, status="invalid", reason=case.error)
    command = [sys.executable, "-m", "bitequiv", "_solve-case", "-",
               "--timeout-ms", str(case.timeout_ms), "--rlimit", str(case.rlimit)]
    try:
        result = subprocess.run(command, input=json.dumps(case.problem.to_dict()), capture_output=True,
                                text=True, encoding="utf-8", env=_worker_env(),
                                timeout=max(10, case.timeout_ms / 1000 + 5))
        if result.returncode not in (0, 1, 2):
            detail = result.stderr.strip()[:1000]
            reason = f"Solver worker exited with code {result.returncode}"
            return dict(schema_version=1, status="unknown", reason=reason + (": " + detail if detail else "."))
        report = json.loads(result.stdout)
        if type(report) is not dict or report.get("status") not in EXIT_CODES:
            raise ValueError("solver worker returned an invalid report")
        return report
    except subprocess.TimeoutExpired:
        return dict(schema_version=1, status="unknown", reason="Solver worker exceeded its outer wall-clock deadline.")
    except (OSError, ValueError, TypeError) as exc:
        return dict(schema_version=1, status="unknown", reason="Solver worker failed: " + str(exc))


def _write_new(path, content):
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(content)


def _json(value):
    return json.dumps(value, indent=2, ensure_ascii=True) + "\n"


def junit_xml(summary):
    counts = summary["counts"]
    root = ET.Element("testsuites", name="bitequiv", tests=str(summary["total"]),
                      failures=str(counts["different"] + counts["invalid"]),
                      errors=str(counts["unknown"]))
    suite = ET.SubElement(root, "testsuite", name="corpus", tests=str(summary["total"]),
                          failures=str(counts["different"] + counts["invalid"]), errors=str(counts["unknown"]))
    for case in summary["cases"]:
        node = ET.SubElement(suite, "testcase", classname="bitequiv.corpus", name=case["id"])
        if case["status"] == "different":
            failure = ET.SubElement(node, "failure", message="counterexample", type="different")
            failure.text = case.get("reason", "Expressions differ; see report.json for the replayed witness.")
        elif case["status"] == "unknown":
            error = ET.SubElement(node, "error", message="inconclusive", type="unknown")
            error.text = case.get("reason", "No conclusion; see report.json.")
        elif case["status"] == "invalid":
            failure = ET.SubElement(node, "failure", message="invalid case", type="invalid")
            failure.text = case.get("reason", "Invalid case; see report.json.")
    ET.indent(root, space="  ")
    return '<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


def _safe_solve_case(case):
    """Keep an unexpected worker-side failure local to its case."""
    try:
        return solve_case(case)
    except Exception as exc:  # A corpus must continue even if a worker adapter fails.
        return dict(schema_version=1, status="unknown", reason="Solver worker failed: " + str(exc)[:1000])


def run_corpus(corpus, evidence, *, timeout_ms=5000, rlimit=2000000,
               summary_path=None, junit_path=None, jobs=1):
    _integer(jobs, "jobs", 1, 64)
    corpus = corpus.resolve()
    evidence = evidence.resolve()
    if evidence.is_relative_to(corpus):
        raise InvalidProblem("evidence directory must be outside the corpus")
    outputs = [p.resolve() for p in (summary_path, junit_path) if p is not None]
    if evidence in outputs or any(p.is_relative_to(corpus) for p in outputs):
        raise InvalidProblem("batch outputs must be outside the corpus and distinct from evidence")
    if len(set(outputs)) != len(outputs):
        raise InvalidProblem("summary and JUnit output paths must be distinct")
    for path in [evidence, *outputs]:
        if path.exists() or path.is_symlink():
            raise InvalidProblem(f"refusing to overwrite existing output: {path.name}")
        if not path.parent.is_dir():
            raise InvalidProblem(f"output parent directory does not exist: {path.parent}")
    cases = discover_cases(corpus, timeout_ms=timeout_ms, rlimit=rlimit)
    evidence.mkdir()
    outcomes = []
    counts = {status: 0 for status in EXIT_CODES}
    if jobs == 1 or len(cases) <= 1:
        reports = [_safe_solve_case(case) for case in cases]
    else:
        # Executor.map yields in input order and never creates more than jobs workers.
        # Solving is the only concurrent phase; artifact writes remain serial/exclusive.
        with ThreadPoolExecutor(max_workers=min(jobs, len(cases)), thread_name_prefix="bitequiv") as pool:
            reports = list(pool.map(_safe_solve_case, cases))
    for case, report in zip(cases, reports, strict=False):
        status = report["status"]
        counts[status] += 1
        folder = evidence / case.id
        folder.mkdir()
        _write_new(folder / "report.json", _json(report))
        if case.problem is not None:
            _write_new(folder / "problem.json", _json(case.problem.to_dict()))
            _write_new(folder / "query.smt2", export_smt2(case.problem))
        outcome = dict(id=case.id, source=case.source, source_sha256=case.source_sha256,
                       status=status, exit_code=EXIT_CODES[status], evidence=f"{case.id}/report.json")
        for key in ("fingerprint", "reason", "engine"):
            if key in report:
                outcome[key] = report[key]
        outcomes.append(outcome)
    summary = dict(schema_version=1, status="completed", total=len(outcomes), counts=counts,
                   budgets=dict(timeout_ms=timeout_ms, rlimit=rlimit), cases=outcomes)
    serialized = _json(summary)
    if summary_path is not None:
        _write_new(summary_path, serialized)
    if junit_path is not None:
        _write_new(junit_path, junit_xml(summary))
    return summary, serialized, max((case["exit_code"] for case in outcomes), default=0)
