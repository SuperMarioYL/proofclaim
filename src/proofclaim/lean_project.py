"""Lean project discovery, source scanning, and `lake env lean` invocation.

This module owns every fact about the audited repository's layout: where the
toolchain and lakefile are, which module is the library root, which source files
belong to that module, and how to run a file through the project's own Lean.
It writes only inside the temporary `_proofclaim` probe directory: `lake` is
invoked only after a default-layout olean is confirmed present, so an unbuilt
checkout is reported without `lake` initializing `.lake/` or `lake-manifest.json`.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

PROBE_DIR = "_proofclaim"
PROBE_STEM = "Probe"
PROBE_FILENAME = f"{PROBE_STEM}.lean"
PROBE_TIMEOUT_SECONDS = 600
BUILD_TIMEOUT_SECONDS = 3600

MANIFEST_FILENAME = "lake-manifest.json"

# The probe reports a missing declaration on its own line with this marker, so
# callers get a typed error instead of matching Lean's free-form diagnostic.
DECL_NOT_FOUND_MARKER = "PRFCLAIM-DECL-NOT-FOUND|"

_LAKEFILE_NAMES = ("lakefile.lean", "Lakefile.lean", "lakefile.toml")

_LEAN_LIB_RE = re.compile(r"(?m)^[ \t]*lean_lib[ \t]+(?:«([^»]+)»|([A-Za-z_][\w.']*))")
_ROOTS_RE = re.compile(r"roots\s*:=\s*#\[([^\]]*)\]")
_BACKTICK_NAME_RE = re.compile(r"`([A-Za-z_][\w.']*)")

_DECL_RE = re.compile(
    r"^[ \t]*(?:@\[[^\]]*\][ \t]*)*"
    r"(?:(?:private|protected|noncomputable|partial|unsafe)[ \t]+)*"
    r"(?:theorem|lemma)[ \t]+(«[^»]*»|[^\s:{(]+)"
)
_NAMESPACE_RE = re.compile(r"^[ \t]*namespace[ \t]+([A-Za-z_«][^\s]*)")
_SECTION_RE = re.compile(r"^[ \t]*section\b")
_END_RE = re.compile(r"^[ \t]*end\b")
_SORRY_RE = re.compile(r"\bsorry\b")


class ProjectDiscoveryError(Exception):
    """No Lean project was found, or its root module is ambiguous (usage error)."""


class LeanProjectError(Exception):
    """The project exists but Lean could not elaborate the probe (unauditable)."""


class ToolchainMissingError(LeanProjectError):
    """`lake` is not on PATH."""


class DeclarationNotFoundError(LeanProjectError):
    """The probed name is not declared in the project's environment."""

    def __init__(self, name: str) -> None:
        super().__init__(f"declaration {name!r} was not found in this project")
        self.name = name


@dataclass(frozen=True)
class LeanProject:
    root: Path
    toolchain: str
    module: str
    lakefile: Path


@dataclass(frozen=True)
class TheoremCandidate:
    name: str
    path: Path
    line: int
    namespaces: tuple[str, ...] = ()


def discover(start: Path) -> LeanProject:
    """Find the nearest enclosing Lean project.

    A project is a directory with `lean-toolchain` and a lakefile. Raises
    ProjectDiscoveryError when there is none or its root module is ambiguous.
    """
    start = start.resolve()
    for candidate in (start, *start.parents):
        toolchain_file = candidate / "lean-toolchain"
        if not toolchain_file.is_file():
            continue
        lakefile = _find_lakefile(candidate)
        if lakefile is None:
            continue
        toolchain = toolchain_file.read_text(encoding="utf-8").strip()
        if not toolchain:
            raise ProjectDiscoveryError(f"{toolchain_file} is empty")
        return LeanProject(
            root=candidate,
            toolchain=toolchain,
            module=_detect_module(candidate, lakefile),
            lakefile=lakefile,
        )
    raise ProjectDiscoveryError(
        f"no Lean project found at or above {start} "
        "(expected a lean-toolchain file next to lakefile.lean or lakefile.toml)"
    )


def _find_lakefile(root: Path) -> Path | None:
    for name in _LAKEFILE_NAMES:
        candidate = root / name
        if candidate.is_file():
            return candidate
    return None


