"""Phase 4B-Lite & 4B-Formal: unit and live E2E tests for Forkline native debug and Z3 verification."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from tbf.cli import main
from tbf.forkline_native import (
    available_smt_solvers,
    build_close_cmd,
    build_diff_cmd,
    build_eq_cmd,
    build_fix_cmd,
    build_formal_cmd,
    build_hw_replay_cmd,
    build_mine_cmd,
    build_tree_cmd,
    find_smt_solver,
)
from tbf_cosim.sims import FORKLINE_MISSING, ForklineSim, get_sim


def _forkline_ready() -> bool:
    return get_sim("forkline").available()


def _z3_ready() -> bool:
    name, _path = find_smt_solver("z3")
    return name == "z3"


def _make_dummy_forkline(tmp_path: Path) -> ForklineSim:
    binary = tmp_path / "forkline"
    binary.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    os.chmod(binary, 0o755)
    return ForklineSim(binary=str(binary))


def test_phase4b_builders_and_solver_doctor(tmp_path: Path, capsys) -> None:
    sim = _make_dummy_forkline(tmp_path)
    dut = tmp_path / "dut.vhd"
    dut.write_text("entity dut is end entity;\n", encoding="utf-8")

    tree = build_tree_cmd(sim, "dut", tmp_path / "tree", [str(dut)], generics={"G_W": 4})
    assert tree[:4] == [sim.binary, "static-model", "--top", "dut"]
    assert "-gG_W=4" in tree

    diff = build_diff_cmd(
        sim,
        "tb_dut",
        tmp_path / "diff",
        [str(dut)],
        inject=".tb_dut.u_dut.r1",
        at="15ns",
        stop="100ns",
        bit=0,
        sig=".tb_dut.u_dut.r2",
    )
    assert diff[:4] == [sim.binary, "diff", "--top", "tb_dut"]
    assert "--inject" in diff and ".tb_dut.u_dut.r1" in diff
    assert "--bit" in diff and "0" in diff
    assert "--sig" in diff and ".tb_dut.u_dut.r2" in diff
    assert "--json" in diff

    fix = build_fix_cmd(
        sim,
        "tb_dut",
        tmp_path / "fix",
        [str(dut)],
        stop="500ns",
        scope="tb_dut.u_dut",
        psl=True,
        prove=True,
        solver="z3",
        cycles=6,
        max_candidates=24,
        find_all=True,
    )
    assert fix[:4] == [sim.binary, "fix", "--top", "tb_dut"]
    assert "--psl" in fix and "--prove" in fix and "--solve" in fix and "z3" in fix
    assert "--max-candidates" in fix and "24" in fix and "--all" in fix
    assert "--apply" not in fix

    mine = build_mine_cmd(
        sim,
        "tb_dut",
        tmp_path / "mine",
        [str(dut)],
        clock="clk",
        reset="rst",
        rank_mutants=True,
        emit_hw_monitor=tmp_path / "mon.vhd",
        monitor_entity="mon_dut",
        top_n=5,
    )
    assert mine[:4] == [sim.binary, "mine", "--top", "tb_dut"]
    assert "--clock" in mine and "clk" in mine and "--rank-mutants" in mine
    assert "--emit-hw-monitor" in mine and "--monitor-entity" in mine and "mon_dut" in mine

    hwr_cap_only = build_hw_replay_cmd(sim, tmp_path / "cap.csv", tmp_path / "hwr0", [])
    assert hwr_cap_only[:4] == [sim.binary, "hw-replay", "--capture", str(tmp_path / "cap.csv")]
    assert "--lib" not in hwr_cap_only

    hwr = build_hw_replay_cmd(
        sim,
        tmp_path / "cap.csv",
        tmp_path / "hwr",
        [str(dut)],
        top="dut",
        tick_ns=10,
        maps=["in_a=a"],
        emit_tb=tmp_path / "tb_cap.vhd",
    )
    assert "--top" in hwr and "dut" in hwr and "--tick-ns" in hwr and "10" in hwr
    assert "--map" in hwr and "in_a=a" in hwr and "--emit-tb" in hwr

    frm = build_formal_cmd(
        sim,
        "dut",
        tmp_path / "frm",
        [str(dut)],
        cycles=8,
        psl=True,
        prove=True,
        target=".dut.state=11",
        clock="i_clk",
        solver="z3",
        verify_witness=True,
    )
    assert frm[:4] == [sim.binary, "formal", "--top", "dut"]
    assert "--cycles" in frm and "8" in frm and "--psl" in frm and "--prove" in frm
    assert "--target" in frm and "--solve" in frm and "z3" in frm and "--verify-witness" in frm

    eq = build_eq_cmd(
        sim,
        "ref_e",
        "impl_e",
        tmp_path / "eq",
        [str(dut)],
        cycles=6,
        prove=True,
        outputs=["q"],
        clock="clk",
        solver="z3",
    )
    assert eq[:6] == [sim.binary, "eq", "--ref", "ref_e", "--impl", "impl_e"]
    assert "--prove" in eq and "--output" in eq and "q" in eq and "--solve" in eq

    cls = build_close_cmd(
        sim,
        "dut",
        tmp_path / "cls",
        [str(dut)],
        cov=tmp_path / "dut.fcov.json",
        cycles=10,
        solver="z3",
        out_dir=tmp_path / "closure",
    )
    assert cls[:6] == [sim.binary, "close", "--cov", str(tmp_path / "dut.fcov.json"), "--top", "dut"]
    assert "--solve" in cls and "-o" in cls

    solvers = available_smt_solvers()
    assert set(solvers) == {"z3", "bitwuzla", "cvc5"}
    capsys.readouterr()
    rc_doc = main(["env", "doctor", "--format", "json"])
    assert rc_doc == 0
    doc = json.loads(capsys.readouterr().out)
    assert "solvers" in doc
    assert "available" in doc["solvers"]
    assert doc["solvers"]["preferred"] == (find_smt_solver()[0] or "")


@pytest.mark.skipif(not _forkline_ready(), reason=FORKLINE_MISSING)
def test_live_forkline_slice_diff_and_probe(tmp_path: Path, capsys) -> None:
    dut = tmp_path / "pipe_dut.vhd"
    dut.write_text(
        """library ieee;
