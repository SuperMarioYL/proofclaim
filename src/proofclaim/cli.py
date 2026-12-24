"""Proofclaim's command line: `init` discovers a Lean project, `inspect`
elaborates one declaration through the project's own toolchain, and `audit`
compares that declaration with an independent reference statement.

Nothing here proves anything. `audit` establishes whether the declaration is
the announced theorem: the canonical statement type, one hash per definition it
depends on, axioms and `sorry` on the target side, an optional real build, and
the reviewer's prose checklist as a labeled residual.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import replace
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as package_version
from pathlib import Path
from typing import NoReturn

import typer
from rich.console import Console
from rich.table import Table
from rich.text import Text

from . import claims as claims_module
from . import config as config_module
from . import lean_project, probe, report, statement

app = typer.Typer(
    add_completion=False,
    help="Audit whether a Lean proof states the theorem it claims.",
)


def _version_callback(value: bool) -> bool:
    if not value:
        return False
    try:
        current = package_version("proofclaim")
    except PackageNotFoundError:
        current = "unknown"
    typer.echo(f"proofclaim {current}")
    raise typer.Exit()


@app.callback()
def main(
    version: bool = typer.Option(
        False,
        "--version",
        callback=_version_callback,
        is_eager=True,
        help="Show the installed version and exit.",
    ),
) -> None:
    """Audit whether a Lean proof states the theorem it claims."""

# Every report states what the checks cannot see. These lines are always
# present; per-run limits (a truncated closure, a collision, an absent claims
# file) are appended by `audit`.
_BASELINE_LIMITS = (
    "canonical form is syntactic: de Bruijn indices, explicit universes and "
    "`LOCAL:<basename>` renaming only. There is no whnf, zeta or delta "
    "reduction, so definitionally equal statements written differently can "
    "read as `differs`.",
    "`sorry` is a lexical `\\bsorry\\b` scan of the audited declaration's "
    "source span, not a whole-module or transitive scan.",
    "axioms are collected on the target side only; a published reference may "
    "legitimately rest on `sorry`, so the reference is not axiom-checked.",
    "the definition closure is budgeted: constants past `max_local_constants` "
    "are reported under `limits`, not hashed.",
    "no rename or notation reconciliation: a differently named reference "
    "constant reads as a difference for human review.",
)


def _fail(message: str, code: int) -> NoReturn:
    Console(stderr=True).print(Text(f"error: {message}", style="red"), soft_wrap=True)
    raise typer.Exit(code)


def _field(console: Console, label: str, value: str = "") -> None:
    text = Text()
    text.append(f"{label}:", style="bold")
    if value:
        text.append(" ")
        text.append(value)
    console.print(text, soft_wrap=True)


@app.command()
def doctor() -> None:
    """Print the Lean toolchain versions and refuse when they are missing."""
    paths: dict[str, str] = {}
    missing: list[str] = []
    for name in ("lean", "lake"):
        path = shutil.which(name)
        if path is None:
            missing.append(name)
        else:
            paths[name] = path
    if missing:
        names = " and ".join(f"`{name}`" for name in missing)
        _fail(
            f"{names} not on PATH; install Lean 4 with elan "
            "(https://leanprover-community.github.io/install/project.html) "
            "and retry",
            3,
        )

    console = Console()
    for name in ("lean", "lake"):
        try:
            result = subprocess.run(
                [paths[name], "--version"], capture_output=True, check=False, timeout=30
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            _fail(f"cannot run `{name} --version`: {exc}", 3)
        text = (result.stdout + result.stderr).decode("utf-8", "replace").strip()
        if result.returncode != 0:
            _fail(f"`{name} --version` failed (exit {result.returncode}): {text}", 3)
        _field(console, name, text or "unknown")


@app.command()
def init(
    theorem: str | None = typer.Option(
        None,
        "--theorem",
        help="Fully qualified theorem to audit by default.",
        show_default=False,
    ),
    scan: bool = typer.Option(
        False,
        "--scan",
        help="List candidate theorem declarations with file and line.",
    ),
    force: bool = typer.Option(
        False,
        "--force",
        help="Overwrite an existing proofclaim.yaml.",
    ),
) -> None:
    """Discover the Lean project and write proofclaim.yaml."""
    try:
        project = lean_project.discover(Path.cwd())
    except lean_project.ProjectDiscoveryError as exc:
        _fail(str(exc), 2)

    config_path = project.root / config_module.CONFIG_FILENAME
    if config_path.exists() and not force:
        _fail(f"{config_path} already exists; pass --force to overwrite", 2)

    prefixes = (
        lean_project.local_prefixes_for(project, theorem)
        if theorem
        else [project.module]
    )
    config = config_module.Config(
        toolchain=project.toolchain,
        module=project.module,
        theorem=theorem,
        local_prefixes=prefixes,
        max_local_constants=config_module.DEFAULT_MAX_LOCAL_CONSTANTS,
        axiom_allowlist=list(config_module.DEFAULT_AXIOM_ALLOWLIST),
        claims=config_module.DEFAULT_CLAIMS_FILE,
        reference=config_module.Reference(),
    )
    try:
        config_module.write_config(config_path, config)
    except config_module.ConfigError as exc:
        _fail(str(exc), 2)

    console = Console()
    console.print(
        Text.assemble(
            ("wrote ", "green"),
            (os.path.relpath(config_path, Path.cwd()), "bold"),
        ),
        soft_wrap=True,
    )
    _field(console, "module", project.module)
    _field(console, "toolchain", project.toolchain)
    _field(console, "theorem", theorem or "unset (pass --theorem to inspect/audit)")

    if scan:
        candidates = lean_project.scan_declarations(
            lean_project.module_sources(project)
        )
        console.print()
        if not candidates:
            console.print(
                Text("no theorem or lemma declarations found", style="yellow"),
                soft_wrap=True,
            )
            return
        table = Table(box=None, pad_edge=False, header_style="bold")
        table.add_column("theorem")
        table.add_column("file")
        table.add_column("line", justify="right")
        for candidate in candidates:
            table.add_row(
                candidate.name,
                str(candidate.path.relative_to(project.root)),
                str(candidate.line),
            )
        console.print(
            Text(f"{len(candidates)} candidate theorem(s):", style="bold"),
            soft_wrap=True,
        )
        console.print(table)


@app.command()
def inspect(
    theorem: str | None = typer.Option(
        None,
        "--theorem",
        help="Fully qualified theorem name; overrides proofclaim.yaml.",
        show_default=False,
    ),
    keep_probe: bool = typer.Option(
        False,
        "--keep-probe",
        help="Leave _proofclaim/Probe.lean in the repository.",
    ),
) -> None:
    """Print one theorem's canonical type, closure, axioms and sorry status."""
    try:
        project = lean_project.discover(Path.cwd())
    except lean_project.ProjectDiscoveryError as exc:
        _fail(str(exc), 2)

    config_path = project.root / config_module.CONFIG_FILENAME
    try:
        config = config_module.load_config(config_path)
    except config_module.ConfigError as exc:
        hint = "" if config_path.exists() else "\nrun `proofclaim init` first"
        _fail(f"{exc}{hint}", 2)

    target = theorem or config.theorem
    if not target:
        _fail(
            "no theorem selected; pass --theorem or set `theorem:` in proofclaim.yaml",
            2,
        )

    prefixes = lean_project.merge_local_prefixes(
        project, target, config.local_prefixes
    )
    try:
        source = probe.render_probe(
            module=config.module,
            theorem=target,
            local_prefixes=prefixes,
            max_local_constants=config.max_local_constants,
        )
        result = lean_project.run_probe(
            project, source, keep_probe=keep_probe, imported_module=config.module
        )
        failure = lean_project.diagnose_failure(project, result)
        if failure is not None:
            raise failure
        probe_result = probe.parse_probe_output(result.stdout)
    except (lean_project.LeanProjectError, probe.ProbeError) as exc:
        _fail(str(exc), 3)

    console = Console()
    _field(console, "project", str(project.root))
    _field(console, "toolchain", project.toolchain)
    _field(console, "module", config.module)
    _field(console, "theorem", target)
    _field(console, "type", probe_result.type_nf)

    console.print(Text("closure:", style="bold"), soft_wrap=True)
    if probe_result.closure:
        for entry in probe_result.closure:
            line = Text("  ")
            line.append(entry.name)
            line.append("  ")
            line.append(entry.kind, style="dim")
            line.append("  ")
            line.append(f"sha256:{entry.sha256}")
            line.append(f"  <- {entry.original}", style="dim")
            console.print(line, soft_wrap=True)
    else:
        console.print(Text("  (none)", style="dim"), soft_wrap=True)

    if probe_result.axioms:
        console.print(Text("axioms:", style="bold"), soft_wrap=True)
        for name in probe_result.axioms:
            console.print(Text(f"  axiom: {name}"), soft_wrap=True)
    else:
        _field(console, "axioms", "none")

    hits = lean_project.sorry_hits(
        project,
        probe_result.decl_module,
        probe_result.start_line,
        probe_result.end_line,
    )
    if hits is None:
        _field(console, "sorry", "unknown (declaration source is outside this project)")
    elif hits:
        locations = ", ".join(f"{path}:{line}" for path, line in hits)
        _field(console, "sorry", f"present ({locations})")
    else:
        source_file = lean_project.module_file(project, probe_result.decl_module)
        span = (
            f"{source_file.relative_to(project.root)}:"
            f"{probe_result.start_line}-{probe_result.end_line}"
            if source_file is not None
            else ""
        )
        _field(console, "sorry", f"absent ({span})" if span else "absent")

    if probe_result.limits:
        shown = ", ".join(probe_result.limits[:5])
        more = len(probe_result.limits) - 5
        suffix = f" and {more} more" if more > 0 else ""
        _field(
            console,
            "limits",
            f"{len(probe_result.limits)} local constant(s) beyond "
            f"max_local_constants={config.max_local_constants}: {shown}{suffix}",
        )


