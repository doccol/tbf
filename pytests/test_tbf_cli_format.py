"""Runner keys on tbf_summary.json and --format llm|json."""

from __future__ import annotations

from tbf_cosim.sims import repo_root
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from _tbf_cli_util import have, sim_home, sim_params

from tbf.cli import format_llm, merge_runner_keys
from tbf_cosim.sims import get_sim, tbf_lib_dir

REPO = repo_root()


def _canned(**overrides) -> dict:
    data = {
        "schema_version": 2,
        "suite": "tb_demo",
        "seed": 7,
        "tests": [{"name": "a", "status": "fail", "checks": 2, "failures": 1}],
        "failures": [
            {
                "test": "bounds",
                "task": "worker",
                "t_ns": 120,
                "what": "eq",
                "expected": "1",
                "actual": "0",
                "msg": "deliberate",
            }
        ],
        "totals": {"tests": 4, "checks": 9, "failures": 1, "passed_tests": 3},
        "first_fail_ns": 120,
        "recent_events": [
            {"t_ns": 10, "test": "bounds", "task": "", "msg": "start"},
            {"t_ns": 120, "test": "bounds", "task": "worker", "msg": "FAIL eq"},
        ],
        "trace_total": 2,
        "sim": "nvc",
        "wall_ms": 40,
        "repro_cmd": "PYTHONPATH=lib/tbf/py python3 -m tbf run tb_demo --sim nvc -g g_FAIL=1",
        "artifacts": {
            "workdir": "/tmp/tb_demo",
            "wave_file": None,
            "wave_window_ns": None,
        },
        "runner": "tbf-cli",
    }
    data.update(overrides)
    return data


def test_llm_pass_is_one_line():
    data = _canned(
        failures=[],
        totals={"tests": 3, "checks": 8, "failures": 0, "passed_tests": 3},
        first_fail_ns=-1,
    )
    text = format_llm(data, "tb_demo")
    assert text == "PASS tb_demo sim=nvc tests=3 checks=8 wall_ms=40\n"
    assert len(text.splitlines()) == 1


def test_format_llm_includes_counterfactual():
    data = _canned(
        counterfactual={
            "proven": True,
            "trigger": "en",
            "kind": "sa1",
            "fail_ns": 40,
            "line": "PROVEN TRIGGER: forcing en=1 @40ns flips FAIL->PASS",
            "interventions": [{"signal": "en", "kind": "sa1", "verdict": "PASS"}],
            "mode": "elab-cache",
        }
    )
    text = format_llm(data, "tb_demo")
    lines = text.splitlines()
    assert "counterfactual:" in text
    assert "PROVEN TRIGGER: forcing en=1 @40ns flips FAIL->PASS" in text
    assert len(lines) <= 18
    assert any(line.startswith("repro: ") for line in lines)
    assert any(line.startswith("summary: ") for line in lines)
    bare = format_llm(_canned(), "tb_demo")
    assert "counterfactual:" not in bare


def test_llm_fail_block_is_bounded_and_has_repro():
    text = format_llm(_canned(), "tb_demo")
    lines = text.splitlines()
    assert 8 <= len(lines) <= 15
    assert lines[0] == "FAIL tb_demo sim=nvc failures=1 checks=9"
    assert any(line.startswith("- bounds/worker @120ns") for line in lines)
    assert any(line.startswith("repro: ") for line in lines)
    assert any("g_FAIL=1" in line for line in lines)
    assert any(line.startswith("summary: ") for line in lines)
    assert any(line.startswith("  120ns bounds") for line in lines)
    long = _canned()
    long["failures"][0]["msg"] = "x" * 400
    clipped = format_llm(long, "tb_demo")
    for line in clipped.splitlines():
        assert len(line) <= 400