use ieee.std_logic_1164.all;
entity pipe_dut is
  port (
    clk  : in  std_logic;
    din  : in  std_logic;
    dout : out std_logic
  );
end entity;
architecture rtl of pipe_dut is
  signal r1 : std_logic := '0';
  signal r2 : std_logic := '0';
begin
  process (clk)
  begin
    if rising_edge(clk) then
      r1 <= din;
      r2 <= r1;
    end if;
  end process;
  dout <= r2;
end architecture;
""",
        encoding="utf-8",
    )
    tb = tmp_path / "tb_pipe_dut.vhd"
    tb.write_text(
        """library ieee;
use ieee.std_logic_1164.all;
use std.env.all;
entity tb_pipe_dut is
end entity;
architecture sim of tb_pipe_dut is
  signal clk, din, dout : std_logic := '0';
begin
  u_dut: entity work.pipe_dut port map (clk => clk, din => din, dout => dout);
  process
  begin
    din <= '1';
    wait for 5 ns; clk <= '1'; wait for 5 ns; clk <= '0';
    wait for 5 ns; clk <= '1'; wait for 5 ns; clk <= '0';
    assert dout = '1' report "expected dout=1" severity failure;
    finish;
  end process;
end architecture;
""",
        encoding="utf-8",
    )

    capsys.readouterr()
    wd_sl = tmp_path / "sl_wd"
    rc_sl = main(
        [
            "verify",
            "slice",
            "tb_pipe_dut",
            "--sig",
            ".tb_pipe_dut.u_dut.r2",
            "--src",
            str(dut),
            "--src",
            str(tb),
            "--stop-time",
            "100ns",
            "--workdir",
            str(wd_sl),
            "--format",
            "json",
        ]
    )
    assert rc_sl == 0
    sl_out = json.loads(capsys.readouterr().out)
    assert len(sl_out["hops"]) >= 1
    assert (wd_sl / "tbf_slice.json").is_file()

    capsys.readouterr()
    wd_df = tmp_path / "df_wd"
    rc_df = main(
        [
            "verify",
            "diff",
            "tb_pipe_dut",
            "--inject",
            ".tb_pipe_dut.u_dut.r1",
            "--bit",
            "0",
            "--at",
            "12ns",
            "--stop-time",
            "100ns",
            "--sig",
            ".tb_pipe_dut.u_dut.r2",
            "--src",
            str(dut),
            "--src",
            str(tb),
            "--workdir",
            str(wd_df),
            "--format",
            "json",
        ]
    )
    assert rc_df == 0
    df_out = json.loads(capsys.readouterr().out)
    assert df_out["t_div_ns"] is not None
    assert df_out["root"] is not None
    assert (wd_df / "tbf_diff.json").is_file()

    capsys.readouterr()
    rc_tr = main(
        [
            "verify",
            "probe",
            "tb_pipe_dut",
            "--sim",
            "forkline",
            "--action",
            "tree",
            "--src",
            str(dut),
            "--src",
            str(tb),
            "--workdir",
            str(tmp_path / "probe_tree"),
            "--format",
            "json",
        ]
    )
    assert rc_tr == 0
    tr_out = json.loads(capsys.readouterr().out)
    assert tr_out["backend"] == "forkline" and tr_out["ok"] is True

    tb_fail = tmp_path / "tb_pipe_fail.vhd"
    tb_fail.write_text(
        """library ieee;
use ieee.std_logic_1164.all;
use std.env.all;
entity tb_pipe_fail is
end entity;
architecture sim of tb_pipe_fail is
  signal clk, din, dout : std_logic := '0';
begin
  u_dut: entity work.pipe_dut port map (clk => clk, din => din, dout => dout);
  process
  begin
    din <= '1';
    wait for 5 ns; clk <= '1'; wait for 5 ns; clk <= '0';
    wait for 5 ns; clk <= '1'; wait for 5 ns; clk <= '0';
    assert dout = '0' report "deliberate failure" severity failure;
    finish;
  end process;
end architecture;
""",
        encoding="utf-8",
    )
    capsys.readouterr()
    rc_wh = main(
        [
            "verify",
            "probe",
            "tb_pipe_fail",
            "--sim",
            "forkline",
            "--action",
            "triage",
            "--src",
            str(dut),
            "--src",
            str(tb_fail),
            "--workdir",
            str(tmp_path / "probe_why"),
            "--format",
            "json",
        ]
    )
    assert rc_wh == 0
    wh_out = json.loads(capsys.readouterr().out)
    assert wh_out["backend"] == "forkline" and wh_out["ok"] is True
    assert wh_out["payload"]["failed"] is True


@pytest.mark.skipif(not _forkline_ready(), reason=FORKLINE_MISSING)
def test_live_forkline_fix_mine_and_hw_replay(tmp_path: Path, capsys) -> None:
    buggy = tmp_path / "buggy_mux.vhd"
    orig_text = """library ieee;
