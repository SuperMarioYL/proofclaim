# `proofclaim/report@1`

The audit report is one JSON document, printed by `proofclaim audit --json`.
The normative definition is the shipped schema at
[`src/proofclaim/schema/report.schema.json`](../src/proofclaim/schema/report.schema.json);
this page explains it. CI checks the schema itself and validates the recorded
fixture report in `docs/demo-results.json` against it with `jsonschema`
(Draft 2020-12).

A report says what was compared, what the checks observed, and what they could
not see. It never says a theorem is true: Proofclaim compares statements, not
proofs.

## Top level

```json
{
  "schema": "proofclaim/report@1",
  "verdict": "definitions-differ",
  "reason": null,
  "checks": { "...": "..." },
  "limits": ["..."]
}
```

| field | type | meaning |
| --- | --- | --- |
| `schema` | string, constant | Always `proofclaim/report@1`. |
| `verdict` | enum | The strongest claim the evidence supports. |
| `reason` | null or string | `null` unless the verdict is `unauditable`, in which case it names the check or precondition that blocked a verdict. |
| `checks` | object | One entry per check; keys are always present. |
| `limits` | array of strings | What the audit could not see or did not walk. Never empty: the syntactic-only canonicalizer rule is always included. |

No other top-level fields are allowed (`additionalProperties: false`).

## Verdicts and exit codes

| verdict | exit | meaning |
| --- | --- | --- |
| `declaration-verified` | 0 | Statement identical, every closure entry matches, and the closure walk was not truncated. Axioms allowlisted, `sorry` absent. The build was not run, or at least one claims row is `missing`/`unmapped`. |
| `fully-verified` | 0 | `declaration-verified` plus `build.state: "passed"`, a completed claims check (`checks.claims.checked: true`), and no `missing` or `unmapped` claims rows. |
| `statement-differs` | 1 | The canonical statement types are not equal; both sides are printed side by side. |
| `definitions-differ` | 1 | The statements are identical, but at least one `LOCAL:` closure entry is a mismatch (missing on one side, or a different hash). |
| `unauditable` | 3 | A check is unverifiable or a precondition failed. `reason` names it. |

Exit code `2` is reserved for CLI usage errors (no project, no theorem, no
reference, an unreadable config, an unreadable or non-UTF-8 claims file). It is
not a report verdict and produces no JSON document.

A verified verdict is gated in the schema, not only in code: it requires
`axioms.state: "checked"`, `axioms.allowlisted: true`, `sorry.state: "absent"`
and an empty `sorry.hits` array, and `fully-verified` additionally requires
`checks.claims.checked: true`. A target proved by `sorry` or resting on an
unlisted axiom can never be `declaration-verified`; a truncated closure walk
cannot support either verified verdict.

## Reasons

`reason` must be `null` for every non-`unauditable` verdict, and a non-null
string for `unauditable`.

| token | meaning |
| --- | --- |
| `toolchain-mismatch` | The two `lean-toolchain` files differ, or both `lake-manifest.json` files pin different revisions of a shared package. No probe is run. |
| `build-failed` | `--build` ran and `lake build` returned nonzero. The build result is recorded, no probe is run, and every other check is `not-checked`/`unverifiable`. |
| `missing-reference-decl` | The reference project elaborated, but the requested declaration is not in its environment. Target checks are still reported; the reference side is unverifiable. |
| `axioms-violated` | The target declaration rests on an axiom outside `axiom_allowlist`. `sorryAx` is never allowlisted. Also used when the audited declaration is itself an `axiom`. Axioms reached only through an inductive/structure constructor or field type count. |
| `sorry-present` | The lexical `\bsorry\b` scan of the audited declaration's source span found a hit. |
| `sorry-not-checked` | The declaration's source is outside the target project, so the lexical scan was skipped. A skipped check cannot support a verified verdict. |
| `stale-artifact` | An olean reachable from the audited module predates its source, so the comparison would describe code this checkout has not compiled. Rebuild with `--build` or `lake build`. |
| `closure-truncated` | The definition-closure walk stopped at `max_local_constants` (or a project-declared constant reachable from the statement did not enter the closure), so reachable definitions were not hashed. No verified verdict may rest on an incomplete closure. |
| `basename-collision:LOCAL:<name>` | Two distinct constants collapse to one `LOCAL:<basename>` entry on either side. That entry is `unverifiable` and no verdict is issued. |

