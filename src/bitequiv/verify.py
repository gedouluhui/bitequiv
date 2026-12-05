"""Independently re-solve serialized finite-domain UNSAT replay evidence."""
from __future__ import annotations

import json

from .evidence import _same, _validate_native_json, parse_report
from .language import InvalidProblem, Problem, _integer, _text
from .proof import PROOF_SCOPE
from .solver import SEMANTICS, to_z3

_SCOPE = ("Re-solves the saved assertions in a fresh Z3 context and checks them against "
          "the included canonical problem. This is not a proof certificate or a claim "
          "about the program that generated the expressions.")
_ALLOWED = {"schema_version", "status", "problem", "fingerprint", "semantics", "engine",
            "coverage", "witness", "proof", "reason"}


def verify_proof(report, *, timeout_ms=5000, rlimit=2000000):
    """Return a typed verification result; malformed evidence is never re-solved."""
    def answer(status, reason, **facts):
        return dict(verification_status=status, reason=reason, scope=_SCOPE, **facts)

    try:
        _integer(timeout_ms, "timeout_ms", 1, 60000)
        _integer(rlimit, "rlimit", 1, 20000000)
        _validate_native_json(report)
        r = parse_report(json.dumps(report, ensure_ascii=True, allow_nan=False))
        if type(r) is not dict or r.keys() - _ALLOWED:
            raise InvalidProblem("unsupported report fields")
        if type(r.get("schema_version")) is not int or r["schema_version"] != 1:
            raise InvalidProblem("unsupported report schema version")
        status = r.get("status")
        if type(status) is not str or status not in ("equivalent", "different", "unknown", "invalid"):
            raise InvalidProblem("unrecognized check status")
        if status != "equivalent":
            return answer("unverifiable", "Only an equivalent report can contain finite-domain UNSAT evidence.")
        if r.keys() != _ALLOWED - {"reason", "witness"}:
            raise InvalidProblem("equivalent report must contain exactly the required fields")
        for name in ("engine", "coverage", "proof"):
            if type(r[name]) is not dict:
                raise InvalidProblem(f"{name} must be an object")
        if r["engine"].keys() != {"name", "version", "timeout_ms", "rlimit"}:
            raise InvalidProblem("unsupported engine fields")
        if r["coverage"].keys() != {"domain_assignments", "proof_certificate", "scope", "method"}:
            raise InvalidProblem("unsupported coverage fields")
        if r["proof"].keys() != {"solver", "version", "problem_sha256", "declarations", "assertions", "scope"}:
            raise InvalidProblem("unsupported proof fields")
        p = Problem.from_dict(r["problem"])
        _text(r["engine"]["name"], "engine name", 128)
        _text(r["engine"]["version"], "engine version", 128)
        _integer(r["engine"]["timeout_ms"], "saved timeout_ms", 1, 60000)
        _integer(r["engine"]["rlimit"], "saved rlimit", 1, 20000000)
        _text(r["coverage"]["scope"], "coverage scope", 1024)
        _text(r["coverage"]["method"], "coverage method", 1024)
        _text(r["proof"]["scope"], "proof scope", 1024)
        _text(r["proof"]["version"], "proof solver version", 128)
        for name in ("declarations", "assertions"):
            if type(r["proof"][name]) is not list or any(type(s) is not str for s in r["proof"][name]):
                raise InvalidProblem(f"proof {name} must be a list of SMT-LIB strings")
        if len(r["proof"]["declarations"]) > len(p.variables) or len(r["proof"]["assertions"]) > 2 * len(p.variables) + 1:
            raise InvalidProblem("proof declaration or assertion count exceeds the problem bounds")
        checks = [
            ("problem fingerprint", r["fingerprint"], p.fingerprint),
            ("semantics", r["semantics"], SEMANTICS),
            ("domain size", r["coverage"]["domain_assignments"], str(p.domain_size)),
            ("proof certificate claim", r["coverage"]["proof_certificate"], False),
            ("proof problem hash", r["proof"]["problem_sha256"], p.fingerprint),
            ("proof scope", r["proof"]["scope"], PROOF_SCOPE),
            ("proof solver", r["proof"]["solver"], "Z3"),
        ]
        for name, supplied, expected in checks:
            if not _same(supplied, expected):
                return answer("mismatch", f"Report {name} does not match the included problem or supported contract.")
        try:
            import z3
        except ImportError:
            return answer("unknown", "Z3 is unavailable; install the declared z3-solver dependency to verify a proof.",
                          solver_available=False)

        # Validate the exact canonical query before trusting the serialized evidence.
        ctx = z3.Context()
        symbols = {name: z3.BitVec(f"v{i}", p.width, ctx=ctx) for i, name in enumerate(p.variables)}
        expected_assertions: list = []
        for name, low, high in p.ranges:
            expected_assertions.extend((z3.UGE(symbols[name], low), z3.ULE(symbols[name], high)))
        expected_assertions.append(to_z3(p.left_ast, symbols, p.width, ctx) !=
                                   to_z3(p.right_ast, symbols, p.width, ctx))
        expected_declarations = [f"(declare-fun v{i} () (_ BitVec {p.width}))"
                                 for i in range(len(p.variables))]
        if (r["proof"]["declarations"] != expected_declarations or
                r["proof"]["assertions"] != [a.sexpr() for a in expected_assertions]):
            return answer("mismatch", "Proof declarations or assertions differ from the canonical problem query.")

        # This solver sees only the serialized evidence, in a context unrelated to check().
        query = "\n".join([*r["proof"]["declarations"],
                           *(f"(assert {assertion})" for assertion in r["proof"]["assertions"])])
        solver = z3.Solver(ctx=ctx)
        solver.add(z3.parse_smt2_string(query, ctx=ctx))
        solver.set(timeout=timeout_ms, rlimit=rlimit)
        try:
            result = solver.check()
        except z3.Z3Exception as exc:
            return answer("mismatch", "Saved proof could not be re-solved: " + str(exc))
        if result == z3.unsat:
            return answer("verified_unsat", "A fresh Z3 solver independently returned UNSAT for the canonical query.",
                          fingerprint=p.fingerprint, solver_available=True, result="unsat",
                          engine=dict(name="Z3", version=z3.get_version_string(),
                                      timeout_ms=timeout_ms, rlimit=rlimit))
        if result == z3.sat:
            return answer("mismatch", "Saved assertions are satisfiable; they do not prove equivalence.")
        return answer("unknown", solver.reason_unknown() or "Z3 returned unknown while re-solving the proof.",
                      solver_available=True)
    except (InvalidProblem, TypeError, ValueError, RecursionError, UnicodeError, OSError) as exc:
        return answer("invalid", str(exc))
