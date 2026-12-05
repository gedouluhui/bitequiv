#!/usr/bin/env python3
"""Generate or verify the fixed BitEquiv benchmark corpus byte-for-byte."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT = ROOT / "benchmarks" / "corpus.json"


def problem(width, variables, left, right, *, ranges=None, title=None):
    data = dict(width=width, variables=variables, left=left, right=right)
    if ranges is not None:
        data["ranges"] = ranges
    if title is not None:
        data["title"] = title
    return data


def case(case_id, expected, shape, data, *, timeout_ms=None, rlimit=None):
    entry = dict(id=case_id, expected=expected, shape=shape, problem=data)
    if timeout_ms is not None:
        entry["timeout_ms"] = timeout_ms
    if rlimit is not None:
        entry["rlimit"] = rlimit
    return entry


def build_corpus():
    return dict(schema_version=1, cases=[
        case("w01-constant-unsat", "equivalent", "constant",
             problem(1, [], "0", "0")),
        case("w01-constant-sat", "different", "constant",
             problem(1, [], "0", "1")),
        case("w04-add-identity-unsat", "equivalent", "identity",
             problem(4, ["x"], "x+0", "x")),
        case("w04-wrap-sat", "different", "wrap",
             problem(4, ["x"], "x+1", "x")),
        case("w08-bounded-mean-unsat", "equivalent", "average",
             problem(8, ["x", "y"], "(x+y)>>1", "(x&y)+((x^y)>>1)",
                     ranges={"x": [0, 127], "y": [0, 127]})),
        case("w08-overflow-mean-sat", "different", "average",
             problem(8, ["x", "y"], "(x+y)>>1", "(x&y)+((x^y)>>1)")),
        case("w08-overshift-unsat", "equivalent", "shift",
             problem(8, ["x"], "x<<8", "0")),
        case("w16-shift-distribute-unsat", "equivalent", "shift",
             problem(16, ["x", "y", "z"], "((x+y)<<1)+(z-z)", "(x<<1)+(y<<1)")),
        case("w16-lost-high-bit-sat", "different", "shift",
             problem(16, ["x", "y", "z"], "(x<<1)>>1", "x")),
        case("w32-multiply-add-commute-unsat", "equivalent", "multiplication",
             problem(32, ["a", "b", "c", "d"], "(a*b)+(c*d)", "(c*d)+(a*b)")),
        case("w32-bitwise-mix-sat", "different", "bitwise",
             problem(32, ["a", "b", "c", "d"], "(a&b)|(c&d)", "(a&b)&(c&d)")),
        case("w64-eight-var-add-commute-unsat", "equivalent", "arithmetic",
             problem(64, list("abcdefgh"), "a+b+c+d+e+f+g+h", "h+g+f+e+d+c+b+a")),
        case("w64-eight-var-sum-sat", "different", "arithmetic",
             problem(64, list("abcdefgh"), "a+b+c+d+e+f+g+h", "a+b+c+d+e+f+g")),
        case("w32-resource-unknown", "unknown", "resource-limit",
             problem(32, ["a", "b"], "a*b", "a+b"), timeout_ms=1000, rlimit=1),
        case("w64-eight-var-timeout-unknown", "unknown", "timeout",
             problem(64, list("abcdefgh"), "a*b*c*d*e*f*g*h", "a+b+c+d+e+f+g+h"),
             timeout_ms=1, rlimit=2000000),
    ])


def canonical_bytes():
    return (json.dumps(build_corpus(), indent=2, ensure_ascii=True) + "\n").encode("utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="verify the published corpus without writing")
    parser.add_argument("--output", type=Path, default=DEFAULT)
    args = parser.parse_args()
    content = canonical_bytes()
    digest = hashlib.sha256(content).hexdigest()
    if args.check:
        if not args.output.is_file() or args.output.read_bytes() != content:
            print("corpus: DRIFT (run without --check to regenerate)", file=__import__("sys").stderr)
            return 1
        print(f"corpus: OK ({len(build_corpus()['cases'])} cases, sha256 {digest})")
        return 0
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(content)
    print(f"corpus: wrote {args.output} ({len(build_corpus()['cases'])} cases, sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