use ieee.std_logic_1164.all;
entity buggy_mux is
  port (
    clk : in  std_logic;
    sel : in  std_logic;
    a   : in  std_logic;
    b   : in  std_logic;
    q   : out std_logic
  );
end entity;
architecture rtl of buggy_mux is
  signal r_q : std_logic := '0';
begin
  process (clk)
  begin
    if rising_edge(clk) then
      if sel = '0' then
        r_q <= a;
      else
        r_q <= b;
      end if;
    end if;
  end process;
  q <= r_q;
end architecture;
"""
    buggy.write_text(orig_text, encoding="utf-8")
    tb_mux = tmp_path / "tb_buggy_mux.vhd"
    tb_mux.write_text(
        """library ieee;
use ieee.std_logic_1164.all;
use std.env.all;
entity tb_buggy_mux is
end entity;
architecture sim of tb_buggy_mux is
  signal clk, sel, a, b, q : std_logic := '0';
begin
  u_dut: entity work.buggy_mux port map (clk => clk, sel => sel, a => a, b => b, q => q);
  process
  begin
    sel <= '1'; a <= '1'; b <= '0';
    wait for 5 ns; clk <= '1'; wait for 5 ns; clk <= '0';
    assert q = '1' report "expected q=a when sel=1" severity failure;
    sel <= '0'; a <= '1'; b <= '0';
    wait for 5 ns; clk <= '1'; wait for 5 ns; clk <= '0';
    assert q = '0' report "expected q=b when sel=0" severity failure;
    finish;
  end process;
end architecture;
""",
        encoding="utf-8",
    )

    capsys.readouterr()
    wd_fix = tmp_path / "fix_wd"
    rc_fix = main(
        [
            "verify",
            "fix",
            "tb_buggy_mux",
            "--src",
            str(buggy),
            "--src",
            str(tb_mux),
            "--stop-time",
            "100ns",
            "--workdir",
            str(wd_fix),
            "--format",
            "json",
        ]
    )
    assert rc_fix == 0
    fix_out = json.loads(capsys.readouterr().out)
    assert fix_out["fixed"] is True
    assert len(fix_out["patches"]) >= 1
    assert fix_out["patches"][0]["unified_diff"]
    assert (wd_fix / "tbf_fix.json").is_file()
    assert buggy.read_text(encoding="utf-8") == orig_text

    cnt_dut = tmp_path / "cnt_dut.vhd"
    cnt_dut.write_text(
        """library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
entity cnt_dut is
  port (
    clk : in  std_logic;
    rst : in  std_logic;
    cnt : out std_logic_vector(2 downto 0)
  );
end entity;
architecture rtl of cnt_dut is
  signal r_cnt : unsigned(2 downto 0) := (others => '0');
begin
  process (clk)
  begin
    if rising_edge(clk) then
      if rst = '1' then
        r_cnt <= (others => '0');
      elsif r_cnt < 3 then
        r_cnt <= r_cnt + 1;
      else
        r_cnt <= (others => '0');
      end if;
    end if;
  end process;
  cnt <= std_logic_vector(r_cnt);
end architecture;
""",
        encoding="utf-8",
    )
    tb_cnt = tmp_path / "tb_cnt_dut.vhd"
    tb_cnt.write_text(
        """library ieee;
use ieee.std_logic_1164.all;
use std.env.all;
entity tb_cnt_dut is
end entity;
architecture sim of tb_cnt_dut is
  signal clk, rst : std_logic := '0';
  signal cnt : std_logic_vector(2 downto 0);
begin
  u_dut: entity work.cnt_dut port map (clk => clk, rst => rst, cnt => cnt);
  process
  begin
    rst <= '1';
    wait for 5 ns; clk <= '1'; wait for 5 ns; clk <= '0';
    rst <= '0';
    for i in 0 to 7 loop
      wait for 5 ns; clk <= '1'; wait for 5 ns; clk <= '0';
    end loop;
    finish;
  end process;
end architecture;
""",
        encoding="utf-8",
    )
    capsys.readouterr()
    wd_mine = tmp_path / "mine_wd"
    mon_out = wd_mine / "cnt_monitor.vhd"
    rc_mine = main(
        [
            "verify",
            "mine",
            "tb_cnt_dut",
            "--src",
            str(cnt_dut),
            "--src",
            str(tb_cnt),
            "--clock",
            "clk",
            "--reset",
            "rst",
            "--stop-time",
            "200ns",
            "--emit-hw-monitor",
            str(mon_out),
            "--workdir",
            str(wd_mine),
            "--format",
            "json",
        ]
    )
    assert rc_mine == 0
    mine_out = json.loads(capsys.readouterr().out)
    assert mine_out["samples"] >= 1
    assert (wd_mine / "tbf_mine.json").is_file()
    assert mon_out.is_file()

    comb_dut = tmp_path / "comb_and.vhd"
    comb_dut.write_text(
        """library ieee;
use ieee.std_logic_1164.all;
entity comb_and is
  port (
    a : in  std_logic;
    b : in  std_logic;
    q : out std_logic
  );
