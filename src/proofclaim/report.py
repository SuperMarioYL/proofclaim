"""The audit report: `proofclaim/report@1` plus its terminal and Markdown forms.

One object, three renderings: `document()` is exactly the plan's JSON shape,
`render_console()` is the one-screen table, and `render_markdown()` is the
review note. The JSON schema shipped next to this module is the authority on
the document; `schema/report.schema.json` is validated in the build's checks.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path

from rich.console import Console
from rich.text import Text

from .claims import ClaimsCheck, ClaimRowResult
from .statement import DefinitionsCheck, StatementCheck

SCHEMA_ID = "proofclaim/report@1"
SCHEMA_RESOURCE = ("schema", "report.schema.json")

VERIFIED_VERDICTS = ("declaration-verified", "fully-verified")
DIFFERS_VERDICTS = ("statement-differs", "definitions-differ")
UNAUDITABLE = "unauditable"

TOOLCHAIN_MISMATCH = "toolchain-mismatch"
BUILD_FAILED = "build-failed"
MISSING_REFERENCE_DECL = "missing-reference-decl"
AXIOMS_VIOLATED = "axioms-violated"
SORRY_PRESENT = "sorry-present"
SORRY_NOT_CHECKED = "sorry-not-checked"
STALE_ARTIFACT = "stale-artifact"


def exit_code(verdict: str) -> int:
    """0 verified, 1 differs, 3 unauditable (2 is the CLI's usage error)."""
    if verdict in VERIFIED_VERDICTS:
        return 0
    if verdict in DIFFERS_VERDICTS:
        return 1
    return 3


def report_schema() -> dict[str, object]:
    """The shipped report@1 schema, for CI and for callers that validate."""
    path = resources.files("proofclaim").joinpath(*SCHEMA_RESOURCE)
    return json.loads(path.read_text(encoding="utf-8"))


@dataclass(frozen=True)
class Context:
    """What was audited, for the human renderings (never part of the JSON)."""

    target_root: Path
    target_module: str
    target_toolchain: str
    theorem: str
    reference_root: Path | None = None
    reference_module: str | None = None
    reference_toolchain: str | None = None
    reference_decl: str | None = None


@dataclass(frozen=True)
class AxiomsCheck:
    """Axioms over the target declaration's type and value, target side only.

    `state` distinguishes a completed collection from a report where no probe
    ran; `allowlisted` is null when no list was collected, so an empty default
    can never read as "allowlisted".
    """

    scope: str = "target"
    state: str = "not-checked"
    list: tuple[str, ...] = ()
    allowlisted: bool | None = None
    violations: tuple[str, ...] = ()


@dataclass(frozen=True)
class SorryCheck:
    """Lexical `\\bsorry\\b` hits inside the audited declaration's source span.

    `state` is tri-state so a skipped scan (an imported, out-of-project
    declaration, or a report built before any probe ran) cannot be read as a
    clean one: `not-checked` always carries an empty `hits` list.
    """

    scope: str = "target"
    state: str = "not-checked"
    hits: tuple[tuple[str, int], ...] = ()


@dataclass(frozen=True)
class BuildCheck:
    """`lake build` in the target repository, only with `--build`."""

    state: str = "not-run"
    exit_code: int | None = None
    log_tail: str | None = None


@dataclass(frozen=True)
class AuditReport:
    context: Context
    verdict: str
    reason: str | None
    statement: StatementCheck
    definitions: DefinitionsCheck
    axioms: AxiomsCheck = field(default_factory=AxiomsCheck)
    sorry: SorryCheck = field(default_factory=SorryCheck)
    build: BuildCheck = field(default_factory=BuildCheck)
    claims: ClaimsCheck = field(default_factory=ClaimsCheck)
    limits: tuple[str, ...] = ()

    @property
    def code(self) -> int:
        return exit_code(self.verdict)

    def document(self) -> dict[str, object]:
        """The exact report@1 document, nothing display-only."""
        return {
            "schema": SCHEMA_ID,
            "verdict": self.verdict,
            "reason": self.reason,
            "checks": {
                "statement": {
                    "state": self.statement.state,
                    "target": self.statement.target,
                    "reference": self.statement.reference,
                },
                "definitions": {
                    "state": self.definitions.state,
                    "entries": [
                        entry.to_json() for entry in self.definitions.entries
                    ],
                },
                "axioms": {
                    "scope": self.axioms.scope,
                    "state": self.axioms.state,
                    "list": list(self.axioms.list),
                    "allowlisted": self.axioms.allowlisted,
                    "violations": list(self.axioms.violations),
                },
                "sorry": {
                    "scope": self.sorry.scope,
                    "state": self.sorry.state,
                    "hits": [
                        {"file": path, "line": line}
                        for path, line in self.sorry.hits
                    ],
                },
                "build": {
                    "state": self.build.state,
                    "exit_code": self.build.exit_code,
                    "log_tail": self.build.log_tail,
                },
                "claims": self.claims.to_json(),
            },
            "limits": list(self.limits),
        }

    def render_console(self) -> None:
        console = Console()
        context = self.context
        _field(
            console,
            "target",
            f"{context.target_root} (module {context.target_module}, "
            f"toolchain {context.target_toolchain})",
        )
        if context.reference_root is not None:
            _field(
                console,
                "reference",
                f"{context.reference_root} (decl {context.reference_decl}, "
                f"module {context.reference_module}, "
                f"toolchain {context.reference_toolchain})",
            )
        _field(console, "theorem", context.theorem)
        _field(console, "statement", self.statement.state)
        if self.statement.target is not None:
            console.print(
                Text(f"  target    {self.statement.target}", style="dim"),
                soft_wrap=True,
            )
        if self.statement.reference is not None:
            console.print(
                Text(f"  reference {self.statement.reference}", style="dim"),
                soft_wrap=True,
            )

        _field(
            console,
            "definitions",
            f"{self.definitions.state} "
            f"({self.definitions.matched}/{self.definitions.total} match)",
        )
        for entry in self.definitions.entries:
            line = Text("  ")
            line.append(entry.name)
            line.append("  ")
            line.append(entry.state, style=_state_style(entry.state))
            console.print(line, soft_wrap=True)
            console.print(
                Text(
                    f"    target    {_entry_hash(entry.target_sha256)}"
                    f"  {_originals(entry.target_originals)}",
                    style="dim",
                ),
                soft_wrap=True,
            )
            console.print(
                Text(
                    f"    reference {_entry_hash(entry.reference_sha256)}"
                    f"  {_originals(entry.reference_originals)}",
                    style="dim",
                ),
                soft_wrap=True,
            )

        if self.axioms.state == "not-checked":
            _field(console, "axioms", "not checked (no probe was run)")
        elif self.axioms.violations:
            _field(console, "axioms", f"{len(self.axioms.violations)} violation(s)")
        elif self.axioms.list:
            _field(console, "axioms", "allowlisted")
        else:
            _field(console, "axioms", "allowlisted (none)")
        for name in self.axioms.list:
            style = "red" if name in self.axioms.violations else "dim"
            console.print(Text(f"  axiom: {name}", style=style), soft_wrap=True)

        if self.sorry.state == "not-checked":
            note = (
                "no probe was run"
                if self.axioms.state == "not-checked"
                else "declaration outside this project"
            )
            _field(console, "sorry", f"not checked ({note})")
        elif self.sorry.hits:
            shown = ", ".join(f"{path}:{line}" for path, line in self.sorry.hits)
            _field(console, "sorry", f"present ({shown})")
        else:
            _field(console, "sorry", "absent")

        if self.build.state == "not-run":
            _field(console, "build", "not-run")
        else:
            _field(
                console,
                "build",
                f"{self.build.state} (exit {self.build.exit_code})",
            )

        if not self.claims.checked:
            _field(console, "claims", "not checked (no probe was run)")
        else:
            _field(
                console,
                "claims",
                f"{self.claims.coverage} covered (partial {self.claims.partial}, "
                f"missing {self.claims.missing}, unmapped {self.claims.unmapped})",
            )
        if self.reason is not None:
            _field(console, "reason", self.reason)
        console.print(
            Text.assemble(
                ("verdict: ", "bold"),
                (self.verdict, "bold red" if self.code else "bold green"),
                (f" (exit {self.code})", "dim"),
            ),
            soft_wrap=True,
        )
        if self.limits:
            _field(
                console,
                "limits",
                f"{len(self.limits)} item(s); see --out or --json",
            )

    def render_markdown(self) -> str:
        context = self.context
        lines: list[str] = [
            f"# Proofclaim audit — `{context.theorem}`",
            "",
            f"**Verdict: `{self.verdict}`** (exit {self.code})",
            "",
        ]
        if self.reason is not None:
            lines.append(f"- reason: `{self.reason}`")
        lines.append(
            f"- target: `{context.target_root}` — module `{context.target_module}`, "
            f"toolchain `{context.target_toolchain}`"
        )
        if context.reference_root is not None:
            lines.append(
                f"- reference: `{context.reference_root}` — declaration "
                f"`{context.reference_decl}`, module `{context.reference_module}`, "
                f"toolchain `{context.reference_toolchain}`"
            )
        lines += ["", "## statement — `" + self.statement.state + "`", ""]
        lines += [
            "```text",
            f"target    {_or_not_elaborated(self.statement.target)}",
            f"reference {_or_not_elaborated(self.statement.reference)}",
            "```",
        ]

        definitions = self.definitions
        lines += [
            "",
            f"## definitions — `{definitions.state}` "
            f"({definitions.matched}/{definitions.total} match)",
            "",
            "| entry | state | target sha256 | reference sha256 |",
            "| --- | --- | --- | --- |",
        ]
        if definitions.entries:
            for entry in definitions.entries:
                lines.append(
                    f"| `{entry.name}` | {entry.state} | "
                    f"{_md_hash(entry.target_sha256)} | "
                    f"{_md_hash(entry.reference_sha256)} |"
                )
        else:
            lines.append("| — | — | — | — |")
        for entry in definitions.entries:
            if entry.state == "match":
                continue
            lines += ["", f"### `{entry.name}`", ""]
            lines += [
                f"target `{_originals(entry.target_originals)}`",
                "",
                "```text",
                f"type: {entry.target_type}",
                f"body: {entry.target_body if entry.target_body else '(none)'}",
                "```",
                "",
                f"reference `{_originals(entry.reference_originals)}`",
                "",
                "```text",
                f"type: {entry.reference_type}",
                f"body: {entry.reference_body if entry.reference_body else '(none)'}",
                "```",
            ]

        if self.axioms.state == "not-checked":
            lines += ["", "## axioms — not checked", ""]
            lines.append(
                "not checked: no probe was run, so the axiom list is unknown."
            )
        else:
            lines += [
                "",
                f"## axioms — {'allowlisted' if self.axioms.allowlisted else 'violations'}",
                "",
            ]
            lines.append(f"scope `{self.axioms.scope}`")
            lines.append("")
            if self.axioms.list:
                for name in self.axioms.list:
                    mark = " (violation)" if name in self.axioms.violations else ""
                    lines.append(f"- `{name}`{mark}")
            else:
                lines.append("- none")
            if self.axioms.violations:
                listed = ", ".join(f"`{name}`" for name in self.axioms.violations)
                lines += ["", f"violations: {listed}"]

        if self.sorry.state == "not-checked":
            lines += ["", "## sorry — not checked", ""]
            if self.axioms.state == "not-checked":
                lines.append(
                    "not checked: no probe was run, so the lexical `sorry` scan "
                    f"was skipped (scope `{self.sorry.scope}`)."
                )
            else:
                lines.append(
                    "not checked (declaration outside this project). The lexical "
                    f"`sorry` scan was skipped (scope `{self.sorry.scope}`)."
                )
        else:
            lines += [
                "",
                f"## sorry — {'present' if self.sorry.hits else 'absent'}",
                "",
            ]
            if self.sorry.hits:
                for path, line in self.sorry.hits:
                    lines.append(f"- `{path}:{line}`")
            else:
                lines.append(
                    f"no lexical `sorry` in the audited declaration's source "
                    f"(scope `{self.sorry.scope}`)."
                )

        lines += ["", f"## build — `{self.build.state}`", ""]
        if self.build.state == "not-run":
            lines.append("Not run; pass `--build` to record a real `lake build`.")
        else:
            lines.append(f"exit code `{self.build.exit_code}`")
            if self.build.log_tail:
                lines += ["", "```text", self.build.log_tail, "```"]

        if not self.claims.checked:
            lines += [
                "",
                "## claims — not checked",
                "",
                "not checked: no probe was run, so no claim rows were classified.",
            ]
        else:
            lines += [
                "",
                f"## claims — {self.claims.coverage} covered",
                "",
                f"{self.claims.covered} covered, {self.claims.partial} partial, "
                f"{self.claims.missing} missing, {self.claims.unmapped} unmapped "
                f"of {self.claims.total} row(s).",
            ]
        if self.claims.results:
            lines += [
                "",
                "| row | classification | claim | identifiers |",
                "| --- | --- | --- | --- |",
            ]
            for result in self.claims.results:
                lines.append(_claims_md_row(result))
            residual = self.claims.residual
            if residual:
                lines += [
                    "",
                    f"Residual: {self.claims.missing} missing and "
                    f"{self.claims.unmapped} unmapped row(s) — counted, never guessed.",
                ]

        lines += ["", "## limits", ""]
        if self.limits:
            lines += [f"- {limit}" for limit in self.limits]
        else:
            lines.append("- none recorded")
        lines.append("")
        return "\n".join(lines)


def _field(console: Console, label: str, value: str = "") -> None:
    text = Text()
    text.append(f"{label}:", style="bold")
    if value:
        text.append(" ")
        text.append(value)
    console.print(text, soft_wrap=True)


def _state_style(state: str) -> str:
    return {"match": "green", "mismatch": "red", "unverifiable": "yellow"}.get(
        state, "default"
    )


def _entry_hash(value: str | None) -> str:
    return f"sha256:{value}" if value else "sha256:(missing)"


def _originals(originals: tuple[str, ...]) -> str:
    if not originals:
        return "(none)"
    shown = ", ".join(originals)
    return f"{shown} (collision)" if len(originals) > 1 else shown


def _md_hash(value: str | None) -> str:
    return f"`{value}`" if value else "—"


def _or_not_elaborated(value: str | None) -> str:
    return value if value is not None else "(not elaborated)"


def _claims_md_row(result: ClaimRowResult) -> str:
    if result.matched:
        identifiers = ", ".join(f"`{name}`" for name in result.matched)
    elif result.unmatched:
        identifiers = ", ".join(f"`{name}`" for name in result.unmatched)
    else:
        identifiers = "(none)"
    if result.unmatched and result.matched:
        identifiers += " / unmatched: " + ", ".join(
            f"`{name}`" for name in result.unmatched
        )
    claim = result.row.claim.replace("|", "\\|")
    return f"| `{result.row.id}` | {result.state} | {claim} | {identifiers} |"
