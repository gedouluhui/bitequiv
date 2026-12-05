# BitEquiv design

A focused local workflow for checking two fixed-width integer expressions and understanding a concrete counterexample. This is a Z3-backed tool, not a new solver, C interpreter, LLVM validator, or proof certificate checker.

## Contract

Python 3.11+, Z3 4.12–4.x. No cloud service, model download, API key, or GPU. Each problem is a strict JSON object with `width` (integer 1–64), `variables` (up to 8 distinct ASCII identifiers), `left`, `right` (expressions), optional `ranges` mapping names to inclusive unsigned `[min,max]`, and optional `title` (plain text, at most 120 characters). Unknown keys, duplicate JSON keys, undeclared names, booleans masquerading as integers, empty intervals, and out-of-range bounds/literals are invalid.

Only integer literals, variables, parentheses, unary `-`, `~`, `+`, and binary `+ - * & | ^ << >>` are accepted. Python syntax and precedence are used, NOT Python integer semantics. Every operand and intermediate is the same width; arithmetic wraps modulo 2^width. `>>` is logical; shift count is itself a same-width value, and a count at least width yields zero. Constants must fit the width; negative values can be expressed using unary minus. No division, comparison, calls, indexing, attributes, strings, floating point, imports, or arbitrary code execution.

Limit input JSON to 64 KiB, each expression to 2048 characters, AST to 256 nodes and 32 levels. User variable values must fit declared ranges. A valid empty variables list is a constant expression domain with one assignment. Cartesian nonempty ranges establish that the domain is nonempty without another solver call.

## Outcomes

- `equivalent`: Z3 proved the inequality unsatisfiable over the declared domain. Not a proof about the generating program, C undefined behavior, performance, timing, or side channels. The solver and translation remain trusted.
- `different`: Z3 found an assignment; an independent Python bitvector interpreter evaluates both expressions, checks range membership and agrees with BOTH solver outputs. Include per-node intermediate values and differing bits. Failure of replay becomes `unknown`, never a counterexample claim.
- `unknown`: resource limit, timeout, solver failure, missing solver, or a replay disagreement. No equivalence claim.
- `invalid`: rejected input or options. CLI exit codes 0 / 1 / 2 / 3 respectively for equivalent / different / unknown / invalid; operational output failures also exit 3.

Default solver timeout 5000 ms (maximum 60000) and resource limit 2000000 (maximum 20000000). These constrain Z3 checking, not a hard whole-process memory or wall-clock sandbox. No concurrency guarantee for the Python API; independent CLI processes are the recommended parallelism boundary.

## Architecture

`language.py` strictly parses and validates; `evaluate.py` evaluates concrete values with Python integers; `solver.py` separately lowers the AST into Z3 bitvectors, checks inequality, and replays models; `report.py` builds fully escaped static HTML; `cli.py` handles bounded JSON reads and explicit file outputs. No filesystem/network access from expression evaluation. Canonical input SHA-256 and solver version accompany every valid report. JSON reports contain expressions and concrete witness values: treat them as source code if inputs are sensitive.

HTML is self-contained with CSS, no JavaScript, fonts, external assets, or telemetry. Native details/summary provides expandable traces. JSON/HTML output creation refuses to overwrite existing files; it must not overwrite the problem file. Static example report comes from a real CLI run, not a hand-written verdict.

## Examples and tests

1. Shift distribution `(x+y)<<1` vs `(x<<1)+(y<<1)` is equivalent under wrapping.
2. Unsafely shifted mean `(x+y)>>1` vs `(x&y)+((x^y)>>1)` differs on overflow; restricted to x,y ≤127 at width 8 it agrees.
3. `(x<<1)>>1` loses the high bit; logical right shift of a high bit never sign-extends.
4. Saturation is not wrapping: no saturating arithmetic claim.

Test every binary/unary operator, fixed and variable shifts, width boundaries, deterministic parser limits, executable-looking rejected input, canonical fingerprints, range preconditions, constant-only problems, independent exhaustive small domains, witness traces, mocked solver-unknown and replay disagreement, and real CLI round trips. Exhaustive comparison must use the independent concrete evaluator rather than prefilled expected results. Add targeted source mutations in isolated copies, never mutate a shared worktree.

## Relationship to other tools

Z3 supplies the reasoning engine. BitEquiv adds a bounded input format, explicit unsigned semantics, independent witness replay and shareable offline reports. It does not replace SMT-LIB/Z3 for general logic or Alive2 for LLVM transformations. This limited convenience/teaching value is a positioning hypothesis, not evidence of adoption or originality.

Primary semantics: https://smt-lib.org/theories-FixedSizeBitVectors.shtml and https://microsoft.github.io/z3guide/docs/theories/Bitvectors/ . The fixed-size theory defines word-level arithmetic and unsigned shifts separately from host-language semantics.

## 0.2 evidence workflow

The next revision keeps the existing arithmetic language and check exit codes. It adds independent consumption paths, not an enlarged programming language.

### Standard query export

`bitequiv export case.json --smt2 query.smt2` writes an exclusive-create SMT-LIB 2 file, sets QF_BV, declares fresh internal names `v0`, `v1`, etc., asserts each unsigned input bound and the inequality between two expressions, and ends with `(check-sat)`. `unsat` means equivalent; `sat` means a counterexample exists; `unknown` means no conclusion. The Python API `export_smt2(problem) -> str` returns the same bytes-as-UTF-8 text. It does not import Z3: a separate AST-to-SMT lowering is tested against both engines. User titles and raw expressions never enter executable SMT commands or comments. The canonical problem fingerprint is embedded for identity, not authentication. Only generated queries are exported: this tool never executes arbitrary user-supplied SMT files or starts external solvers.