end entity;
architecture rtl of comb_and is
begin
  q <= a and b;
end architecture;
""",
        encoding="utf-8",
    )
    cap_csv = tmp_path / "capture.csv"
    cap_csv.write_text("a,b,q\n0,0,0\n1,0,0\n1,1,1\n0,1,0\n", encoding="utf-8")
    capsys.readouterr()
    wd_hw = tmp_path / "hw_wd"
    emit_tb = wd_hw / "tb_cap.vhd"
    rc_hw = main(
        [
            "verify",
            "hw-replay",
            "comb_and",
            "--capture",
            str(cap_csv),
            "--src",
            str(comb_dut),
            "--tick-ns",
            "10",
            "--emit-tb",
            str(emit_tb),
            "--workdir",
            str(wd_hw),
            "--format",
            "json",
        ]
    )
    assert rc_hw == 0
    hw_out = json.loads(capsys.readouterr().out)
    assert hw_out["status"] == "PASS"
    assert (wd_hw / "tbf_hw_replay.json").is_file()
    assert emit_tb.is_file()


@pytest.mark.skipif(not (_forkline_ready() and _z3_ready()), reason="forkline and z3 required")
def test_live_forkline_z3_formal_eq_close_and_elim_equiv(tmp_path: Path, capsys) -> None:
    safe_cnt = tmp_path / "safe_cnt.vhd"
    safe_cnt.write_text(
        """library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
entity safe_cnt is
  port (
    i_clk : in  std_logic;
    i_rst : in  std_logic;
    o_cnt : out std_logic_vector(1 downto 0)
  );
end entity;
architecture rtl of safe_cnt is
  signal r_cnt : unsigned(1 downto 0) := "00";
begin
  process (i_clk)
  begin
    if rising_edge(i_clk) then
      if i_rst = '1' then
        r_cnt <= "00";
      elsif r_cnt < 2 then
        r_cnt <= r_cnt + 1;
      else
        r_cnt <= "00";
      end if;
    end if;
  end process;
  o_cnt <= std_logic_vector(r_cnt);
  -- psl default clock is rising_edge(i_clk);
  -- psl a_le_2 : assert always r_cnt <= 2;
end architecture;
""",
        encoding="utf-8",
    )

    capsys.readouterr()
    wd_ok = tmp_path / "frm_ok"
    rc_ok = main(
        [
            "verify",
            "formal",
            str(safe_cnt),
            "--sim",
            "forkline",
            "--psl",
            "--prove",
            "--cycles",
            "4",
            "--clock",
            "i_clk",
            "--workdir",
            str(wd_ok),
            "--format",
            "json",
        ]
    )
    assert rc_ok == 0
    ok_doc = json.loads(capsys.readouterr().out)
    assert ok_doc["solver_status"] == "proved"
    assert (wd_ok / "tbf_formal.json").is_file()

    bad_cnt = tmp_path / "bad_cnt.vhd"
    bad_cnt.write_text(
        """library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
entity bad_cnt is
  port (
    i_clk : in  std_logic;
    i_rst : in  std_logic;
    o_cnt : out std_logic_vector(1 downto 0)
  );
end entity;
architecture rtl of bad_cnt is
  signal r_cnt : unsigned(1 downto 0) := "00";
begin
  process (i_clk)
  begin
    if rising_edge(i_clk) then
      if i_rst = '1' then
        r_cnt <= "00";
      else
        r_cnt <= r_cnt + 1;
      end if;
    end if;
  end process;
  o_cnt <= std_logic_vector(r_cnt);
  -- psl default clock is rising_edge(i_clk);
  -- psl a_lt_3 : assert always r_cnt < 3;
end architecture;
""",
        encoding="utf-8",
    )

    capsys.readouterr()
    wd_bad = tmp_path / "frm_bad"
    rc_bad = main(
        [
            "verify",
            "formal",
            str(bad_cnt),
            "--sim",
            "forkline",
            "--psl",
            "--prove",
            "--cycles",
            "6",
            "--clock",
            "i_clk",
            "--workdir",
            str(wd_bad),
            "--format",
            "json",
        ]
    )
    assert rc_bad == 1
    bad_doc = json.loads(capsys.readouterr().out)
    assert bad_doc["solver_status"] == "falsified"

    capsys.readouterr()
    wd_tgt = tmp_path / "frm_tgt"
    rc_tgt = main(
        [
            "verify",
            "formal",
            "--sim",
            "forkline",
            "--top",
            "safe_cnt",
            "--src",
            str(safe_cnt),
            "--target",
            ".safe_cnt.o_cnt=2",
            "--cycles",
            "5",
            "--clock",
            "i_clk",
            "--workdir",
            str(wd_tgt),
            "--format",
            "json",
        ]
    )
    assert rc_tgt == 0
    tgt_doc = json.loads(capsys.readouterr().out)
    assert tgt_doc["solver_status"] == "sat"

    eq_file = tmp_path / "eq_pair.vhd"
    eq_file.write_text(
        """library ieee;
use ieee.std_logic_1164.all;
entity eq_ref is
  port (a, b, s : in std_logic; q : out std_logic);
end entity;
architecture rtl of eq_ref is
begin
  q <= (a and s) or (b and not s);
end architecture;

library ieee;
use ieee.std_logic_1164.all;
entity eq_impl_ok is
  port (a, b, s : in std_logic; q : out std_logic);
