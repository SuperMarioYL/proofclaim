"""Pipeline tests that do not need a Lean installation.

Three groups:

- the probe channel: a well-formed block with `|` and newlines in a payload
  round-trips by byte length, and every truncated or malformed block is a
  `ProbeProtocolError`;
- the exit-code contract: verdict to exit-code mapping, plus the CLI's usage
  errors (2) and probe failures (3) driven through a fake `lake` on PATH;
- one end-to-end audit against the shipped fixtures, skipped cleanly when
  `lean`/`lake` are absent (CI does not install Lean).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import jsonschema

from proofclaim import probe, report

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
REPORT_SCHEMA = json.loads(
    (SRC / "proofclaim" / "schema" / "report.schema.json").read_text(
        encoding="utf-8"
    )
)

LEAN = shutil.which("lean")
LAKE = shutil.which("lake")
lean_required = pytest.mark.skipif(
    LEAN is None or LAKE is None,
    reason="Lean and Lake must be on PATH",
)


def _cli(cwd: Path, *args: str, path_prepend: Path | None = None) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    entries = [str(SRC)]
    if path_prepend is not None:
        entries.insert(0, str(path_prepend))
    env["PYTHONPATH"] = os.pathsep.join(entries)
    if path_prepend is not None:
        env["PATH"] = os.pathsep.join([str(path_prepend), env.get("PATH", "")])
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return subprocess.run(
        [sys.executable, "-c", "from proofclaim.cli import app; app()", *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _frame(payload: str) -> bytes:
    data = payload.encode("utf-8")
    return b"PRFCLAIM|" + str(len(data)).encode("ascii") + b"|" + data


def _stream(*payloads: str) -> bytes:
    body = b"\n".join(_frame(payload) for payload in payloads)
    return b"noise before\nPRFCLAIM|BEGIN|1\n" + body + b"\nPRFCLAIM|END|1\n"


# --- probe channel ---------------------------------------------------------


def test_frame_length_survives_pipes_and_newlines() -> None:
    stream = _stream(
        "decl\ttheorem\tMini\t3\t4",
        'type\t(app (const "LOCAL:RiemannHypothesis" []) (a|b))',
        "axiom\tpropext",
    )
    result = probe.parse_probe_output(stream)

    assert result.type_nf == '(app (const "LOCAL:RiemannHypothesis" []) (a|b))'
    assert result.decl_module == "Mini"
    assert result.start_line == 3
    assert result.axioms == ("propext",)


def test_missing_begin_marker_is_rejected() -> None:
    with pytest.raises(probe.ProbeProtocolError, match="BEGIN"):
        probe.parse_probe_output(b"PRFCLAIM|END|1\n")


def test_truncated_payload_is_rejected() -> None:
    stream = b"PRFCLAIM|BEGIN|1\nPRFCLAIM|20|short"
    with pytest.raises(probe.ProbeProtocolError, match="inside a frame"):
        probe.parse_probe_output(stream)


def test_non_numeric_frame_length_is_rejected() -> None:
    stream = b"PRFCLAIM|BEGIN|1\nPRFCLAIM|abc|payload\nPRFCLAIM|END|1\n"
    with pytest.raises(probe.ProbeProtocolError, match="not a number"):
        probe.parse_probe_output(stream)


def test_unknown_frame_kind_is_rejected() -> None:
    stream = _stream("decl\ttheorem\tMini\t3\t4", "type\tT", "mystery\tvalue")
    with pytest.raises(probe.ProbeProtocolError, match="unknown probe frame"):
        probe.parse_probe_output(stream)


def test_bytes_after_end_marker_are_rejected() -> None:
    stream = b"PRFCLAIM|BEGIN|1\nPRFCLAIM|END|1\nstray\n"
    with pytest.raises(probe.ProbeProtocolError, match="after the END marker"):
        probe.parse_probe_output(stream)


def test_missing_decl_or_type_frame_is_rejected() -> None:
    with pytest.raises(probe.ProbeProtocolError, match="decl frame"):
        probe.parse_probe_output(_stream("type\tT"))
    with pytest.raises(probe.ProbeProtocolError, match="type frame"):
        probe.parse_probe_output(_stream("decl\ttheorem\tMini\t3\t4"))


# --- exit codes ------------------------------------------------------------


@pytest.mark.parametrize(
    ("verdict", "code"),
    [
        ("declaration-verified", 0),
        ("fully-verified", 0),
        ("statement-differs", 1),
        ("definitions-differ", 1),
        ("unauditable", 3),
    ],
)
def test_verdict_exit_codes(verdict: str, code: int) -> None:
    assert report.exit_code(verdict) == code


def test_init_outside_a_lean_project_is_usage_error(tmp_path: Path) -> None:
    result = _cli(tmp_path, "init")
    assert result.returncode == 2
    assert "no Lean project found" in (result.stdout + result.stderr)


def test_version_option(tmp_path: Path) -> None:
    result = _cli(tmp_path, "--version")
    assert result.returncode == 0
    assert result.stdout.strip().startswith("proofclaim ")


# --- fake lake -------------------------------------------------------------


def _project(tmp_path: Path) -> tuple[Path, Path, Path]:
    """A minimal project, a fake `lake` on PATH, and the fake's stream file."""
    project = tmp_path / "project"
    project.mkdir()
    source = project / "Mini.lean"
    source.write_text(
        "namespace Mini\n"
        "\n"
        "/-- The statement under audit. -/\n"
        "def RiemannHypothesis : Prop := ∀ n : Nat, n + 0 = n\n"
        "\n"
        "theorem claimed : RiemannHypothesis := fun _ => rfl\n"
        "\n"
        "end Mini\n",
        encoding="utf-8",
    )
    (project / "lean-toolchain").write_text("leanprover/lean4:v4.10.0\n", encoding="utf-8")
    (project / "lakefile.lean").write_text(
        "import Lake\nopen Lake DSL\n\npackage «fake»\n\n"
        "@[default_target]\nlean_lib Mini\n",
        encoding="utf-8",
    )
    # The probe refuses to start without a default-layout olean newer than the
    # source; the fake emits the probe output, so the olean only has to exist.
    olean = project / ".lake" / "build" / "lib" / "lean" / "Mini.olean"
    olean.parent.mkdir(parents=True)
    olean.write_bytes(b"fake olean")

    line = source.read_text(encoding="utf-8").splitlines().index(
        "theorem claimed : RiemannHypothesis := fun _ => rfl"
    ) + 1
    stream = _stream(
        f"decl\ttheorem\tMini\t{line}\t{line}",
        'type\t(const "LOCAL:RiemannHypothesis" [])',
        "closure\tLOCAL:RiemannHypothesis\tMini.RiemannHypothesis\tdef"
        '\t(const "RiemannHypothesis" [])'
        '\t(forall default (const "Nat" []) (forall default (bvar 0) (app (app (const "Eq" []) (bvar 1)) (bvar 0))))',
    )

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_lake = bin_dir / "lake"
    fake_lake.write_text(
        f"#!{sys.executable}\n"
        "import pathlib, sys\n"
        "root = pathlib.Path(__file__).resolve().parent.parent\n"
        "if sys.argv[1:3] == ['env', 'lean']:\n"
        "    sys.stdout.write((root / 'probe-output.bin').read_text('utf-8'))\n"
        "    sys.exit(0)\n"
        "sys.stderr.write('fake lake: unsupported ' + ' '.join(sys.argv[1:]) + '\\n')\n"
        "sys.exit(1)\n",
        encoding="utf-8",
    )
    fake_lake.chmod(0o755)
    (tmp_path / "probe-output.bin").write_text(stream.decode("utf-8"), encoding="utf-8")

    (project / "proofclaim.yaml").write_text(
        "schema: proofclaim/config@1\n"
        "toolchain: leanprover/lean4:v4.10.0\n"
        "module: Mini\n"
        "theorem: Mini.claimed\n"
        "local_prefixes: [Mini]\n"
        "max_local_constants: 200\n"
        "axiom_allowlist: [propext, Classical.choice, Quot.sound]\n"
        "claims: claims.yaml\n"
        "reference:\n"
        "  repo: null\n"
        "  decl: null\n",
        encoding="utf-8",
    )
    return project, bin_dir, source


