"""End-to-end UX tests across legacy, VUnit (auto-shim), native tbf, init, hints, and --watch."""

from __future__ import annotations

from pathlib import Path

import pytest

from _tbf_cli_util import have, run_tbf
from tbf.human_fmt import format_card

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("sim", ["nvc", "ghdl"])
def test_zero_flag_vunit_auto_shim(sim: str, tmp_path: Path) -> None:
    """A VUnit bench runs with ZERO --src adapters/vunit_compat/... flags."""
    if not have(sim):
        pytest.skip(f"{sim} not available")
    tb = tmp_path / "tb_auto_vunit.vhd"
    tb.write_text(
        """\
library vunit_lib;
context vunit_lib.vunit_context;

entity tb_auto_vunit is
  generic (runner_cfg : string := runner_cfg_default);
end entity;

architecture sim of tb_auto_vunit is
begin
  main : process
  begin
    test_runner_setup(runner, runner_cfg);
    check_equal(2 + 2, 4, "math");
    test_runner_cleanup(runner);
    wait;
  end process;
end architecture;
""",
        encoding="utf-8",
    )
    work = tmp_path / "work"
    proc = run_tbf(
        [
            "run",
            "tb_auto_vunit",
            "--sim",
            sim,
            "--workdir",
            str(work),
            "--format",
            "card",
            "--src",
            str(tb),
        ]
    )
    blob = proc.stdout + proc.stderr
    assert proc.returncode == 0, blob
    assert "PASS  tb_auto_vunit" in blob


def test_gen_init_and_legacy_project(tmp_path: Path) -> None:
    """`tbf gen init` bootstraps a plain legacy VHDL project and `tbf run` passes."""
    if not have("nvc") and not have("ghdl"):
        pytest.skip("no simulator available")
    sim = "nvc" if have("nvc") else "ghdl"
    (tmp_path / "rtl").mkdir()
    (tmp_path / "tb").mkdir()
    (tmp_path / "rtl" / "inv.vhd").write_text(
        """\
library ieee;
use ieee.std_logic_1164.all;
entity inv is port (a : in std_logic; y : out std_logic); end entity;
architecture rtl of inv is begin y <= not a; end architecture;
""",
        encoding="utf-8",
    )
    (tmp_path / "tb" / "tb_inv.vhd").write_text(
        """\
library ieee;
use ieee.std_logic_1164.all;
entity tb_inv is end entity;
architecture sim of tb_inv is
  signal a : std_logic := '0';
  signal y : std_logic;
begin
  u : entity work.inv port map (a => a, y => y);
  process begin
    wait for 10 ns;
    assert y = '1' report "expected 1" severity error;
    a <= '1';
    wait for 10 ns;
    assert y = '0' report "expected 0" severity error;
    wait;
  end process;
end architecture;
""",
        encoding="utf-8",
    )
    p_init = run_tbf(["gen", "init", "--dir", str(tmp_path), "--sim", sim])
    assert p_init.returncode == 0, p_init.stdout + p_init.stderr
    assert (tmp_path / ".tbf.yaml").is_file()

    p_run = run_tbf(
        [
            "run",
            "tb_inv",
            "--sim",
            sim,
            "--workdir",
            str(tmp_path / "work"),
            "--format",
            "card",
            "--src",
            str(tmp_path / "rtl" / "inv.vhd"),
            "--src",
            str(tmp_path / "tb" / "tb_inv.vhd"),
        ]
    )
    blob = p_run.stdout + p_run.stderr
    assert p_run.returncode == 0, blob
    assert "PASS  tb_inv" in blob


