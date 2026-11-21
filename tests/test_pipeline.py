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

from proofclaim import probe, report

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
FIXTURES = Path(__file__).resolve().parent / "fixtures"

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
