"""Reproducible, process-isolated SAT/UNSAT/unknown timing benchmarks."""
from __future__ import annotations

import hashlib
import json
import os
import platform
import queue
import re
import statistics
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from .language import MAX_INPUT_BYTES, InvalidProblem, Problem, _integer, load_json_object
from .solver import check

SCHEMA_VERSION = 1
MAX_CORPUS_BYTES = 1048576
MAX_CASES = 256
MAX_REPEAT = 100
EXPECTED = {"equivalent", "different", "unknown"}
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")


@dataclass(frozen=True)
class BenchmarkCase:
    id: str
    expected: str
    shape: str
    problem: Problem
    timeout_ms: int
    rlimit: int

    @property
    def fingerprint(self):
        return self.problem.fingerprint


def _identifier(value, name):
    if type(value) is not str or not _ID.fullmatch(value) or value in (".", ".."):
        raise InvalidProblem(f"{name} must be 1–64 ASCII letters, digits, dots, underscores or hyphens")
    return value


def load_benchmark_corpus(path, *, timeout_ms=5000, rlimit=2000000):
    """Load the strict versioned benchmark manifest without invoking a solver."""
    _integer(timeout_ms, "timeout_ms", 1, 60000)
    _integer(rlimit, "rlimit", 1, 20000000)
    path = Path(path)
    if not path.is_file():
        raise InvalidProblem("benchmark corpus must be an existing regular JSON file")
    content = path.read_bytes()
    if len(content) > MAX_CORPUS_BYTES:
        raise InvalidProblem(f"benchmark corpus exceeds {MAX_CORPUS_BYTES} bytes")
    try:
        data = load_json_object(content.decode("utf-8"), max_bytes=MAX_CORPUS_BYTES)
    except UnicodeError as exc:
        raise InvalidProblem("benchmark corpus must be UTF-8 JSON") from exc
    if type(data) is not dict or data.keys() != {"schema_version", "cases"}:
        raise InvalidProblem("benchmark corpus expects schema_version and cases only")
    if type(data["schema_version"]) is not int or data["schema_version"] != SCHEMA_VERSION:
        raise InvalidProblem(f"benchmark corpus schema_version must be {SCHEMA_VERSION}")
    entries = data["cases"]
    if type(entries) is not list or not 1 <= len(entries) <= MAX_CASES:
        raise InvalidProblem(f"benchmark cases must be a list of 1–{MAX_CASES} entries")
    cases = []
    seen = set()
    for index, entry in enumerate(entries, 1):
        if type(entry) is not dict:
            raise InvalidProblem(f"benchmark case {index} must be an object")
        required = {"id", "expected", "shape", "problem"}
        if not required <= entry.keys() or entry.keys() - required - {"timeout_ms", "rlimit"}:
            raise InvalidProblem(f"benchmark case {index} has missing or unsupported fields")
        case_id = _identifier(entry["id"], f"benchmark case {index} id")
        if case_id in seen:
            raise InvalidProblem(f"duplicate benchmark case id: {case_id}")
        seen.add(case_id)
        if type(entry["expected"]) is not str or entry["expected"] not in EXPECTED:
            raise InvalidProblem(f"benchmark case {case_id} expected must be equivalent, different or unknown")
        shape = _identifier(entry["shape"], f"benchmark case {case_id} shape")
        case_timeout_ms = _integer(entry.get("timeout_ms", timeout_ms), f"benchmark case {case_id} timeout_ms", 1, 60000)
        case_rlimit = _integer(entry.get("rlimit", rlimit), f"benchmark case {case_id} rlimit", 1, 20000000)
        try:
            problem = Problem.from_dict(entry["problem"])
        except InvalidProblem as exc:
            raise InvalidProblem(f"benchmark case {case_id}: {exc}") from exc
        cases.append(BenchmarkCase(case_id, entry["expected"], shape, problem, case_timeout_ms, case_rlimit))
    return cases


