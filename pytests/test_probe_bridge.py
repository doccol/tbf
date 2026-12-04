"""Tests for tbf <-> doccol/probe bridge (probe_bridge.py and `tbf verify probe`)."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

from _tbf_cli_util import have, run_tbf
from tbf.probe_bridge import find_probe, run_probe_action, run_probe_json

ROOT = Path(__file__).resolve().parents[1]


def test_verify_probe_portable_fallback(tmp_path: Path) -> None:
    """When probe is absent (or sim=ghdl), `tbf verify probe` returns portable metadata."""
    work = tmp_path / "work"
    work.mkdir()
    (work / "tbf_summary.json").write_text(
        json.dumps({"result": "PASS", "totals": {"checks": 4, "failures": 0}}),
        encoding="utf-8",
    )
    (work / "fail.fst").write_text("", encoding="utf-8")

    proc = run_tbf(
        [
            "verify",
            "probe",
            "tb_demo",
            "--sim",
            "ghdl",
            "--workdir",
            str(work),
            "--format",
            "json",
        ]
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    data = json.loads(proc.stdout)
    assert data["backend"] == "portable"
    assert data["ok"] is True
    assert data["summary_present"] is True
    assert len(data["wave_files"]) == 1


def test_verify_probe_delegates_to_probe_cli(tmp_path: Path, monkeypatch) -> None:
    """When PROBE_HOME/scripts/probe exists, `tbf verify probe` delegates without --json and merges into summary."""
    probe_home = tmp_path / "fake_probe"
    scripts_dir = probe_home / "scripts"
    scripts_dir.mkdir(parents=True)
    fake_probe = scripts_dir / "probe"
    fake_probe.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        "print('doctor: banner line')\n"
        "print(json.dumps({'ok': True, 'argv': sys.argv[1:], 'signals': ['tb.u_dut.o_ack']}))\n",
        encoding="utf-8",
    )
    fake_probe.chmod(fake_probe.stat().st_mode | stat.S_IXUSR)

    work = tmp_path / "work"
    work.mkdir()
    summary_path = work / "tbf_summary.json"
    summary_path.write_text(
        json.dumps({"result": "FAIL", "totals": {"checks": 1, "failures": 1}}),
        encoding="utf-8",
    )
    (work / "fail.fst").write_text("", encoding="utf-8")

    monkeypatch.setenv("PROBE_HOME", str(probe_home))
    proc = run_tbf(
        [
            "verify",
            "probe",
            "tb_demo",
            "--action",
            "why",
            "--sig",
            "o_ack",
            "--time",
            "100ns",
            "--sim",
            "nvc",
            "--workdir",
            str(work),
            "--format",
            "json",
        ]
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    data = json.loads(proc.stdout)
    assert data["backend"] == "probe"
    assert data["ok"] is True
    assert "--json" not in data["data"]["argv"]
    assert "o_ack@100ns" in data["data"]["argv"]

    merged = json.loads(summary_path.read_text(encoding="utf-8"))
    assert "probe" in merged
    assert merged["probe"]["action"] == "why"
    assert merged["probe"]["ok"] is True


def test_run_probe_json_tolerates_human_prefix_lines(tmp_path: Path, monkeypatch) -> None:
    probe_home = tmp_path / "fake_probe_lines"
    scripts_dir = probe_home / "scripts"
    scripts_dir.mkdir(parents=True)
    fake_probe = scripts_dir / "probe"
    fake_probe.write_text(
        "#!/usr/bin/env python3\n"
        "print('# markdown heading')\n"
        "print('- bullet 1')\n"
        'print(\'{"ok": true, "cmd": "why", "verdict": "sliced"}\')\n',
        encoding="utf-8",
    )
    fake_probe.chmod(fake_probe.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PROBE_HOME", str(probe_home))
    res = run_probe_json(["why", "auto", "--top", "tb_demo"])
    assert res["ok"] is True
    assert res["data"]["verdict"] == "sliced"


def test_tbf_run_triage_card_and_llm(tmp_path: Path) -> None:
    for sim in ("ghdl", "nvc"):
        if not have(sim):
            continue
        wd_card = tmp_path / f"card_{sim}"
        proc = run_tbf(
            [
                "run",
                "tb_tbf_axil_slave",
                "-g",
                "g_FAIL=1",
                "--sim",
                sim,
                "--triage",
                "--format",
                "card",
                "--workdir",
                str(wd_card),
            ]
        )
        assert proc.returncode == 1
        assert "triage:" in proc.stdout, proc.stdout
        sdata = json.loads((wd_card / "tbf_summary.json").read_text(encoding="utf-8"))
        assert isinstance(sdata.get("probe"), dict)

    if have("nvc"):
        wd_llm = tmp_path / "llm_nvc"
        proc_llm = run_tbf(
            [
                "run",
                "tb_tbf_axil_slave",
                "-g",
                "g_FAIL=1",
                "--sim",
                "nvc",
                "--triage",
                "--format",
                "llm",
                "--workdir",
                str(wd_llm),
            ]
        )
        assert proc_llm.returncode == 1
        assert "probe:" in proc_llm.stdout, proc_llm.stdout
        assert (wd_llm / "fail.fst").is_file()


def test_live_probe_why_on_timer_fst(tmp_path: Path) -> None:
    import pytest

    exe = find_probe()
    if exe is None or not have("nvc"):
        pytest.skip("probe CLI or nvc not available")
    fst_bin = exe.resolve().parents[1] / "build" / "probe" / "probe_fst"
    if not fst_bin.is_file():
        pytest.skip("probe_fst helper not built")

    wd = tmp_path / "timer_fail"
    run_proc = run_tbf(
        [
            "run",
            "tb_tbf_timer",
            "-g",
            "g_FAULT=1",
            "--sim",
            "nvc",
            "--wave",
            "--workdir",
            str(wd),
        ]
    )
    assert run_proc.returncode == 1
    assert (wd / "fail.fst").is_file()

    from tbf.sources import tb_sources

    res = run_probe_action(
        tb="tb_tbf_timer",
        action="why",
        sig="w_irq",
        time_spec="150ns",
        workdir=wd,
        srcs=tb_sources("tb_tbf_timer"),
        sim="nvc",
        project_root=ROOT,
    )
    assert res["ok"] is True, res
    assert res["backend"] == "probe"
    assert res["data"]["verdict"] == "sliced"
    assert res["data"].get("root") or res["data"].get("candidates")
    assert "timer_ctrl.vhd" in (res["data"].get("root") or {}).get("src", "")