def test_fake_lake_drives_inspect(tmp_path: Path) -> None:
    project, bin_dir, _ = _project(tmp_path)
    result = _cli(project, "inspect", "--theorem", "Mini.claimed", path_prepend=bin_dir)

    assert result.returncode == 0, result.stdout + result.stderr
    output = result.stdout
    assert 'type: (const "LOCAL:RiemannHypothesis" [])' in output
    assert "closure:" in output
    assert "LOCAL:RiemannHypothesis" in output
    assert "axioms: none" in output
    assert "sorry: absent" in output


def test_fake_lake_bad_frame_is_unauditable(tmp_path: Path) -> None:
    project, bin_dir, _ = _project(tmp_path)
    (tmp_path / "probe-output.bin").write_text(
        'PRFCLAIM|BEGIN|1\nPRFCLAIM|9|too-short\nPRFCLAIM|END|1\n',
        encoding="utf-8",
    )
    result = _cli(project, "inspect", "--theorem", "Mini.claimed", path_prepend=bin_dir)

    assert result.returncode == 3
    assert "error:" in (result.stdout + result.stderr)


# --- real Lean end-to-end (skipped in CI) ----------------------------------


@lean_required
def test_fixture_audit_end_to_end(tmp_path: Path) -> None:
    target = tmp_path / "target"
    reference = tmp_path / "reference"
    shutil.copytree(FIXTURES / "target", target)
    shutil.copytree(FIXTURES / "reference", reference)
    for project in (target, reference):
        built = subprocess.run(
            ["lake", "build"], cwd=project, capture_output=True, text=True, check=False
        )
        assert built.returncode == 0, built.stdout + built.stderr

    result = _cli(
        target,
        "audit",
        "--theorem",
        "Mini.claimed",
        "--reference-repo",
        "../reference",
        "--reference-decl",
        "Ref.reference",
        "--json",
    )
    document = json.loads(result.stdout)
    assert result.returncode == 1
    assert document["verdict"] == "definitions-differ"
    assert document["reason"] is None
    assert document["checks"]["statement"]["state"] == "identical"

    entry = next(
        item
        for item in document["checks"]["definitions"]["entries"]
        if item["name"] == "LOCAL:RiemannHypothesis"
    )
    assert entry["state"] == "mismatch"
    assert entry["target_sha256"] != entry["reference_sha256"]

    import jsonschema

    schema = json.loads(
        (SRC / "proofclaim" / "schema" / "report.schema.json").read_text(
            encoding="utf-8"
        )
    )
    jsonschema.validate(document, schema)

    control = _cli(
        target,
        "audit",
        "--theorem",
        "Mini.control",
        "--reference-repo",
        "../reference",
        "--reference-decl",
        "Ref.control",
        "--json",
    )
    assert control.returncode == 0
    assert json.loads(control.stdout)["verdict"] == "declaration-verified"