def distribution(samples):
    """Deterministic summary statistics; sorted samples remain available for audit."""
    values = sorted(float(value) for value in samples)
    if not values:
        return dict(count=0, min=None, median=None, mean=None, p90=None, max=None, samples=[])
    p90_index = max(0, min(len(values) - 1, int((len(values) - 1) * 0.9)))
    return dict(count=len(values), min=values[0], median=statistics.median(values),
                mean=round(statistics.fmean(values), 6), p90=values[p90_index],
                max=values[-1], samples=values)


def _canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode("utf-8")


def _hash_files(files):
    digest = hashlib.sha256()
    for relative, path in sorted(files):
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def hardware_identity():
    hardware = dict(platform=platform.platform(), system=platform.system(), release=platform.release(),
                    machine=platform.machine(), processor=platform.processor(),
                    python_implementation=platform.python_implementation(), python_version=platform.python_version(),
                    cpu_count=os.cpu_count(), logical_cpus=os.cpu_count())
    hardware["sha256"] = hashlib.sha256(_canonical(hardware)).hexdigest()
    return hardware


def solver_identity():
    """Hash Z3 Python bindings and native libz3 artifacts, excluding caches/headers."""
    try:
        import z3
    except ImportError:
        identity = dict(name="Z3", available=False, version=None, full_version=None,
                        bindings_sha256=None, binary_sha256=None)
        identity["sha256"] = hashlib.sha256(_canonical(identity)).hexdigest()
        return identity
    root = Path(z3.__file__).resolve().parent
    bindings = [(p.relative_to(root).as_posix(), p) for p in root.glob("*.py")]
    libdir = root / "lib"
    binaries = []
    if libdir.is_dir():
        binaries = [(p.relative_to(root).as_posix(), p) for p in libdir.glob("libz3*") if p.is_file()]
    bindings_hash = _hash_files(bindings)
    binary_hash = _hash_files(binaries) if binaries else None
    identity = dict(name="Z3", available=True, version=z3.get_version_string(),
                    full_version=z3.get_full_version(), bindings_sha256=bindings_hash,
                    binary_sha256=binary_hash)
    identity["sha256"] = hashlib.sha256(_canonical(identity)).hexdigest()
    return identity


def _worker_env():
    env = dict(os.environ)
    package_parent = str(Path(__file__).resolve().parent.parent)
    env["PYTHONPATH"] = package_parent + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env["PYTHONHASHSEED"] = "0"
    return env


def benchmark_worker(timeout_ms=5000, rlimit=2000000):
    """Internal ready/result protocol; Z3 import is part of measured startup."""
    try:
        import z3
        ready = dict(event="ready", solver="Z3", version=z3.get_version_string(), available=True)
    except ImportError:
        ready = dict(event="ready", solver="Z3", version=None, available=False)
    sys.stdout.write(json.dumps(ready, sort_keys=True) + "\n")
    sys.stdout.flush()
    content = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
    if len(content) > MAX_INPUT_BYTES:
        raise InvalidProblem(f"input exceeds {MAX_INPUT_BYTES} bytes")
    problem = Problem.from_dict(load_json_object(content.decode("utf-8")))
    started = time.perf_counter_ns()
    report = check(problem, timeout_ms=timeout_ms, rlimit=rlimit)
    solve_ns = time.perf_counter_ns() - started
    sys.stdout.write(json.dumps(dict(event="result", solve_ns=solve_ns, report=report), sort_keys=True) + "\n")
    sys.stdout.flush()


def _reader(process, events):
    ready_line = process.stdout.readline()
    events.put(("ready", ready_line, time.perf_counter_ns()))
    if ready_line:
        result_line = process.stdout.readline()
        events.put(("result", result_line, time.perf_counter_ns()))
    stderr = process.stderr.read()
    returncode = process.wait()
    events.put(("done", (returncode, stderr), time.perf_counter_ns()))


