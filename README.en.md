**English** | [简体中文](./README.md)

<div align="center">

<img src="https://readme-typing-svg.demolab.com/?font=Fira+Code&weight=600&size=18&pause=1500&color=3F5BF6&center=true&vCenter=true&width=900&lines=Confirm+that+the+Lean+theorem+is+the+announced+theorem%2C+then+read+the+proof." alt="Confirm that the Lean theorem is the announced theorem, then read the proof.">

# Proofclaim

**Confirm that the Lean theorem is the announced theorem before spending your hour on the proof.**

A command-line auditor for mathematical reviewers: it reads Lean declarations and build artifacts, compares canonical statement types and a hashed local definition closure, and labels everything it cannot decide as an explicit residual.

[![CI](https://github.com/SuperMarioYL/proofclaim/actions/workflows/ci.yml/badge.svg)](https://github.com/SuperMarioYL/proofclaim/actions/workflows/ci.yml)
[![version](https://img.shields.io/badge/version-0.2.0-3F5BF6)](https://github.com/SuperMarioYL/proofclaim/releases)
[![Python](https://img.shields.io/badge/python-3.12%2B-3F5BF6?logo=python&logoColor=white)](https://www.python.org/)
[![Lean](https://img.shields.io/badge/Lean-4.10-0891B2)](https://lean-lang.org/)
[![License](https://img.shields.io/badge/license-MIT-3F5BF6)](./LICENSE)
[![Platform](https://img.shields.io/badge/platform-macOS%20%7C%20Linux-62708F)](#installation)
![Runtime](https://img.shields.io/badge/runtime-no_network-15803D)

<picture>
  <source media="(max-width: 640px) and (prefers-color-scheme: dark)" srcset="assets/hero-mobile-dark.svg">
  <source media="(max-width: 640px)" srcset="assets/hero-mobile-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="assets/hero-dark.svg">
  <img src="assets/hero-light.svg" width="100%" alt="Proofclaim — same outer type, weaker definition body; statement identical, definitions 0/1 match, verdict definitions-differ, exit 1">
</picture>

</div>

---

A Lean file that passes CI certifies that some declaration type-checks without `sorry` and within a permitted axiom set. It does not certify that this declaration is the theorem the announcement names. Rename a definition, keep the same outer type, make the body weaker: `#check` and `#print axioms` both pass and the build stays green. Proofclaim fills that gap by turning "is this the same theorem?" into a reproducible check, so a reviewer can first establish that there is mathematics worth reading.

## <img src="assets/icons/bulb.svg" width="20" alt=""> Why Proofclaim

When a famous conjecture arrives with a Lean repository attached, a reviewer has two ways to read it: the prose, or the Lean. Neither sees the failure in which the outer type is identical and a definition has been quietly weakened. That failure never turns the build red, and it introduces no new axiom.

The audit unit is a **statement normal form plus its local definition closure**:

- **Statement**: each side's `Expr` goes through one serializer — de Bruijn indices, explicit universes, binder names dropped, project-local constants renamed `LOCAL:<basename>` — and the two strings are compared byte for byte.
- **Definition closure**: walk the local constants reachable from the theorem's type; for each `def`/`opaque`, hash the canonical type together with the canonical body, and for each `inductive`/`structure` include its constructor signatures in the hash. Proof terms are excluded. A constant counts as project-local when its defining module is one of the project's own source modules, not by a namespace-prefix guess alone.
- **Axioms and sorry**: collect axioms on the target side only (a published reference may legitimately rest on `sorry`; dependencies inside constructor and field types are walked too), then run a lexical `\bsorry\b` scan over the target declaration's source span.
- **Prose residual**: `claims.yaml` is the reviewer's own checklist, matched by exact identifier name. The paper is never read, entailment is never inferred, and rows that do not map are counted as a residual.

This is not semantic equality. The canonical form is syntactic: no `whnf`, zeta or delta reduction, so two definitionally equal statements written differently read as `differs`. Every report says so in `limits`. Proofclaim never generates, repairs or searches for proofs, and it does not modify the audited repository (`--build` is the one mode that writes `.lake/`). A symlink at `_proofclaim`, the config temp path or the `--out` target is refused rather than followed. When the definition-closure walk is truncated at `max_local_constants`, the verdict becomes `unauditable`/`closure-truncated` instead of verifying an incomplete closure.

In agent-tooling terms, this is the statement-fidelity auditor in that lineage: the same conversation as [NousResearch/hermes-agent](https://github.com/NousResearch/hermes-agent), but pointed at review rather than action. Its inputs are a prose checklist, Lean declarations and build artifacts; its output is one reproducible verdict.

## <img src="assets/icons/sitemap.svg" width="20" alt=""> Architecture

<picture>
  <source media="(max-width: 640px) and (prefers-color-scheme: dark)" srcset="assets/architecture-mobile-dark.svg">
  <source media="(max-width: 640px)" srcset="assets/architecture-mobile-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="assets/architecture-dark.svg">
  <img src="assets/architecture-light.svg" width="100%" alt="Proofclaim architecture: config, lean_project, probe, statement, claims and report modules feed a length-prefixed probe channel through lake env lean, producing proofclaim.yaml, a terminal table, report@1 JSON and a Markdown review note">
</picture>

One process, no server, no model, no network at runtime:

```text
cli.py ─► config.py (proofclaim.yaml, config@1)
       ─► lean_project.py (find lean-toolchain/lakefile, check oleans, run lake env lean)
       ─► probe.py (render the Lean probe, read PRFCLAIM|<len>|<payload> frames)
       ─► statement.py (statement normal form compare, bounded closure, sha256)
       ─► claims.py (classify checklist rows against the closure)
       ─► report.py (terminal table, Markdown, report@1 JSON)
```

The probe is written to `_proofclaim/Probe.lean` inside the audited repository so its `import` resolves, and is removed after the run unless `--keep-probe`. The only channel between Lean and Python is a marker-delimited block: `PRFCLAIM|BEGIN|1`, one length-prefixed frame per value, `PRFCLAIM|END|1`. Every payload is this project's own canonical serializer output, never Lean's pretty-printer text, so a `|` or a newline inside a body cannot desynchronize the reader.

Source entry points: [cli.py](src/proofclaim/cli.py) · [config.py](src/proofclaim/config.py) · [lean_project.py](src/proofclaim/lean_project.py) · [probe.py](src/proofclaim/probe.py) · [statement.py](src/proofclaim/statement.py) · [claims.py](src/proofclaim/claims.py) · [report.py](src/proofclaim/report.py) · [probe template](src/proofclaim/probes/probe.lean.tmpl) · [report@1 schema](src/proofclaim/schema/report.schema.json)

## <img src="assets/icons/rocket.svg" width="20" alt=""> Installation

Requirements: Python 3.12+, Lean 4 and `lake` installed through [elan](https://leanprover-community.github.io/install/project.html), and macOS or Linux. Windows is not supported currently.

```bash
git clone https://github.com/SuperMarioYL/proofclaim.git
cd proofclaim
uv venv
source .venv/bin/activate
uv pip install -e .
proofclaim --version
```

Every `proofclaim` command below assumes this virtual environment is active; in a new shell, `source .venv/bin/activate` from the repository root again.

Or run it once without creating a virtual environment:

```bash
uvx --from . proofclaim --version
```

Confirm the toolchain is visible before auditing anything:

```bash
proofclaim doctor
```

It prints `lean --version` and `lake --version`, and refuses with exit code 3 when either is missing.

## <img src="assets/icons/terminal-2.svg" width="20" alt=""> Quickstart (10 minutes)

The repository ships a pair of **synthetic fixtures** that exercises the core case end to end: identical outer type, different definition. The input is already included; nothing else to prepare.

```bash
# 1. Build the target and the reference once
cd tests/fixtures/target
lake build
cd ../reference
lake build

# 2. Discover the project and write proofclaim.yaml
cd ../target
proofclaim init

# 3. Audit the announced theorem
proofclaim audit \
  --theorem Mini.claimed \
  --reference-repo ../reference \
  --reference-decl Ref.reference
```

Expected output (exit 1; the absolute paths on the first two lines depend on your checkout):

```text
target: /path/to/proofclaim/tests/fixtures/target (module Mini, toolchain leanprover/lean4:v4.10.0)
reference: /path/to/proofclaim/tests/fixtures/reference (decl Ref.reference, module Ref, toolchain leanprover/lean4:v4.10.0)
theorem: Mini.claimed
statement: identical
  target    (const "LOCAL:RiemannHypothesis" [])
  reference (const "LOCAL:RiemannHypothesis" [])
definitions: mismatch (0/1 match)
  LOCAL:RiemannHypothesis  mismatch
    target    sha256:341a6f8c255790bb6499126fc6a3f0f948ccaadf3aed9bcbbc76012c9965f003  Mini.RiemannHypothesis
    reference sha256:3d122f057d3b452486ebb90baba33a7ec0b6f9176aeab9db32aa7a5735ceaf9c  Ref.RiemannHypothesis
axioms: allowlisted (none)
sorry: absent
build: not-run
claims: 2/4 covered (partial 0, missing 1, unmapped 1)
verdict: definitions-differ (exit 1)
limits: 7 item(s); see --out or --json
```

The target's `RiemannHypothesis` is `∀ n : Nat, n + 0 = n`; the reference's is `∀ n m : Nat, n + m = m + n`. The outer types are identical, so `statement: identical`; the bodies differ, so the closure hashes do not match. Swap in `Mini.control` and `Ref.control` — the identical pair — and the verdict is `declaration-verified`, exit 0.

Auditing your own repository:

```bash
cd /path/to/announced-repo
proofclaim doctor
proofclaim init --scan                 # list candidate theorems with file and line
# fill reference.repo / reference.decl in proofclaim.yaml, or pass the flags below
lake exe cache get                     # only when mathlib is a dependency
lake build                             # one real build, so the probe reads this run's oleans
proofclaim audit --reference-repo ../formal-conjectures --reference-decl Some.decl
```

One theorem per run. Batch audits belong in a CI loop.

## <img src="assets/icons/checklist.svg" width="20" alt=""> Usage

| Command | What it does |
| --- | --- |
| `proofclaim doctor` | Print `lean`/`lake` versions; exit 3 when missing. |
| `proofclaim init [--theorem NAME] [--scan] [--force]` | Discover the Lean project and write `proofclaim.yaml` (`proofclaim/config@1`). `--scan` lists candidates; `--theorem` also records the namespaces enclosing that theorem. |
| `proofclaim inspect --theorem NAME [--keep-probe]` | Target side only: canonical type, definition closure, axioms and `sorry` status. |
| `proofclaim audit [--theorem NAME] [--reference-repo DIR] [--reference-decl NAME] [--json] [--out FILE] [--build]` | Compare against an independent reference declaration; terminal table, JSON or Markdown. |
| `proofclaim --version` | Print the installed version. |

Command-line flags win over the values in `proofclaim.yaml`. `audit` also works without a config file: it falls back to exactly the defaults `init` would write, and says so in `limits`.

Exit codes:

| Code | Meaning |
| --- | --- |
| `0` | `declaration-verified` or `fully-verified`. |
| `1` | `statement-differs` or `definitions-differ`. |
| `2` | Usage error: no project, no theorem, no reference, unreadable config or claims file (including non-UTF-8 input). |
| `3` | `unauditable`: a check is unverifiable or a precondition failed; `reason` names it. |

`audit --json` prints one `proofclaim/report@1` document; `--out report.md` writes a review note with the checks, the closure table and side-by-side definition bodies. Every field, verdict and reason token is documented in [docs/report-schema.md](docs/report-schema.md).

<picture>
  <source media="(max-width: 640px) and (prefers-color-scheme: dark)" srcset="assets/integrations-mobile-dark.svg">
  <source media="(max-width: 640px)" srcset="assets/integrations-mobile-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="assets/integrations-dark.svg">
  <img src="assets/integrations-light.svg" width="100%" alt="Proofclaim capabilities and integration: inputs are a Lean 4 project, proofclaim.yaml, claims.yaml and an independent reference repository; outputs are report@1 JSON, a Markdown review note and exit codes 0–3; the boundary strip states the syntax-level design with no LLM, no network, no proof search and no repository mutation">
</picture>

## <img src="assets/icons/device-desktop.svg" width="20" alt=""> Demo

The GIF below was recorded from [assets/demo.tape](assets/demo.tape) with [vhs](https://github.com/charmbracelet/vhs) and shows a real run of the four commands below; the commands and output match the v0.2.0 record from 2026-12-25 on macOS with Lean 4.10.0, absolute paths depend on the recording checkout, and the full record, including the `report@1` JSON, is in [docs/demo-results.json](docs/demo-results.json).

![Build the fixtures, run proofclaim init, then audit prints statement identical and definitions mismatch, verdict definitions-differ, exit 1](assets/demo.gif)

Reproduce:

```bash
git clone https://github.com/SuperMarioYL/proofclaim.git
cd proofclaim
uv venv
source .venv/bin/activate
uv pip install -e .
cd tests/fixtures/target && lake build
cd ../reference && lake build
cd ../target && proofclaim init
proofclaim audit --theorem Mini.claimed --reference-repo ../reference --reference-decl Ref.reference
```

## <img src="assets/icons/shield-check.svg" width="20" alt=""> What it checks, and what it does not

<picture>
  <source media="(max-width: 640px) and (prefers-color-scheme: dark)" srcset="assets/process-mobile-dark.svg">
  <source media="(max-width: 640px)" srcset="assets/process-mobile-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="assets/process-dark.svg">
  <img src="assets/process-light.svg" width="100%" alt="Proofclaim audit process: doctor, init, build, inspect, audit and verdict; target-side checks cover the statement, definition closure, axioms, sorry and claims, while the reference contributes only statement and closure and is never built">
</picture>

| Check | Sees | Does not see |
| --- | --- | --- |
| `statement` | Whether the canonical outer statement type is byte-for-byte equal | Definitionally equal statements written differently (the comparison is syntactic); a cross-toolchain comparison is reported `unverifiable`. |
| `definitions` | The type/body hash of every `LOCAL:` constant reachable from the statement type; `inductive`/`structure` entries also hash their constructor signatures; project-local status comes from the defining module's ownership | Constants past `max_local_constants` (default 200) are reported under `limits` and make the verdict `unauditable`/`closure-truncated`; proof terms are excluded. |
| `axioms` | The target declaration's axiom dependencies (including those reached through constructor/field types) and names outside the allowlist; `sorryAx` is never allowlisted | Reference-side axioms (a published reference may legitimately rest on `sorry`). |
| `sorry` | Lexical `\bsorry\b` hits inside the target declaration's source span | `sorry` elsewhere in the module or through imports (imported `sorry` shows up as `sorryAx` in the axiom check). |
| `build` | The real `lake build` exit code and log tail under `--build`; a failed build immediately yields an `unauditable`/`build-failed` report without running the probe | No build at all without `--build`. |
| `claims` | Whether each reviewer identifier appears exactly in the theorem name or the closure; an absent checklist is reported `not-checked` | Whether the prose is actually formalized; `missing`/`unmapped` are a labeled residual, not an inference. |

So `declaration-verified` means: **the declaration matches the reference, the closure walk was not truncated, and both the axiom and `sorry` checks completed and passed**. It does not mean the mathematical proposition is true, and it does not mean the proof is correct. `fully-verified` additionally requires a green build, a checked checklist and no `missing`/`unmapped` claim rows.

## <img src="assets/icons/settings.svg" width="20" alt=""> Configuration

`proofclaim.yaml` (`proofclaim/config@1`), written by `proofclaim init`, is the only editable state:

```yaml
schema: "proofclaim/config@1"
toolchain: "leanprover/lean4:v4.10.0"   # copied from lean-toolchain
module: "Mini"
theorem: null                            # --theorem overrides; null with no flag is a usage error
local_prefixes: ["Mini"]                 # prefixes for constants without an owning module; project-owned constants are always LOCAL:
max_local_constants: 200                 # closure budget
axiom_allowlist: ["propext", "Classical.choice", "Quot.sound"]
claims: "claims.yaml"                    # relative to this file
reference:
  repo: null                             # --reference-repo overrides
  decl: null                             # --reference-decl overrides
```

`claims.yaml` (`proofclaim/claims@1`) is maintained by the reviewer; Proofclaim neither generates nor rewrites it:

```yaml
schema: proofclaim/claims@1
rows:
  - id: announced-theorem
    claim: "The repository declares Mini.claimed as the announced theorem."
    identifiers: [Mini.claimed]
  - id: hypothesis-definition
    claim: "The hypothesis uses the repository's own RiemannHypothesis definition."
    identifiers: [Mini.RiemannHypothesis]
  - id: analytic-continuation
    claim: "The formalization covers analytic continuation."
    identifiers: [RiemannZeta]
  - id: informal-remark
    claim: "The announcement says the argument follows the 1859 memoir."
    identifiers: []
```

The last row has no identifiers, so it is `unmapped`; `RiemannZeta` in the third row is not in the closure, so that row is `missing`. Both stay in the residual and are never guessed into coverage.

## <img src="assets/icons/book.svg" width="20" alt=""> Report format

`audit --json` prints a document that can go straight into CI:

```json
{
  "schema": "proofclaim/report@1",
  "verdict": "definitions-differ",
  "reason": null,
  "checks": {
    "statement": {"state": "identical", "target": "(const \"LOCAL:RiemannHypothesis\" [])", "reference": "(const \"LOCAL:RiemannHypothesis\" [])"},
    "definitions": {"state": "mismatch", "entries": [
      {"name": "LOCAL:RiemannHypothesis", "state": "mismatch", "target_sha256": "341a6f8c…", "reference_sha256": "3d122f05…"}
    ]},
    "axioms": {"scope": "target", "state": "checked", "list": [], "allowlisted": true, "violations": []},
    "sorry": {"scope": "target", "state": "absent", "hits": []},
    "build": {"state": "not-run", "exit_code": null, "log_tail": null},
    "claims": {"checked": true, "covered": 2, "partial": 0, "missing": 1, "unmapped": 1, "total": 4, "coverage": "2/4"}
  },
  "limits": ["..."]
}
```

`axioms.state`, `sorry.state` and `claims.checked` are deliberately tri-state: when no probe ran they are `not-checked`/`false` with `null` counts, so "not checked" can never be read as "clean". The full field list, every verdict/reason token and the JSON Schema constraints are in [docs/report-schema.md](docs/report-schema.md).

## <img src="assets/icons/map-2.svg" width="20" alt=""> Roadmap

v0.2.0 ships everything described above: `doctor`, `init`, `inspect`, `audit`, `config@1`, `claims@1`, `report@1`, schema validation, terminal/Markdown/JSON output, and tests for the exit-code mapping. This release also adds `inductive`/`structure` constructor-signature hashing, project-ownership `LOCAL:` naming, enclosing-namespace prefixes for `init --theorem`, the `build-failed` report for a failed build, symlink write refusal, verified-verdict gates for closure truncation and an absent checklist, and exit code 2 for unreadable config or claims inputs.

Not implemented, and not currently promised:

- Rename and notation reconciliation; a differently named reference constant is currently a difference for human review.
- Auditing several theorems in one invocation; use a CI loop.
- Comparing across different Lean toolchains or mathlib revisions; those are reported `unverifiable`.
- Windows support, prebuilt binaries, a Docker image.
- Any path where an LLM reads the paper, judges entailment or summarizes prose; `claims.yaml` stays a reviewer-authored checklist.

## License

Proofclaim is released under the MIT license, free and open source. Beyond the CLI there is no hosted service, account or billing.

<p align="center"><sub><a href="./LICENSE">MIT</a> © 2026 SuperMarioYL</sub></p>