def test_clean_error_and_missing_unit_hint(tmp_path: Path, monkeypatch) -> None:
    """format_card skips caret-only lines and hints where a missing VHDL unit lives."""
    (tmp_path / "rtl").mkdir()
    (tmp_path / "rtl" / "eth_pkg.vhd").write_text("package eth_pkg is end package;\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    out = format_card(
        {"error": "| ^^^^^^^^^^^^^^^^^^^^^^^^^^^^", "totals": None},
        raw_log="** Error: cannot find unit eth_pkg in library work\n| ^^^^^^^^^^^^^^^^^^^^^^^^^^^^\n",
        tb="tb_eth",
        sim="nvc",
        wall_ms=50,
    )
    assert "ERROR  tb_eth" in out
    assert "cannot find unit eth_pkg" in out
    assert "rtl/eth_pkg.vhd" in out


def test_watch_once_mode(tmp_path: Path) -> None:
    """`tbf run --watch-once` runs one watch cycle with --format card and exits 0."""
    if not have("nvc") and not have("ghdl"):
        pytest.skip("no simulator available")
    sim = "nvc" if have("nvc") else "ghdl"
    tb = ROOT / "examples" / "tb_tbf_axil_slave.vhd"
    proc = run_tbf(
        [
            "run",
            "tb_tbf_axil_slave",
            "--sim",
            sim,
            "--workdir",
            str(tmp_path / "work"),
            "--src",
            str(tb),
            "--watch-once",
        ]
    )
    blob = proc.stdout + proc.stderr
    assert proc.returncode == 0, blob
    assert "[tbf watch #1]" in blob
    assert "PASS  tb_tbf_axil_slave" in blob


def test_auto_shim_ignores_vunit_in_comments(tmp_path: Path) -> None:
    """A comment mentioning `library vunit_lib;` must NOT trigger shim injection."""
    from tbf.cli import _split_vunit_compat_sources

    f = tmp_path / "tb_plain.vhd"
    f.write_text("-- Note: previously used library vunit_lib;\nentity tb_plain is end;\n", encoding="utf-8")
    work, extra = _split_vunit_compat_sources([str(f)])
    assert work == [str(f)]
    assert extra == []


def test_gen_init_refuses_overwrite_without_force(tmp_path: Path) -> None:
    """`tbf gen init` protects existing .tbf.yaml unless --force is passed."""
    p1 = run_tbf(["gen", "init", "--dir", str(tmp_path), "--sim", "ghdl"])
    assert p1.returncode == 0
    p2 = run_tbf(["gen", "init", "--dir", str(tmp_path), "--sim", "nvc"])
    assert p2.returncode == 1
    assert "already exists" in p2.stdout + p2.stderr
    p3 = run_tbf(["gen", "init", "--dir", str(tmp_path), "--sim", "nvc", "--force"])
    assert p3.returncode == 0
    assert "sim: nvc" in (tmp_path / ".tbf.yaml").read_text(encoding="utf-8")


def test_format_card_handles_malformed_and_empty_inputs() -> None:
    """format_card never crashes on None, empty failures, or X/U vectors."""
    out1 = format_card(None, tb="tb_empty", sim="nvc")
    assert "ERROR  tb_empty" in out1

    out2 = format_card(
        {
            "suite": "tb_x",
            "result": "FAIL",
            "totals": {"checks": 1, "failures": 1},
            "failures": [{"test": "t", "t_ns": 10, "what": "x_val", "expected": "0x00FF", "actual": "0x00XX"}],
        },
        sim="nvc",
    )
    assert "0x00XX" in out2
    assert "^^^^_^^^^" in out2