@app.command()
def audit(
    theorem: str | None = typer.Option(
        None,
        "--theorem",
        help="Fully qualified theorem name; overrides proofclaim.yaml.",
        show_default=False,
    ),
    reference_repo: str | None = typer.Option(
        None,
        "--reference-repo",
        help="Directory of the independently written statement corpus.",
        show_default=False,
    ),
    reference_decl: str | None = typer.Option(
        None,
        "--reference-decl",
        help="Fully qualified reference declaration to compare against.",
        show_default=False,
    ),
    json_output: bool = typer.Option(
        False,
        "--json",
        help="Print the proofclaim/report@1 document on stdout.",
    ),
    out: Path | None = typer.Option(
        None,
        "--out",
        help="Write the Markdown review note to this path.",
        show_default=False,
    ),
    build: bool = typer.Option(
        False,
        "--build",
        help="Run `lake build` in the audited repository (writes .lake/).",
    ),
) -> None:
    """Compare one declaration with an independent reference statement.

    Exit 0 only when the verdict is verified: identical statement, every closure
    entry matching, allowlisted axioms and a completed `sorry` scan with no hit
    in the audited declaration. Exit 1 when the statement or a definition
    differs, 2 for usage errors, 3 when a check is unverifiable or a
    precondition failed (an unlisted axiom, a `sorry`, a skipped `sorry` scan, a
    stale olean, a failed build); the report's `reason` names it.
    """
    project = _discover_or_fail(Path.cwd())

    config_path = project.root / config_module.CONFIG_FILENAME
    config_note: str | None = None
    if config_path.exists():
        config = _load_config_or_fail(project)
    else:
        # `audit` is usable from a fresh checkout with every input on the
        # command line; the fallback is exactly what `init` would have written.
        config = config_module.Config(
            toolchain=project.toolchain,
            module=project.module,
            theorem=None,
            local_prefixes=[project.module],
            max_local_constants=config_module.DEFAULT_MAX_LOCAL_CONSTANTS,
            axiom_allowlist=list(config_module.DEFAULT_AXIOM_ALLOWLIST),
            claims=config_module.DEFAULT_CLAIMS_FILE,
            reference=config_module.Reference(),
        )
        config_note = (
            f"no {config_module.CONFIG_FILENAME} was found; audit used the "
            f"defaults `init` would write (module `{project.module}`, "
            f"max_local_constants {config.max_local_constants}, "
            f"claims `{config.claims}`)"
        )

    target = theorem or config.theorem
    if not target:
        _fail(
            "no theorem selected; pass --theorem or set `theorem:` in proofclaim.yaml",
            2,
        )
    prefixes = lean_project.merge_local_prefixes(
        project, target, config.local_prefixes
    )
    config = replace(config, local_prefixes=prefixes)
    if config_note is not None:
        config_note += f", local_prefixes {prefixes}"
    repo = reference_repo or config.reference.repo
    if not repo:
        _fail(
            "no reference repository selected; pass --reference-repo or set "
            "`reference.repo` in proofclaim.yaml",
            2,
        )
    reference_name = reference_decl or config.reference.decl
    if not reference_name:
        _fail(
            "no reference declaration selected; pass --reference-decl or set "
            "`reference.decl` in proofclaim.yaml",
            2,
        )

    try:
        reference_project = lean_project.discover(Path(repo))
    except lean_project.ProjectDiscoveryError as exc:
        _fail(f"reference repository: {exc}", 2)
    if reference_project.root == project.root:
        _fail(
            "the reference repository is the audited repository; "
            "pass an independent checkout",
            2,
        )

    context = report.Context(
        target_root=project.root,
        target_module=config.module,
        target_toolchain=project.toolchain,
        theorem=target,
        reference_root=reference_project.root,
        reference_module=reference_project.module,
        reference_toolchain=reference_project.toolchain,
        reference_decl=reference_name,
    )
    limits = list(_BASELINE_LIMITS)
    if config_note is not None:
        limits.append(config_note)

    build_check = report.BuildCheck()

    def emit(document: report.AuditReport) -> NoReturn:
        _emit(document, json_output=json_output, out=out)
        raise typer.Exit(document.code)

    def unverifiable(
        reason: str, message: str, *, statement_note: str | None = None
    ) -> NoReturn:
        limits.append(message)
        if statement_note:
            limits.append(statement_note)
        _note(message)
        emit(
            report.AuditReport(
                context=context,
                verdict=report.UNAUDITABLE,
                reason=reason,
                statement=statement.StatementCheck(statement.UNVERIFIABLE, None, None),
                definitions=statement.DefinitionsCheck(statement.UNVERIFIABLE, ()),
                axioms=report.AxiomsCheck(state="not-checked"),
                sorry=report.SorryCheck(state="not-checked"),
                build=build_check,
                claims=claims_module.ClaimsCheck(checked=False),
                limits=tuple(limits),
            )
        )

    # Preconditions first, so a mismatched environment is one clean sentence
    # instead of a wall of incompatible-olean diagnostics.
    target_toolchain = (project.root / "lean-toolchain").read_bytes()
    reference_toolchain = (reference_project.root / "lean-toolchain").read_bytes()
    if target_toolchain != reference_toolchain:
        unverifiable(
            report.TOOLCHAIN_MISMATCH,
            f"target pins {project.toolchain!r} but the reference pins "
            f"{reference_project.toolchain!r}; statement comparison across Lean "
            f"toolchains is reported unverifiable, never guessed",
            statement_note=(
                "no probe was run, so statement, definitions, axioms, sorry and "
                "claims are unverifiable in this report."
            ),
        )

    dependency = lean_project.dependency_mismatch(project, reference_project)
    if dependency is not None:
        name, target_rev, reference_rev = dependency
        unverifiable(
            report.TOOLCHAIN_MISMATCH,
            f"target and reference pin different revisions of {name} "
            f"({target_rev} vs {reference_rev}); a comparison across different "
            f"dependency revisions is reported unverifiable",
            statement_note=(
                "`toolchain-mismatch` is the report's reason for a "
                "toolchain-level precondition; this message names the "
                "differing dependency."
            ),
        )

    # `--build` is the sanctioned mutation, so it runs before the probe: the
    # elaboration below then reads the oleans this build produced, never the
    # ones that predated the source.
    if build:
        try:
            exit_code, log_tail = lean_project.run_build(project)
        except lean_project.LeanProjectError as exc:
            _fail(str(exc), 3)
        state = "passed" if exit_code == 0 else "failed"
        build_check = report.BuildCheck(
            state=state, exit_code=exit_code, log_tail=log_tail
        )
        if state == "failed":
            # A failed build cannot produce the oleans the probe would read (and
            # an old olean still present must never be elaborated for code this
            # build did not compile). Emit the documented report now and stop.
            unverifiable(
                report.BUILD_FAILED,
                f"`lake build` failed (exit {exit_code}); no probe was run, so "
                f"statement, definitions, axioms, sorry and claims are not "
                f"checked and the verdict is `unauditable`/`build-failed`.",
                statement_note=(
                    "fix the build and rerun; the report records the build "
                    "result only."
                ),
            )

    # On the plain path the probe would load whatever olean Lake left behind.
    # A source newer than its olean invalidates the comparison, so it is
    # unauditable rather than silently reported against old code. The target is
    # exempt under `--build`: Lake's content trace just decided what to rebuild,
    # so its oleans are the ones this run produced even when a source mtime is
    # skewed ahead of the clock. The reference is never built here, so it is
    # still checked.
    for side, side_project, side_module in (
        ("target", project, config.module),
        ("reference", reference_project, reference_project.module),
    ):
        if build and side == "target":
            continue
        stale = lean_project.stale_artifact(side_project, side_module)
        if stale is None:
            continue
        olean, source = stale
        unverifiable(
            report.STALE_ARTIFACT,
            f"the {side} olean {olean} predates {source}; the comparison "
            f"would describe code this checkout has not compiled, so the "
            f"verdict is `unauditable`/`stale-artifact`. Rebuild with "
            f"`--build` (or `lake build`) and retry.",
            statement_note=(
                "no probe was run against the stale artifact, so statement, "
                "definitions, axioms, sorry and claims are unverifiable in "
                "this report."
            ),
        )

    try:
        target_result = _elaborate(
            project,
            module=config.module,
            theorem=target,
            prefixes=config.local_prefixes,
            budget=config.max_local_constants,
            require_olean=not build,
        )
    except lean_project.DeclarationNotFoundError as exc:
        _fail(f"{exc} (target repository: {project.root})", 3)
    except (lean_project.LeanProjectError, probe.ProbeError) as exc:
        _fail(str(exc), 3)

    allowed = tuple(name for name in config.axiom_allowlist if name != "sorryAx")
    # The probe collects the axioms reachable from the declaration's type and
    # value. A declaration that is itself an `axiom` has no proof to walk: its
    # own name is the unproven assertion, so it must be counted (and, unless it
    # is allowlisted, named as a violation) rather than passing as verified.
    asserted = set(target_result.axioms)
    if target_result.decl_kind == "axiom":
        asserted.add(target)
    violations = tuple(sorted(asserted - set(allowed)))
    axioms_check = report.AxiomsCheck(
        state="checked",
        list=tuple(sorted(asserted)),
        allowlisted=not violations,
        violations=violations,
    )
    if "sorryAx" in config.axiom_allowlist:
        limits.append(
            "`sorryAx` was listed in `axiom_allowlist` but is never allowlisted; "
            "it remains a violation."
        )

    hits = lean_project.sorry_hits(
        project,
        target_result.decl_module,
        target_result.start_line,
        target_result.end_line,
    )
    if hits is None:
        sorry_check = report.SorryCheck(state="not-checked")
        limits.append(
            "the audited declaration's source is outside the target project; "
            "the lexical `sorry` scan was skipped."
        )
    elif hits:
        sorry_check = report.SorryCheck(state="present", hits=tuple(hits))
    else:
        sorry_check = report.SorryCheck(state="absent")

    try:
        claims_check, claims_notes = _claims_check(
            project, config, target, target_result
        )
    except claims_module.ClaimsError as exc:
        _fail(str(exc), 2)
    limits.extend(claims_notes)

    reference_prefixes = lean_project.merge_local_prefixes(
        reference_project, reference_name
    )
    limits.append(
        "reference local prefixes: "
        + ", ".join(reference_prefixes)
        + " (the root module plus the namespaces enclosing the reference "
        "declaration, found by a lexical source scan)."
    )
    try:
        reference_result = _elaborate(
            reference_project,
            module=reference_project.module,
            theorem=reference_name,
            prefixes=reference_prefixes,
            budget=config.max_local_constants,
        )
    except lean_project.DeclarationNotFoundError:
        limits.append(
            f"the reference declaration {reference_name!r} is not declared in "
            f"{reference_project.root}."
        )
        limits.append(
            "no reference closure was available; target closure entries are "
            "listed as unverifiable rather than compared."
        )
        _note(f"reference declaration {reference_name!r} was not found")
        emit(
            report.AuditReport(
                context=context,
                verdict=report.UNAUDITABLE,
                reason=report.MISSING_REFERENCE_DECL,
                statement=statement.StatementCheck(
                    statement.UNVERIFIABLE, target_result.type_nf, None
                ),
                definitions=statement.unverifiable_definitions(target_result.closure),
                axioms=axioms_check,
                sorry=sorry_check,
                build=build_check,
                claims=claims_check,
                limits=tuple(limits),
            )
        )
    except (lean_project.LeanProjectError, probe.ProbeError) as exc:
        _fail(f"reference repository: {exc}", 3)

    if (
        lean_project.module_file(
            reference_project, reference_result.decl_module or ""
        )
        is None
    ):
        limits.append(
            "the reference declaration is not declared in the reference "
            "repository's own sources; only its root module and no enclosing "
            "namespace was treated as local."
        )

    statement_check = statement.compare_statements(
        target_result.type_nf, reference_result.type_nf
    )
    definitions_check = statement.compare_definitions(
        target_result.closure, reference_result.closure
    )
    limits.extend(
        _closure_limits(
            target_result, reference_result, config.max_local_constants
        )
    )

    if definitions_check.collision is not None:
        verdict = report.UNAUDITABLE
        reason = f"basename-collision:{definitions_check.collision}"
        limits.append(
            f"two distinct constants share {definitions_check.collision}, so "
            f"no closure entry under that name is called a match."
        )
    elif build_check.state == "failed":
        verdict, reason = report.UNAUDITABLE, report.BUILD_FAILED
    elif statement_check.state == statement.DIFFERS:
        verdict, reason = "statement-differs", None
    elif definitions_check.state == statement.MISMATCH:
        verdict, reason = "definitions-differ", None
    elif (
        build_check.state == "passed"
        and claims_check.checked
        and claims_check.missing == 0
        and claims_check.unmapped == 0
    ):
        verdict, reason = "fully-verified", None
    else:
        verdict, reason = "declaration-verified", None

    # A verified verdict makes a positive claim about the target declaration's
    # own soundness. A non-allowlisted axiom or a `sorry` in that declaration
    # defeats it, however green the build is; so does a `sorry` scan that never
    # ran, because a skipped check is not evidence of a clean one.
    if verdict in report.VERIFIED_VERDICTS:
        if sorry_check.state == "present":
            # `by sorry` also shows up as `sorryAx` below; the lexical hit is
            # the direct cause, so it names the reason.
            verdict, reason = report.UNAUDITABLE, report.SORRY_PRESENT
            limits.append(
                "the target declaration's source span contains `sorry`; no "
                "verified verdict may be issued, so the verdict is "
                "`unauditable`/`sorry-present`."
            )
        elif sorry_check.state != "absent":
            verdict, reason = report.UNAUDITABLE, report.SORRY_NOT_CHECKED
            limits.append(
                "the target declaration's lexical `sorry` scan did not run "
                "(its source is outside this project); a skipped check cannot "
                "support a verified verdict, so the verdict is "
                "`unauditable`/`sorry-not-checked`."
            )
        elif not axioms_check.allowlisted:
            verdict, reason = report.UNAUDITABLE, report.AXIOMS_VIOLATED
            listed = ", ".join(f"`{name}`" for name in axioms_check.violations)
            limits.append(
                f"the target declaration rests on non-allowlisted axiom(s) "
                f"{listed}; no verified verdict may be issued, so the verdict "
                f"is `unauditable`/`axioms-violated`."
            )
        elif target_result.closure_truncated or reference_result.closure_truncated:
            verdict, reason = report.UNAUDITABLE, "closure-truncated"
            limits.append(
                "the definition closure walk stopped before every reachable "
                "local constant was hashed; no verified verdict may rest on an "
                "incomplete closure, so the verdict is "
                "`unauditable`/`closure-truncated`."
            )

    emit(
        report.AuditReport(
            context=context,
            verdict=verdict,
            reason=reason,
            statement=statement_check,
            definitions=definitions_check,
            axioms=axioms_check,
            sorry=sorry_check,
            build=build_check,
            claims=claims_check,
            limits=tuple(limits),
        )
    )