## `checks`

Three fields are tri-state rather than a boolean with a convenient default:
`checks.axioms.state` (`checked` / `not-checked`), `checks.sorry.state`
(`absent` / `present` / `not-checked`) and `checks.claims.checked`
(`true` / `false`). A `not-checked` state or `checked: false` is never evidence
of a clean check.

### `checks.statement`

```json
{"state": "identical", "target": "(const \"LOCAL:RiemannHypothesis\" [])", "reference": "(const \"LOCAL:RiemannHypothesis\" [])"}
```

- `state`: `identical`, `differs`, or `unverifiable`.
- `target`, `reference`: the canonical statement normal form, or `null` when
  that side was not elaborated.

The canonical form is this project's own serializer: de Bruijn indices,
explicit universe levels, binder names dropped, project-local constants renamed
`LOCAL:<basename>`. It is syntactic. There is no `whnf`, zeta or delta
reduction, so two definitionally equal statements written differently can read
as `differs`; `limits` says so.

`unverifiable` appears only when a precondition failed before either side was
elaborated (toolchain mismatch, stale artifact), in which case both sides are
usually `null`.

### `checks.definitions`

```json
{
  "state": "mismatch",
  "entries": [
    {
      "name": "LOCAL:RiemannHypothesis",
      "state": "mismatch",
      "target_sha256": "341a6f8c255790bb6499126fc6a3f0f948ccaadf3aed9bcbbc76012c9965f003",
      "reference_sha256": "3d122f057d3b452486ebb90baba33a7ec0b6f9176aeab9db32aa7a5735ceaf9c"
    }
  ]
}
```

- `state`: `match`, `mismatch`, or `unverifiable`.
- `entries`: one object per `LOCAL:<basename>` constant reachable from the
  statement type, sorted by name. Locality is project ownership: a constant
  whose defining module is one of the audited project's own source modules is
  local wherever it is declared (root scope, a namespace unrelated to the
  module name, or a submodule); imported constants are never local.
  - `name` matches `^LOCAL:.+$`.
  - `state`: `match`, `mismatch`, or `unverifiable`.
  - `target_sha256`, `reference_sha256`: lowercase hex sha256 of the canonical
    type (plus the canonical body for `def`/`opaque`, and plus the canonical
    constructor signatures for an `inductive`/`structure`), or `null` when
    that side has no single entry of that name.

A missing name on either side, or two different hashes, is `mismatch`. A
same-name structure whose constructor field types differ is a `mismatch`: the
constructor signatures are part of the hashed entry. A basename collision is
`unverifiable` and makes the whole report `unauditable`. Proof terms of
theorems are excluded from the closure: the hash covers the statement's
dependencies, not the proof.

### `checks.axioms`

```json
{"scope": "target", "state": "checked", "list": [], "allowlisted": true, "violations": []}
```

- `scope` is always `"target"`. The reference is not axiom-checked because a
  published reference may legitimately rest on `sorry`.
- `state` is tri-state:
  - `"checked"` — a probe collected the axioms over the declaration's type and
    value (including the types of reachable inductive/structure constructors);
    `allowlisted` is then a boolean.
  - `"not-checked"` — no probe ran (toolchain mismatch, stale artifact). `list`
    and `violations` are empty and `allowlisted` is `null`; an absent list is
    never reported as allowlisted.
- `list`: every axiom found, sorted.
- `violations`: names outside `axiom_allowlist`, sorted. `sorryAx` is never
  allowlisted even if a config lists it.

### `checks.sorry`

```json
{"scope": "target", "state": "absent", "hits": []}
```

- `scope` is always `"target"`.
- `state` is tri-state:
  - `"absent"` — the lexical scan ran over the declaration's source span and
    found no hit; `hits` is empty.
  - `"present"` — at least one hit; `hits` has at least one item.
  - `"not-checked"` — the scan was skipped because the declaration's source is
    outside the target project; `hits` is empty.
- `hits`: `[{"file": "Mini.lean", "line": 26}]`, relative to the project root,
  1-based lines.

This is a lexical `\bsorry\b` scan of the declaration's own span, not a
whole-module or transitive scan. Imported `sorry` is caught separately by the
axiom check as `sorryAx`.

