"""`proofclaim.yaml` — the audited project's configuration (proofclaim/config@1).

The config file is the only user-editable state. `init` writes it from project
discovery; every option is overridable on the command line. The schema lives
here, next to the loader, because this module is its single owner.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import jsonschema
import yaml

SCHEMA_ID = "proofclaim/config@1"
CONFIG_FILENAME = "proofclaim.yaml"

DEFAULT_MAX_LOCAL_CONSTANTS = 200
DEFAULT_AXIOM_ALLOWLIST = ("propext", "Classical.choice", "Quot.sound")
DEFAULT_CLAIMS_FILE = "claims.yaml"


class ConfigError(Exception):
    """The config file is missing, unreadable, or does not match config@1."""


CONFIG_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": SCHEMA_ID,
    "type": "object",
    "additionalProperties": False,
    "required": [
        "schema",
        "toolchain",
        "module",
        "theorem",
        "local_prefixes",
        "max_local_constants",
        "axiom_allowlist",
        "claims",
        "reference",
    ],
    "properties": {
        "schema": {"const": SCHEMA_ID},
        "toolchain": {"type": "string", "minLength": 1},
        "module": {"type": "string", "minLength": 1},
        "theorem": {"type": ["string", "null"]},
        "local_prefixes": {
            "type": "array",
            "minItems": 1,
            "items": {"type": "string", "minLength": 1},
        },
        "max_local_constants": {"type": "integer", "minimum": 1},
        "axiom_allowlist": {
            "type": "array",
            "items": {"type": "string", "minLength": 1},
        },
        "claims": {"type": "string", "minLength": 1},
        "reference": {
            "type": "object",
            "additionalProperties": False,
            "required": ["repo", "decl"],
            "properties": {
                "repo": {"type": ["string", "null"]},
                "decl": {"type": ["string", "null"]},
            },
        },
    },
}


@dataclass(frozen=True)
class Reference:
    """The independently written statement to compare against."""

    repo: str | None = None
    decl: str | None = None


@dataclass(frozen=True)
class Config:
    """A validated `proofclaim/config@1` document."""

    toolchain: str
    module: str
    theorem: str | None
    local_prefixes: list[str]
    max_local_constants: int
    axiom_allowlist: list[str]
    claims: str
    reference: Reference
    schema: str = SCHEMA_ID


def load_config(path: Path) -> Config:
    """Read and validate a config file.

    Raises:
        ConfigError: the file is absent, not YAML, or violates config@1.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"cannot read {path}: {exc.strerror or exc}") from exc

    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path} is not valid YAML: {exc}") from exc

    if not isinstance(data, dict):
        raise ConfigError(f"{path} must contain a YAML mapping")

    try:
        jsonschema.validate(data, CONFIG_SCHEMA)
    except jsonschema.ValidationError as exc:
        where = "/".join(str(part) for part in exc.absolute_path) or "<root>"
        raise ConfigError(f"{path}: {where}: {exc.message}") from exc

    reference = data["reference"]
    return Config(
        schema=data["schema"],
        toolchain=data["toolchain"],
        module=data["module"],
        theorem=data["theorem"],
        local_prefixes=list(data["local_prefixes"]),
        max_local_constants=data["max_local_constants"],
        axiom_allowlist=list(data["axiom_allowlist"]),
        claims=data["claims"],
        reference=Reference(repo=reference["repo"], decl=reference["decl"]),
    )


def render_config(config: Config) -> str:
    """Render a config file a human can edit, with the defaults documented."""

    def scalar(value: str | None) -> str:
        return "null" if value is None else json.dumps(value, ensure_ascii=False)

    def seq(values: list[str]) -> str:
        return "[" + ", ".join(json.dumps(v, ensure_ascii=False) for v in values) + "]"

    lines = [
        "# proofclaim config (proofclaim/config@1)",
        "# Command-line flags win over these values.",
        f"schema: {scalar(config.schema)}",
        f"toolchain: {scalar(config.toolchain)}   # copied from lean-toolchain",
        f"module: {scalar(config.module)}",
        (
            f"theorem: {scalar(config.theorem)}"
            "   # --theorem overrides; null with no flag is a usage error"
        ),
        f"local_prefixes: {seq(config.local_prefixes)}",
        f"max_local_constants: {config.max_local_constants}",
        (
            f"axiom_allowlist: {seq(config.axiom_allowlist)}"
            "   # sorryAx is never allowlisted"
        ),
        f"claims: {scalar(config.claims)}   # relative to this file",
        "reference:",
        f"  repo: {scalar(config.reference.repo)}   # --reference-repo overrides",
        f"  decl: {scalar(config.reference.decl)}   # --reference-decl overrides",
        "",
    ]
    return "\n".join(lines)


def write_config(path: Path, config: Config) -> None:
    """Write a config file atomically enough for a CLI: temp file, then rename."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(render_config(config), encoding="utf-8")
    tmp.replace(path)