def _discover_or_fail(start: Path) -> lean_project.LeanProject:
    try:
        return lean_project.discover(start)
    except lean_project.ProjectDiscoveryError as exc:
        _fail(str(exc), 2)


def _load_config_or_fail(project: lean_project.LeanProject) -> config_module.Config:
    config_path = project.root / config_module.CONFIG_FILENAME
    try:
        return config_module.load_config(config_path)
    except config_module.ConfigError as exc:
        hint = "" if config_path.exists() else "\nrun `proofclaim init` first"
        _fail(f"{exc}{hint}", 2)


def _elaborate(
    project: lean_project.LeanProject,
    *,
    module: str,
    theorem: str,
    prefixes: list[str],
    budget: int,
    require_olean: bool = True,
) -> probe.ProbeResult:
    """Render one probe, run it with the project's own Lean, and parse it."""
    source = probe.render_probe(
        module=module,
        theorem=theorem,
        local_prefixes=prefixes,
        max_local_constants=budget,
    )
    result = lean_project.run_probe(
        project,
        source,
        imported_module=module,
        require_olean=require_olean,
    )
    failure = lean_project.diagnose_failure(project, result)
    if failure is not None:
        raise failure
    return probe.parse_probe_output(result.stdout)


def _claims_check(
    project: lean_project.LeanProject,
    config: config_module.Config,
    theorem: str,
    target_result: probe.ProbeResult,
) -> tuple[claims_module.ClaimsCheck, list[str]]:
    path = Path(config.claims)
    if not path.is_absolute():
        path = project.root / path
    try:
        rows = claims_module.load_claims(path)
    except FileNotFoundError:
        # The probe ran and the checklist was absent: the claims check did not
        # run. It is reported as not checked (null counts, never a clean 0/0)
        # and the limit names the missing file; `fully-verified` requires a
        # checked claims result.
        return claims_module.ClaimsCheck(checked=False), [
            f"claims: {path} was not found; no prose rows were classified."
        ]
    check = claims_module.classify(
        rows, theorem=theorem, closure=target_result.closure
    )
    notes: list[str] = []
    if check.residual:
        notes.append(
            f"claims residual: {check.missing} missing and {check.unmapped} "
            f"unmapped row(s) are counted and printed, never guessed into "
            f"coverage."
        )
    return check, notes


