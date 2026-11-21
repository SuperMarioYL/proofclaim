"""Regression tests for the m2/m3 kickback fixes.

The Lean-dependent tests are skipped when `lean` and `lake` are not on PATH;
they copy the small `fixtures/gates` projects into a temporary directory so the
shipped fixtures stay unbuilt.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
GATES = Path(__file__).resolve().parent / "fixtures" / "gates"
MULTIMODULE = Path(__file__).resolve().parent / "fixtures" / "multimodule"
SCHEMA = json.loads(
    (SRC / "proofclaim" / "schema" / "report.schema.json").read_text(encoding="utf-8")
)

pytestmark = pytest.mark.skipif(
    shutil.which("lean") is None or shutil.which("lake") is None,
    reason="Lean and Lake must be on PATH",
)


def _cli(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        [str(SRC), env["PYTHONPATH"]] if env.get("PYTHONPATH") else [str(SRC)]
    )
    return subprocess.run(
        [sys.executable, "-c", "from proofclaim.cli import app; app()", *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _build(project: Path) -> None:
    result = subprocess.run(
        ["lake", "build"], cwd=project, capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr


def _pair(tmp_path: Path) -> tuple[Path, Path]:
    target = tmp_path / "target"
    reference = tmp_path / "reference"
    shutil.copytree(GATES / "target", target)
    shutil.copytree(GATES / "reference", reference)
    _build(target)
    _build(reference)
    return target, reference


def _audit(target: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return _cli(target, "audit", "--reference-repo", "../reference", *args)


def _document(result: subprocess.CompletedProcess[str]) -> dict:
    assert result.stdout.strip(), result.stderr
    document = json.loads(result.stdout)
    _assert_schema(document)
    return document


def _assert_schema(document: dict) -> None:
    import jsonschema

    jsonschema.Draft202012Validator.check_schema(SCHEMA)
    jsonschema.validate(document, SCHEMA)


def _mm_pair(tmp_path: Path) -> tuple[Path, Path]:
    target = tmp_path / "target"
    reference = tmp_path / "reference"
    shutil.copytree(MULTIMODULE / "target", target)
    shutil.copytree(MULTIMODULE / "reference", reference)
    _build(target)
    _build(reference)
    return target, reference


def test_sorry_proved_target_is_unauditable(tmp_path: Path) -> None:
    target, _ = _pair(tmp_path)
    result = _audit(
        target,
        "--theorem",
        "Gates.sorryproved",
        "--reference-decl",
        "Refs.clean",
        "--json",
    )
    document = _document(result)

    assert result.returncode == 3
    assert document["verdict"] == "unauditable"
    assert document["reason"] == "sorry-present"
    assert document["checks"]["sorry"]["state"] == "present"
    assert document["checks"]["sorry"]["hits"]


def test_unlisted_axiom_target_is_unauditable(tmp_path: Path) -> None:
    target, _ = _pair(tmp_path)
    result = _audit(
        target,
        "--theorem",
        "Gates.axiomproved",
        "--reference-decl",
        "Refs.clean",
        "--json",
    )
    document = _document(result)

    assert result.returncode == 3
    assert document["verdict"] == "unauditable"
    assert document["reason"] == "axioms-violated"
    assert document["checks"]["axioms"]["allowlisted"] is False
    assert "Gates.unlisted" in document["checks"]["axioms"]["violations"]


def test_imported_declaration_sorry_is_not_checked(
    tmp_path: Path,
) -> None:
    target, _ = _pair(tmp_path)
    markdown = tmp_path / "imported.md"

    result = _audit(
        target,
        "--theorem",
        "Nat.add_comm",
        "--reference-decl",
        "Refs.clean",
        "--json",
        "--out",
        str(markdown),
    )
    document = _document(result)

    assert document["checks"]["sorry"] == {
        "scope": "target",
        "state": "not-checked",
        "hits": [],
    }
    rendered = markdown.read_text(encoding="utf-8")
    assert "not checked (declaration outside this project)" in rendered

    console = _audit(
        target,
        "--theorem",
        "Nat.add_comm",
        "--reference-decl",
        "Refs.clean",
    )
    output = console.stdout + console.stderr
    assert "sorry: not checked (declaration outside this project)" in output


def test_edited_definition_is_stale_then_built(tmp_path: Path) -> None:
    target, _ = _pair(tmp_path)
    source = target / "Gates.lean"
    original = source.read_text(encoding="utf-8")
    weakened = original.replace(
        "def SharedStatement : Prop := ∀ n : Nat, n = n",
        "def SharedStatement : Prop := True",
    ).replace(
        "theorem clean : SharedStatement := fun _ => rfl",
        "theorem clean : SharedStatement := trivial",
    )
    assert weakened != original
    source.write_text(weakened, encoding="utf-8")

    # Make the gap unambiguous even on a filesystem with coarse timestamps.
    future = time.time() + 60
    os.utime(source, (future, future))

    stale = _audit(
        target,
        "--theorem",
        "Gates.clean",
        "--reference-decl",
        "Refs.clean",
        "--json",
    )
    stale_document = _document(stale)
    assert stale.returncode == 3
    assert stale_document["verdict"] == "unauditable"
    assert stale_document["reason"] == "stale-artifact"

    os.utime(source, None)
    built = _audit(
        target,
        "--theorem",
        "Gates.clean",
        "--reference-decl",
        "Refs.clean",
        "--build",
        "--json",
    )
    built_document = _document(built)

    assert built_document["checks"]["build"]["state"] == "passed"
    assert built.returncode == 1
    assert built_document["verdict"] == "definitions-differ"
    entry = next(
        item
        for item in built_document["checks"]["definitions"]["entries"]
        if item["name"] == "LOCAL:SharedStatement"
    )
    assert entry["state"] == "mismatch"


def test_axiom_target_is_unauditable(tmp_path: Path) -> None:
    """A declaration whose own kind is `axiom` is never a verified theorem."""
    target, _ = _pair(tmp_path)
    result = _audit(
        target,
        "--theorem",
        "Gates.axthm",
        "--reference-decl",
        "Refs.clean",
        "--json",
    )
    document = _document(result)

    assert result.returncode == 3
    assert document["verdict"] == "unauditable"
    assert document["reason"] == "axioms-violated"
    assert document["checks"]["axioms"]["allowlisted"] is False
    assert "Gates.axthm" in document["checks"]["axioms"]["violations"]


def test_multimodule_edit_is_stale_then_built(tmp_path: Path) -> None:
    """An edited submodule source invalidates the plain path; --build fixes it."""
    target, _ = _mm_pair(tmp_path)
    clean = _audit(
        target,
        "--theorem",
        "Gates.clean",
        "--reference-decl",
        "Refs.clean",
        "--json",
    )
    assert clean.returncode == 0
    assert _document(clean)["verdict"] == "declaration-verified"

    sub = target / "Gates" / "Sub.lean"
    original = sub.read_text(encoding="utf-8")
    weakened = original.replace("∀ n : Nat, n = n", "∀ n : Nat, n + 0 = n")
    assert weakened != original
    sub.write_text(weakened, encoding="utf-8")
    future = time.time() + 60
    os.utime(sub, (future, future))

    stale = _audit(
        target,
        "--theorem",
        "Gates.clean",
        "--reference-decl",
        "Refs.clean",
        "--json",
    )
    stale_document = _document(stale)
    assert stale.returncode == 3
    assert stale_document["verdict"] == "unauditable"
    assert stale_document["reason"] == "stale-artifact"

    built = _audit(
        target,
        "--theorem",
        "Gates.clean",
        "--reference-decl",
        "Refs.clean",
        "--build",
        "--json",
    )
    built_document = _document(built)
    assert built.returncode == 1
    assert built_document["verdict"] == "definitions-differ"
    entry = next(
        item
        for item in built_document["checks"]["definitions"]["entries"]
        if item["name"] == "LOCAL:SharedStatement"
    )
    assert entry["state"] == "mismatch"
    assert entry["target_sha256"] != entry["reference_sha256"]


def test_toolchain_mismatch_report_asserts_nothing(tmp_path: Path) -> None:
    target, reference = _pair(tmp_path)
    (reference / "lean-toolchain").write_text(
        "leanprover/lean4:v4.11.0\n", encoding="utf-8"
    )

    result = _audit(
        target,
        "--theorem",
        "Gates.clean",
        "--reference-decl",
        "Refs.clean",
        "--json",
    )
    document = _document(result)

    assert result.returncode == 3
    assert document["verdict"] == "unauditable"
    assert document["reason"] == "toolchain-mismatch"
    assert document["checks"]["sorry"]["state"] == "not-checked"
    assert document["checks"]["axioms"]["state"] == "not-checked"
    assert document["checks"]["axioms"]["allowlisted"] is None
    assert document["checks"]["claims"]["checked"] is False
    assert document["checks"]["claims"]["covered"] is None

    console = _audit(
        target, "--theorem", "Gates.clean", "--reference-decl", "Refs.clean"
    )
    output = console.stdout + console.stderr
    assert "sorry: absent" not in output
    assert "axioms: allowlisted" not in output


def test_stale_artifact_report_asserts_nothing(tmp_path: Path) -> None:
    target, _ = _mm_pair(tmp_path)
    sub = target / "Gates" / "Sub.lean"
    sub.write_text(
        sub.read_text(encoding="utf-8").replace(
            "∀ n : Nat, n = n", "∀ n : Nat, n + 0 = n"
        ),
        encoding="utf-8",
    )
    future = time.time() + 60
    os.utime(sub, (future, future))

    result = _audit(
        target,
        "--theorem",
        "Gates.clean",
        "--reference-decl",
        "Refs.clean",
        "--json",
    )
    document = _document(result)

    assert result.returncode == 3
    assert document["verdict"] == "unauditable"
    assert document["reason"] == "stale-artifact"
    assert document["checks"]["sorry"]["state"] == "not-checked"
    assert document["checks"]["axioms"]["state"] == "not-checked"
    assert document["checks"]["axioms"]["allowlisted"] is None
    assert document["checks"]["claims"]["checked"] is False
    assert document["checks"]["claims"]["coverage"] is None