# --- v0.2.0 verdict gates and input guards (fake lake, no Lean) ------------


def _fake_pair(
    tmp_path: Path,
    *,
    stream: bytes | None = None,
    build_exit: int = 0,
    build_log: str = "fake lake build\n",
    claims_text: str | None = None,
) -> tuple[Path, Path, Path]:
    target = tmp_path / "target"
    reference = tmp_path / "reference"
    for root, module in ((target, "Mini"), (reference, "Ref")):
        root.mkdir(parents=True)
        (root / "lean-toolchain").write_text(
            "leanprover/lean4:v4.10.0\n", encoding="utf-8"
        )
        (root / "lakefile.lean").write_text(
            "import Lake\nopen Lake DSL\n\npackage «fake»\n\n"
            "@[default_target]\n"
            f"lean_lib {module}\n",
            encoding="utf-8",
        )
        (root / f"{module}.lean").write_text(
            f"namespace {module}\n\n"
            "theorem claimed : True := trivial\n\n"
            f"end {module}\n",
            encoding="utf-8",
        )
        olean = root / ".lake" / "build" / "lib" / "lean" / f"{module}.olean"
        olean.parent.mkdir(parents=True)
        olean.write_bytes(b"fake olean")
    if stream is None:
        stream = _stream(
            "decl\ttheorem\tMini\t3\t3",
            'type\t(const "True" [])',
        )
    (tmp_path / "probe-output.bin").write_bytes(stream)
    (tmp_path / "build-exit.txt").write_text(str(build_exit), encoding="utf-8")
    (tmp_path / "build-log.txt").write_text(build_log, encoding="utf-8")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_lake = bin_dir / "lake"
    fake_lake.write_text(
        f"#!{sys.executable}\n"
        "import pathlib, sys\n"
        "root = pathlib.Path(__file__).resolve().parent.parent\n"
        "if sys.argv[1:3] == ['env', 'lean']:\n"
        "    (root / 'probe-ran').write_text('yes', encoding='utf-8')\n"
        "    sys.stdout.write((root / 'probe-output.bin').read_text('utf-8'))\n"
        "    sys.exit(0)\n"
        "if sys.argv[1:] == ['build']:\n"
        "    sys.stdout.write((root / 'build-log.txt').read_text('utf-8'))\n"
        "    sys.exit(int((root / 'build-exit.txt').read_text('utf-8')))\n"
        "sys.exit(1)\n",
        encoding="utf-8",
    )
    fake_lake.chmod(0o755)

    (target / "proofclaim.yaml").write_text(
        "schema: proofclaim/config@1\n"
        "toolchain: leanprover/lean4:v4.10.0\n"
        "module: Mini\n"
        "theorem: Mini.claimed\n"
        "local_prefixes: [Mini]\n"
        "max_local_constants: 200\n"
        "axiom_allowlist: [propext, Classical.choice, Quot.sound]\n"
        "claims: claims.yaml\n"
        "reference:\n"
        "  repo: null\n"
        "  decl: null\n",
        encoding="utf-8",
    )
    if claims_text is not None:
        (target / "claims.yaml").write_text(claims_text, encoding="utf-8")
    return target, bin_dir, tmp_path


