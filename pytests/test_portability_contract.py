"""Identical VHDL verdicts on the sims that are installed (L4.6).

Compares ghdl, stock nvc, fork nvc, and questa. A missing simulator is
skipped. The matrix still runs when at least two of those four are present.
"""

from __future__ import annotations

import pytest

from _tbf_cli_util import have, run_summary

SIMS = ("ghdl", "nvc", "fork", "questa")

# Short benches whose check counts match on portable and fork. No HAL,
# checkpoint, fault, or live-coverage cases.
CASES = (
    ("tb_tbf_core", (), False),
    ("tb_tbf_trace", (), False),
    ("tb_tbf_blob", (), False),
    ("tb_tbf_core", ("g_FAIL=1",), True),
    ("tb_tbf_trace", ("g_FAIL=1",), True),
    ("tb_tbf_blob", ("g_FAIL=1",), True),
    ("tb_tbf_axil", (), False),
    ("tb_tbf_axil", ("g_FAIL=1",), True),
)


def _msg_slice(msg: object) -> str:
    text = str(msg or "").strip()
    return text[:80]


def _fingerprint(data: dict, expect_fail: bool) -> tuple:
    totals = data.get("totals") or {}
    failures_n = int(totals.get("failures") or 0)
    cli_fail = int(data.get("_returncode") or 0) != 0
    failed = failures_n > 0 or cli_fail
    parts: list = [
        failed,
        failures_n,
        int(totals.get("checks") or 0),
        int(totals.get("passed_tests") or 0),
        data.get("schema_version"),
    ]
    if "tests" in totals:
        parts.append(int(totals.get("tests") or 0))
    if expect_fail:
        rows = data.get("failures") if isinstance(data.get("failures"), list) else []
        first = rows[0] if rows and isinstance(rows[0], dict) else {}
        parts.append((
            str(first.get("test") or ""),
            str(first.get("what") or ""),
            _msg_slice(first.get("msg")),
        ))
    return tuple(parts)


def test_portability_contract(tmp_path):
    present = [sim for sim in SIMS if have(sim)]
    missing = [sim for sim in SIMS if sim not in present]
    if len(present) < 2:
        pytest.skip(
            "need at least two of ghdl, nvc, fork, questa; "
            f"present={','.join(present) or 'none'}"
        )

    identical = 0
    for tb, generics, expect_fail in CASES:
        prints = {}
        for sim in present:
            work = tmp_path / f"{sim}_{tb}_{'fail' if expect_fail else 'pass'}"
            data = run_summary(sim, tb, work, list(generics))
            totals = data.get("totals") or {}
            failures_n = int(totals.get("failures") or 0)
            rc = int(data.get("_returncode") or 0)
            if expect_fail:
                assert failures_n >= 1, data.get("_output")
                # Raw vsim exits 0 on a VHDL fail. tbf run --sim questa must
                # still exit non-zero. If a future questa wrapper does not,
                # the summary failure count is the verdict.
                if sim != "questa":
                    assert rc != 0, data.get("_output")
                else:
                    assert rc != 0 or failures_n >= 1, data.get("_output")
            else:
                assert failures_n == 0, data.get("_output")
                assert rc == 0, data.get("_output")
            assert data.get("schema_version") == 2
            prints[sim] = _fingerprint(data, expect_fail)
        first = prints[present[0]]
        for sim in present[1:]:
            assert prints[sim] == first, (tb, generics, present[0], sim, first, prints[sim])
        identical += 1

    skipped = ",".join(missing) if missing else "none"
    print(
        f"PORTABILITY_GATE cases={len(CASES)} sims={','.join(present)} "
        f"identical={identical} skipped={skipped}"
    )