def test_zero_arg_tbf_run_in_external_project(tmp_path: Path) -> None:
    """Zero-arg `tbf run` in an external directory with no .tbf.yaml discovers and runs all tbs."""
    import os
    import subprocess
    import sys

    if not have("nvc") and not have("ghdl"):
        pytest.skip("no simulator available")
    sim = "nvc" if have("nvc") else "ghdl"
    (tmp_path / "rtl").mkdir()
    (tmp_path / "tb").mkdir()
    (tmp_path / "rtl" / "buf.vhd").write_text(
        "library ieee; use ieee.std_logic_1164.all;\n"
        "entity buf is port (a : in std_logic; y : out std_logic); end entity;\n"
        "architecture rtl of buf is begin y <= a; end architecture;\n",
        encoding="utf-8",
    )
    (tmp_path / "tb" / "tb_buf_legacy.vhd").write_text(
        "library ieee; use ieee.std_logic_1164.all;\n"
        "entity tb_buf_legacy is end entity;\n"
        "architecture sim of tb_buf_legacy is\n"
        "  signal a : std_logic := '1'; signal y : std_logic;\n"
        "begin\n"
        "  u : entity work.buf port map (a => a, y => y);\n"
        "  process begin wait for 5 ns; assert y = '1' severity error; wait; end process;\n"
        "end architecture;\n",
        encoding="utf-8",
    )
    (tmp_path / "tb" / "tb_vunit_zero.vhd").write_text(
        "library vunit_lib; context vunit_lib.vunit_context;\n"
        "entity tb_vunit_zero is generic (runner_cfg : string := runner_cfg_default); end entity;\n"
        "architecture sim of tb_vunit_zero is begin\n"
        "  main : process begin test_runner_setup(runner, runner_cfg);\n"
        "  check_equal(7, 7, \"seven\"); test_runner_cleanup(runner); wait; end process;\n"
        "end architecture;\n",
        encoding="utf-8",
    )

    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "py")
    env.pop("TBF_PROJECT_ROOT", None)
    proc = subprocess.run(
        [sys.executable, "-m", "tbf", "run", "--sim", sim, "--format", "json"],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    import json

    data = json.loads(proc.stdout)
    assert data["status"] == "PASS"
    assert data["passed"] == 2
    assert {r["tb"] for r in data["results"]} == {"tb_buf_legacy", "tb_vunit_zero"}


def test_watch_affected_benches_dag_filter(tmp_path: Path) -> None:
    """affected_benches() maps an RTL edit only to testbenches that depend on it."""
    from tbf.commands.watch import affected_benches

    (tmp_path / "rtl").mkdir()
    (tmp_path / "tb").mkdir()
    dut_a = tmp_path / "rtl" / "dut_a.vhd"
    dut_a.write_text("entity dut_a is port (x : in bit); end entity;\narchitecture r of dut_a is begin end;\n", encoding="utf-8")
    dut_b = tmp_path / "rtl" / "dut_b.vhd"
    dut_b.write_text("entity dut_b is port (x : in bit); end entity;\narchitecture r of dut_b is begin end;\n", encoding="utf-8")
    (tmp_path / "tb" / "tb_a.vhd").write_text(
        "entity tb_a is end entity;\narchitecture s of tb_a is signal w : bit; begin u : entity work.dut_a port map (x => w); end;\n",
        encoding="utf-8",
    )
    (tmp_path / "tb" / "tb_b.vhd").write_text(
        "entity tb_b is end entity;\narchitecture s of tb_b is signal w : bit; begin u : entity work.dut_b port map (x => w); end;\n",
        encoding="utf-8",
    )
    assert affected_benches([dut_a], tmp_path) == ["tb_a"]
    assert affected_benches([dut_b], tmp_path) == ["tb_b"]


def test_env_doctor_diagnostics_fields() -> None:
    """`tbf env doctor --format json` exposes probe, osvvm, viewers, nvc_lib, and hints cleanly."""
    import json
    import shutil

    proc = run_tbf(["env", "doctor", "--format", "json"])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    data = json.loads(proc.stdout)
    assert "sims" in data and "netlist" in data
    assert "probe" in data and "available" in data["probe"]
    assert "osvvm" in data and "available" in data["osvvm"]
    assert "viewers" in data and "surfer" in data["viewers"]
    assert "nvc_lib" in data and "ok" in data["nvc_lib"]
    if shutil.which("nvc"):
        assert data["nvc_lib"]["ok"] is True
    fl = data["sims"].get("forkline") or {}
    if fl.get("available"):
        assert "tbf_abi_v1" in fl
    assert "hints" in data and isinstance(data["hints"], list)