end entity;
architecture rtl of eq_impl_ok is
begin
  q <= a when s = '1' else b;
end architecture;

library ieee;
use ieee.std_logic_1164.all;
entity eq_impl_bad is
  port (a, b, s : in std_logic; q : out std_logic);
end entity;
architecture rtl of eq_impl_bad is
begin
  q <= a and b;
end architecture;
""",
        encoding="utf-8",
    )

    capsys.readouterr()
    wd_eq_ok = tmp_path / "eq_ok"
    rc_eq_ok = main(
        [
            "verify",
            "eq",
            "--ref",
            "eq_ref",
            "--impl",
            "eq_impl_ok",
            "--src",
            str(eq_file),
            "--prove",
            "--cycles",
            "4",
            "--workdir",
            str(wd_eq_ok),
            "--format",
            "json",
        ]
    )
    assert rc_eq_ok == 0
    eq_ok_doc = json.loads(capsys.readouterr().out)
    assert eq_ok_doc["status"] == "PASS"
    assert (wd_eq_ok / "tbf_eq.json").is_file()

    capsys.readouterr()
    wd_eq_bad = tmp_path / "eq_bad"
    rc_eq_bad = main(
        [
            "verify",
            "eq",
            "--ref",
            "eq_ref",
            "--impl",
            "eq_impl_bad",
            "--src",
            str(eq_file),
            "--cycles",
            "4",
            "--workdir",
            str(wd_eq_bad),
            "--format",
            "json",
        ]
    )
    assert rc_eq_bad == 1
    assert (wd_eq_bad / "tbf_eq.json").is_file()

    tb_cov = tmp_path / "tb_safe_cnt.vhd"
    tb_cov.write_text(
        """library ieee;
use ieee.std_logic_1164.all;
use std.env.all;
entity tb_safe_cnt is
end entity;
architecture sim of tb_safe_cnt is
  signal i_clk, i_rst : std_logic := '0';
  signal o_cnt : std_logic_vector(1 downto 0);
begin
  u_dut: entity work.safe_cnt port map (i_clk => i_clk, i_rst => i_rst, o_cnt => o_cnt);
  process
  begin
    i_rst <= '1';
    wait for 5 ns; i_clk <= '1'; wait for 5 ns; i_clk <= '0';
    i_rst <= '0';
    wait for 5 ns; i_clk <= '1'; wait for 5 ns; i_clk <= '0';
    finish;
  end process;
end architecture;
""",
        encoding="utf-8",
    )
    wd_cov = tmp_path / "cov_wd"
    rc_cov = main(
        [
            "run",
            "tb_safe_cnt",
            "--sim",
            "forkline",
            "--cover",
            "--src",
            str(safe_cnt),
            "--src",
            str(tb_cov),
            "--workdir",
            str(wd_cov),
            "--stop-time",
            "50ns",
        ]
    )
    assert rc_cov == 0
    fcov = wd_cov / "tb_safe_cnt.fcov.json"
    assert fcov.is_file()

    capsys.readouterr()
    wd_cls = tmp_path / "close_wd"
    rc_cls = main(
        [
            "verify",
            "close",
            "safe_cnt",
            "--cov",
            str(fcov),
            "--src",
            str(safe_cnt),
            "--cycles",
            "6",
            "--out-dir",
            str(wd_cls / "witnesses"),
            "--workdir",
            str(wd_cls),
            "--format",
            "json",
        ]
    )
    assert rc_cls == 0
    cls_doc = json.loads(capsys.readouterr().out)
    assert cls_doc["status"] == "PASS"
    assert (wd_cls / "tbf_close.json").is_file()

    ee_dut = tmp_path / "ee_dut.vhd"
    ee_dut.write_text(
        """library ieee;
use ieee.std_logic_1164.all;
entity ee_dut is
  port (
    clk : in  std_logic;
    a   : in  std_logic;
    b   : in  std_logic;
    q   : out std_logic
  );
end entity;
architecture rtl of ee_dut is
  signal r_q : std_logic := '0';
begin
  process (clk)
  begin
    if rising_edge(clk) then
      if a = '1' then
        r_q <= b;
      else
        r_q <= not b;
      end if;
    end if;
  end process;
  q <= r_q;
end architecture;
""",
        encoding="utf-8",
    )
    tb_ee = tmp_path / "tb_ee_dut.vhd"
    tb_ee.write_text(
        """library ieee;
use ieee.std_logic_1164.all;
use std.env.all;
entity tb_ee_dut is
end entity;
architecture sim of tb_ee_dut is
  signal clk, a, b, q : std_logic := '0';
begin
  u_dut: entity work.ee_dut port map (clk => clk, a => a, b => b, q => q);
  process
  begin
    a <= '0'; b <= '0';
    wait for 5 ns; clk <= '1'; wait for 5 ns; clk <= '0';
    assert q = '1' report "expected q=1" severity failure;
    a <= '1'; b <= '0';
    wait for 5 ns; clk <= '1'; wait for 5 ns; clk <= '0';
    assert q = '0' report "expected q=0" severity failure;
    a <= '1'; b <= '1';
    wait for 5 ns; clk <= '1'; wait for 5 ns; clk <= '0';
    assert q = '1' report "expected q=1" severity failure;
    finish;
  end process;
