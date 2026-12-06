"""CLI boundaries: bounded reads, command-specific outcomes, no file overwrites."""
import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

from . import __version__
from .batch import run_corpus
from .benchmark import benchmark_worker, run_benchmark
from .evidence import MAX_REPORT_BYTES, parse_report, replay_report
from .language import MAX_INPUT_BYTES, InvalidProblem, parse_json
from .report import render_html
from .smtlib import export_smt2
from .solver import check
from .verify import verify_proof

EXIT_CODES = {"equivalent": 0, "different": 1, "unknown": 2, "invalid": 3}
REPLAY_CODES = {"verified_counterexample": 0, "mismatch": 1, "unverifiable": 2, "unknown": 2, "invalid": 3}
PROOF_CODES = {"verified_unsat": 0, "mismatch": 1, "unverifiable": 2, "unknown": 2, "invalid": 3}


class _HelpExit(Exception):
    pass


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise InvalidProblem(message)

    def _print_message(self, message, file=None):
        if message:
            stream = file if file is not None else sys.stdout
            stream.write(message)
            stream.flush()

    def exit(self, status=0, message=None):
        if status:
            raise InvalidProblem(message or "argument parsing failed")
        raise _HelpExit()


def _save_outputs(items, input_path=None):
    # Multiple files are not a transaction; a later I/O failure can leave earlier outputs.
    resolved = [path.resolve() for path, _ in items]
    source = input_path.resolve() if input_path is not None and str(input_path) != "-" else None
    if len(set(resolved)) != len(resolved) or source in resolved:
        raise InvalidProblem("output paths must be distinct and must not name the input")
    for path, _ in items:
        if path.exists() or path.is_symlink():
            raise InvalidProblem(f"refusing to overwrite existing output: {path.name}")
        if not path.parent.is_dir():
            raise InvalidProblem(f"output parent directory does not exist: {path.parent.name}")
    for path, content in items:
        with path.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(content)


def _read_input(path, limit):
    if str(path) == "-":
        if hasattr(sys.stdin, "buffer"):
            content = sys.stdin.buffer.read(limit + 1)
        else:
            content = sys.stdin.read(limit + 1).encode("utf-8")
    else:
        if not path.is_file():
            raise InvalidProblem("input must be an existing regular JSON file")
        with path.open("rb") as stream:
            content = stream.read(limit + 1)
    if len(content) > limit:
        raise InvalidProblem(f"input exceeds {limit} bytes")
    return content.decode("utf-8")


def _silence_failed_stream(stream):
    # Prevent interpreter shutdown from re-flushing a failed descriptor and changing rc.
    try:
        with open(os.devnull, "w") as sink:
            os.dup2(sink.fileno(), stream.fileno())
    except (OSError, AttributeError, ValueError):
        pass


def _diagnostic(message):
    try:
        print("bitequiv: " + message, file=sys.stderr)
        sys.stderr.flush()
    except OSError:
        _silence_failed_stream(sys.stderr)


def _parser():
    parser = Parser(prog="bitequiv", description="Check, batch, export and replay fixed-width unsigned expression evidence.")
    parser.add_argument("--version", action="version", version=f"bitequiv {__version__}")
    commands = parser.add_subparsers(dest="command", required=True, parser_class=Parser)
    command = commands.add_parser("check", help="solve one JSON problem (use - for stdin)")
    command.add_argument("input", type=Path)
    command.add_argument("--json", type=Path, metavar="FILE", help="save JSON to a NEW file")
    command.add_argument("--html", type=Path, metavar="FILE", help="save an offline report to a NEW file")
    command.add_argument("--timeout-ms", type=int, default=5000)
    command.add_argument("--rlimit", type=int, default=2000000)
    run = commands.add_parser("run", help="solve a JSON corpus directory, isolating every case")
    run.add_argument("corpus", type=Path)
    run.add_argument("--evidence-dir", type=Path, required=True, metavar="NEW_DIR")
    run.add_argument("--json", type=Path, metavar="FILE", help="save deterministic summary to a NEW file")
    run.add_argument("--junit", type=Path, metavar="FILE", help="save JUnit XML to a NEW file")
    run.add_argument("--timeout-ms", type=int, default=5000)
    run.add_argument("--rlimit", type=int, default=2000000)
    run.add_argument("--jobs", type=int, default=1, metavar="N",
                     help="run at most N isolated case workers concurrently (1–64, default: 1)")
    benchmark = commands.add_parser("benchmark", help="run the reproducible SAT/UNSAT/unknown timing corpus")
    benchmark.add_argument("corpus", type=Path, metavar="CORPUS")
    benchmark.add_argument("--output", type=Path, required=True, metavar="NEW_DIR",
                           help="write raw samples, metadata and distributions to a NEW directory")
    benchmark.add_argument("--repeat", type=int, default=3, metavar="N",
                           help="repetitions per case (1–100, default: 3)")
    benchmark.add_argument("--timeout-ms", type=int, default=5000)
    benchmark.add_argument("--rlimit", type=int, default=2000000)
    export = commands.add_parser("export", help="export a standard SMT-LIB query, without solving")
    export.add_argument("input", type=Path, help="JSON problem path, or - for stdin")
    export.add_argument("--smt2", type=Path, required=True, metavar="FILE", help="write query to a NEW file")
    replay = commands.add_parser("replay", help="recompute a saved concrete counterexample, without a solver")
    replay.add_argument("input", type=Path, help="JSON report path, or - for stdin")
    proof = commands.add_parser("verify-proof", help="independently re-solve saved UNSAT evidence with Z3")
    proof.add_argument("input", type=Path, help="JSON report path, or - for stdin")
    proof.add_argument("--timeout-ms", type=int, default=5000)
    proof.add_argument("--rlimit", type=int, default=2000000)
    return parser