def test_merge_keeps_vhdl_keys(tmp_path: Path):
    original = {
        "schema_version": 2,
        "suite": "tb_demo",
        "seed": 3,
        "tests": [{"name": "only"}],
        "failures": [],
        "totals": {"tests": 1, "checks": 1, "failures": 0, "passed_tests": 1},
        "first_fail_ns": -1,
        "recent_events": [{"t_ns": 1, "test": "only", "task": "", "msg": "ok"}],
        "trace_total": 4,
        "warnings": ["kept"],
    }
    path = tmp_path / "tbf_summary.json"
    path.write_text(json.dumps(original), encoding="utf-8")
    merged = merge_runner_keys(
        tmp_path,
        sim="nvc",
        sim_version_text="nvc 1.2.3",
        wall_ms=15,
        command="PYTHONPATH=lib/tbf/py python3 -m tbf run tb_demo --sim nvc",
    )
    written = json.loads(path.read_text(encoding="utf-8"))
    assert written == merged
    for key, value in original.items():
        assert written[key] == value
    assert written["sim"] == "nvc"
    assert written["sim_version"] == "nvc 1.2.3"
    assert written["wall_ms"] == 15
    assert written["runner"] == "tbf-cli"
    assert written["repro_cmd"].startswith("PYTHONPATH=lib/tbf/py ")
    assert written["artifacts"]["wave_file"] is None
    assert written["artifacts"]["wave_window_ns"] is None
    assert "error" not in written
    assert not (tmp_path / "tbf_summary.json.tmp").exists()


def test_merge_writes_minimal_when_summary_missing(tmp_path: Path):
    merged = merge_runner_keys(
        tmp_path,
        sim="ghdl",
        sim_version_text="GHDL 5",
        wall_ms=3,
        command="PYTHONPATH=lib/tbf/py python3 -m tbf run tb_demo --sim ghdl",
        error="simulator exit 2, no tbf_summary.json",
    )
    assert merged["totals"] is None
    assert "simulator exit 2" in merged["error"]
    assert merged["runner"] == "tbf-cli"
    assert (tmp_path / "tbf_summary.json").is_file()


def _run_tbf(args: list[str]) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["HOME"] = sim_home()
    env["PYTHONPATH"] = str(tbf_lib_dir() / "py")
    return subprocess.run(
        [sys.executable, "-m", "tbf", *args],
        cwd=str(REPO),
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )


@pytest.mark.parametrize("sim", sim_params())
def test_llm_and_json_formats(sim, tmp_path):
    if not have(sim):
        pytest.skip(f"{sim} is not available")
    # Own workdirs: the default build/tbf-run/<sim>/tb_tbf_core is shared with
    # other tests in this process, and a leftover compile there turns --format json into a diag payload.
    fail_wd = tmp_path / "fail"
    pass_wd = tmp_path / "ok"
    failed = _run_tbf(
        ["run", "tb_tbf_core", "--sim", sim, "-g", "g_FAIL=1", "--format", "llm", "--workdir", str(fail_wd)]
    )
    assert failed.returncode == 1, failed.stderr
    lines = failed.stdout.splitlines()
    assert 8 <= len(lines) <= 15
    assert any(line.startswith("repro:") and "g_FAIL=1" in line for line in lines)
    assert all(not line.startswith("** ") and not line.startswith(sim) for line in lines)
    assert failed.stderr == "" or not any(line.startswith("** ") for line in failed.stderr.splitlines())
    parsed = _run_tbf(
        ["run", "tb_tbf_core", "--sim", sim, "--format", "json", "--workdir", str(pass_wd)]
    )
    assert parsed.returncode == 0, parsed.stderr
    data = json.loads(parsed.stdout)
    assert data["sim"] == sim
    assert list(parsed.stdout.strip().splitlines())[0].lstrip().startswith("{")
    work = pass_wd / "tbf_summary.json"
    on_disk = json.loads(work.read_text(encoding="utf-8"))
    assert "repro_cmd" in on_disk
    assert on_disk["sim_version"]
    assert on_disk["schema_version"] == 2
    assert f"--sim {sim}" in on_disk["repro_cmd"]


def test_fork_fail_records_wave_file():
    # fork: default run writes fail.fst with a 20 us wave-on-error window; Questa writes fail.vcd only when a wave was requested.
    fork = get_sim("fork")
    if not fork.available():
        pytest.skip(f"fork nvc is not available ({fork.binary})")
    proc = _run_tbf(
        ["run", "tb_tbf_core", "--sim", "fork", "-g", "g_FAIL=1", "--format", "json"]
    )
    assert proc.returncode == 1, proc.stderr + proc.stdout
    data = json.loads(proc.stdout)
    wave = data["artifacts"]["wave_file"]
    assert isinstance(wave, str) and wave.endswith("fail.fst")
    assert data["artifacts"]["wave_window_ns"] == 20000
    assert Path(wave).is_file()
