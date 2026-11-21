"""Statement normal form comparison and the definition-closure diff.

The comparison is deliberately syntactic. Two canonical forms are equal when
their serialized text is equal: de Bruijn indices, explicit universes, binder
names dropped, every project-local constant renamed `LOCAL:<basename>`. There
is no whnf, zeta or delta reduction here, so two definitionally equal
statements written differently read as `differs`; every report says so in its
`limits` list.

`#print axioms` cannot make the second half of this comparison: a weakened
`def` with the same name and the same outer type passes the statement check and
is only visible as a differing closure hash.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .probe import ClosureEntry

IDENTICAL = "identical"
DIFFERS = "differs"
UNVERIFIABLE = "unverifiable"

MATCH = "match"
MISMATCH = "mismatch"


@dataclass(frozen=True)
class StatementCheck:
    """One canonical type compared against the other repository's."""

    state: str
    target: str | None
    reference: str | None


@dataclass(frozen=True)
class DefinitionEntry:
    """One `LOCAL:<basename>` entry, hashed on both sides.

    The `*_originals`, `*_type` and `*_body` fields are display detail for the
    terminal table and the Markdown note; `to_json` keeps only the plan's four
    fields. A basename collision leaves the originals as the evidence.
    """

    name: str
    state: str
    target_sha256: str | None
    reference_sha256: str | None
    target_originals: tuple[str, ...] = ()
    reference_originals: tuple[str, ...] = ()
    target_type: str | None = None
    target_body: str | None = None
    reference_type: str | None = None
    reference_body: str | None = None

    def to_json(self) -> dict[str, object]:
        return {
            "name": self.name,
            "state": self.state,
            "target_sha256": self.target_sha256,
            "reference_sha256": self.reference_sha256,
        }


@dataclass(frozen=True)
class DefinitionsCheck:
    """The closure diff. `collision` names the first ambiguous LOCAL entry."""

    state: str
    entries: tuple[DefinitionEntry, ...]
    collision: str | None = None

    @property
    def matched(self) -> int:
        return sum(1 for entry in self.entries if entry.state == MATCH)

    @property
    def total(self) -> int:
        return len(self.entries)


def compare_statements(
    target: str | None, reference: str | None
) -> StatementCheck:
    """Compare two canonical forms; `None` means that side did not elaborate."""
    if target is None or reference is None:
        return StatementCheck(UNVERIFIABLE, target, reference)
    state = IDENTICAL if target == reference else DIFFERS
    return StatementCheck(state, target, reference)


def compare_definitions(
    target_closure: Sequence[ClosureEntry] = (),
    reference_closure: Sequence[ClosureEntry] = (),
) -> DefinitionsCheck:
    """Compare the two closures by LOCAL name, hash by hash.

    A name missing on either side, or carrying different hashes, is `mismatch`
    (the plan's "missing or differing hash"). Two distinct constants of one
    repository that collapse to the same `LOCAL:<basename>` cannot be compared
    by name at all, so that entry is `unverifiable` and the caller turns the
    audit into `unauditable`.
    """
    target_groups = _group(target_closure)
    reference_groups = _group(reference_closure)
    colliding = _colliding_names(target_groups, reference_groups)

    entries: list[DefinitionEntry] = []
    for name in sorted(set(target_groups) | set(reference_groups)):
        target_entries = target_groups.get(name, ())
        reference_entries = reference_groups.get(name, ())
        if name in colliding:
            state = UNVERIFIABLE
        elif (
            len(target_entries) == 1
            and len(reference_entries) == 1
            and target_entries[0].sha256 == reference_entries[0].sha256
        ):
            state = MATCH
        else:
            state = MISMATCH
        entries.append(
            DefinitionEntry(
                name=name,
                state=state,
                target_sha256=_only_hash(target_entries),
                reference_sha256=_only_hash(reference_entries),
                target_originals=tuple(sorted(e.original for e in target_entries)),
                reference_originals=tuple(
                    sorted(e.original for e in reference_entries)
                ),
                target_type=_only(target_entries, "canonical_type"),
                target_body=_only(target_entries, "canonical_body"),
                reference_type=_only(reference_entries, "canonical_type"),
                reference_body=_only(reference_entries, "canonical_body"),
            )
        )

    if colliding:
        state = UNVERIFIABLE
    elif all(entry.state == MATCH for entry in entries):
        state = MATCH
    else:
        state = MISMATCH
    return DefinitionsCheck(
        state=state,
        entries=tuple(entries),
        collision=min(colliding) if colliding else None,
    )


def unverifiable_definitions(
    target_closure: Sequence[ClosureEntry] = (),
) -> DefinitionsCheck:
    """The target closure as a list of entries with nothing to compare against.

    Used when the reference declaration is missing: the reviewer still sees
    which definitions the audited statement depends on, but no hash is called a
    match or a mismatch.
    """
    entries = tuple(
        DefinitionEntry(
            name=entry.name,
            state=UNVERIFIABLE,
            target_sha256=entry.sha256,
            reference_sha256=None,
            target_originals=(entry.original,),
            target_type=entry.canonical_type,
            target_body=entry.canonical_body,
        )
        for entry in target_closure
    )
    return DefinitionsCheck(state=UNVERIFIABLE, entries=entries)


def _group(closure: Sequence[ClosureEntry]) -> dict[str, tuple[ClosureEntry, ...]]:
    groups: dict[str, list[ClosureEntry]] = {}
    for entry in closure:
        groups.setdefault(entry.name, []).append(entry)
    return {name: tuple(entries) for name, entries in groups.items()}


def _colliding_names(
    target: dict[str, tuple[ClosureEntry, ...]],
    reference: dict[str, tuple[ClosureEntry, ...]],
) -> set[str]:
    colliding: set[str] = set()
    for groups in (target, reference):
        for name, entries in groups.items():
            if len({entry.original for entry in entries}) > 1:
                colliding.add(name)
    return colliding


def _only_hash(entries: Sequence[ClosureEntry]) -> str | None:
    return entries[0].sha256 if len(entries) == 1 else None


def _only(entries: Sequence[ClosureEntry], attribute: str) -> str | None:
    return getattr(entries[0], attribute) if len(entries) == 1 else None
