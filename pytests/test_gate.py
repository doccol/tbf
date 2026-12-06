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


def test_verify_gate_multi_sim_valid_json(tmp_path: Path) -> None:
    if not (have("ghdl") and have("nvc")):
        pytest.skip("ghdl and nvc are both required")
    work = tmp_path / "gate_multi"
    proc = run_tbf(
        [
            "verify",
            "gate",
            "tb_tbf_axil_slave",
            "--repeat",
            "2",
            "--sims",
            "ghdl,nvc",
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
    assert data["xsim"] == "match"
    assert {row["sim"] for row in data["sims"]} == {"ghdl", "nvc"}


def test_verify_gate_auto_uses_available_sims(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import argparse
    import subprocess
    from tbf.commands.gate import cmd_gate

    monkeypatch.setattr(
        "tbf_cosim.sims.available_sims",
        lambda: {"questa": object(), "nvc": object()},
    )
    seen_sims: list[str] = []

    def fake_run(cmd, capture_output=True, text=True):
        sim = cmd[cmd.index("--sim") + 1]
        seen_sims.append(sim)
        wdir = Path(cmd[cmd.index("--workdir") + 1])
        wdir.mkdir(parents=True, exist_ok=True)
        (wdir / "tbf_summary.json").write_text(
            json.dumps(
                {
                    "totals": {"tests": 1, "checks": 1, "failures": 0, "passed_tests": 1},
                    "failures": [],
                    "repeat": {"flaky": False},
                }
            ),
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    args = argparse.Namespace(
        tb="tb_demo",
        repeat=2,
        sims="auto",
        require_multi_sim=True,
        workdir=str(tmp_path / "auto_gate"),
        src=None,
        generic=None,
        format="json",
    )
    rc = cmd_gate(args)
    assert rc == 0
    assert seen_sims == ["questa", "nvc"]
    data = json.loads(capsys.readouterr().out)
    assert data["verdict"] == "PASS"
    assert data["xsim"] == "match"
    assert [row["sim"] for row in data["sims"]] == ["questa", "nvc"]