def _worker_parser():
    # Kept outside public subparsers so implementation details do not leak into help.
    parser = Parser(prog="bitequiv", add_help=False)
    parser.add_argument("input", type=Path, nargs="?", default=Path("-"))
    parser.add_argument("--timeout-ms", type=int, default=5000)
    parser.add_argument("--rlimit", type=int, default=2000000)
    return parser


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    raw_args = list(sys.argv[1:] if argv is None else argv)
    result_key = "verification_status" if raw_args and raw_args[0] in ("replay", "verify-proof") else "status"
    try:
        if raw_args[:1] == ["_solve-case"]:
            args = _worker_parser().parse_args(raw_args[1:])
            args.command = "_solve-case"
        elif raw_args[:1] == ["_benchmark-case"]:
            args = _worker_parser().parse_args(raw_args[1:])
            args.command = "_benchmark-case"
        else:
            args = _parser().parse_args(raw_args)
        result_key = "verification_status" if args.command in ("replay", "verify-proof") else "status"
        if args.command == "_benchmark-case":
            benchmark_worker(timeout_ms=args.timeout_ms, rlimit=args.rlimit)
            return 0
        if args.command == "benchmark":
            report, serialized, exit_code = run_benchmark(args.corpus, args.output,
                                                           repeat=args.repeat, timeout_ms=args.timeout_ms,
                                                           rlimit=args.rlimit)
        elif args.command == "run":
            report, serialized, exit_code = run_corpus(args.corpus, args.evidence_dir,
                                                       timeout_ms=args.timeout_ms, rlimit=args.rlimit,
                                                       summary_path=args.json, junit_path=args.junit,
                                                       jobs=args.jobs)
        else:
            limit = MAX_REPORT_BYTES if args.command in ("replay", "verify-proof") else MAX_INPUT_BYTES
            text = _read_input(args.input, limit)
            outputs = []
            if args.command == "replay":
                report = replay_report(parse_report(text))
                exit_code = REPLAY_CODES[report["verification_status"]]
            elif args.command == "verify-proof":
                report = verify_proof(parse_report(text), timeout_ms=args.timeout_ms, rlimit=args.rlimit)
                exit_code = PROOF_CODES[report["verification_status"]]
            elif args.command == "export":
                problem = parse_json(text)
                query = export_smt2(problem)
                outputs.append((args.smt2, query))
                report = dict(status="exported", fingerprint=problem.fingerprint,
                              query_sha256=hashlib.sha256(query.encode("utf-8")).hexdigest(),
                              scope="Export succeeded, not a verdict. Solve this query: unsat=equivalent, sat=different, unknown=no conclusion.")
                exit_code = 0
            else:
                report = check(parse_json(text), timeout_ms=args.timeout_ms, rlimit=args.rlimit)
                exit_code = EXIT_CODES[report["status"]]
                if args.command == "check":
                    if args.json:
                        outputs.append((args.json, json.dumps(report, indent=2, ensure_ascii=True) + "\n"))
                    if args.html:
                        outputs.append((args.html, render_html(report)))
            _save_outputs(outputs, args.input)
            serialized = json.dumps(report, indent=2, ensure_ascii=True) + "\n"
    except _HelpExit:
        return 0
    except (InvalidProblem, OSError, UnicodeError) as exc:
        report = {result_key: "invalid", "reason": str(exc)}
        exit_code = 3
        serialized = json.dumps(report, indent=2, ensure_ascii=True) + "\n"
        _diagnostic(str(exc))
    try:
        sys.stdout.write(serialized)
        sys.stdout.flush()
    except OSError as exc:
        _silence_failed_stream(sys.stdout)
        _diagnostic("stdout output failed: " + str(exc))
        return 3
    return exit_code
