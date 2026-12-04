"""Classify repeated ``tbf run`` verdicts.

A list that contains both PASS and FAIL is flaky. Every verdict the same
is stable: all PASS exits 0, and all FAIL is a consistent failure.
"""

from __future__ import annotations

__all__ = [
    "PASS",
    "FAIL",
    "classify",
    "exit_code",
    "is_flaky",
    "summary_fields",
]

PASS = "PASS"
FAIL = "FAIL"


def _norm(verdict: str) -> str:
    return str(verdict).strip().upper()


def classify(verdicts: list[str]) -> dict:
    """Return ``flaky``, ``repeat``, ``iterations``, and ``exit_code``.

    ``flaky`` is true only when the list mixes PASS with something else.
    Every verdict PASS recommends exit 0. Any failure recommends exit 1.
    An empty list is not flaky and recommends a non-zero exit.
    """
    iterations = [_norm(verdict) for verdict in verdicts]
    passed = sum(1 for verdict in iterations if verdict == PASS)
    failed = len(iterations) - passed
    flaky = passed > 0 and failed > 0
    code = 0 if iterations and failed == 0 else 1
    return {
        "flaky": flaky,
        "repeat": len(iterations),
        "iterations": iterations,
        "exit_code": code,
    }


def is_flaky(verdicts: list[str]) -> bool:
    return bool(classify(verdicts)["flaky"])


def exit_code(verdicts: list[str]) -> int:
    """0 when every iteration passed, otherwise 1."""
    return int(classify(verdicts)["exit_code"])


def summary_fields(verdicts: list[str]) -> dict:
    """``flaky``, ``repeat``, and ``iterations`` (one verdict per run)."""
    info = classify(verdicts)
    return {
        "flaky": info["flaky"],
        "repeat": info["repeat"],
        "iterations": list(info["iterations"]),
    }