### `checks.build`

```json
{"state": "not-run", "exit_code": null, "log_tail": null}
```

- `state`: `not-run` (no `--build`), `passed`, or `failed`.
- `exit_code`: the real `lake build` exit code, or `null`.
- `log_tail`: the last 20 lines of build output, or `null`.

`--build` runs before the probe, so the elaborated oleans are the ones the build
produced, not ones that predated the source.

### `checks.claims`

```json
{"checked": true, "covered": 2, "partial": 0, "missing": 1, "unmapped": 1, "total": 4, "coverage": "2/4"}
```

- `checked`: `false` when no probe ran or the claims file was absent. Every
  count and `coverage` is then `null`, never a clean `0/0`.
- `covered`, `partial`, `missing`, `unmapped`, `total`: row counts.
- `coverage`: `"<covered>/<total>"`, matching `^[0-9]+/[0-9]+$`.

Rows come from `claims.yaml` (`proofclaim/claims@1`), authored by the reviewer.
Classification is exact-string membership against the theorem name, each
`LOCAL:<basename>` entry, and each entry's original constant. A row with no
identifiers is `unmapped`; a row whose identifiers are all absent is `missing`.
Both stay in the labeled residual and are counted, never guessed into coverage.
A missing claims file yields `checked: false` with null counts, `limits` names
the absent file, and `fully-verified` is blocked until a checklist is present.

## Worked example

This is the shipped fixture, reproduced by `docs/demo-results.json`:

```json
{
  "schema": "proofclaim/report@1",
  "verdict": "definitions-differ",
  "reason": null,
  "checks": {
    "statement": {
      "state": "identical",
      "target": "(const \"LOCAL:RiemannHypothesis\" [])",
      "reference": "(const \"LOCAL:RiemannHypothesis\" [])"
    },
    "definitions": {
      "state": "mismatch",
      "entries": [
        {
          "name": "LOCAL:RiemannHypothesis",
          "state": "mismatch",
          "target_sha256": "341a6f8c255790bb6499126fc6a3f0f948ccaadf3aed9bcbbc76012c9965f003",
          "reference_sha256": "3d122f057d3b452486ebb90baba33a7ec0b6f9176aeab9db32aa7a5735ceaf9c"
        }
      ]
    },
    "axioms": {"scope": "target", "state": "checked", "list": [], "allowlisted": true, "violations": []},
    "sorry": {"scope": "target", "state": "absent", "hits": []},
    "build": {"state": "not-run", "exit_code": null, "log_tail": null},
    "claims": {"checked": true, "covered": 2, "partial": 0, "missing": 1, "unmapped": 1, "total": 4, "coverage": "2/4"}
  },
  "limits": [
    "canonical form is syntactic: de Bruijn indices, explicit universes and `LOCAL:<basename>` renaming only. There is no whnf, zeta or delta reduction, so definitionally equal statements written differently can read as `differs`.",
    "`sorry` is a lexical `\\bsorry\\b` scan of the audited declaration's source span, not a whole-module or transitive scan.",
    "axioms are collected on the target side only; a published reference may legitimately rest on `sorry`, so the reference is not axiom-checked.",
    "the definition closure is budgeted: constants past `max_local_constants` are reported under `limits`, not hashed.",
    "no rename or notation reconciliation: a differently named reference constant reads as a difference for human review.",
    "claims residual: 1 missing and 1 unmapped row(s) are counted and printed, never guessed into coverage.",
    "reference local prefixes: Ref (the root module plus the namespaces enclosing the reference declaration, found by a lexical source scan)."
  ]
}
```

The target's `RiemannHypothesis` is `∀ n : Nat, n + 0 = n`; the reference's is
`∀ n m : Nat, n + m = m + n`. The outer types are equal, so `statement` is
`identical`; the bodies differ, so the closure entry is a `mismatch`.

## Limits

Every report carries at least the syntactic-canonicalizer rule in `limits`;
per-run limits add a truncated closure, a basename collision, an absent claims
file, a missing reference declaration, or a configuration fallback. Consumers
should print `limits` next to the verdict rather than dropping it: the verdict
is only meaningful with the stated scope.

The schema is versioned by its `schema` constant. A shape change ships as
`proofclaim/report@2`, never as a silent edit to `@1`.
