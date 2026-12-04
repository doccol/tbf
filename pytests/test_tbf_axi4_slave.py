"""Tests for tbf_axi4_slave_pkg (AXI4 burst read/write slave backed by tbf_mem_pkg)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from _tbf_cli_util import have, run_tbf

ROOT = Path(__file__).resolve().parents[1]
TB = ROOT / "examples" / "tb_tbf_axi4_slave.vhd"


@pytest.mark.parametrize("sim", ["nvc", "ghdl"])
def test_tbf_axi4_slave_pass(sim: str, tmp_path: Path) -> None:
    if not have(sim):
        pytest.skip(f"{sim} not available")
    work = tmp_path / "work"
    proc = run_tbf(
        [
            "run",
            "tb_tbf_axi4_slave",
            "--sim",
            sim,
            "--workdir",
            str(work),
            "--src",
            str(TB),
        ]
    )
    blob = proc.stdout + proc.stderr
    assert proc.returncode == 0, blob
    assert "RESULT=PASS" in blob
    assert "TBF FAIL" not in blob
    data = json.loads((work / "tbf_summary.json").read_text(encoding="utf-8"))
    assert data["totals"]["failures"] == 0
    assert data["totals"]["checks"] >= 30
    names = [t["name"] for t in data["tests"]]
    assert set(names) >= {
        "incr_burst_write_read",
        "out_of_range_decerr",
        "wrap_burst",
        "narrow_unaligned",
        "ooo_read_ids",
    }


@pytest.mark.parametrize("sim", ["nvc", "ghdl"])
def test_tbf_axi4_slave_deliberate_fail(sim: str, tmp_path: Path) -> None:
    if not have(sim):
        pytest.skip(f"{sim} not available")
    work = tmp_path / "work"
    proc = run_tbf(
        [
            "run",
            "tb_tbf_axi4_slave",
            "--sim",
            sim,
            "--workdir",
            str(work),
            "--src",
            str(TB),
            "-g",
            "g_FAIL=1",
        ]
    )
    blob = proc.stdout + proc.stderr
    assert proc.returncode != 0, blob
    assert "TBF FAIL" in blob
    assert "deliberate_beat_mismatch" in blob
    data = json.loads((work / "tbf_summary.json").read_text(encoding="utf-8"))
    assert data["totals"]["failures"] >= 1
