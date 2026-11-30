# Changelog

## 0.2.2 — 2026-11-30

- Add `bitequiv run` corpus execution with per-case subprocess/Z3 isolation, budget overrides, deterministic JSON summaries, JUnit XML and replayable evidence directories; one case failure does not stop later cases.
- Add `bitequiv verify-proof` to validate canonical UNSAT evidence and independently re-solve it in a fresh Z3 context, with explicit tampering and missing-solver outcomes. Keep `replay` solver-free.
- Add package `--version` and bounded `-` stdin input for check/export/replay/proof commands.
- Add real subprocess CLI coverage for mixed equivalent/counterexample/timeout corpora, JUnit outcomes, malformed-case isolation, evidence replay, proof tampering, missing solvers, stdin limits and version output.

## Unreleased

- Add bounded `bitequiv run --jobs N` scheduling (default 1, range 1–64) while preserving fresh-process case isolation, per-case budgets, severity, deterministic sorted summaries/JUnit and exclusive no-clobber output writes.
- Add a reproducible 15-case SAT/UNSAT/unknown benchmark corpus spanning widths 1–64, 0–8 variables and multiple expression shapes, plus a generator drift check and `bitequiv benchmark` runner with separate startup/solve/total timings, repeated-run distributions, hardware/solver/corpus hashes and retained raw JSONL samples.
- Extend CI with documentation validation, benchmark corpus verification, benchmark smoke artifacts and `v*` tag triggers; package the corpus in source distributions. No version bump.

## 0.2.1 — 2026-11-28

- Add replayable finite-domain UNSAT evidence with solver identity, canonical problem hash, positional declarations and exact assertions for fresh-context re-solving.
- Keep `different` and `unknown` reports free of proof claims and derive report footer version from package metadata.
- Align public governance, bilingual quickstarts, issue templates, documentation validation, and immutable CI Action pins.
- Current source version. Publication status and supported environments are documented in [README.md](README.md).

## 0.2.0

- Current source version. Publication status and supported environments are documented in [README.md](README.md).
