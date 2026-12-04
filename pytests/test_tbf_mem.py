"""Sparse memory model: tb_tbf_mem pass and a deliberate mismatch.

g_FAIL=0 exits 0 with RESULT=PASS. The pass log records that a partial
strobe left unread bytes at X. g_FAIL=1 exits non-zero with TBF FAIL.
Skips a simulator only when that simulator is absent.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from _tbf_cli_util import have, run_tbf


@pytest.mark.parametrize("sim", ["nvc", "ghdl"])
def test_tbf_mem_pass(sim: str, tmp_path: Path) -> None:
    if not have(sim):
        pytest.skip(f"{sim} not available")

    passed = run_tbf(
        [
            "run",
            "tb_tbf_mem",
            "--sim",
            sim,
            "--workdir",
            str(tmp_path / "pass"),
            "-g",
            "g_FAIL=0",
        ]
    )
    blob = passed.stdout + passed.stderr
    assert passed.returncode == 0, blob
    assert "RESULT=PASS" in blob
    assert "partial strobe left unread bytes X" in blob
    assert "XXb2XXd4" in blob


@pytest.mark.parametrize("sim", ["nvc", "ghdl"])
def test_tbf_mem_fail(sim: str, tmp_path: Path) -> None:
    if not have(sim):
        pytest.skip(f"{sim} not available")

    failed = run_tbf(
        [
            "run",
            "tb_tbf_mem",
            "--sim",
            sim,
            "--workdir",
            str(tmp_path / "fail"),
            "-g",
            "g_FAIL=1",
        ]
    )
    blob = failed.stdout + failed.stderr
    assert failed.returncode != 0, blob
    assert "TBF FAIL" in blob
    assert "demo_byte" in blob
