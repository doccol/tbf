"""``tbf run --wave`` requests a wave path; ``--gui`` builds a viewer command.

The viewer binary is not required. A missing Surfer or GTKWave prints the
command and does not fail the run. Simulator cases skip when that simulator
is not installed. Questa is not required.
"""

from __future__ import annotations

import json
import os
from pathlib import Path, PureWindowsPath

import pytest

from _tbf_cli_util import have, run_tbf
from tbf.cli import (
    _WAVE_REQUEST,
    _questa_tcl_path,
    _work_commands,
    build_viewer_command,
    gui_focus,
    open_wave_gui,
)


class _Sim:
    def __init__(self, name: str, binary: str | None = None) -> None:
        self.name = name
        self.binary = binary or name

    def _tool(self, tool: str) -> str:
        return tool


def _arm(raw: str):
    return _WAVE_REQUEST.set(raw)


def test_gui_focus_time_zero_without_cone():
    has_cone, ns = gui_focus({"first_fail_ns": 120, "totals": {"failures": 1}})
    assert has_cone is False
    assert ns == 0


def test_gui_focus_near_first_fail_when_cone_present():
    summary = {
        "first_fail_ns": 120,
        "causal_cone": {
            "signal": "dut:tick",
            "depth": 1,
            "events": [{"signal": ":tb:dut:tick", "line": 4}],
        },
    }
    has_cone, ns = gui_focus(summary)
    assert has_cone is True
    assert ns == 120
    cmd = build_viewer_command(Path("/tmp/fail.fst"), summary, viewer="surfer")
    text = " ".join(cmd.argv)
    assert "120ns" in text
    assert "zoom_to 0ns 1120ns" in text
    assert "variable_add dut:tick" in text
    assert "variable_add :tb:dut:tick" in text
    assert cmd.argv[0] == "surfer"
    assert cmd.argv[1] == os.fspath(Path("/tmp/fail.fst"))
    assert Path(cmd.argv[1]) == Path("/tmp/fail.fst")
    assert "-C" in cmd.argv


def test_gui_command_starts_at_time_zero_without_cone():
    summary = {"first_fail_ns": 40, "totals": {"failures": 1}}
    surfer = build_viewer_command(Path("/tmp/fail.fst"), summary, viewer="surfer")
    text = " ".join(surfer.argv)
    assert "goto_start" in text
    assert "cursor_set 0ns" in text
    assert "variable_add" not in text
    assert "40ns" not in text
    gtk = build_viewer_command(Path("/tmp/fail.ghw"), summary, viewer="gtkwave")
    assert gtk.argv[0] == "gtkwave"
    assert gtk.argv[1] == "-S"
    script = Path("/tmp/fail.ghw").parent / "tbf_gui.tcl"
    assert gtk.argv[2] == os.fspath(script)
    assert Path(gtk.argv[2]) == script
    assert Path(gtk.argv[3]) == Path("/tmp/fail.ghw")
    assert "setWindowStartTime 0ns" in gtk.script_text
    assert "setMarker 0ns" in gtk.script_text
    assert "addSignalsFromList" not in gtk.script_text