### Report replay

`bitequiv replay report.json` reads a bounded JSON report (maximum 1 MiB), independently evaluates the stored assignment against the stored problem, and compares the complete witness: both values, every evaluation step, binaries, differing bit positions and replay marker, using type-strict comparisons. It also checks schema version, canonical problem identity, semantics identifier, domain size and proof-certificate flag. Duplicate keys and unknown top-level fields are rejected. The historical engine name/version/budgets are metadata only, not authenticated by replay.

Result JSON uses `verification_status`, separate from a check's `status`: `verified_counterexample` (exit 0), `mismatch` (exit 1), `unverifiable` (exit 2), `invalid` (exit 3). Every successful replay states that it proves only this concrete inequality for the included problem, not author identity, historical solver execution, equivalence of all inputs, or provenance. An equivalent/unknown/invalid check report is never upgraded to verified by replay. Equivalent requires fresh solving of an exported problem, not an assertion in a JSON file.

No report is executed or directly converted into HTML. The replay output only contains freshly computed facts and bounded diagnostics. Existing schema_version=1 counterexample reports remain replayable.

### Development cross-checks

cvc5 is a development extra only; normal installation remains dependent on Z3 alone. Test the emitted SMT-LIB with both Z3's parser and cvc5's parser, independent of the in-process `to_z3` path. Use known arithmetic identities/anti-identities at varied widths, singleton ranges that make expected results calculable, exhaustive small cases, and every unary/binary operator including wide logical shifts. Fresh-engine runs receive budgets; test subprocesses receive wall-clock limits. Missing cvc5 must fail the explicit cross-check command/CI job, not silently pass. Agreement is additional evidence, not an independently checked proof certificate, because the common parser and specification remain shared assumptions.

### Release safety

New version is 0.2.0. Existing 0.1.0 release assets stay untouched. Package verification discovers version from pyproject.toml and accepts an explicit dist directory; the new artifacts were built under `artifacts/v0.2.0/dist` and published as v0.2.0.

Current source 0.2.1 retains those commands and adds self-describing finite-domain UNSAT proof evidence. Concrete `replay` deliberately does not solve universal claims.

## Flagship CLI workflow

`bitequiv run corpus/ --evidence-dir new-evidence --json summary.json --junit junit.xml` discovers immediate JSON files in lexical order. A file may contain a problem, a list, or `id`/`problem`/budget wrappers; `corpus.json` may contain a `cases` list. `batch.py` validates each case, then invokes a fresh Python subprocess per valid case. Each worker creates a fresh Z3 context and receives effective per-case timeout/resource budgets; an outer subprocess deadline bounds worker stalls. Parsing, solver and worker failures become explicit case outcomes rather than aborting later cases. This is process isolation, not a hardened multi-tenant sandbox.

Evidence directories are exclusive-create and outside the corpus. Each valid case stores its canonical problem, portable SMT-LIB inequality and complete check report. Invalid cases store an explanatory report only. Deterministic summaries omit timestamps, durations and absolute paths; source bytes are identified by SHA-256. JUnit maps equivalent to pass, different/invalid to failure and unknown to error. The command returns the maximum case severity (0/1/2/3), while corpus-level output/configuration errors return 3.

`bitequiv verify-proof report.json` accepts only equivalent schema-1 reports. `verify.py` checks the complete schema, canonical fingerprint, semantics/domain, proof identity/scope and exact expected declarations/assertions. It then parses only the serialized evidence into a fresh Z3 context and requires UNSAT under explicit verification budgets. Identity/query changes or SAT return mismatch; missing Z3, timeout or unknown return no conclusion; malformed reports are invalid. This validates the included query's mathematics, not authorship, historical execution, engine metadata or a generating program. `replay` remains solver-free and concrete-only.

Single-report commands accept `-` as stdin, reading at most the command limit plus one byte (64 KiB problems, 1 MiB reports). `--version` prints the package version without parsing a command or importing a solver at runtime.

## v3 flagship: bounded corpora and reproducible benchmarks

`bitequiv run --jobs N` accepts 1–64 and defaults to 1. `batch.py` uses a bounded thread pool only to launch existing per-case subprocess workers; it never runs two cases in one Python/Z3 context. `ThreadPoolExecutor.map` preserves discovery order, and the parent process alone creates evidence directories and summary/JUnit files with exclusive writes. Thus scheduling cannot reorder outcomes, weaken per-case budgets, change maximum severity or introduce artifact races. Unexpected worker-adapter exceptions become case-local `unknown` results.

`benchmarks/corpus.json` is a strict version-1 manifest generated byte-for-byte by `scripts/generate_benchmark_corpus.py`. Its fixed SAT/UNSAT/unknown labels cover multiple widths, variable counts and expression shapes. `bitequiv benchmark` validates the complete manifest before writing, runs repetitions serially in fresh processes, and refuses existing output directories. A ready/result subprocess protocol separates process-and-import startup from the `check()` solve interval. Raw JSONL rows are never aggregated away; summary distributions retain sorted samples plus count/min/median/mean/p90/max. Metadata hashes the corpus bytes, normalized hardware identity, Z3 Python bindings and native `libz3` artifacts. These hashes identify the measured environment; they do not make timings portable or authenticate an author.
