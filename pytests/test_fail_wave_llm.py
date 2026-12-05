"""Failing ``--format llm`` keeps a wave and prints ``evt:``. A pass does not.

No waveform viewer is required. Simulator cases skip when that simulator
is not installed.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

import pytest

from _tbf_cli_util import have, run_tbf, sim_params
from tbf.cli import (
    _WAVE_FAIL_ONLY,
    _WAVE_REQUEST,
    _WAVE_SETTLED,
    _arm_wave_request,
    _wave_artifact,
    _work_commands,
    clip_events_for_fail,
    format_llm,
    wave_path_for,
)


class _Sim:
    def __init__(self, name: str, binary: str | None = None) -> None:
        self.name = name
        self.binary = binary or name

    def _tool(self, tool: str) -> str:
        return tool


def _reset_wave() -> None:
    _WAVE_FAIL_ONLY.set(False)
    _WAVE_SETTLED.set(False)


def _resolved(work: str, name: str) -> str:
    return os.fspath((Path(work) / name).resolve())


def _evt_ns(line: str) -> int | None:
    parts = line.split()
    if len(parts) < 2 or not parts[1].endswith("ns"):
        return None
    try:
        return int(parts[1][:-2])
    except ValueError:
        return None


def test_format_llm_prints_wave_and_evt_inside_the_cap():
    data = {
        "totals": {"tests": 1, "checks": 4, "failures": 1},
        "failures": [
            {"test": "mon", "task": "", "t_ns": 1000, "what": "eq", "expected": "0", "actual": "1", "msg": "trip"}
        ],
        "first_fail_ns": 1000,
        "sim": "nvc",
        "wall_ms": 12,
        "repro_cmd": "python3 -m tbf run tb_tbf_mon --sim nvc -g g_FAIL=1",
        "recent_events": [{"t_ns": 1000, "test": "mon", "msg": "fail"}],
        "artifacts": {
            "workdir": "/tmp/tb_tbf_mon",
            "wave_file": "/tmp/tb_tbf_mon/fail.fst",
            "wave_window_ns": 20000,
        },
        "evt": [
            {"t_ns": 1000, "src": "forbid_bad", "kind": "trip"},
            {"t_ns": 1010, "src": "forbid_bad", "kind": "trip"},
        ],
    }
    text = format_llm(data, "tb_tbf_mon")
    lines = text.splitlines()
    assert any(line.startswith("wave: /tmp/tb_tbf_mon/fail.fst") for line in lines)
    assert any(line.startswith("evt: 1000ns forbid_bad trip") for line in lines)
    assert any(line.startswith("repro: ") for line in lines)
    assert any(line.startswith("summary: ") for line in lines)
    assert len(lines) <= 18

    alt = dict(data)
    alt.pop("evt")
    alt["events"] = data["evt"]
    assert any(line.startswith("evt: ") for line in format_llm(alt, "tb_tbf_mon").splitlines())

    busy = dict(data)
    busy["failures"] = [
        {"test": f"t{i}", "task": "", "t_ns": i, "what": "eq", "expected": "1", "actual": "0", "msg": "x"}
        for i in range(3)
    ]
    busy["recent_events"] = [{"t_ns": i, "test": "t", "msg": f"ev{i}"} for i in range(5)]
    busy["evt"] = [{"t_ns": 1000 + i, "src": "forbid_bad", "kind": "trip"} for i in range(5)]
    busy["causal_cone"] = {
        "signal": "dut:tick",
        "events": [
            {"signal": "tick", "file": "/work/timer_mini.vhd", "line": 63, "old": "0", "new": "1", "time_ps": 1, "delta": 0},
            {"signal": "en", "file": "/work/timer_mini.vhd", "line": 40, "old": "0", "new": "1", "time_ps": 2, "delta": 0},
            {"signal": "clk", "file": "/work/tb.vhd", "line": 12, "old": "0", "new": "1", "time_ps": 3, "delta": 0},
        ],
    }
    busy_lines = format_llm(busy, "tb_tbf_mon").splitlines()
    assert len(busy_lines) <= 18
    assert any(line.startswith("wave:") for line in busy_lines)
    assert any(line.startswith("evt:") for line in busy_lines)
    assert any(line.startswith("repro:") for line in busy_lines)
    assert any(line.startswith("summary:") for line in busy_lines)
    assert any(line.startswith("cone:") for line in busy_lines)


def test_format_llm_pass_is_one_line_without_wave():
    data = {
        "totals": {"tests": 1, "checks": 2, "failures": 0, "passed_tests": 1},
        "failures": [],
        "first_fail_ns": -1,
        "sim": "nvc",
        "wall_ms": 5,
        "artifacts": {"workdir": "/tmp/tb_tbf_core", "wave_file": None, "wave_window_ns": None},
    }
    text = format_llm(data, "tb_tbf_core")
    assert text == "PASS tb_tbf_core sim=nvc tests=1 checks=2 wall_ms=5\n"
    assert "wave:" not in text
    assert len(text.splitlines()) == 1


def test_clip_events_keeps_rows_near_first_fail(tmp_path: Path):
    rows = [
        {"t_ns": "10", "src": "early", "kind": "ok", "value": 0, "blob_id": 0},
        {"t_ns": "1000", "src": "forbid_bad", "kind": "trip", "value": 1, "blob_id": 0},
        {"t_ns": "50000", "src": "late", "kind": "trip", "value": 0, "blob_id": 0},
    ]
    path = tmp_path / "tbf_events.jsonl"
    path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
    clipped = clip_events_for_fail(tmp_path, 1000)
    assert [item["src"] for item in clipped] == ["early", "forbid_bad"]
    assert clipped[1]["kind"] == "trip"
    assert clipped[1]["t_ns"] == 1000


def test_llm_arms_a_dump_and_pass_discards_it(tmp_path: Path):
    _reset_wave()
    args = argparse.Namespace(wave=None, gui=False, triage=False, format="llm", no_wave_on_fail=False, wave_on_fail=False)
    try:
        assert _arm_wave_request(args) is None
        assert _WAVE_FAIL_ONLY.get() is True
        work = "/tmp/tbf-llm-wave"
        _cmds, nvc = _work_commands(_Sim("nvc"), ["a.vhd"], "tb_x", {}, None, work)
        _cmds, ghdl = _work_commands(_Sim("ghdl"), ["a.vhd"], "tb_x", {}, None, work)
        _cmds, fork = _work_commands(_Sim("fork"), ["a.vhd"], "tb_x", {}, None, work)
        assert f"--wave={_resolved(work, 'fail.fst')}" in nvc
        assert "--wave-on-error" not in " ".join(nvc)
        assert f"--wave={_resolved(work, 'fail.ghw')}" in ghdl
        assert f"--wave={_resolved(work, 'fail.fst')}" in fork
        assert "--wave-on-error=20us" in fork

        passed = tmp_path / "pass"
        passed.mkdir()
        (passed / "tbf_summary.json").write_text(
            json.dumps({"totals": {"tests": 1, "checks": 1, "failures": 0}, "failures": [], "first_fail_ns": -1}),
            encoding="utf-8",
        )
        wave = passed / "fail.fst"
        wave.write_bytes(b"fst")
        recorded, window = _wave_artifact("nvc", passed)
        assert recorded is None and window is None
        assert not wave.is_file()
        assert wave_path_for("nvc", passed) is None

        failed = tmp_path / "fail"
        failed.mkdir()
        (failed / "tbf_summary.json").write_text(
            json.dumps({"totals": {"tests": 1, "checks": 1, "failures": 1}, "failures": [{"test": "mon"}], "first_fail_ns": 1000}),
            encoding="utf-8",
        )
        kept = failed / "fail.fst"
        kept.write_bytes(b"fst")
        recorded, window = _wave_artifact("nvc", failed)
        assert recorded == str(kept.resolve())
        assert window == 20000
        assert kept.is_file()
    finally:
        _reset_wave()


def test_explicit_wave_on_pass_is_kept(tmp_path: Path):
    _reset_wave()
    token = _WAVE_REQUEST.set("")
    try:
        (tmp_path / "tbf_summary.json").write_text(
            json.dumps({"totals": {"tests": 1, "checks": 1, "failures": 0}, "failures": []}),
            encoding="utf-8",
        )
        wave = tmp_path / "fail.fst"
        wave.write_bytes(b"fst")
        recorded, window = _wave_artifact("nvc", tmp_path)
        assert recorded == str(wave.resolve())
        assert window is None
        assert wave.is_file()
    finally:
        _WAVE_REQUEST.reset(token)
        _reset_wave()


def test_no_wave_on_fail_disables_the_llm_default():
    _reset_wave()
    try:
        human = argparse.Namespace(wave=None, gui=False, triage=False, format="human")
        assert _arm_wave_request(human) is None
        assert _WAVE_FAIL_ONLY.get() is False
        off = argparse.Namespace(
            wave=None, gui=False, triage=False, format="llm", no_wave_on_fail=True, wave_on_fail=False
        )
        assert _arm_wave_request(off) is None
        assert _WAVE_FAIL_ONLY.get() is False
        forced = argparse.Namespace(
            wave=None, gui=False, triage=False, format="human", no_wave_on_fail=False, wave_on_fail=True
        )
        assert _arm_wave_request(forced) is None
        assert _WAVE_FAIL_ONLY.get() is True
    finally:
        _reset_wave()


def _summary(work: Path) -> dict:
    return json.loads((work / "tbf_summary.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("sim", sim_params())
def test_llm_fail_keeps_wave_and_prints_evt(sim: str, tmp_path: Path):
    if not have(sim):
        pytest.skip(f"{sim} is not available")
    work = tmp_path / sim
    proc = run_tbf(
        [
            "run",
            "tb_tbf_mon",
            "-g",
            "g_FAIL=1",
            "--sim",
            sim,
            "--format",
            "llm",
            "--no-memo",
            "--workdir",
            str(work),
        ]
    )
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "tbf: gui:" not in proc.stderr
    lines = proc.stdout.splitlines()
    assert any(line.startswith("wave:") for line in lines), proc.stdout
    evt = [line for line in lines if line.startswith("evt:")]
    assert evt, proc.stdout
    assert any("trip" in line for line in evt), proc.stdout
    assert len(lines) <= 18
    assert any(line.startswith("repro:") for line in lines)
    assert any(line.startswith("summary:") for line in lines)
    data = _summary(work)
    wave = data["artifacts"]["wave_file"]
    assert isinstance(wave, str) and wave
    assert Path(wave).is_file() and Path(wave).stat().st_size > 0
    assert data["artifacts"]["wave_window_ns"] == 20000
    focus = data["first_fail_ns"]
    assert isinstance(focus, int) and focus >= 0
    assert any(_evt_ns(line) is not None and abs(_evt_ns(line) - focus) <= 10000 for line in evt), evt


@pytest.mark.parametrize("sim", sim_params())
def test_llm_pass_is_one_line_and_drops_the_wave(sim: str, tmp_path: Path):
    if not have(sim):
        pytest.skip(f"{sim} is not available")
    work = tmp_path / "pass" / sim
    proc = run_tbf(
        [
            "run",
            "tb_tbf_core",
            "--sim",
            sim,
            "--format",
            "llm",
            "--no-memo",
            "--workdir",
            str(work),
        ]
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert proc.stdout.endswith("\n")
    assert len(proc.stdout.splitlines()) == 1
    assert proc.stdout.startswith("PASS ")
    assert "wave:" not in proc.stdout
    assert "tbf: gui:" not in proc.stderr
    data = _summary(work)
    assert not data.get("artifacts", {}).get("wave_file")

    kept = tmp_path / "explicit" / sim
    explicit = run_tbf(
        [
            "run",
            "tb_tbf_core",
            "--sim",
            sim,
            "--format",
            "llm",
            "--wave",
            "--no-memo",
            "--workdir",
            str(kept),
        ]
    )
    assert explicit.returncode == 0, explicit.stdout + explicit.stderr
    saved = _summary(kept)["artifacts"]["wave_file"]
    assert isinstance(saved, str) and Path(saved).is_file()