def _audit_fake(target: Path, bin_dir: Path, *extra: str) -> subprocess.CompletedProcess[str]:
    return _cli(
        target,
        "audit",
        "--reference-repo",
        "../reference",
        "--reference-decl",
        "Ref.claimed",
        "--json",
        *extra,
        path_prepend=bin_dir,
    )


def _validated(stdout: str) -> dict:
    document = json.loads(stdout)
    jsonschema.validate(document, REPORT_SCHEMA)
    return document


def test_failed_build_emits_report_and_skips_probe(tmp_path: Path) -> None:
    target, bin_dir, root = _fake_pair(
        tmp_path, build_exit=1, build_log="error: boom\n"
    )

    result = _audit_fake(target, bin_dir, "--build")

    assert result.returncode == 3, result.stdout + result.stderr
    document = _validated(result.stdout)
    assert document["verdict"] == "unauditable"
    assert document["reason"] == "build-failed"
    assert document["checks"]["build"]["state"] == "failed"
    assert document["checks"]["build"]["exit_code"] == 1
    assert "boom" in document["checks"]["build"]["log_tail"]
    assert document["checks"]["statement"]["state"] == "unverifiable"
    assert document["checks"]["axioms"]["state"] == "not-checked"
    assert document["checks"]["sorry"]["state"] == "not-checked"
    assert document["checks"]["claims"]["checked"] is False
    assert not (root / "probe-ran").exists()


def test_truncated_closure_never_issues_a_verified_verdict(tmp_path: Path) -> None:
    stream = _stream(
        "decl\ttheorem\tMini\t3\t3",
        'type\t(const "True" [])',
        "closure\tLOCAL:A\tMini.A\tdef\tT\t",
        "limit\tMini.B",
    )
    target, bin_dir, _ = _fake_pair(tmp_path, stream=stream)

    result = _audit_fake(target, bin_dir)

    assert result.returncode == 3, result.stdout + result.stderr
    document = _validated(result.stdout)
    assert document["verdict"] == "unauditable"
    assert document["reason"] == "closure-truncated"
    assert document["verdict"] not in ("declaration-verified", "fully-verified")
    assert any("truncated" in limit for limit in document["limits"])


def test_absent_claims_check_is_not_checked_and_blocks_fully_verified(
    tmp_path: Path,
) -> None:
    target, bin_dir, _ = _fake_pair(tmp_path)

    result = _audit_fake(target, bin_dir, "--build")

    assert result.returncode == 0, result.stdout + result.stderr
    document = _validated(result.stdout)
    assert document["verdict"] == "declaration-verified"
    assert document["checks"]["build"]["state"] == "passed"
    assert document["checks"]["claims"] == {
        "checked": False,
        "covered": None,
        "partial": None,
        "missing": None,
        "unmapped": None,
        "total": None,
        "coverage": None,
    }
    assert any(
        "claims.yaml" in limit and "was not found" in limit
        for limit in document["limits"]
    )