def _detect_module(root: Path, lakefile: Path) -> str:
    if lakefile.suffix == ".lean":
        text = lakefile.read_text(encoding="utf-8")
        roots_match = _ROOTS_RE.search(text)
        if roots_match:
            roots = _BACKTICK_NAME_RE.findall(roots_match.group(1))
            if len(roots) == 1:
                return roots[0]
        library = _library_name(text)
        if library is not None:
            return library

    modules = sorted(
        path.stem
        for path in root.glob("*.lean")
        if path.name not in {"lakefile.lean", "Lakefile.lean"}
    )
    if len(modules) == 1:
        return modules[0]
    if not modules:
        raise ProjectDiscoveryError(
            f"{root}: no root Lean module next to {lakefile.name}"
        )
    listed = ", ".join(modules)
    raise ProjectDiscoveryError(
        f"{root}: several root Lean modules ({listed}); "
        "declare one `lean_lib` in the lakefile or pick one in `module:`"
    )


def _library_name(lakefile_text: str) -> str | None:
    matches = list(_LEAN_LIB_RE.finditer(lakefile_text))
    if not matches:
        return None
    for match in matches:
        before = lakefile_text[max(0, match.start() - 200) : match.start()]
        if "default_target" in before:
            return match.group(1) or match.group(2)
    return matches[0].group(1) or matches[0].group(2)


def module_sources(project: LeanProject, module: str | None = None) -> list[Path]:
    """The `.lean` sources that make up one of this project's modules.

    `module` defaults to the discovered root module. For a nested module only
    that module's own source and directory are returned.
    """
    relative = (module or project.module).replace(".", "/")
    sources: list[Path] = []
    root_file = project.root / f"{relative}.lean"
    if root_file.is_file():
        sources.append(root_file)
    module_dir = project.root / relative
    if module_dir.is_dir():
        sources.extend(sorted(module_dir.rglob("*.lean")))
    return sources


def module_file(project: LeanProject, module: str) -> Path | None:
    """Map a module name to its source file inside this project, if present."""
    path = project.root / (module.replace(".", "/") + ".lean")
    return path if path.is_file() else None


_IMPORT_RE = re.compile(r"(?m)^[ \t]*import[ \t]+([A-Za-z_][\w.']*)")


def _imported_sources(project: LeanProject, source: Path) -> list[Path]:
    """Project-local sources named by one file's `import` lines."""
    try:
        text = source.read_text(encoding="utf-8")
    except OSError:
        return []
    imported: list[Path] = []
    for match in _IMPORT_RE.finditer(text):
        local = module_file(project, match.group(1))
        if local is not None:
            imported.append(local)
    return imported


def probe_loadable_sources(
    project: LeanProject, module: str | None = None
) -> list[Path]:
    """Every project-local source the probe for `module` may load.

    Starts from the root file and the module directory (`module_sources`) and
    follows each file's project-local imports transitively. Sources imported
    from outside this project have no local file and are not walked.
    """
    pending: list[Path] = []
    for name in dict.fromkeys((project.module, module or project.module)):
        pending.extend(module_sources(project, name))
    seen: dict[Path, Path] = {}
    while pending:
        source = pending.pop()
        key = source.resolve()
        if key in seen:
            continue
        seen[key] = source
        pending.extend(_imported_sources(project, source))
    return sorted(seen.values(), key=lambda path: str(path))


def _source_module(project: LeanProject, source: Path) -> str:
    return ".".join(source.relative_to(project.root).with_suffix("").parts)


_OLEAN_LAYOUTS = (("lib", "lean"), ("lib",))


def _module_olean_candidates(
    project: LeanProject, module: str | None = None
) -> list[Path]:
    """Default-layout paths for the compiled module that the probe imports.

    Lake moved its default lean-lib directory from `.lake/build/lib` to
    `.lake/build/lib/lean` in Lean v4.18.0, so both layouts are checked, the
    newer one first. `module` defaults to the discovered root module; callers
    that render a probe importing a different module pass it. Custom
    `buildDir`/`leanLibDir` settings in a lakefile are out of scope for this
    precheck.
    """
    relative = (module or project.module).replace(".", "/")
    build = project.root / ".lake" / "build"
    return [build.joinpath(*layout) / f"{relative}.olean" for layout in _OLEAN_LAYOUTS]


def stale_artifact(
    project: LeanProject, module: str | None = None
) -> tuple[Path, Path] | None:
    """The first (olean, source) pair where the loaded olean predates its source.

    The probe loads whatever olean Lake last produced for every project source
    reachable from the imported module, not only the root module: an edited
    `Gates/Sub.lean` would otherwise be audited as code no compiler saw. Each
    source is checked against its own default-layout olean; a source with no
    olean is left to the missing-olean diagnosis. The caller turns a non-None
    result into `unauditable`/`stale-artifact` for either side.
    """
    for source in probe_loadable_sources(project, module):
        module_name = _source_module(project, source)
        olean = next(
            (
                path
                for path in _module_olean_candidates(project, module_name)
                if path.is_file()
            ),
            None,
        )
        if olean is None:
            continue
        if olean.stat().st_mtime < source.stat().st_mtime:
            return olean, source
    return None


