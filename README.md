# BitEquiv

BitEquiv decides whether two fixed-width unsigned integer expressions compute the same value over declared input ranges: Z3 proves or disproves it, and every counterexample is replayed by a separate concrete interpreter.

[![CI](https://github.com/gedouluhui/bitequiv/actions/workflows/ci.yml/badge.svg)](https://github.com/gedouluhui/bitequiv/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/tag/gedouluhui/bitequiv?label=release&sort=semver)](https://github.com/gedouluhui/bitequiv/releases)
[![Python](https://img.shields.io/badge/python-3.11%2B-blue)](https://github.com/gedouluhui/bitequiv/blob/main/pyproject.toml)
[![License](https://img.shields.io/github/license/gedouluhui/bitequiv)](LICENSE)
[![OpenSSF Scorecard](https://api.securityscorecards.dev/projects/github.com/gedouluhui/bitequiv/badge)](https://securityscorecards.dev/viewer/?uri=github.com/gedouluhui/bitequiv)

![Recorded terminal session](docs/assets/demo.svg)

*Recorded output from `python -m bitequiv check` and `verify-proof`/`replay`: Z3 proves the bounded average equivalent, a fresh solver re-solves the saved UNSAT evidence, then a deliberately altered witness is rejected as `mismatch`. The raw transcript is [docs/assets/demo.txt](docs/assets/demo.txt).*

> Alpha: a focused bitvector workflow, not a C/LLVM verifier. A solver proof is not a proof about the program that produced your expressions. No independently checkable proof certificate is emitted.

## Quickstart and support

### Problem

A word-level rewrite can look algebraically right, pass every test whose inputs stay small,
and still wrap at the declared width for the inputs nobody tried. `(x + y) >> 1` and
`(x & y) + ((x ^ y) >> 1)` both look like an integer average; at 8 bits the first returns `0`
for `x = 128, y = 128` because the addition wrapped before the shift. A test with
`x = 3, y = 5` cannot see that.

BitEquiv turns the question into a bounded bitvector problem, lets Z3 answer it, replays any
counterexample with a separate concrete interpreter, and writes evidence you can re-check
without trusting the saved verdict.

### Install

```bash
git clone https://github.com/gedouluhui/bitequiv.git
cd bitequiv
python -m pip install .          # Python 3.11+, z3-solver>=4.12,<5
```

Or install the release wheel directly:

```bash
python -m pip install "https://github.com/gedouluhui/bitequiv/releases/download/v0.3.0/bitequiv-0.3.0-py3-none-any.whl"
```

The console command `bitequiv` is installed alongside the module. Source and wheel installs
need no development tools; only dependency installation may need network access.

### Success

```bash
python -m bitequiv check examples/bounded-mean.json
# exit 0: equivalent within the restricted domain
python -m bitequiv check examples/shift-distribution.json
# exit 0: wrapping addition distributes over this shift
```

Exit 0 is the only result that means equivalence. The report records the canonical input
SHA-256, the solver version, the budgets and the exact domain, together with the assertions a
fresh solver can re-solve.

### Deliberate failure

```bash
python -m bitequiv check examples/overflow-mean.json --json result.json --html result.html
# exit 1: a counterexample exists — this is not a crash
python -m bitequiv check examples/lost-high-bit.json
# exit 1: shifting left and back right loses the high bit
```

`result.html` shows the exact assignment, the differing output bits, every intermediate value,
the input domain and a reproducible JSON case. Existing output files are never overwritten;
choose new names on repeat runs. This is a mathematical example, so the solver may pick a
different valid witness.

| Exit | JSON status | Meaning |
|---|---|---|
| 0 | `equivalent` | Z3 proved the inequality unsatisfiable over the nonempty declared domain. |
| 1 | `different` | A satisfying assignment was independently replayed and both outputs matched. |
| 2 | `unknown` | Solver timeout, resource failure, missing dependency, or replay disagreement. |
| 3 | `invalid` | Rejected input or options, unreadable file, or an output I/O problem. |

### Evidence and coverage boundaries

Three solver-independent commands let a reader check the claim instead of the prose:
`bitequiv export` writes the portable QF_BV question, `bitequiv replay` recomputes a concrete
counterexample without any solver, and `bitequiv verify-proof` re-solves saved UNSAT evidence
in a fresh Z3 context. Each has its own exit table further down.

None of them establishes author identity, a signature, that a historical solver run happened,
or the accuracy of reported engine metadata. A solver proof is not a proof about the program
that produced your expressions, and no independently checkable proof certificate is emitted.
Equivalence is claimed only inside the declared nonempty finite domain; the exact supported
language subset is documented under "Precisely which language?" below.

### Support status

Version 0.3.0 is an alpha for Python 3.11+ with `z3-solver>=4.12,<5`. Assets ship as GitHub
Release artifacts and are installed by URL; there is no PyPI publication. Maintenance is
best-effort with no SLA, and no measured adoption is claimed.

### Limitations

Not a C or LLVM verifier: there is no automatic LLVM extraction, no minimal-witness guarantee,
and no constant-time or security claim. The language is one unsigned width of 1–64 bits with
explicit operators and ranges, which deliberately differs from C integer promotions,
undefined shifts and signed overflow. The package makes no network requests, and reports
contain your expressions and counterexample values — review them before sharing private code.

## Export the question. Replay the evidence.

Version 0.3.0 adds two solver-independent commands and the reproducible benchmark runner. Download the latest release or install this checkout to use these additions.

### Hand the exact question to another solver

```bash
bitequiv export examples/overflow-mean.json --smt2 question.smt2
# Optional: use a separately installed SMT-LIB solver binary
z3 question.smt2
cvc5 question.smt2
```

Export does not solve anything: **exit 0 means the file was created, not that the expressions are equivalent**. The generated QF_BV problem includes every unsigned input bound and asks whether the outputs can differ. A solver's `sat` means a counterexample exists; `unsat` means no difference within the domain; `unknown` is inconclusive. Set resource limits in the external solver according to its own documentation; the portable query deliberately contains no Z3-specific limits.

The export translation does not call Z3. Variable names are replaced by `v0`, `v1`, … in the declared variable order to avoid SMT keyword collisions. The file identifies the canonical problem by SHA-256. Only generated problems are exported; BitEquiv never imports or executes arbitrary SMT files. Neither solver binary is bundled by this command.

### Check a report without trusting its saved verdict

```bash
bitequiv check examples/overflow-mean.json --json evidence.json
# The check above intentionally exits 1.
bitequiv replay evidence.json
# exit 0: the concrete counterexample and complete trace were recomputed
bitequiv replay docs/example-report.json
# The historical 0.1 report is also supported.
```

Replay checks the problem fingerprint, declared semantics/domain, both output values, all trace steps, binary values, changed bits and replay marker with type-strict comparisons. Tampering with one of those fields fails verification. An equivalent report returns **unverifiable**, not verified: there is no concrete witness proving a universal statement. Equivalent JSON reports separately include finite-domain UNSAT replay evidence that can be re-solved in a fresh Z3 context.

### Independently re-solve finite-domain UNSAT evidence

An `equivalent` report includes `proof` with the solver name/version, canonical problem SHA-256, variable declarations and the **exact assertions** added to the original solver: both unsigned bounds for every variable and the final `left != right` query. These are the complete assertions, not a minimized UNSAT core. Verify them without trusting the saved verdict:

```bash
python -m bitequiv check examples/bounded-mean.json --json equivalence.json
# exit 0: the original check proved equivalence
bitequiv verify-proof equivalence.json
# exit 0: a fresh Z3 context re-solved the canonical query to UNSAT
```

`verify-proof` validates the report schema, problem fingerprint, declared semantics/domain, proof identity and exact canonical declarations/assertions before parsing the serialized evidence in a fresh Z3 solver. Changing a bound, dropping an assertion, replacing the problem, or changing the query fails with `mismatch`; it never upgrades saved metadata to a proof. Verification has its own `--timeout-ms` and `--rlimit` budgets (the same defaults and maxima as `check`).

| Verify exit | `verification_status` | Meaning |
|---|---|---|
| 0 | `verified_unsat` | A fresh Z3 solver returned UNSAT for evidence matching the included canonical problem. |
| 1 | `mismatch` | Evidence identity/query tampering, or a supposedly UNSAT query that is SAT or cannot be re-solved. |
| 2 | `unverifiable` / `unknown` | Not an equivalent report, missing Z3, or verification budget exhausted. |
| 3 | `invalid` | Unsupported/malformed report, invalid options, resource limit or file I/O error. |

If Z3 is missing, the result explicitly says `Z3 is unavailable` and exits 2. This is replay evidence for the declared nonempty finite domain, not an independently checkable proof certificate or a universal claim about the generating program. It does not authenticate a historical solver run or reported engine version. `bitequiv replay` remains solver-free and concrete-only; it returns `unverifiable` for equivalence reports rather than calling a solver.

| Replay exit | `verification_status` | Meaning |
|---|---|---|
| 0 | `verified_counterexample` | The included problem really differs at the included assignment, and the full trace matches. |
| 1 | `mismatch` | Input identity, semantic claims or witness evidence disagrees with recomputation. |
| 2 | `unverifiable` | The report claims equivalence, unknown or invalid; concrete replay cannot validate that claim. |
| 3 | `invalid` | Unsupported/malformed report, invalid schema, resource limit or file I/O error. |

Replay accepts schema version 1 JSON up to 1 MiB; problem files remain limited to 64 KiB. Export and replay themselves import no SMT solver. A `--no-deps` installation can use them; `check` correctly returns unknown without Z3. Normal installation still includes Z3 for checking.

**What replay does not establish:** author identity, signature, historical solver execution, accuracy of reported engine metadata, or equivalence over all inputs. A malicious author can construct a mathematically valid counterexample; replay checks its mathematics, not its origin. The parser and concrete semantics remain trusted.

## Put a check in CI

Create a problem file:

```json
{
  "title": "Addition distributes over a left shift",
  "width": 32,
  "variables": ["x", "y"],
  "left": "(x + y) << 1",
  "right": "(x << 1) + (y << 1)"
}
```

Then use `bitequiv check case.json`. Only **exit 0** means equivalence was established. Do not treat all non-crashing checks as success.

| Exit | JSON status | Meaning |
|---|---|---|
| 0 | `equivalent` | Z3 proved inequality unsatisfiable over the nonempty declared domain. |
| 1 | `different` | A satisfying assignment was independently replayed and both solver outputs matched. |
| 2 | `unknown` | Solver timeout/resource failure/missing dependency, or replay disagreement. No conclusion. |
| 3 | `invalid` | Rejected input/options, unreadable file, or an output I/O problem. |

The default solver budget is 5000 ms and 2000000 resource units. Set `--timeout-ms` and `--rlimit` explicitly when needed, up to 60000 and 20000000. These are **solver query limits**, not a process-wide time or memory sandbox. Resource units are solver-specific, not seconds.

## Batch corpora and CI reports

Run every immediate `*.json` file in a directory, in lexical filename order:

```bash
bitequiv run corpus/ --evidence-dir evidence-run --json summary.json --junit junit.xml --jobs 4
```

Each file can be a normal problem object, a list of problem objects, or a case wrapper with a stable ID and optional per-case budget overrides:

```json
{
  "id": "wrapping-identity",
  "problem": {
    "width": 8, "variables": ["x"], "left": "x+0", "right": "x"
  },
  "timeout_ms": 1000,
  "rlimit": 2000000
}
```

A file named `corpus.json` may instead contain `{"cases": [ ... ]}`. Without explicit IDs, the filename stem is used (with `-1`, `-2`, … for lists). IDs must be unique ASCII identifiers of 1–64 letters, digits, dots, underscores or hyphens. Per-case budgets override `run --timeout-ms/--rlimit`; invalid cases are recorded without preventing later cases from running.

Every case runs in a **fresh Python subprocess with a fresh Z3 context** and its own solver budgets, plus an outer worker deadline. A crash, malformed input, timeout or counterexample in one case does not stop the corpus. The evidence directory must be new and outside the corpus. Each case directory contains:

- `problem.json`: the validated canonical problem;
- `query.smt2`: the portable inequality query;
- `report.json`: the complete check result, including a replayed counterexample, UNSAT evidence, or an explicit unknown/invalid reason.

Invalid cases still receive `report.json`; they have no query because no valid problem exists. Use `bitequiv replay evidence-run/<id>/report.json` for concrete witnesses and `bitequiv verify-proof evidence-run/<id>/report.json` for equivalent results. Existing evidence and report files are never overwritten.

The deterministic JSON summary contains sorted case outcomes, source SHA-256 hashes, effective budgets, counts and relative evidence paths—no timestamps, durations or absolute paths. Repeating the same corpus with the same solver version and budgets produces the same summary bytes. JUnit XML maps equivalent to pass, counterexample/invalid to failure, and unknown to error. Batch exit status is the maximum case severity: **0** all equivalent (or empty corpus), **1** a counterexample with no worse outcome, **2** any unknown with no invalid case, **3** any invalid case or a corpus/output error.

`--jobs N` defaults to **1** and accepts **1–64**. At most `min(N, case count)` workers solve at once; every case still gets its own Python subprocess, fresh Z3 context, effective per-case budgets and outer deadline. Only solving is concurrent: outcomes are collected in lexical case order and all evidence/summary/JUnit writes remain serial and exclusive. Therefore 1 versus N jobs produces byte-identical sorted summaries and JUnit for the same corpus and solver, including mixed crash, timeout, invalid and counterexample outcomes. Crashes remain `unknown`; severity and no-clobber rules do not change.

## Reproducible SAT/UNSAT/unknown benchmarks

The published corpus contains 15 fixed cases across widths 1, 4, 8, 16, 32 and 64, 0–8 variables, and constant, identity, wrap, average, shift, multiplication, bitwise and arithmetic shapes. `different` is SAT, `equivalent` is UNSAT, and two deliberately constrained cases are `unknown`.

```bash
python scripts/generate_benchmark_corpus.py --check
python -m bitequiv benchmark benchmarks/corpus.json --repeat 5 --output artifacts/benchmark-local
```

Benchmarks run serially to avoid timing interference. Each repetition launches a fresh worker. Corpus entries may override the global `--timeout-ms`/`--rlimit` defaults. `startup_ms` measures process launch through the ready signal, including Python and Z3 import; `solve_ms` measures only `check()` (query construction, solving and concrete replay); `total_ms` measures process launch through exit. The new output directory retains every measurement in `raw.jsonl`, environment/solver/corpus identity in `metadata.json`, and per-case median, min, mean, p90, max and sorted samples in `summary.json`. Hardware, Z3 binding/native-library and corpus SHA-256 hashes make comparisons auditable; timings are not portable performance guarantees. Exit **0** means every observed status matched its expected label, **1** means a mismatch or worker failure, and **3** means invalid input/options or output I/O. Existing benchmark output directories are never overwritten.

All single-report commands accept `-` for bounded stdin (`check`, `export`, `replay`, `verify-proof`), and `bitequiv --version` prints the installed package version without requiring a command or solver. Problem stdin is limited to 64 KiB; report/proof stdin to 1 MiB.

## Python API

```python
from bitequiv import Problem, check, evaluate

p = Problem.from_dict({
    "width": 8, "variables": ["x"],
    "left": "(x << 1) >> 1", "right": "x",
    "ranges": {"x": [128, 255]}
})
report = check(p)
assert report["status"] == "different"
assignment = report["witness"]["assignment"]
assert evaluate(p, "left", assignment)["value"] != evaluate(p, "right", assignment)["value"]
```

`Problem.from_dict` and `parse_json` reject invalid inputs with `InvalidProblem`. `check` accepts a `Problem` or dictionary and returns a JSON-compatible report. The pure evaluator validates assignment ranges. Use `bitequiv run --jobs N` for isolated corpus parallelism; concurrent Python API calls have not been verified.

## Precisely which language?

- **One width, 1–64 bits**, for variables, literals, and EVERY intermediate operation.
- **Unsigned inclusive ranges**, independently declared per variable. Omitted ranges cover the full width. Empty ranges are rejected, not reported as vacuous proofs.
- Python expression syntax and precedence for `+ - * & | ^ << >>`, unary `+ - ~`, parentheses, and integer literals. **Not Python integer semantics.**
- Addition, subtraction, multiplication and unary negation wrap modulo `2**width`.
- `>>` is logical, not sign-extending. Shift counts are same-width bitvectors; counts at least the width yield zero. For example, at width 8, `x << (255 + 1)` shifts by zero.
- Literals must fit the width. Write `-1` to construct the all-ones vector, not an oversized literal. At width 8, `256` is rejected.
- ASCII expression tokens only; comments, Unicode look-alike identifiers and control whitespace are rejected before Python AST parsing. Spaces and tabs are supported.
- No calls, imports, attributes, indexing, assignments, loops, division, comparisons or arbitrary Python execution.
- Up to 8 variables, 64 KiB of UTF-8 JSON, 2048 characters per expression, 256 AST nodes, 32 levels. Duplicate JSON keys, unknown fields and booleans used as integers are rejected.

This explicitly differs from C integer promotions and undefined shifts, signed overflow, saturating quantization, floating point, and LLVM poison/undef semantics. If you need LLVM transformation validation, use [Alive2](https://github.com/AliveToolkit/alive2); for general logic, use [Z3](https://github.com/Z3Prover/z3) directly. BitEquiv is not a performance optimizer and makes no constant-time or security claim.

## Tests and contributing

```bash
python -m pip install ".[crosscheck]" build
python -m unittest discover -s tests -v
python scripts/check_docs.py
python scripts/generate_benchmark_corpus.py --check
python -m bitequiv benchmark benchmarks/corpus.json --repeat 1 --output artifacts/benchmark-smoke
python scripts/check_mutations.py
python scripts/check_cross_solver.py
python -m build
python scripts/check_package.py
```

The package check creates a temporary virtual environment, first installs the wheel without dependencies to verify solver-free export/replay and unknown-on-missing-Z3, then installs dependencies and runs supplied check/replay examples outside the source checkout. It may download dependencies. For a custom build location use `python scripts/check_package.py --dist-dir path/to/dist`.

The explicit cross-solver gate requires the optional cvc5 dependency. It compares the regular Z3 API path with the exported query parsed by Z3 and cvc5, including actual SAT model replay. The corpus contains hand-computed singleton controls and variable-range identities/counterexamples. Missing cvc5, timeouts, unknowns and disagreements fail this gate; there is no silent skip. Its worker has an outer 120-second deadline. Agreement on a finite corpus is additional evidence, not an independently checkable proof certificate or a guarantee over arbitrary input.

The suite includes hand-calculated wrap/shift cases, exhaustive operator tables at widths 1–4, small-domain solver/enumerator comparisons, actual resource-limit unknowns, witness disagreement controls, and real subprocess CLI/file round trips. Targeted mutations run in temporary copies, never the live source tree. A passing suite does not establish full program correctness or measured user adoption.

Useful contributions include a minimized wrong-result case, independently checked semantic examples, or better diagnostics. New language operators require explicit concrete and symbolic semantics plus boundary tests. Do not silently broaden the supported language. See [the design](docs/DESIGN.md) for the implementation boundaries.

## Privacy and operational limits

The package performs no network requests. Inputs are never executed as Python. Reports contain
your expressions and counterexample values, so **review them before sharing private code**.
HTML output uses no JavaScript and no external assets. The CLI does not modify inputs or
existing output files, but multiple writes are not an atomic transaction: a later I/O failure
may leave an earlier newly created file, so run only one writer per output destination.

This is not a hardened multi-tenant execution service, and no model-quality or hardware-timing
claim is made. Benchmarks and cross-platform statements must be measured, not inferred from the
implementation language.

## License and foundations

MIT. Z3 is a separately installed dependency under its own MIT license. The project is AI-assisted; review and reproducible evidence matter more than authorship marketing.

Semantics follow the [SMT-LIB fixed-size bitvector theory](https://smt-lib.org/theories-FixedSizeBitVectors.shtml) and the [Z3 bitvector guide](https://microsoft.github.io/z3guide/docs/theories/Bitvectors/).