def test_open_wave_gui_skips_missing_viewer(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("TBF_WAVE_VIEWER", "surfer")
    monkeypatch.setattr("tbf.cli.shutil.which", lambda _name: None)
    wave = tmp_path / "fail.fst"
    wave.write_bytes(b"fst")
    summary = {
        "first_fail_ns": 80,
        "causal_cone": {"signal": "dut:tick", "events": []},
    }
    argv = open_wave_gui(wave, summary)
    err = capsys.readouterr().err
    assert argv[0] == "surfer"
    assert "80ns" in " ".join(argv)
    assert "tbf: gui:" in err
    assert "not installed" in err


def _run_argv(sim: _Sim, work: str) -> list[str]:
    _cmds, run = _work_commands(sim, ["a.vhd"], "tb_x", {}, None, work)
    return run


def _resolved(work: str, name: str) -> str:
    """Same absolute text ``wave_path_for`` puts on the simulator argv."""
    return os.fspath((Path(work) / name).resolve())


def test_wave_flag_requests_simulator_path(monkeypatch):
    """No simulator binary: the run argv is what ``--wave`` would execute."""
    monkeypatch.delenv("TBF_WAVE", raising=False)
    work = "/tmp/tbf-wave-unit"
    token = _arm("")
    try:
        nvc = _run_argv(_Sim("nvc"), work)
        ghdl = _run_argv(_Sim("ghdl"), work)
        fork = _run_argv(_Sim("fork"), work)
        questa = _run_argv(_Sim("questa", "vsim"), work)
    finally:
        _WAVE_REQUEST.reset(token)
    token = _arm("waves/out.vcd")
    try:
        ghdl_vcd = _run_argv(_Sim("ghdl"), work)
    finally:
        _WAVE_REQUEST.reset(token)

    assert f"--wave={_resolved(work, 'fail.fst')}" in nvc
    assert "--wave-on-error=20us" not in nvc
    assert f"--wave={_resolved(work, 'fail.ghw')}" in ghdl
    assert f"--wave={_resolved(work, 'fail.fst')}" in fork
    assert "--wave-on-error=20us" in fork
    do = questa[questa.index("-do") + 1]
    shown = _questa_tcl_path(_resolved(work, "fail.vcd"))
    assert f"vcd file {shown}" in do
    assert "run -all; quit -f" in do
    assert f"--vcd={_resolved(work, 'waves/out.vcd')}" in ghdl_vcd


def test_viewer_wave_path_matches_with_windows_separators():
    """Windows ``str(Path('/tmp/fail.fst'))`` is ``\\tmp\\fail.fst``.

    The viewer argv is that string. Path and PureWindowsPath compare it
    equal to the forward-slash form.
    """
    windows = os.fspath(PureWindowsPath("/tmp/fail.fst"))
    assert windows == "\\tmp\\fail.fst"
    assert PureWindowsPath(windows) == PureWindowsPath("/tmp/fail.fst")
    summary = {"totals": {"failures": 1}}
    cmd = build_viewer_command(Path("/tmp/fail.fst"), summary, viewer="surfer")
    assert Path(cmd.argv[1]) == Path("/tmp/fail.fst")
    assert PureWindowsPath(os.fspath(Path(cmd.argv[1]))) == PureWindowsPath("/tmp/fail.fst")
    script = os.fspath(PureWindowsPath("/tmp/fail.ghw").parent / "tbf_gui.tcl")
    assert script == "\\tmp\\tbf_gui.tcl"
    assert PureWindowsPath(script) == PureWindowsPath("/tmp/tbf_gui.tcl")


def test_fork_without_wave_flag_keeps_default(monkeypatch):
    monkeypatch.delenv("TBF_WAVE", raising=False)
    assert _WAVE_REQUEST.get() is None
    _cmds, run = _work_commands(_Sim("fork"), ["a.vhd"], "tb_x", {}, None, "/work")
    assert "--wave=fail.fst" in run
    assert "--wave-on-error=20us" in run


@pytest.mark.parametrize("sim", ["nvc", "ghdl"])
def test_wave_and_gui_command(sim: str, tmp_path: Path, monkeypatch):
    """Proves --wave writes a wave and --gui prints a viewer command.

    Skips when that simulator is not installed. The viewer is not launched.
    """
    if not have(sim):
        pytest.skip(f"{sim} is not available")
    monkeypatch.setenv("TBF_GUI_LAUNCH", "0")
    monkeypatch.setenv("TBF_WAVE_VIEWER", "surfer")
    work = tmp_path / sim
    proc = run_tbf(
        [
            "run",
            "tb_tbf_core",
            "--sim",
            sim,
            "-g",
            "g_FAIL=1",
            "--wave",
            "--gui",
            "--format",
            "json",
            "--workdir",
            str(work),
        ]
    )
    assert proc.returncode == 1, proc.stdout + proc.stderr
    data = json.loads(proc.stdout)
    wave = data["artifacts"]["wave_file"]
    assert isinstance(wave, str) and wave
    path = Path(wave)
    assert path.name == ("fail.ghw" if sim == "ghdl" else "fail.fst")
    assert path.is_file() and path.stat().st_size > 0, data["artifacts"]
    assert "tbf: gui:" in proc.stderr
    assert str(path) in proc.stderr
    assert "goto_start" in proc.stderr
    assert "cursor_set 0ns" in proc.stderr
    assert "not launched" in proc.stderr or "not installed" in proc.stderr


def test_nvc_failing_bench_wave_artifact(tmp_path: Path):
    """NVC: a failing bench with --wave leaves a wave file or a documented path."""
    if not have("nvc"):
        pytest.skip("nvc is not available")
    wave = tmp_path / "custom" / "fail.fst"
    proc = run_tbf(
        [
            "run",
            "tb_tbf_core",
            "--sim",
            "nvc",
            "-g",
            "g_FAIL=1",
            "--wave",
            str(wave),
            "--format",
            "json",
            "--workdir",
            str(tmp_path / "work"),
        ]
    )
    assert proc.returncode == 1, proc.stdout + proc.stderr
    data = json.loads(proc.stdout)
    recorded = data["artifacts"]["wave_file"]
    assert isinstance(recorded, str) and recorded
    assert Path(recorded) == wave.resolve()
    assert wave.is_file() and wave.stat().st_size > 0, recorded