end architecture;
""",
        encoding="utf-8",
    )
    capsys.readouterr()
    wd_ee = tmp_path / "ee_wd"
    rc_ee = main(
        [
            "verify",
            "fault",
            "tb_ee_dut",
            "--sim",
            "forkline",
            "--campaign",
            "--dut",
            str(ee_dut),
            "--src",
            str(ee_dut),
            "--src",
            str(tb_ee),
            "--elim-equiv",
            "z3",
            "--workdir",
            str(wd_ee),
            "--stop-time",
            "100ns",
            "--format",
            "json",
        ]
    )
    assert rc_ee == 0
    ee_doc = json.loads(capsys.readouterr().out)
    assert "equivalent_proved" in ee_doc
    assert (wd_ee / "campaign.json").is_file()
    assert (wd_ee / "campaign.html").is_file()


def test_phase4_hardening_json_paths_stale_oracle_and_missing_tools(tmp_path: Path, monkeypatch, capsys) -> None:
    import subprocess as _subprocess
    import sys

    from tbf.forkline_native import _resolve_sources_and_libs, parse_json_output

    # 1. Noisy stdout + braces + multi-line pretty JSON + trailing logs
    noisy = (
        "banner: init {cfg=1}\n"
        'warn: partial {"ignore": 1\n'
        '{"early": 0}\n'
        "{\n"
        '  "outer": {\n'
        '    "ok": true,\n'
        '    "items": [1, 2]\n'
        "  }\n"
        "}\n"
        "tail: done {status=ok}\n"
    )
    assert parse_json_output(noisy) == {"outer": {"ok": True, "items": [1, 2]}}

    pretty_clean = 'log {bad\n{\n  "status": "ok",\n  "nested": {"k": 1}\n}'
    assert parse_json_output(pretty_clean) == {"status": "ok", "nested": {"k": 1}}

    # 2. Positional .vhd + --src keeps the .vhd file in sources
    pkg_vhd = tmp_path / "helpers_pkg.vhd"
    pkg_vhd.write_text("package helpers_pkg is end package;\n", encoding="utf-8")
    dut_vhd = tmp_path / "my_dut.vhd"
    dut_vhd.write_text("library ieee;\nentity my_dut_ent is end entity;\n", encoding="utf-8")
    top_name, work_srcs, _libs = _resolve_sources_and_libs(str(dut_vhd), [str(pkg_vhd)])
    assert top_name == "my_dut_ent"
    assert str(pkg_vhd.resolve()) in work_srcs
    assert str(dut_vhd.resolve()) in work_srcs

    # Fake forkline script recording argv and verifying -o parent dirs exist
    fake_bin = tmp_path / "fake_bin"
    fake_bin.mkdir()
    fake_log = tmp_path / "fake_calls.jsonl"
    fake_forkline = fake_bin / "forkline"
    fake_forkline.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "from pathlib import Path\n"
        f"LOG = Path({str(fake_log)!r})\n"
        "args = sys.argv[1:]\n"
        "with LOG.open('a', encoding='utf-8') as fh:\n"
        "    fh.write(json.dumps(args) + '\\n')\n"
        "if '--version' in args:\n"
        "    print('forkline 0.9.0-test')\n"
        "    raise SystemExit(0)\n"
        "sub = args[0] if args else ''\n"
        "if '-o' in args:\n"
        "    out_p = Path(args[args.index('-o') + 1])\n"
        "    if not out_p.parent.is_dir():\n"
        "        raise SystemExit(f'missing parent for -o: {out_p}')\n"
        "    out_p.write_text('; dummy\\n', encoding='utf-8')\n"
        "if sub == 'fuzz':\n"
        "    fc = int(os.environ.get('FAKE_FUZZ_FINDINGS', '0'))\n"
        "    repro = None\n"
        "    if '--emit-tb' in args and fc > 0:\n"
        "        repro = args[args.index('--emit-tb') + 1]\n"
        "        Path(repro).write_text('entity fuzz_repro is end entity;\\n', encoding='utf-8')\n"
        "    payload = {\n"
        "        'findings_count': fc,\n"
        "        'findings': ([{'id': 1}] if fc > 0 else []),\n"
        "        'iterations': 5,\n"
        "        'final_coverage': {'stmt_hit': 2, 'stmt_total': 2, 'br_hit': 1, 'br_total': 1},\n"
        "    }\n"
        "    if repro:\n"
        "        payload['repro_tb'] = repro\n"
        "    print(json.dumps(payload))\n"
        "    raise SystemExit(1 if fc > 0 else 0)\n"
        "if sub == 'cdc':\n"
        "    print(json.dumps({'ok': True, 'findings_total': 0, 'crossings_total': 0, 'waived': 0, 'domains': [], 'findings': []}))\n"
        "    raise SystemExit(0)\n"
        "if sub in ('formal', 'eq'):\n"
        "    print(json.dumps({'solver_status': 'unsat', 'status': 'emitted' if '--no-solve' in args else 'unsat', 'psl_props': 0}))\n"
        "    raise SystemExit(0)\n"
        "print(json.dumps({'ok': True}))\n",
        encoding="utf-8",
    )
    os.chmod(fake_forkline, 0o755)
    monkeypatch.setenv("PATH", str(fake_bin))

    # 3. Stale repro TB is moved aside and oracle is skipped on 0 findings
    wd_fuzz0 = tmp_path / "fuzz0"
    stale_tb = wd_fuzz0 / "nested" / "stale_repro_tb.vhd"
    stale_tb.parent.mkdir(parents=True)
    stale_tb.write_text("-- STALE\nentity stale_repro is end entity;\n", encoding="utf-8")
    oracle_calls: list[list[str]] = []
    orig_subproc_run = _subprocess.run

    def fake_oracle_run(cmd, *args, **kw):
        cmd_list = list(cmd)
        if len(cmd_list) >= 4 and cmd_list[1:4] == ["-m", "tbf", "run"]:
            oracle_calls.append(cmd_list)
            return _subprocess.CompletedProcess(cmd, int(os.environ.get("FAKE_ORACLE_RC", "2")), "", "compile err")
        return orig_subproc_run(cmd, *args, **kw)

    monkeypatch.setenv("FAKE_FUZZ_FINDINGS", "0")
    monkeypatch.setattr(_subprocess, "run", fake_oracle_run)
    capsys.readouterr()
    rc0 = main(
        [
            "verify",
            "fuzz",
            "my_dut_ent",
            "--sim",
            "forkline",
            "--oracle",
            "nvc",
            "--emit-tb",
            str(stale_tb),
            "--src",
            str(dut_vhd),
            "--workdir",
            str(wd_fuzz0),
            "--format",
            "json",
        ]
    )
    assert rc0 == 0
    assert oracle_calls == []
    assert not stale_tb.exists()
    assert list(stale_tb.parent.glob("stale_repro_tb.vhd.aside-*"))
    fuzz0_doc = json.loads(capsys.readouterr().out)
    assert fuzz0_doc["oracle"] is None

    # 4. Oracle exit 2 marks tool_error=True and confirmed=False; exit 1 marks confirmed=True
    wd_fuzz1 = tmp_path / "fuzz1"
    monkeypatch.setenv("FAKE_FUZZ_FINDINGS", "1")
    monkeypatch.setenv("FAKE_ORACLE_RC", "2")
    capsys.readouterr()
    rc_f1 = main(
        [
            "verify",
            "fuzz",
            "my_dut_ent",
            "--sim",
            "forkline",
            "--oracle",
            "nvc",
            "--src",
            str(dut_vhd),
            "--workdir",
            str(wd_fuzz1),
            "--format",
            "json",
        ]
    )
    assert rc_f1 == 1
    assert len(oracle_calls) == 1
    doc_err = json.loads(capsys.readouterr().out)
    assert doc_err["oracle"]["returncode"] == 2
    assert doc_err["oracle"]["confirmed"] is False
    assert doc_err["oracle"]["tool_error"] is True

    monkeypatch.setenv("FAKE_ORACLE_RC", "1")
    capsys.readouterr()
    rc_f2 = main(
        [
            "verify",
            "fuzz",
            "my_dut_ent",
            "--sim",
            "forkline",
            "--oracle",
            "nvc",
            "--src",
            str(dut_vhd),
            "--workdir",
            str(tmp_path / "fuzz2"),
            "--format",
            "json",
        ]
    )
    assert rc_f2 == 1
    doc_ok = json.loads(capsys.readouterr().out)
    assert doc_ok["oracle"]["confirmed"] is True
    assert doc_ok["oracle"]["tool_error"] is False

    # 5. --prove --no-solve, --sim sby + Forkline flags, and -o nested dirs
    assert main(
        [
            "verify",
            "formal",
            str(dut_vhd),
            "--sim",
            "forkline",
            "--src",
            str(dut_vhd),
            "--prove",
            "--no-solve",
            "--workdir",
            str(tmp_path / "bad_prove"),
        ]
    ) == 2

    for flag_args in (
        ["--psl"],
        ["--prove"],
        ["--target", "cnt=1"],
        ["--from-sim-cycles", "2"],
        ["--top", "my_dut_ent"],
    ):
        assert main(["verify", "formal", str(dut_vhd), "--sim", "sby", *flag_args]) == 2

    cdc_nested = tmp_path / "nested_cdc" / "sub"
    assert main(["verify", "cdc", "my_dut_ent", "--src", str(dut_vhd), "-o", str(cdc_nested)]) == 0
    assert (cdc_nested / "tbf_cdc.json").is_file()

    frm_nested = tmp_path / "nested_frm" / "sub"
    assert main(
        [
            "verify",
            "formal",
            str(dut_vhd),
            "--sim",
            "forkline",
            "--src",
            str(dut_vhd),
            "--no-solve",
            "-o",
            str(frm_nested),
        ]
    ) == 0
    assert (frm_nested / "tbf_formal.json").is_file()
    assert (frm_nested / "my_dut_ent.smt2").is_file()

    eq_nested = tmp_path / "nested_eq" / "sub"
    assert main(
        [
            "verify",
            "eq",
            "--ref",
            "my_dut_ent",
            "--impl",
            "my_dut_ent",
            "--src",
            str(dut_vhd),
            "--no-solve",
            "-o",
            str(eq_nested),
        ]
    ) == 0
    assert (eq_nested / "my_dut_ent_vs_my_dut_ent.smt2").is_file()

    # 6. Missing SMT solver exits 2 on formal, eq, close, and fault --elim-equiv
    # (PATH currently points only to fake_bin, which has forkline but no z3/bitwuzla/cvc5)
    fcov = tmp_path / "c.fcov.json"
    fcov.write_text("{}\n", encoding="utf-8")
    assert main(["verify", "formal", str(dut_vhd), "--sim", "forkline", "--src", str(dut_vhd), "--workdir", str(tmp_path / "noslv_f")]) == 2
    assert main(["verify", "eq", "--ref", "r", "--impl", "i", "--src", str(dut_vhd), "--workdir", str(tmp_path / "noslv_e")]) == 2
    assert main(["verify", "close", "my_dut_ent", "--cov", str(fcov), "--src", str(dut_vhd), "--workdir", str(tmp_path / "noslv_c")]) == 2
    assert main(
        [
            "verify",
            "fault",
            "my_dut_ent",
            "--sim",
            "forkline",
            "--campaign",
            "--dut",
            str(dut_vhd),
            "--src",
            str(dut_vhd),
            "--elim-equiv",
            "--workdir",
            str(tmp_path / "noslv_m"),
        ]
    ) == 2

    # 7. Missing forkline exits 2 across all Forkline-backed commands + probe
    cap_csv = tmp_path / "cap.csv"
    cap_csv.write_text("clk,rst\n0,1\n1,0\n", encoding="utf-8")
    monkeypatch.setattr("tbf_cosim.sims.ForklineSim.available", lambda _self: False)
    missing_invocations = [
        ["verify", "cdc", "my_dut_ent", "--src", str(dut_vhd), "--workdir", str(tmp_path / "m_cdc")],
        ["verify", "chaos", "my_dut_ent", "--src", str(dut_vhd), "--workdir", str(tmp_path / "m_chaos")],
        ["verify", "fault", "my_dut_ent", "--sim", "forkline", "--src", str(dut_vhd), "--workdir", str(tmp_path / "m_fault")],
        ["verify", "fuzz", "my_dut_ent", "--sim", "forkline", "--src", str(dut_vhd), "--workdir", str(tmp_path / "m_fuzz")],
        ["verify", "slice", "my_dut_ent", "--sig", "my_dut_ent.q", "--src", str(dut_vhd), "--workdir", str(tmp_path / "m_slice")],
        ["verify", "diff", "my_dut_ent", "--inject", "my_dut_ent.q", "--at", "10ns", "--src", str(dut_vhd), "--workdir", str(tmp_path / "m_diff")],
        ["verify", "fix", "my_dut_ent", "--src", str(dut_vhd), "--workdir", str(tmp_path / "m_fix")],
        ["verify", "mine", "my_dut_ent", "--src", str(dut_vhd), "--workdir", str(tmp_path / "m_mine")],
        ["verify", "hw-replay", "my_dut_ent", "--capture", str(cap_csv), "--src", str(dut_vhd), "--workdir", str(tmp_path / "m_hwr")],
        ["verify", "formal", str(dut_vhd), "--sim", "forkline", "--src", str(dut_vhd), "--no-solve", "--workdir", str(tmp_path / "m_frm")],
        ["verify", "eq", "--ref", "r", "--impl", "i", "--src", str(dut_vhd), "--no-solve", "--workdir", str(tmp_path / "m_eq")],
        ["verify", "close", "my_dut_ent", "--cov", str(fcov), "--src", str(dut_vhd), "--no-solve", "--workdir", str(tmp_path / "m_cls")],
        ["verify", "probe", "my_dut_ent", "--sim", "forkline", "--action", "tree", "--src", str(dut_vhd), "--workdir", str(tmp_path / "m_prb")],
    ]
    for argv in missing_invocations:
        assert main(argv) == 2, f"expected exit 2 for {argv}"


@pytest.mark.skipif(
    not (_forkline_ready() and get_sim("ghdl").available()),
    reason="forkline and ghdl required",
)
def test_live_forkline_fuzz_with_ghdl_oracle_replay(tmp_path: Path, capsys) -> None:
    bug_dut = tmp_path / "fuzz_bug.vhd"
    bug_dut.write_text(
        """library ieee;
