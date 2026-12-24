"""Regression tests for the v0.2.0 definition-closure fixes.

The probe-channel tests need no Lean installation. The end-to-end audits that
elaborate real projects are added with their own fix slices and skip cleanly
when `lean` or `lake` is absent.
"""

from __future__ import annotations

from proofclaim import probe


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
