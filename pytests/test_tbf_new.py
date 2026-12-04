"""Entity parser and ``tbf new`` end-to-end runs."""

from __future__ import annotations

from tbf_cosim.sims import repo_root
from pathlib import Path

import pytest

from _tbf_cli_util import have, require_files, run_tbf, sim_params
from tbf.scaffold import parse_entity

ROOT = repo_root()


def test_parser_multi_name_and_generic_vector() -> None:
    ent = parse_entity(
        """
        entity wide is
          generic (
            g_W : positive := 8;
            g_A, g_B : integer := 1
          );
          port (
            -- both clocks
            i_Clk, s_clk : in std_logic; -- pair
            a, b : in std_logic_vector(g_W-1 downto 0);
            bus_in : in t_req;  -- record
            y : out std_logic
          );
        end entity wide;
        """
    )
    assert ent.name == "wide"
    assert [(g.name, g.default) for g in ent.generics] == [
        ("g_W", "8"),
        ("g_A", "1"),
        ("g_B", "1"),
    ]
    by = {p.name: p for p in ent.ports}
    assert by["a"].type == "std_logic_vector(g_W-1 downto 0)"
    assert by["b"].mode == "in"
    assert by["bus_in"].type == "t_req"
    assert ent.clocks == ["i_Clk", "s_clk"]


def test_parser_active_low_reset_and_no_clock() -> None:
    ent = parse_entity(
        """
        entity norst is
          port (
            i_Rst_n : in std_logic;
            din : in std_logic
          );
        end entity norst;
        """
    )
    assert ent.clocks == []
    assert ent.resets == [("i_Rst_n", True)]
    assert ent.wishbone == {}


def test_parser_wishbone_suffix_style() -> None:
    ent = parse_entity(
        """
        entity wb_periph is
          port (
            clk : in std_logic;
            rst : in std_logic;
            cyc_i : in std_logic;
            stb_i : in std_logic;
            we_i : in std_logic;
            addr_i : in std_logic_vector(7 downto 0);
            wdata_i : in std_logic_vector(31 downto 0);
            rdata_o : out std_logic_vector(31 downto 0);
            ack_o : out std_logic;
            sel_i : in std_logic_vector(3 downto 0);
            err_o : out std_logic;
            stall_o : out std_logic
          );
        end entity wb_periph;
        """
    )
    assert ent.wishbone["cyc"] == "cyc_i"
    assert ent.wishbone["wdata"] == "wdata_i"
    assert ent.wishbone["rdata"] == "rdata_o"
    assert ent.wishbone["ack"] == "ack_o"
    assert ent.wishbone["sel"] == "sel_i"
    assert ent.wishbone["err"] == "err_o"
    assert ent.wishbone["stall"] == "stall_o"
    assert ent.resets == [("rst", False)]
    assert ent.clocks == ["clk"]


def test_parser_axis_groups() -> None:
    ent = parse_entity(
        """
        entity stream is
          port (
            i_Clk : in std_logic;
            s_axis_tvalid : in std_logic;
            s_axis_tready : out std_logic;
            s_axis_tdata : in std_logic_vector(7 downto 0);
            s_axis_tlast : in std_logic;
            m_tvalid : out std_logic;
            m_tready : in std_logic;
            m_tdata : out std_logic_vector(7 downto 0);
            m_tlast : out std_logic
          );
        end entity stream;
        """
    )
    assert len(ent.axis) == 2
    by = {g.prefix: g for g in ent.axis}
    assert by["s_axis_"].source is True
    assert by["m_"].source is False
    assert "tlast" in by["m_"].roles


def _src_args(paths: list[Path]) -> list[str]:
    args: list[str] = []
    for path in paths:
        args.extend(["--src", str(path)])
    return args


def test_new_timer_ctrl_pass_and_fail(tmp_path: Path) -> None:
    require_files(
        ROOT / "lib" / "timer" / "rtl" / "timer_ctrl.vhd",
        ROOT / "lib" / "common" / "rtl" / "wb_pkg.vhd",
    )
    sims = [sim for sim in sim_params() if have(sim)]
    if not sims:
        pytest.skip("no simulator available")
    dut = ROOT / "lib" / "timer" / "rtl" / "timer_ctrl.vhd"
    wb = ROOT / "lib" / "common" / "rtl" / "wb_pkg.vhd"
    proc = run_tbf(["new", str(dut), "--out", str(tmp_path)])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    tb = tmp_path / "tb_timer_ctrl.vhd"
    assert tb.is_file()
    assert "g_FAIL" in tb.read_text(encoding="utf-8")
    assert "tbf run" in proc.stdout
    again = run_tbf(["new", str(dut), "--out", str(tmp_path)])
    assert again.returncode != 0
    sources = _src_args([wb, dut, tb])
    for sim in sims:
        work = tmp_path / f"pass-{sim}"
        ok = run_tbf(["run", "tb_timer_ctrl", "--sim", sim, "--workdir", str(work), *sources])
        assert ok.returncode == 0, ok.stdout + ok.stderr
        assert "tbf: PASS" in ok.stdout
        bad = run_tbf(
            ["run", "tb_timer_ctrl", "--sim", sim, "--workdir", str(work / "fail"), "-g", "g_FAIL=1", *sources]
        )
        assert bad.returncode != 0, bad.stdout + bad.stderr
        assert "TBF FAIL" in bad.stdout + bad.stderr


def test_new_byte_fifo_nvc(tmp_path: Path) -> None:
    require_files(ROOT / "lib" / "common" / "rtl" / "byte_fifo.vhd")
    if not have("nvc"):
        pytest.skip("nvc not available")
    dut = ROOT / "lib" / "common" / "rtl" / "byte_fifo.vhd"
    proc = run_tbf(["new", str(dut), "--out", str(tmp_path)])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    tb = tmp_path / "tb_byte_fifo.vhd"
    work = tmp_path / "run"
    ok = run_tbf(
        ["run", "tb_byte_fifo", "--sim", "nvc", "--workdir", str(work), *_src_args([dut, tb])]
    )
    assert ok.returncode == 0, ok.stdout + ok.stderr
    assert "tbf: PASS" in ok.stdout