def _missing_olean_message(project: LeanProject, module: str | None = None) -> str:
    inspected = "\n".join(
        f"  {path}" for path in _module_olean_candidates(project, module)
    )
    return (
        f"cannot import module '{module or project.module}': no default-layout "
        f"olean was found.\ninspected:\n{inspected}\n"
        f"remedy: run `lake build` in {project.root} "
        "(precede it with `lake exe cache get` when mathlib is a dependency), "
        "then retry. A custom buildDir/leanLibDir is not detected by this check."
    )


def local_prefixes_for(project: LeanProject, declaration: str) -> list[str]:
    """The prefixes that make this project's constants `LOCAL:` for `declaration`.

    Rule: the project's root module, plus the cumulative namespaces that
    lexically enclose `declaration` in the project's own sources. A real
    repository often names its namespace differently from its root module
    (`module Ref` containing `namespace RefNS`), and without the namespace the
    locals would stay fully qualified and a matching statement would read as
    `differs`.

    The declaration has to be found by the source scan for the namespace part
    to apply, so an imported declaration (not in this project's sources) falls
    back to the root module alone; `audit` records that fallback under
    `limits`.
    """
    prefixes = [project.module]
    for candidate in scan_declarations(module_sources(project)):
        if candidate.name != declaration:
            continue
        cumulative: list[str] = []
        for part in candidate.namespaces:
            cumulative.append(part)
            prefixes.append(".".join(cumulative))
        break
    return list(dict.fromkeys(prefixes))


def merge_local_prefixes(
    project: LeanProject,
    declaration: str,
    configured: Sequence[str] = (),
) -> list[str]:
    """One prefix rule for init, audit, inspect and the reference side.

    Configured prefixes come first, then the root module and enclosing
    namespaces derived by `local_prefixes_for`, deduplicated in order. Project
    ownership in the probe remains authoritative for the audited project's own
    constants; these prefixes keep configured and derived paths consistent and
    cover declarations with no owning module.
    """
    return list(
        dict.fromkeys([*configured, *local_prefixes_for(project, declaration)])
    )


def scan_declarations(sources: Sequence[Path]) -> list[TheoremCandidate]:
    """List `theorem`/`lemma` declarations with file and line.

    A lexical scan with namespace tracking; it intentionally does not try to be
    an elaborator. Declarations inside block comments are skipped.
    """
    candidates: list[TheoremCandidate] = []
    for source in sources:
        namespace: list[str] = []
        depth = 0
        for number, raw in enumerate(
            source.read_text(encoding="utf-8").splitlines(), start=1
        ):
            line, depth = _strip_comments(raw, depth)
            if not line.strip():
                continue
            ns_match = _NAMESPACE_RE.match(line)
            if ns_match:
                namespace.append(ns_match.group(1).strip("«»"))
                continue
            if _SECTION_RE.match(line):
                namespace.append("")
                continue
            end_match = _END_RE.match(line)
            if end_match:
                if namespace:
                    namespace.pop()
                continue
            decl_match = _DECL_RE.match(line)
            if decl_match:
                prefix = [part for part in namespace if part]
                name = ".".join([*prefix, decl_match.group(1)])
                candidates.append(
                    TheoremCandidate(
                        name=name,
                        path=source,
                        line=number,
                        namespaces=tuple(prefix),
                    )
                )
    return candidates


def _strip_comments(line: str, depth: int) -> tuple[str, int]:
    """Remove `--` comments and nested `/- ... -/` blocks from one line."""
    out: list[str] = []
    i = 0
    while i < len(line):
        if depth == 0 and line.startswith("--", i):
            break
        if line.startswith("/-", i):
            depth += 1
            i += 2
            continue
        if depth > 0 and line.startswith("-/", i):
            depth -= 1
            i += 2
            continue
        if depth == 0:
            out.append(line[i])
        i += 1
    return "".join(out), depth