def test_present_zero_residual_claims_with_build_is_fully_verified(
    tmp_path: Path,
) -> None:
    claims_text = (
        "schema: proofclaim/claims@1\n"
        "rows:\n"
        "  - id: announced\n"
        '    claim: "The repository declares Mini.claimed."\n'
        "    identifiers: [Mini.claimed]\n"
    )
    target, bin_dir, _ = _fake_pair(tmp_path, claims_text=claims_text)

    result = _audit_fake(target, bin_dir, "--build")

    assert result.returncode == 0, result.stdout + result.stderr
    document = _validated(result.stdout)
    assert document["verdict"] == "fully-verified"
    assert document["checks"]["claims"]["checked"] is True
    assert document["checks"]["claims"]["coverage"] == "1/1"


def test_symlinked_probe_never_writes_audited_source(tmp_path: Path) -> None:
    target, bin_dir, root = _fake_pair(tmp_path)
    (target / "_proofclaim").mkdir()
    (target / "_proofclaim" / "Probe.lean").symlink_to("../Mini.lean")
    source = target / "Mini.lean"
    before = source.read_bytes()

    result = _cli(
        target, "inspect", "--theorem", "Mini.claimed", path_prepend=bin_dir
    )

    assert result.returncode != 0
    assert "error:" in (result.stdout + result.stderr)
    assert source.read_bytes() == before
    assert not (root / "probe-ran").exists()


def test_out_refuses_a_symlinked_target(tmp_path: Path) -> None:
    target, bin_dir, _ = _fake_pair(tmp_path)
    victim = tmp_path / "victim.md"
    victim.write_text("ORIGINAL\n", encoding="utf-8")
    (target / "note.md").symlink_to(victim)

    result = _audit_fake(target, bin_dir, "--out", "note.md")

    assert result.returncode == 2
    assert result.stdout == ""
    assert "error:" in result.stderr
    assert victim.read_text(encoding="utf-8") == "ORIGINAL\n"


# --- Lean-backed regressions for the v0.2.0 closure fixes ------------------


def _write_lean_project(root: Path, module: str, source: str) -> Path:
    root.mkdir(parents=True)
    (root / "lean-toolchain").write_text(
        "leanprover/lean4:v4.10.0\n", encoding="utf-8"
    )
    (root / "lakefile.lean").write_text(
        "import Lake\nopen Lake DSL\n\npackage «fixture»\n\n"
        "@[default_target]\n"
        f"lean_lib {module}\n",
        encoding="utf-8",
    )
    path = root / f"{module}.lean"
    path.write_text(source, encoding="utf-8")
    return path


def _build_lean(root: Path) -> None:
    built = subprocess.run(
        ["lake", "build"], cwd=root, capture_output=True, text=True, check=False
    )
    assert built.returncode == 0, built.stdout + built.stderr


def _lean_pair(
    tmp_path: Path,
    target_module: str,
    target_source: str,
    reference_module: str,
    reference_source: str,
) -> tuple[Path, Path]:
    target = tmp_path / "target"
    reference = tmp_path / "reference"
    _write_lean_project(target, target_module, target_source)
    _write_lean_project(reference, reference_module, reference_source)
    _build_lean(target)
    _build_lean(reference)
    return target, reference


@lean_required
def test_structure_constructor_signatures_are_hashed(tmp_path: Path) -> None:
    target, _ = _lean_pair(
        tmp_path,
        "Mini",
        "namespace Mini\n"
        "structure Hypothesis where\n"
        "  ok : True\n"
        "def RiemannHypothesis : Prop := Nonempty Hypothesis\n"
        "theorem claimed : RiemannHypothesis := ⟨{ ok := trivial }⟩\n"
        "end Mini\n",
        "Ref",
        "namespace Ref\n"
        "structure Hypothesis where\n"
        "  ok : ∀ n : Nat, n + 0 = n\n"
        "def RiemannHypothesis : Prop := Nonempty Hypothesis\n"
        "axiom reference : RiemannHypothesis\n"
        "end Ref\n",
    )

    result = _cli(
        target,
        "audit",
        "--theorem",
        "Mini.claimed",
        "--reference-repo",
        "../reference",
        "--reference-decl",
        "Ref.reference",
        "--json",
    )

    assert result.returncode == 1, result.stdout + result.stderr
    document = _validated(result.stdout)
    assert document["verdict"] == "definitions-differ"
    assert document["checks"]["statement"]["state"] == "identical"
    assert document["checks"]["definitions"]["state"] == "mismatch"
    entry = next(
        item
        for item in document["checks"]["definitions"]["entries"]
        if item["name"] == "LOCAL:Hypothesis"
    )
    assert entry["state"] == "mismatch"
    assert entry["target_sha256"] != entry["reference_sha256"]