def _event(events, deadline):
    remaining = (deadline - time.perf_counter_ns()) / 1_000_000_000
    if remaining <= 0:
        raise queue.Empty
    return events.get(timeout=remaining)


def _measure_case(case, repetition):
    command = [sys.executable, "-m", "bitequiv", "_benchmark-case", "-",
               "--timeout-ms", str(case.timeout_ms), "--rlimit", str(case.rlimit)]
    launched = time.perf_counter_ns()
    outer_seconds = max(10, case.timeout_ms / 1000 + 5)
    deadline = launched + int(outer_seconds * 1_000_000_000)
    process = None
    events: queue.Queue = queue.Queue()
    reader = None
    startup_ms = solve_ms = total_ms = None
    operational_ok = False
    report = None
    reason = None
    try:
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True, encoding="utf-8",
                                   env=_worker_env())
        reader = threading.Thread(target=_reader, args=(process, events), daemon=True)
        reader.start()
        kind, ready_line, ready_at = _event(events, deadline)
        if kind != "ready" or not ready_line.strip():
            raise RuntimeError("benchmark worker failed before its ready signal")
        ready = json.loads(ready_line)
        if ready.get("event") != "ready":
            raise RuntimeError("benchmark worker returned an invalid ready signal")
        if ready.get("available") is not True:
            raise RuntimeError("Z3 is unavailable; install the declared z3-solver dependency")
        startup_ms = (ready_at - launched) / 1_000_000
        stdin = process.stdin
        if stdin is None:
            raise RuntimeError("benchmark worker has no stdin pipe")
        stdin.write(json.dumps(case.problem.to_dict(), sort_keys=True))
        stdin.close()
        process.stdin = None
        kind, result_line, result_at = _event(events, deadline)
        if kind != "result" or not result_line.strip():
            raise RuntimeError("benchmark worker returned no result")
        result = json.loads(result_line)
        if result.get("event") != "result" or type(result.get("solve_ns")) is not int:
            raise RuntimeError("benchmark worker returned an invalid result")
        report = result["report"]
        if type(report) is not dict or report.get("status") not in EXPECTED:
            raise RuntimeError("benchmark worker returned an invalid report")
        solve_ms = result["solve_ns"] / 1_000_000
        kind, done, done_at = _event(events, deadline)
        if kind != "done":
            raise RuntimeError("benchmark worker did not exit")
        returncode, stderr = done
        if returncode != 0:
            raise RuntimeError(f"benchmark worker exited with code {returncode}: {stderr.strip()[:1000]}")
        total_ms = (done_at - launched) / 1_000_000
        operational_ok = True
    except (queue.Empty, subprocess.SubprocessError, OSError, ValueError, TypeError, RuntimeError) as exc:
        reason = str(exc) or "benchmark worker failed"
        if process is not None and process.poll() is None:
            process.kill()
            process.wait()
        report = dict(schema_version=1, status="unknown", reason=reason)
    finally:
        if process is not None:
            if process.stdin is not None:
                process.stdin.close()
            if process.poll() is None:
                process.kill()
                process.wait()
            if reader is not None:
                reader.join(timeout=2)
            for stream in (process.stdout, process.stderr):
                if stream is not None:
                    stream.close()
    status = report["status"]
    matched = operational_ok and status == case.expected
    row = dict(case_id=case.id, repetition=repetition, expected=case.expected, shape=case.shape,
               width=case.problem.width, variables=len(case.problem.variables),
               fingerprint=case.fingerprint, status=status, matched=matched,
               operational_ok=operational_ok, startup_ms=None if startup_ms is None else round(startup_ms, 6),
               solve_ms=None if solve_ms is None else round(solve_ms, 6),
               total_ms=None if total_ms is None else round(total_ms, 6))
    if report.get("engine") is not None:
        row["engine"] = report["engine"]
    if report.get("reason") is not None:
        row["reason"] = report["reason"]
    return row


