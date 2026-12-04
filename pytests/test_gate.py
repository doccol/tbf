"""Tests for `tbf verify gate` (default --repeat flake + cross-sim gate)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from _tbf_cli_util import have, run_tbf

ROOT = Path(__file__).resolve().parents[1]
TB = ROOT / "examples" / "tb_tbf_axil_slave.vhd"


def test_verify_gate_pass_json(tmp_path: Path) -> None:
    if not have("ghdl"):
        pytest.skip("ghdl not available")
    work = tmp_path / "gate_pass"
    proc = run_tbf(
        [
            "verify",
            "gate",
            "tb_tbf_axil_slave",
            "--repeat",
            "2",
            "--sims",
            "ghdl",
            "--workdir",
            str(work),
            "--src",
            str(TB),
            "--format",
            "json",
        ]
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    data = json.loads(proc.stdout)
    assert data["verdict"] == "PASS"
    assert data["repeat"] == 2
    assert len(data["sims"]) == 1
    assert data["sims"][0]["ok"] is True
    assert data["sims"][0]["flaky"] is False


def test_verify_gate_fail_propagates(tmp_path: Path) -> None:
    if not have("ghdl"):
        pytest.skip("ghdl not available")
    work = tmp_path / "gate_fail"
    proc = run_tbf(
        [
            "verify",
            "gate",
            "tb_tbf_axil_slave",
            "--repeat",
            "2",
            "--sims",
            "ghdl",
            "--workdir",
            str(work),
            "--src",
            str(TB),
            "-g",
            "g_FAIL=1",
            "--format",
            "json",
        ]
    )
    assert proc.returncode == 1, proc.stdout + proc.stderr
    data = json.loads(proc.stdout)
    assert data["verdict"] == "FAIL"
    assert data["sims"][0]["ok"] is False