@lean_required
def test_identical_structure_constructors_still_verify(tmp_path: Path) -> None:
    source = (
        "namespace Mini\n"
        "structure Hypothesis where\n"
        "  ok : True\n"
        "def RiemannHypothesis : Prop := Nonempty Hypothesis\n"
        "theorem claimed : RiemannHypothesis := ⟨{ ok := trivial }⟩\n"
        "end Mini\n"
    )
    reference = source.replace("namespace Mini", "namespace Ref").replace(
        "end Mini", "end Ref"
    )
    target, _ = _lean_pair(tmp_path, "Mini", source, "Ref", reference)

    result = _cli(
        target,
        "audit",
        "--theorem",
        "Mini.claimed",
        "--reference-repo",
        "../reference",
        "--reference-decl",
        "Ref.claimed",
        "--json",
    )

    assert result.returncode == 0, result.stdout + result.stderr
    document = _validated(result.stdout)
    assert document["verdict"] == "declaration-verified"
    entries = document["checks"]["definitions"]["entries"]
    hypothesis = next(
        item for item in entries if item["name"] == "LOCAL:Hypothesis"
    )
    assert hypothesis["state"] == "match"


@lean_required
def test_axiom_only_in_constructor_type_is_reported(tmp_path: Path) -> None:
    target, _ = _lean_pair(
        tmp_path,
        "Mini",
        "namespace Mini\n"
        "axiom hidden : Prop\n"
        "axiom hiddenProof : hidden\n"
        "structure Hypothesis where\n"
        "  ok : hidden\n"
        "def RiemannHypothesis : Prop := Nonempty Hypothesis\n"
        "theorem claimed : RiemannHypothesis := ⟨{ ok := hiddenProof }⟩\n"
        "end Mini\n",
        "Ref",
        "namespace Ref\n"
        "axiom hidden : Prop\n"
        "structure Hypothesis where\n"
        "  ok : hidden\n"
        "def RiemannHypothesis : Prop := Nonempty Hypothesis\n"
        "axiom reference : RiemannHypothesis\n"
        "end Ref\n",
    )

    result = _cli(
        target,
        "audit",
        "--theorem",
        "Mini.claimed",
        "--reference-repo",
        "../reference",
        "--reference-decl",
        "Ref.reference",
        "--json",
    )

    assert result.returncode == 3, result.stdout + result.stderr
    document = _validated(result.stdout)
    assert document["verdict"] == "unauditable"
    assert document["reason"] == "axioms-violated"
    assert "Mini.hidden" in document["checks"]["axioms"]["violations"]


@lean_required
def test_unprefixed_project_definitions_enter_the_closure(tmp_path: Path) -> None:
    target, _ = _lean_pair(
        tmp_path,
        "Mini",
        "def RiemannHypothesis : Prop := ∀ n : Nat, n + 0 = n\n"
        "theorem claimed : RiemannHypothesis := fun _ => rfl\n",
        "Ref",
        "def RiemannHypothesis : Prop := ∀ n m : Nat, n + m = m + n\n"
        "axiom reference : RiemannHypothesis\n",
    )
    init = _cli(target, "init")
    assert init.returncode == 0, init.stdout + init.stderr

    result = _cli(
        target,
        "audit",
        "--theorem",
        "claimed",
        "--reference-repo",
        "../reference",
        "--reference-decl",
        "reference",
        "--json",
    )

    assert result.returncode == 1, result.stdout + result.stderr
    document = _validated(result.stdout)
    assert document["verdict"] == "definitions-differ"
    assert document["checks"]["statement"]["state"] == "identical"
    assert document["checks"]["statement"]["target"] == (
        '(const "LOCAL:RiemannHypothesis" [])'
    )
    entry = next(
        item
        for item in document["checks"]["definitions"]["entries"]
        if item["name"] == "LOCAL:RiemannHypothesis"
    )
    assert entry["state"] == "mismatch"
    assert entry["target_sha256"] and entry["reference_sha256"]