def sorry_hits(
    project: LeanProject, module: str | None, start_line: int, end_line: int
) -> list[tuple[str, int]] | None:
    """Lexical `\\bsorry\\b` hits inside one declaration's source range.

    Returns None when the declaration's file is not part of this project (for
    example an imported library declaration), so callers can report the check as
    unknown rather than inventing `absent`.
    """
    if not module or start_line <= 0 or end_line < start_line:
        return None
    source = module_file(project, module)
    if source is None:
        return None
    lines = source.read_text(encoding="utf-8").splitlines()
    if start_line > len(lines):
        return None
    hits: list[tuple[str, int]] = []
    last = min(end_line, len(lines))
    for number in range(start_line, last + 1):
        if _SORRY_RE.search(lines[number - 1]):
            hits.append((str(source.relative_to(project.root)), number))
    return hits


def run_probe(
    project: LeanProject,
    source: str,
    *,
    keep_probe: bool = False,
    imported_module: str | None = None,
    require_olean: bool = True,
) -> subprocess.CompletedProcess[bytes]:
    """Write the probe into the project, elaborate it, and clean up.

    The project is never changed beyond the temporary `_proofclaim` directory.
    A missing default-layout olean for the module the probe imports is rejected
    before `lake` runs, so an unbuilt checkout is not polluted with
    `.lake/lakefile.olean` or `lake-manifest.json`. `imported_module` defaults
    to the discovered root module. `require_olean=False` is for `audit --build`,
    where `lake build` is the sanctioned mutation and may have just created the
    oleans (or use a layout this default-layout precheck cannot see).
    """
    lake = shutil.which("lake")
    if lake is None:
        raise ToolchainMissingError(
            "`lake` is not on PATH; install Lean via elan so the project's "
            "own toolchain can be used"
        )

    module = imported_module or project.module
    if require_olean and not any(
        path.is_file() for path in _module_olean_candidates(project, module)
    ):
        raise LeanProjectError(_missing_olean_message(project, module))

    probe_dir = project.root / PROBE_DIR
    created_dir = _prepare_probe_dir(probe_dir)
    probe_path = probe_dir / PROBE_FILENAME
    wrote_probe = False
    try:
        _write_probe_exclusive(probe_path, source)
        wrote_probe = True
        try:
            return subprocess.run(
                [lake, "env", "lean", f"{PROBE_DIR}/{PROBE_FILENAME}"],
                cwd=project.root,
                capture_output=True,
                check=False,
                timeout=PROBE_TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired as exc:
            raise LeanProjectError(
                f"`lake env lean` did not finish within {PROBE_TIMEOUT_SECONDS}s"
            ) from exc
        except OSError as exc:
            raise LeanProjectError(f"cannot run `lake env lean`: {exc}") from exc
    finally:
        if not keep_probe:
            if wrote_probe:
                _remove_probe(probe_dir, created_dir)
            elif created_dir:
                try:
                    probe_dir.rmdir()
                except OSError:
                    pass


def _prepare_probe_dir(probe_dir: Path) -> bool:
    """Create or validate `_proofclaim`; return True when this run created it.

    A symlink or non-directory at the probe directory path is refused before
    anything is written, so a repository-committed link cannot redirect probe
    writes outside the checkout.
    """
    try:
        probe_dir.mkdir(mode=0o700)
        created = True
    except FileExistsError:
        created = False
    except OSError as exc:
        raise LeanProjectError(f"cannot create {probe_dir}: {exc}") from exc
    try:
        mode = probe_dir.lstat().st_mode
    except OSError as exc:
        raise LeanProjectError(f"cannot inspect {probe_dir}: {exc}") from exc
    if stat.S_ISLNK(mode):
        raise LeanProjectError(
            f"refusing to use {probe_dir}: it is a symbolic link; remove it and retry"
        )
    if not stat.S_ISDIR(mode):
        raise LeanProjectError(
            f"refusing to use {probe_dir}: it is not a directory"
        )
    return created


def _write_probe_exclusive(probe_path: Path, source: str) -> None:
    """Create the probe with O_EXCL | O_NOFOLLOW; never follow or replace a link."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    try:
        fd = os.open(probe_path, flags, 0o600)
    except FileExistsError as exc:
        raise LeanProjectError(
            f"refusing to write the probe to {probe_path}: a file or symlink "
            "already exists there; remove it and retry"
        ) from exc
    except OSError as exc:
        raise LeanProjectError(
            f"cannot write the probe to {probe_path}: {exc}"
        ) from exc
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(source)
    except OSError as exc:
        raise LeanProjectError(
            f"cannot write the probe to {probe_path}: {exc}"
        ) from exc


def _remove_probe(probe_dir: Path, created_dir: bool) -> None:
    for suffix in (".lean", ".olean", ".ilean", ".c", ".trace", ".trace.json"):
        (probe_dir / f"{PROBE_STEM}{suffix}").unlink(missing_ok=True)
    if created_dir:
        try:
            probe_dir.rmdir()
        except OSError:
            pass


def diagnose_failure(
    project: LeanProject, result: subprocess.CompletedProcess[bytes]
) -> LeanProjectError | None:
    """Turn a nonzero `lake env lean` exit into a usable, mapped error."""
    if result.returncode == 0:
        return None
    diagnostics = _diagnostics(result)
    missing_declaration = _missing_declaration_name(diagnostics)
    if missing_declaration is not None:
        return DeclarationNotFoundError(missing_declaration)
    if _looks_like_stale_oleans(diagnostics):
        return LeanProjectError(
            f"the oleans in {project.root} were built by a different Lean "
            f"version than lean-toolchain pins ({project.toolchain}).\n"
            "remedy: rebuild with the pinned toolchain (`lake build`, "
            "preceded by `lake exe cache get` when mathlib is a dependency); "
            "use the same toolchain on both sides of an audit"
        )
    if _looks_like_missing_oleans(diagnostics):
        return LeanProjectError(_missing_olean_message(project))
    tail = "\n".join(diagnostics.strip().splitlines()[:20])
    return LeanProjectError(f"Lean rejected the probe:\n{tail}")


def _missing_declaration_name(diagnostics: str) -> str | None:
    """Read the probe's own DECL-NOT-FOUND marker, not Lean's wording."""
    for line in diagnostics.splitlines():
        marker = line.find(DECL_NOT_FOUND_MARKER)
        if marker >= 0:
            name = line[marker + len(DECL_NOT_FOUND_MARKER) :].strip()
            if name:
                return name
    return None


def _diagnostics(result: subprocess.CompletedProcess[bytes]) -> str:
    """Lean 4.10 reports elaboration diagnostics on stdout; accept both streams."""
    combined = result.stdout + b"\n" + result.stderr
    text = combined.decode("utf-8", "replace")
    return "\n".join(
        line for line in text.splitlines() if not line.startswith("PRFCLAIM|")
    )


def _looks_like_missing_oleans(stderr: str) -> bool:
    markers = ("unknown module prefix", "in the search path entries", "object file")
    return any(marker in stderr for marker in markers)


def _looks_like_stale_oleans(diagnostics: str) -> bool:
    """An olean that exists but cannot be read: the pinned toolchain changed."""
    return "invalid header" in diagnostics


def run_build(project: LeanProject) -> tuple[int | None, str]:
    """Run `lake build` in the target repository; return `(exit, log tail)`.

    `--build` is the one mode that intentionally writes inside the audited
    repository (`.lake/`), because a build result is what the caller asked for.
    A timeout records `None` as the exit code with the reason in the tail.
    """
    lake = shutil.which("lake")
    if lake is None:
        raise ToolchainMissingError(
            "`lake` is not on PATH; install Lean via elan so the project's "
            "own toolchain can be used"
        )
    try:
        result = subprocess.run(
            [lake, "build"],
            cwd=project.root,
            capture_output=True,
            check=False,
            timeout=BUILD_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return None, f"`lake build` did not finish within {BUILD_TIMEOUT_SECONDS}s"
    except OSError as exc:
        return None, f"cannot run `lake build`: {exc}"
    text = (result.stdout + result.stderr).decode("utf-8", "replace").strip()
    lines = text.splitlines()
    return result.returncode, "\n".join(lines[-20:])


def manifest_revisions(project: LeanProject) -> dict[str, str]:
    """Package name -> pinned revision from `lake-manifest.json`.

    Returns an empty mapping when the manifest is absent or unreadable: the
    dependency check only reports a difference it can actually see.
    """
    path = project.root / MANIFEST_FILENAME
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    packages = data.get("packages") if isinstance(data, dict) else None
    if not isinstance(packages, list):
        return {}
    revisions: dict[str, str] = {}
    for package in packages:
        if not isinstance(package, dict):
            continue
        name = package.get("name")
        revision = package.get("rev") or package.get("version")
        if isinstance(name, str) and isinstance(revision, str) and revision:
            revisions[name] = revision
    return revisions


def dependency_mismatch(
    target: LeanProject, reference: LeanProject
) -> tuple[str, str, str] | None:
    """First shared package whose pinned revision differs, as (name, t, r)."""
    target_revisions = manifest_revisions(target)
    reference_revisions = manifest_revisions(reference)
    for name in sorted(set(target_revisions) & set(reference_revisions)):
        if target_revisions[name] != reference_revisions[name]:
            return name, target_revisions[name], reference_revisions[name]
    return None
