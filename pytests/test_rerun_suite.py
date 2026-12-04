"""Synthetic rerun suite: 64 short tbf_run cases plus a token test.

tb_tbf_rerun_suite --list-tests prints case_01 .. case_64 and token.
A full run exits 0 with RESULT=PASS, totals.tests >= 64, and failures 0.
Skips a simulator only when that simulator is absent.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from _tbf_cli_util import have, run_tbf

_CASE_NAMES = [f"case_{i:02d}" for i in range(1, 65)]
_TOKEN = "token"


def _names(stdout: str) -> list[str]:
    return [line.strip() for line in stdout.splitlines() if line.strip()]


@pytest.mark.parametrize("sim", ["nvc", "ghdl"])
def test_rerun_suite_list_tests(sim: str, tmp_path: Path) -> None:
    if not have(sim):
        pytest.skip(f"{sim} not available")

    listed = run_tbf(
        [
            "run",
            "tb_tbf_rerun_suite",
            "--list-tests",
            "--sim",
            sim,
            "--workdir",
            str(tmp_path / "list"),
        ]
    )
    blob = listed.stdout + listed.stderr
    assert listed.returncode == 0, blob
    names = _names(listed.stdout)
    assert len(names) >= 64, blob
    assert _TOKEN in names, blob
    assert names == [*_CASE_NAMES, _TOKEN], blob


@pytest.mark.parametrize("sim", ["nvc", "ghdl"])
def test_rerun_suite_full_run(sim: str, tmp_path: Path) -> None:
    if not have(sim):
        pytest.skip(f"{sim} not available")

    passed = run_tbf(
        [
            "run",
            "tb_tbf_rerun_suite",
            "--sim",
            sim,
            "--workdir",
            str(tmp_path / "run"),
        ]
    )
    blob = passed.stdout + passed.stderr
    assert passed.returncode == 0, blob
    assert "RESULT=PASS" in blob
    summary_path = tmp_path / "run" / "tbf_summary.json"
    assert summary_path.is_file(), blob
    data = json.loads(summary_path.read_text(encoding="utf-8"))
    assert data["totals"]["tests"] >= 64
    assert data["totals"]["failures"] == 0