@lean_required
def test_namespaced_init_and_no_config_audits_agree(tmp_path: Path) -> None:
    target, _ = _lean_pair(
        tmp_path,
        "Foo",
        "namespace Bar\n"
        "def R : Prop := ∀ n : Nat, n = n\n"
        "theorem claimed : R := fun _ => rfl\n"
        "end Bar\n",
        "Ref",
        "namespace Other\n"
        "def R : Prop := ∀ n : Nat, n = n\n"
        "theorem claimed : R := fun _ => rfl\n"
        "end Other\n",
    )
    args = (
        "audit",
        "--theorem",
        "Bar.claimed",
        "--reference-repo",
        "../reference",
        "--reference-decl",
        "Other.claimed",
        "--json",
    )
    baseline = _cli(target, *args)
    assert baseline.returncode == 0, baseline.stdout + baseline.stderr
    baseline_document = _validated(baseline.stdout)

    init = _cli(target, "init", "--theorem", "Bar.claimed")
    assert init.returncode == 0, init.stdout + init.stderr
    config_text = (target / "proofclaim.yaml").read_text(encoding="utf-8")
    assert 'local_prefixes: ["Foo", "Bar"]' in config_text

    with_config = _cli(target, *args)
    assert with_config.returncode == baseline.returncode
    with_config_document = _validated(with_config.stdout)
    assert with_config_document["verdict"] == baseline_document["verdict"]
    assert with_config_document["verdict"] == "declaration-verified"
    assert with_config_document["checks"]["statement"]["state"] == "identical"
    assert with_config_document["checks"]["definitions"]["state"] == "match"


@lean_required
def test_truncated_closure_blocks_verified_real_lean(tmp_path: Path) -> None:
    def chain(namespace: str, last_body: str, theorem: str) -> str:
        lines = [
            f"namespace {namespace}",
            "",
            f"def A200 : Prop := {last_body}",
        ]
        for index in range(199, -1, -1):
            lines.append(f"def A{index} : Prop := A{index + 1}")
        lines += [
            "",
            f"theorem {theorem} : A0 := {'fun _ => rfl' if 'n + 0' in last_body else 'True.intro'}",
            "",
            f"end {namespace}",
            "",
        ]
        return "\n".join(lines)

    target, reference = _lean_pair(
        tmp_path,
        "Mini",
        chain("Mini", "∀ n : Nat, n + 0 = n", "claimed"),
        "Ref",
        chain("Ref", "True", "reference"),
    )
    config_path = target / "proofclaim.yaml"
    template = (
        "schema: proofclaim/config@1\n"
        "toolchain: leanprover/lean4:v4.10.0\n"
        "module: Mini\n"
        "theorem: Mini.claimed\n"
        "local_prefixes: [Mini]\n"
        "max_local_constants: {budget}\n"
        "axiom_allowlist: [propext, Classical.choice, Quot.sound]\n"
        "claims: claims.yaml\n"
        "reference:\n"
        "  repo: null\n"
        "  decl: null\n"
    )
    args = (
        "audit",
        "--theorem",
        "Mini.claimed",
        "--reference-repo",
        "../reference",
        "--reference-decl",
        "Ref.reference",
        "--json",
    )

    config_path.write_text(template.format(budget=200), encoding="utf-8")
    truncated = _cli(target, *args)
    assert truncated.returncode == 3, truncated.stdout + truncated.stderr
    truncated_document = _validated(truncated.stdout)
    assert truncated_document["verdict"] == "unauditable"
    assert truncated_document["reason"] == "closure-truncated"
    assert any("truncated" in limit for limit in truncated_document["limits"])

    config_path.write_text(template.format(budget=201), encoding="utf-8")
    control = _cli(target, *args)
    assert control.returncode == 1, control.stdout + control.stderr
    control_document = _validated(control.stdout)
    assert control_document["verdict"] == "definitions-differ"
    mismatches = [
        entry["name"]
        for entry in control_document["checks"]["definitions"]["entries"]
        if entry["state"] != "match"
    ]
    assert mismatches == ["LOCAL:A200"]
    assert reference.exists()