def _write_new(path, content):
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(content)


def run_benchmark(corpus, output, *, repeat=3, timeout_ms=5000, rlimit=2000000):
    """Run repetitions serially and retain raw rows alongside aggregate distributions."""
    _integer(repeat, "repeat", 1, MAX_REPEAT)
    _integer(timeout_ms, "timeout_ms", 1, 60000)
    _integer(rlimit, "rlimit", 1, 20000000)
    corpus = Path(corpus).resolve()
    output = Path(output).resolve()
    if output.exists() or output.is_symlink():
        raise InvalidProblem(f"refusing to overwrite existing output: {output.name}")
    if not output.parent.is_dir():
        raise InvalidProblem(f"output parent directory does not exist: {output.parent}")
    cases = load_benchmark_corpus(corpus, timeout_ms=timeout_ms, rlimit=rlimit)
    rows = []
    for case in cases:
        for repetition in range(1, repeat + 1):
            rows.append(_measure_case(case, repetition))
    by_case: dict[str, list[dict]] = {case.id: [] for case in cases}
    for row in rows:
        by_case[row["case_id"]].append(row)
    summaries = []
    for case in cases:
        case_rows = by_case[case.id]
        item = dict(id=case.id, expected=case.expected, shape=case.shape,
                    width=case.problem.width, variables=len(case.problem.variables),
                    variable_names=list(case.problem.variables), fingerprint=case.fingerprint,
                    budgets=dict(timeout_ms=case.timeout_ms, rlimit=case.rlimit),
                    outcomes={status: sum(row["status"] == status for row in case_rows) for status in sorted(EXPECTED)},
                    matched_runs=sum(row["matched"] for row in case_rows),
                    operational_failures=sum(not row["operational_ok"] for row in case_rows))
        for metric in ("startup_ms", "solve_ms", "total_ms"):
            item[metric] = distribution(row[metric] for row in case_rows if row[metric] is not None)
        summaries.append(item)
    matched_runs = sum(row["matched"] for row in rows)
    operational_failures = sum(not row["operational_ok"] for row in rows)
    metadata = dict(schema_version=SCHEMA_VERSION,
                    corpus=dict(file=corpus.name, sha256=hashlib.sha256(corpus.read_bytes()).hexdigest(),
                                cases=len(cases)),
                    hardware=hardware_identity(), solver=solver_identity(),
                    configuration=dict(repeat=repeat, timeout_ms=timeout_ms, rlimit=rlimit,
                                       scheduling="serial", worker_isolation="fresh Python process and Z3 context",
                                       startup_ms="process launch to worker ready signal, including Python and Z3 import",
                                       solve_ms="check() call only, including query construction and concrete replay",
                                       total_ms="process launch to worker exit"))
    summary = dict(schema_version=SCHEMA_VERSION, status="completed" if matched_runs == len(rows) else "mismatch",
                   repeat=repeat, total_runs=len(rows), matched_runs=matched_runs,
                   operational_failures=operational_failures,
                   outcomes={status: sum(row["status"] == status for row in rows) for status in sorted(EXPECTED)},
                   corpus=metadata["corpus"], corpus_sha256=metadata["corpus"]["sha256"],
                   hardware=metadata["hardware"], solver=metadata["solver"],
                   hardware_sha256=metadata["hardware"]["sha256"],
                   solver_sha256=metadata["solver"]["sha256"], cases=summaries)
    serialized = json.dumps(summary, indent=2, ensure_ascii=True) + "\n"
    raw = "".join(json.dumps(row, sort_keys=True, ensure_ascii=True, separators=(",", ":")) + "\n" for row in rows)
    output.mkdir()
    _write_new(output / "raw.jsonl", raw)
    _write_new(output / "metadata.json", json.dumps(metadata, indent=2, ensure_ascii=True) + "\n")
    _write_new(output / "summary.json", serialized)
    return summary, serialized, 0 if matched_runs == len(rows) else 1
