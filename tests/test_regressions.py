"""Regression tests for the v0.2.0 definition-closure fixes.

Most tests here need no Lean installation: the probe-channel tests decode a
hand-built stream, the loader tests exercise config.py and claims.py directly,
and the CLI tests drive the real command with a fake `lake` on PATH. The
end-to-end audits that elaborate real projects are added with their own fix
slices and skip cleanly when `lean` or `lake` is absent.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import jsonschema
import pytest

from proofclaim import claims, config, probe, report, statement

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
SCHEMA = json.loads(
    (SRC / "proofclaim" / "schema" / "report.schema.json").read_text(
        encoding="utf-8"
    )
)


def _frame(payload: str) -> bytes:
    data = payload.encode("utf-8")
    return b"PRFCLAIM|" + str(len(data)).encode("ascii") + b"|" + data


def _stream(*payloads: str) -> bytes:
    body = b"\n".join(_frame(payload) for payload in payloads)
    return b"PRFCLAIM|BEGIN|1\n" + body + b"\nPRFCLAIM|END|1\n"


def _closure(name: str, original: str) -> str:
    return f"closure\t{name}\t{original}\tdef\tT\t"


def test_limit_frame_marks_the_closure_truncated() -> None:
    """A constant past the budget makes truncation a structured result."""
    result = probe.parse_probe_output(
        _stream(
            "decl\ttheorem\tMini\t3\t4",
            "type\tT",
            _closure("LOCAL:A0", "Mini.A0"),
            "limit\tMini.A1",
        )
    )

    assert result.closure_truncated is True
    assert result.limits == ("Mini.A1",)
    assert [entry.name for entry in result.closure] == ["LOCAL:A0"]


def test_complete_closure_is_not_truncated() -> None:
    """A walk that reached every reachable constant is not truncated."""
    result = probe.parse_probe_output(
        _stream(
            "decl\ttheorem\tMini\t3\t4",
            "type\tT",
            _closure("LOCAL:A0", "Mini.A0"),
        )
    )

    assert result.closure_truncated is False
    assert result.limits == ()


# --- shipped claims fixture -------------------------------------------------


def test_shipped_claims_fixture_validates_and_classifies() -> None:
    rows = claims.load_claims(FIXTURES / "target" / "claims.yaml")
    check = claims.classify(
        rows,
        theorem="Mini.claimed",
        closure=(
            probe.ClosureEntry(
                name="LOCAL:RiemannHypothesis",
                original="Mini.RiemannHypothesis",
                kind="def",
                canonical_type="T",
                canonical_body="B",
            ),
        ),
    )

    assert check.checked is True
    assert check.covered == 2
    assert check.missing == 1
    assert check.unmapped == 1
    assert check.coverage == "2/4"


# --- loader guards (config@1 / claims@1) -----------------------------------


def _sample_config(**overrides: object) -> config.Config:
    values: dict[str, object] = {
        "toolchain": "leanprover/lean4:v4.10.0",
        "module": "Mini",
        "theorem": "Mini.claimed",
        "local_prefixes": ["Mini"],
        "max_local_constants": config.DEFAULT_MAX_LOCAL_CONSTANTS,
        "axiom_allowlist": list(config.DEFAULT_AXIOM_ALLOWLIST),
        "claims": "claims.yaml",
        "reference": config.Reference(),
    }
    values.update(overrides)
    return config.Config(**values)


def test_write_config_refuses_symlinked_tmp(tmp_path: Path) -> None:
    """A pre-existing proofclaim.yaml.tmp symlink cannot redirect the write."""
    target = tmp_path / "proofclaim.yaml"
    victim = tmp_path / "victim.txt"
    victim.write_text("original\n", encoding="utf-8")
    tmp = tmp_path / "proofclaim.yaml.tmp"
    tmp.symlink_to(victim)

    with pytest.raises(config.ConfigError, match="already exists"):
        config.write_config(target, _sample_config())

    assert victim.read_text(encoding="utf-8") == "original\n"
    assert not target.exists()
    assert tmp.is_symlink()


def test_write_config_round_trips_without_leaving_a_temp_file(
    tmp_path: Path,
) -> None:
    target = tmp_path / "proofclaim.yaml"
    original = _sample_config()
    config.write_config(target, original)

    assert config.load_config(target) == original
    assert not (tmp_path / "proofclaim.yaml.tmp").exists()


def test_unreadable_config_is_a_config_error(tmp_path: Path) -> None:
    path = tmp_path / "proofclaim.yaml"
    path.write_bytes(
        config.render_config(_sample_config()).encode("utf-8") + b"\xff"
    )
    with pytest.raises(config.ConfigError, match="cannot read"):
        config.load_config(path)

    directory = tmp_path / "config-dir"
    directory.mkdir()
    with pytest.raises(config.ConfigError, match="cannot read"):
        config.load_config(directory)


def test_unreadable_claims_raise_claims_error_while_absent_propagates(
    tmp_path: Path,
) -> None:
    with pytest.raises(FileNotFoundError):
        claims.load_claims(tmp_path / "missing.yaml")

    directory = tmp_path / "claims-dir"
    directory.mkdir()
    with pytest.raises(claims.ClaimsError, match="cannot read"):
        claims.load_claims(directory)

    bad = tmp_path / "claims.yaml"
    bad.write_bytes(b"schema: proofclaim/claims@1\nrows: []\n\xff")
    with pytest.raises(claims.ClaimsError, match="cannot read"):
        claims.load_claims(bad)


# --- report rendering for an unchecked claims result -----------------------


def test_unchecked_claims_never_render_as_clean(
    capsys: pytest.CaptureFixture[str],
) -> None:
    document = report.AuditReport(
        context=report.Context(
            target_root=Path("/tmp/target"),
            target_module="Mini",
            target_toolchain="leanprover/lean4:v4.10.0",
            theorem="Mini.claimed",
        ),
        verdict=report.UNAUDITABLE,
        reason=report.BUILD_FAILED,
        statement=statement.StatementCheck(statement.UNVERIFIABLE, None, None),
        definitions=statement.DefinitionsCheck(statement.UNVERIFIABLE, ()),
    )
    assert document.document()["checks"]["claims"] == {
        "checked": False,
        "covered": None,
        "partial": None,
        "missing": None,
        "unmapped": None,
        "total": None,
        "coverage": None,
    }

    markdown = document.render_markdown()
    section = markdown.split("## claims — not checked", 1)[1].split("## ", 1)[0]
    assert "no claim rows were classified" in section
    assert "0/0" not in section

    document.render_console()
    output = capsys.readouterr().out
    assert "claims: not checked (no claim rows were classified)" in output


# --- CLI mapping for unreadable inputs (no Lean required) -----------------


def _run_cli(
    cwd: Path, *args: str, bin_dir: Path | None = None
) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    entries = [str(SRC)]
    if bin_dir is not None:
        entries.insert(0, str(bin_dir))
        env["PATH"] = os.pathsep.join([str(bin_dir), env.get("PATH", "")])
    env["PYTHONPATH"] = os.pathsep.join(entries)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return subprocess.run(
        [sys.executable, "-c", "from proofclaim.cli import app; app()", *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _write_project(root: Path, module: str, source: str) -> Path:
    root.mkdir(parents=True)
    (root / "lean-toolchain").write_text(
        "leanprover/lean4:v4.10.0\n", encoding="utf-8"
    )
    (root / "lakefile.lean").write_text(
        "import Lake\nopen Lake DSL\n\n"
        f"package «{module.lower()}»\n\n"
        "@[default_target]\n"
        f"lean_lib {module}\n",
        encoding="utf-8",
    )
    source_file = root / f"{module}.lean"
    source_file.write_text(source, encoding="utf-8")
    return source_file


def _write_olean(root: Path, module: str) -> None:
    olean = root / ".lake" / "build" / "lib" / "lean" / f"{module}.olean"
    olean.parent.mkdir(parents=True)
    olean.write_bytes(b"fake olean")


def _write_target_config(target: Path, claims_file: str) -> None:
    (target / "proofclaim.yaml").write_text(
        config.render_config(_sample_config(claims=claims_file)),
        encoding="utf-8",
    )


def _fake_lake_project(tmp_path: Path) -> tuple[Path, Path]:
    target = tmp_path / "target"
    _write_project(
        target,
        "Mini",
        "namespace Mini\n\n"
        "theorem claimed : True := trivial\n\n"
        "end Mini\n",
    )
    _write_olean(target, "Mini")

    reference = tmp_path / "reference"
    _write_project(
        reference,
        "Ref",
        "namespace Ref\n\n"
        "theorem reference : True := trivial\n\n"
        "end Ref\n",
    )
    _write_olean(reference, "Ref")

    stream = _stream(
        "decl\ttheorem\tMini\t3\t3",
        'type\t(const "True" [])',
    )
    (tmp_path / "probe-output.bin").write_text(
        stream.decode("utf-8"), encoding="utf-8"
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
        "sys.exit(1)\n",
        encoding="utf-8",
    )
    fake_lake.chmod(0o755)
    return target, bin_dir


def test_audit_non_utf8_config_exits_2_without_report(tmp_path: Path) -> None:
    project = tmp_path / "target"
    _write_project(project, "Mini", "namespace Mini\n\nend Mini\n")
    (project / "proofclaim.yaml").write_bytes(
        config.render_config(_sample_config()).encode("utf-8") + b"\xff"
    )

    result = _run_cli(project, "audit", "--json")

    assert result.returncode == 2
    assert result.stdout == ""
    assert "error:" in result.stderr
    assert "Traceback" not in result.stderr


def test_unreadable_claims_inputs_exit_2_without_report(tmp_path: Path) -> None:
    target, bin_dir = _fake_lake_project(tmp_path)
    (target / "claims-dir").mkdir()

    bad_inputs = [
        ("claims-dir", None),
        ("claims.yaml", b"schema: proofclaim/claims@1\nrows: []\n\xff"),
        ("claims.yaml", b"schema: [unterminated\n"),
        ("claims.yaml", b"schema: nope\nrows: []\n"),
    ]
    for claims_file, payload in bad_inputs:
        _write_target_config(target, claims_file)
        if payload is not None:
            (target / claims_file).write_bytes(payload)
        result = _run_cli(
            target,
            "audit",
            "--theorem",
            "Mini.claimed",
            "--reference-repo",
            "../reference",
            "--reference-decl",
            "Ref.reference",
            "--json",
            bin_dir=bin_dir,
        )
        assert result.returncode == 2, (claims_file, result.stderr)
        assert result.stdout == ""
        assert "error:" in result.stderr
        assert "Traceback" not in result.stderr


def test_valid_claims_keep_the_normal_verdict(tmp_path: Path) -> None:
    target, bin_dir = _fake_lake_project(tmp_path)
    _write_target_config(target, "claims.yaml")
    (target / "claims.yaml").write_text(
        "schema: proofclaim/claims@1\n"
        "rows:\n"
        "  - id: announced-theorem\n"
        '    claim: "The repository declares the announced theorem."\n'
        "    identifiers: [Mini.claimed]\n",
        encoding="utf-8",
    )

    result = _run_cli(
        target,
        "audit",
        "--theorem",
        "Mini.claimed",
        "--reference-repo",
        "../reference",
        "--reference-decl",
        "Ref.reference",
        "--json",
        bin_dir=bin_dir,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    document = json.loads(result.stdout)
    jsonschema.validate(document, SCHEMA)
    assert document["verdict"] == "declaration-verified"
    assert document["checks"]["claims"] == {
        "checked": True,
        "covered": 1,
        "partial": 0,
        "missing": 0,
        "unmapped": 0,
        "total": 1,
        "coverage": "1/1",
    }
