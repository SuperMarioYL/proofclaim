# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.2.0] - 2026-12-24

### Fixed

- Hash inductive and structure constructor signatures in the definition closure
  and walk constructor types for axioms, so a same-name structure with different
  field types is reported as a definition mismatch instead of `declaration-verified`.
- Decide locality from project ownership and apply the enclosing-namespace
  prefix rule consistently across `init`, `audit`, `inspect` and the reference
  side, so root-scope and namespaced project definitions enter the closure.
- Emit the documented `build-failed` unauditable report and stop before probing
  when `--build` fails, instead of aborting or elaborating a stale olean.
- Refuse symlinked or non-directory probe paths and open the probe, config
  temporary file and `--out` targets without following symlinks.
- Report a truncated definition closure as `unauditable` and never issue
  `declaration-verified` or `fully-verified` when reachable definitions were
  not hashed.
- Treat an absent claims checklist as not-checked and require a checked claims
  result for `fully-verified`.
- Map unreadable or non-UTF-8 config and claims inputs to a usage-error exit
  code 2 with a concise error message.

## [0.1.0] - 2026-11-22

### Added

- `proofclaim` CLI with `doctor`, `init`, `inspect` and `audit`.
- Canonical statement comparison and a hashed local definition closure with a
  `max_local_constants` budget.
- Axiom allowlist checking, a lexical `sorry` scan, optional `--build` results
  and `claims.yaml` coverage reporting.
- `proofclaim/report@1` JSON output, Markdown review notes and terminal output
  with documented verdicts and exit codes.
- Packaging, CI, release workflow and a recorded fixture demo.

[0.2.0]: https://github.com/SuperMarioYL/proofclaim/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/SuperMarioYL/proofclaim/releases/tag/v0.1.0
