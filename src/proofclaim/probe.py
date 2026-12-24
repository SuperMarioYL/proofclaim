"""Render the Lean probe template and read its length-prefixed result stream.

The probe is the only bridge between Python and elaborated Lean. Its channel is
deliberately dumb: a BEGIN marker, one `PRFCLAIM|<byte-length>|<payload>` frame
per value, and an END marker. The payload carries this project's canonical form,
so the receiver never depends on Lean's pretty-printer.

Hashing lives here too: a definition entry hashes its canonical type, plus the
canonical body for `def`/`opaque`. One rule, one place.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from importlib import resources

TEMPLATE_NAME = "probe.lean.tmpl"

BEGIN_MARKER = "PRFCLAIM|BEGIN|1"
END_MARKER = "PRFCLAIM|END|1"
FRAME_PREFIX = "PRFCLAIM|"

_BEGIN = BEGIN_MARKER.encode("ascii")
_END = END_MARKER.encode("ascii")
_FRAME = FRAME_PREFIX.encode("ascii")

_KINDS = {"axiom", "def", "theorem", "opaque", "quot", "inductive", "ctor", "recursor"}


class ProbeError(Exception):
    """The probe template could not be rendered, or its output is unusable."""


class ProbeProtocolError(ProbeError):
    """The probe output is not a complete, well-framed PRFCLAIM block."""


@dataclass(frozen=True)
class ClosureEntry:
    """One project-local constant in the statement's definition closure."""

    name: str
    original: str
    kind: str
    canonical_type: str
    canonical_body: str | None

    @property
    def sha256(self) -> str:
        return definition_hash(self.canonical_type, self.canonical_body)


@dataclass(frozen=True)
class ProbeResult:
    decl_kind: str
    decl_module: str | None
    start_line: int
    end_line: int
    type_nf: str
    closure: tuple[ClosureEntry, ...]
    axioms: tuple[str, ...]
    limits: tuple[str, ...]

    @property
    def closure_truncated(self) -> bool:
        """True when the closure walk stopped at `max_local_constants`.

        The probe emits one `limit` frame for each reachable local constant it
        did not walk, so a non-empty `limits` means the closure is incomplete
        and no verified verdict can rest on it.
        """
        return bool(self.limits)


def definition_hash(canonical_type: str, canonical_body: str | None = None) -> str:
    """sha256 of a canonical type, plus the canonical body when there is one."""
    payload = canonical_type
    if canonical_body is not None:
        payload = f"{canonical_type}\n{canonical_body}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def render_probe(
    *,
    module: str,
    theorem: str,
    local_prefixes: Sequence[str],
    max_local_constants: int,
    template: str | None = None,
) -> str:
    """Fill the probe template with one theorem's coordinates."""
    if template is None:
        template = (
            resources.files("proofclaim")
            .joinpath("probes", TEMPLATE_NAME)
            .read_text(encoding="utf-8")
        )
    prefixes = ", ".join(
        f"String.toName {_lean_string(prefix)}" for prefix in local_prefixes
    )
    rendered = (
        template.replace("{{module}}", module)
        .replace("{{theorem}}", _lean_string(theorem))
        .replace("{{local_prefixes}}", f"[{prefixes}]")
        .replace("{{max_local_constants}}", str(max_local_constants))
    )
    if "{{" in rendered:
        raise ProbeError("probe template still contains an unrendered placeholder")
    return rendered


def _lean_string(value: str) -> str:
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )
    return f'"{escaped}"'


