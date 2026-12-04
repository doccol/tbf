"""Regression tests for the open P2/P3 findings in REVIEW_QUESTA.md (no simulator needed)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


# --- 1. missing tbf_finish -> runtime no_summary, not a compile diagnostic ---

_QUESTA_NOFINISH = """\
# Loading work.tb_rv_nofinish(sim)#1
# run -all
# --- TEST tb_rv_nofinish.one (test_seed=139973)
#  quit -f
# End time: 20:03:35 on Dec 04,2026, Elapsed time: 0:00:05
# Errors: 0, Warnings: 0
"""


def test_missing_finish_is_no_summary_not_compile_error(tmp_path: Path) -> None:
    from tbf.cli import NO_SUMMARY_ERROR, merge_runner_keys

    data = merge_runner_keys(
        tmp_path,
        sim="questa",
        sim_version_text="",
        wall_ms=1,
        command="x",
        error="elaborate:error: Errors: 0, Warnings: 0",
        log_text=_QUESTA_NOFINISH,
    )
    assert data["reason"] == "no_summary"
    assert data["error"] == NO_SUMMARY_ERROR
    assert "missing tbf_finish" in data["error"]
    assert "compile_diagnostics" not in data
    from tbf._common import read_verdict

    assert read_verdict(tmp_path)["status"] == "FAIL"


def test_real_compile_error_still_parsed(tmp_path: Path) -> None:
    from tbf.cli import merge_runner_keys

    log = "** Error: C:/x/tb.vhd(12): (vcom-1136) Unknown identifier \"foo\".\n"
    data = merge_runner_keys(
        tmp_path, sim="questa", sim_version_text="", wall_ms=1, command="x", error=None, log_text=log
    )
    assert data.get("reason") != "no_summary"
    assert data["compile_diagnostics"]["total_errors"] >= 1


# --- 2. no hard-coded /workspace defaults ---

def test_no_workspace_defaults_in_code() -> None:
    for rel in ("py/tbf_cosim/sims.py", "py/tbf/formal.py"):
        assert "/workspace/" not in (ROOT / rel).read_text(encoding="utf-8"), rel


def test_fork_not_configured_without_env(monkeypatch) -> None:
    from tbf_cosim.sims import ForkSim

    monkeypatch.delenv("TBF_FORK_NVC", raising=False)
    sim = ForkSim()
    assert sim.binary == ""
    assert not sim.available()


def test_env_sims_reports_fork_not_configured(monkeypatch) -> None:
    from tbf.commands.env import _sim_rows

    monkeypatch.delenv("TBF_FORK_NVC", raising=False)
    rows = {name: line for name, _rec, line in _sim_rows()}
    assert "not configured" in rows["fork"] and "TBF_FORK_NVC" in rows["fork"]


def test_find_sby_env(tmp_path: Path, monkeypatch) -> None:
    from tbf import formal

    sby = tmp_path / "bin" / "sby"
    sby.parent.mkdir()
    sby.write_text("")
    monkeypatch.setenv("OSS_CAD_SUITE", str(tmp_path))
    monkeypatch.delenv("TBF_SBY", raising=False)
    assert formal.find_sby_bin() == str(sby)
    monkeypatch.setenv("TBF_SBY", str(sby))
    assert formal.find_sby_bin() == str(sby)


# --- 3. repro_cmd on Windows ---

def test_format_repro_windows_and_posix(monkeypatch) -> None:
    from tbf._common import format_repro

    monkeypatch.setenv("TBF_PROJECT_ROOT", r"C:\proj root")
    win = format_repro(["run", "tb_x", "--sim", "nvc"], pythonpath="py", windows=True)
    assert 'set "TBF_PROJECT_ROOT=C:\\proj root" && ' in win
    assert 'set "PYTHONPATH=py" && ' in win
    assert " -m tbf run tb_x --sim nvc" in win
    # Windows uses sys.executable, which may end in python3 on a POSIX host.
    assert "python3 -m tbf" not in win.replace(sys.executable, "PY")
    posix = format_repro(["run", "tb_x", "--sim", "nvc"], pythonpath="py", windows=False)
    assert posix.startswith("'TBF_PROJECT_ROOT=C:\\proj root' PYTHONPATH=py python3 -m tbf run tb_x")
    monkeypatch.delenv("TBF_PROJECT_ROOT")
    assert format_repro(["run", "t"], pythonpath="py", windows=False) == "PYTHONPATH=py python3 -m tbf run t"


# --- 4. Questa path: QUESTA_DIR, then QDIR, then PATH; bat has no E:\ default ---

def test_find_questa_order(tmp_path: Path, monkeypatch) -> None:
    from tbf_cosim.sims import _find_questa

    a = tmp_path / "a"
    b = tmp_path / "b"
    onpath = tmp_path / "p"
    for d in (a, b, onpath):
        d.mkdir()
    exe = "vsim.exe" if os.name == "nt" else "vsim"
    for d in (a, b, onpath):
        f = d / exe
        f.write_text("")
        f.chmod(0o755)
    monkeypatch.setenv("PATH", str(onpath))
    monkeypatch.setenv("QUESTA_DIR", str(a))
    monkeypatch.setenv("QDIR", str(b))
    assert _find_questa() == str(a / exe)
    monkeypatch.delenv("QUESTA_DIR")
    assert _find_questa() == str(b / exe)
    monkeypatch.delenv("QDIR")
    assert Path(_find_questa() or "").parent == onpath


def test_questa_bat_uses_questa_dir_and_no_e_drive() -> None:
    bat = (ROOT / "questa" / "Run-TbfQuesta.bat").read_text(encoding="utf-8", errors="replace")
    assert "E:\\altera" not in bat
    assert "QUESTA_DIR" in bat
    assert "%%~dp$PATH:P" in bat


# --- 5. Windows hints / probe ---

def test_rel_display_forward_slashes(tmp_path: Path) -> None:
    from tbf.compile_diag import _rel_display

    f = tmp_path / "rtl" / "eth_pkg.vhd"
    f.parent.mkdir()
    f.write_text("")
    assert _rel_display(str(f), tmp_path) == "rtl/eth_pkg.vhd"
    assert _rel_display("rtl\\eth_pkg.vhd", None) == "rtl/eth_pkg.vhd"


def test_probe_argv_runs_script_via_interpreter(tmp_path: Path) -> None:
    from tbf.probe_bridge import probe_argv

    script = tmp_path / "probe"
    script.write_text("#!/usr/bin/env python3\nprint('x')\n")
    assert probe_argv(script, windows=True) == [sys.executable, str(script)]
    assert probe_argv(script, windows=False) == [str(script)]
    exe = tmp_path / "probe.exe"
    exe.write_bytes(b"MZ")
    assert probe_argv(exe, windows=True) == [str(exe)]


def test_project_root_isolated() -> None:
    assert "TBF_PROJECT_ROOT" not in os.environ


# --- 7. P3 ---

def test_warn_duplicate_runs(capsys) -> None:
    from tbf.cli import warn_duplicate_runs

    assert warn_duplicate_runs(["a", "b", "a"], "tb_x") == ["a"]
    err = capsys.readouterr().err
    assert "duplicate test name 'a' in tb_x" in err
    assert warn_duplicate_runs(["a", "b"], "tb_x") == []


def test_legacy_stop_time_without_asserts_warns() -> None:
    from tbf.legacy import parse_legacy_transcript

    rc, summary = parse_legacy_transcript("simulation stopped by --stop-time\n", 0, "tb_free", stop_time="1 us")
    assert rc == 0 and summary["totals"]["failures"] == 0
    assert summary["warning"].startswith("no_assert:")
    _rc, quiet = parse_legacy_transcript("", 0, "tb_free")
    assert "warning" not in quiet


def test_vendor_banner_filter() -> None:
    from tbf.cli import is_vendor_banner

    assert is_vendor_banner("# //  Questa Altera Starter FPGA Edition-64\n")
    assert is_vendor_banner("# //\n")
    assert not is_vendor_banner("# --- TEST tb.one\n")
    assert not is_vendor_banner("TBF FAIL x\n")


def test_check_match_declared_and_watchdog_ns() -> None:
    pkg = (ROOT / "src" / "tbf_pkg.vhd").read_text(encoding="utf-8")
    assert "procedure check_match (actual : std_logic_vector; expected : std_logic_vector; what : string" in pkg
    assert "std_match(actual, expected)" in pkg
    assert '"watchdog expired after " & f_ns_img(limit) & " ns"' in pkg


def test_rand_pkg_no_64bit_to_integer() -> None:
    text = (ROOT / "src" / "tbf_rand_pkg.vhd").read_text(encoding="utf-8")
    assert "to_integer(prod mod" not in text
    assert "to_integer(resize(prod mod to_unsigned(2147483398, 64), 31))" in text


# --- 8. CLI ---

def _tbf(*args: str) -> subprocess.CompletedProcess:
    env = dict(os.environ, PYTHONPATH=str(ROOT / "py"))
    return subprocess.run([sys.executable, "-m", "tbf", *args], capture_output=True, text=True, env=env, cwd=ROOT)


def test_tbf_version() -> None:
    from tbf import __version__

    proc = _tbf("--version")
    assert proc.returncode == 0
    assert proc.stdout.strip() == f"tbf {__version__}"


def test_run_help_strings() -> None:
    out = _tbf("run", "--help").stdout
    assert "set a top-level generic" in out
    assert "extra VHDL source" in out
    assert "run directory" in out


def test_vendor_lib_hint_says_libraries() -> None:
    text = (ROOT / "py" / "tbf" / "compile_diag.py").read_text(encoding="utf-8")
    assert "'libs:'" not in text and "'libraries:' in .tbf.yaml" in text


def test_pyproject_test_extras() -> None:
    import tomllib

    for rel in ("pyproject.toml", "py/pyproject.toml"):
        extras = tomllib.loads((ROOT / rel).read_text(encoding="utf-8"))["project"]["optional-dependencies"]
        assert any(d.startswith("pytest") for d in extras["test"]), rel
        assert any(d.startswith("PyYAML") for d in extras["test"]), rel
        assert "numpy" in extras["dev"], rel