def _closure_limits(
    target_result: probe.ProbeResult,
    reference_result: probe.ProbeResult,
    budget: int,
) -> list[str]:
    limits: list[str] = []
    for side, result in (("target", target_result), ("reference", reference_result)):
        if not result.limits:
            continue
        shown = ", ".join(result.limits[:8])
        more = len(result.limits) - 8
        suffix = f" and {more} more" if more > 0 else ""
        limits.append(
            f"{side} closure walk truncated at max_local_constants={budget}: "
            f"{len(result.limits)} constant(s) past the frontier were not "
            f"walked ({shown}{suffix}). The count is the truncated frontier, "
            f"not an exhaustive over-budget total."
        )
    return limits


def _emit(
    document: report.AuditReport, *, json_output: bool, out: Path | None
) -> None:
    """Write the Markdown note (if asked) and the JSON or terminal report."""
    if out is not None:
        _write_out(out, document.render_markdown())
    if json_output:
        if out is not None:
            _note(f"wrote {out}")
        typer.echo(json.dumps(document.document(), indent=2, ensure_ascii=False))
        return
    document.render_console()
    if out is not None:
        Console().print(
            Text.assemble(("wrote ", "green"), (str(out), "bold")), soft_wrap=True
        )


def _write_out(out: Path, text: str) -> None:
    """Write the Markdown note without following a symlink at the target path."""
    try:
        if out.is_symlink():
            raise OSError("it is a symbolic link")
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW
        fd = os.open(out, flags, 0o666)
    except OSError as exc:
        _fail(f"cannot write {out}: {exc}", 2)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
    except OSError as exc:
        _fail(f"cannot write {out}: {exc}", 2)


def _note(message: str) -> None:
    Console(stderr=True).print(Text(f"note: {message}", style="dim"), soft_wrap=True)