def parse_probe_output(stdout: bytes) -> ProbeResult:
    """Read one BEGIN/END block, honoring each frame's byte length.

    Any missing marker, malformed length, truncated payload, or unknown field
    raises ProbeProtocolError; the caller maps that to exit 3.
    """
    begin = stdout.find(_BEGIN)
    if begin < 0:
        raise ProbeProtocolError("the probe output has no PRFCLAIM|BEGIN|1 marker")

    cursor = begin + len(_BEGIN)
    payloads: list[str] = []
    while True:
        cursor = _consume_eol(stdout, cursor)
        if stdout.startswith(_END, cursor):
            cursor += len(_END)
            break
        if not stdout.startswith(_FRAME, cursor):
            raise ProbeProtocolError(
                f"malformed probe output at byte {cursor}: expected a frame or END marker"
            )
        cursor += len(_FRAME)
        separator = stdout.find(b"|", cursor)
        if separator < 0:
            raise ProbeProtocolError(
                f"truncated probe output at byte {cursor}: frame length is missing"
            )
        raw_length = stdout[cursor:separator]
        if not raw_length.isdigit():
            raise ProbeProtocolError(
                f"malformed probe output at byte {cursor}: frame length is not a number"
            )
        end = separator + 1 + int(raw_length)
        if end > len(stdout):
            raise ProbeProtocolError("the probe output ends inside a frame payload")
        try:
            payloads.append(stdout[separator + 1 : end].decode("utf-8"))
        except UnicodeDecodeError as exc:
            raise ProbeProtocolError("a probe payload is not valid UTF-8") from exc
        cursor = end

    trailing = stdout[cursor:].strip()
    if trailing:
        raise ProbeProtocolError(
            f"unexpected bytes after the END marker: {trailing[:40]!r}"
        )
    return _build_result(payloads)


def _consume_eol(data: bytes, cursor: int) -> int:
    if data.startswith(b"\r\n", cursor):
        return cursor + 2
    if data.startswith(b"\n", cursor):
        return cursor + 1
    return cursor


def _build_result(payloads: list[str]) -> ProbeResult:
    decl: tuple[str, str | None, int, int] | None = None
    type_nf: str | None = None
    closure: list[ClosureEntry] = []
    axioms: list[str] = []
    limits: list[str] = []

    for payload in payloads:
        fields = payload.split("\t")
        kind = fields[0]
        if kind == "decl":
            if len(fields) != 5:
                raise ProbeProtocolError(f"decl frame has {len(fields)} fields")
            _, decl_kind, module, start, end = fields
            if decl_kind not in _KINDS:
                raise ProbeProtocolError(f"unknown declaration kind {decl_kind!r}")
            if decl is not None:
                raise ProbeProtocolError("duplicate decl frame")
            decl = (decl_kind, module or None, _number(start), _number(end))
        elif kind == "type":
            if len(fields) != 2:
                raise ProbeProtocolError(f"type frame has {len(fields)} fields")
            if type_nf is not None:
                raise ProbeProtocolError("duplicate type frame")
            type_nf = fields[1]
        elif kind == "closure":
            if len(fields) != 6:
                raise ProbeProtocolError(f"closure frame has {len(fields)} fields")
            _, name, original, entry_kind, canonical_type, body = fields
            if entry_kind not in _KINDS:
                raise ProbeProtocolError(f"unknown closure kind {entry_kind!r}")
            if not name.startswith("LOCAL:"):
                raise ProbeProtocolError(f"closure entry {name!r} is not LOCAL:")
            closure.append(
                ClosureEntry(
                    name=name,
                    original=original,
                    kind=entry_kind,
                    canonical_type=canonical_type,
                    canonical_body=body if body else None,
                )
            )
        elif kind == "axiom":
            if len(fields) != 2:
                raise ProbeProtocolError(f"axiom frame has {len(fields)} fields")
            axioms.append(fields[1])
        elif kind == "limit":
            if len(fields) != 2:
                raise ProbeProtocolError(f"limit frame has {len(fields)} fields")
            limits.append(fields[1])
        else:
            raise ProbeProtocolError(f"unknown probe frame kind {kind!r}")

    if decl is None:
        raise ProbeProtocolError("the probe output has no decl frame")
    if type_nf is None:
        raise ProbeProtocolError("the probe output has no type frame")

    return ProbeResult(
        decl_kind=decl[0],
        decl_module=decl[1],
        start_line=decl[2],
        end_line=decl[3],
        type_nf=type_nf,
        closure=tuple(sorted(closure, key=lambda entry: (entry.name, entry.original))),
        axioms=tuple(sorted(set(axioms))),
        limits=tuple(sorted(set(limits))),
    )


def _number(value: str) -> int:
    try:
        return int(value)
    except ValueError as exc:
        raise ProbeProtocolError(f"expected a line number, got {value!r}") from exc