use ieee.std_logic_1164.all;

entity fuzz_bug is
  port (
    clk : in  std_logic;
    rst : in  std_logic;
    a   : in  std_logic;
    b   : in  std_logic;
    q   : out std_logic
  );
end entity;

architecture rtl of fuzz_bug is
begin
  process (clk)
  begin
    if rising_edge(clk) then
      if rst = '1' then
        q <= '0';
      else
        q <= a xor b;
        assert not (a = '1' and b = '1')
          report "bug triggered: a and b both 1"
          severity failure;
      end if;
    end if;
  end process;
end architecture;
""",
        encoding="utf-8",
    )
    wd = tmp_path / "fuzz_ghdl_wd"
    repro_tb = wd / "repro_bug_tb.vhd"
    capsys.readouterr()
    rc = main(
        [
            "verify",
            "fuzz",
            "fuzz_bug",
            "--sim",
            "forkline",
            "--oracle",
            "ghdl",
            "--src",
            str(bug_dut),
            "--clock",
            "clk",
            "--reset",
            "rst",
            "--budget",
            "5s",
            "--iterations",
            "200",
            "--seed",
            "1",
            "--emit-tb",
            str(repro_tb),
            "--workdir",
            str(wd),
            "--format",
            "json",
        ]
    )
    assert rc == 1
    doc = json.loads(capsys.readouterr().out)
    assert doc["findings_count"] >= 1
    assert repro_tb.is_file()
    assert doc["oracle"] is not None
    assert doc["oracle"]["sim"] == "ghdl"
    assert doc["oracle"]["tool_error"] is False
    assert doc["oracle"]["returncode"] == 1
    assert doc["oracle"]["confirmed"] is True

