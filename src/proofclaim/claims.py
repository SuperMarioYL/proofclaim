"""`claims.yaml` — the reviewer's prose checklist (proofclaim/claims@1).

A row is one sentence the announcement makes, plus the Lean identifiers the
reviewer expects that sentence to be carried by. Classification is exact-string
membership only: an identifier counts when it names the audited declaration, a
`LOCAL:<basename>` closure entry, or the closure entry's original constant. The
rows that do not map are the labeled residual — they are counted and printed,
never guessed into coverage.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import jsonschema
import yaml

from .probe import ClosureEntry

SCHEMA_ID = "proofclaim/claims@1"

COVERED = "covered"
PARTIAL = "partial"
MISSING = "missing"
UNMAPPED = "unmapped"

CLAIMS_SCHEMA: dict[str, object] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": SCHEMA_ID,
    "type": "object",
    "additionalProperties": False,
    "required": ["schema", "rows"],
    "properties": {
        "schema": {"const": SCHEMA_ID},
        "rows": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["id", "claim", "identifiers"],
                "properties": {
                    "id": {"type": "string", "minLength": 1},
                    "claim": {"type": "string", "minLength": 1},
                    "identifiers": {
                        "type": "array",
                        "items": {"type": "string", "minLength": 1},
                    },
                },
            },
        },
    },
}


class ClaimsError(Exception):
    """The claims file is unreadable or does not match claims@1."""


@dataclass(frozen=True)
class ClaimRow:
    id: str
    claim: str
    identifiers: tuple[str, ...]


@dataclass(frozen=True)
class ClaimRowResult:
    row: ClaimRow
    state: str
    matched: tuple[str, ...]
    unmatched: tuple[str, ...]


@dataclass(frozen=True)
class ClaimsCheck:
    """The labeled residual. `coverage` is covered rows over all rows.

    `checked` is false when the checklist was not classified — either no probe
    ran or the claims file was absent — so the counts are unknown rather than a
    clean 0/0; `to_json` then serializes every count as null.
    """

    results: tuple[ClaimRowResult, ...] = ()
    checked: bool = False

    @property
    def total(self) -> int:
        return len(self.results)

    def _count(self, state: str) -> int:
        return sum(1 for result in self.results if result.state == state)

    @property
    def covered(self) -> int:
        return self._count(COVERED)

    @property
    def partial(self) -> int:
        return self._count(PARTIAL)

    @property
    def missing(self) -> int:
        return self._count(MISSING)

    @property
    def unmapped(self) -> int:
        return self._count(UNMAPPED)

    @property
    def residual(self) -> int:
        return self.missing + self.unmapped

    @property
    def coverage(self) -> str:
        return f"{self.covered}/{self.total}"

    def to_json(self) -> dict[str, object]:
        if not self.checked:
            return {
                "checked": False,
                "covered": None,
                "partial": None,
                "missing": None,
                "unmapped": None,
                "total": None,
                "coverage": None,
            }
        return {
            "checked": True,
            "covered": self.covered,
            "partial": self.partial,
            "missing": self.missing,
            "unmapped": self.unmapped,
            "total": self.total,
            "coverage": self.coverage,
        }


def load_claims(path: Path) -> tuple[ClaimRow, ...]:
    """Read and validate claims@1.

    Raises:
        FileNotFoundError: no claims file was written. Callers report the
            claims check as not checked (never as a clean 0/0 or a parse error).
        ClaimsError: the file exists but cannot be read as UTF-8 or is not
            valid claims@1.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise
    except (OSError, UnicodeDecodeError) as exc:
        reason = getattr(exc, "strerror", None) or str(exc)
        raise ClaimsError(f"cannot read {path}: {reason}") from exc
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ClaimsError(f"{path} is not valid YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise ClaimsError(f"{path} must contain a YAML mapping")
    try:
        jsonschema.validate(data, CLAIMS_SCHEMA)
    except jsonschema.ValidationError as exc:
        where = "/".join(str(part) for part in exc.absolute_path) or "<root>"
        raise ClaimsError(f"{path}: {where}: {exc.message}") from exc
    return tuple(
        ClaimRow(
            id=row["id"],
            claim=row["claim"],
            identifiers=tuple(row["identifiers"]),
        )
        for row in data["rows"]
    )


def classify(
    rows: Sequence[ClaimRow],
    *,
    theorem: str,
    closure: Sequence[ClosureEntry] = (),
) -> ClaimsCheck:
    """Classify each row against the audited declaration and its closure.

    The known set is exactly the theorem's name, each `LOCAL:<basename>` entry,
    and each entry's original constant. No fuzzy or case-insensitive matching:
    a differently spelled identifier is `missing`, not a guess.
    """
    known = {theorem}
    for entry in closure:
        known.add(entry.name)
        known.add(entry.original)

    results: list[ClaimRowResult] = []
    for row in rows:
        matched = tuple(name for name in row.identifiers if name in known)
        unmatched = tuple(name for name in row.identifiers if name not in known)
        if not row.identifiers:
            state = UNMAPPED
        elif not unmatched:
            state = COVERED
        elif matched:
            state = PARTIAL
        else:
            state = MISSING
        results.append(
            ClaimRowResult(row=row, state=state, matched=matched, unmatched=unmatched)
        )
    return ClaimsCheck(results=tuple(results), checked=True)
