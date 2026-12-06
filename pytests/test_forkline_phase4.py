"""Option A (Phase 4A): Deep Forkline integration unit and live E2E tests."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from tbf.cli import main
from tbf.cone import normalize_cone
from tbf.forkline_native import (
    ForklineNativeResult,
    build_cdc_cmd,
    build_chaos_cmd,
    build_fault_cmd,
    build_mutate_cmd,
    build_slice_cmd,
    build_why_cmd,
    why_payload_to_cone,
    why_payload_to_counterfactual,
)
from tbf.rewind import run_rewind, select_mode
from tbf_cosim.sims import FORKLINE_MISSING, ForklineSim, get_sim


def _forkline_ready() -> bool:
    return get_sim("forkline").available()


def _make_dummy_forkline(tmp_path: Path) -> ForklineSim:
    binary = tmp_path / "forkline"
    binary.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    os.chmod(binary, 0o755)
    return ForklineSim(binary=str(binary))


def test_phase4_cmd_builders_and_generics(tmp_path: Path) -> None:
    sim = _make_dummy_forkline(tmp_path)
    dut = tmp_path / "dut.vhd"
    dut.write_text("entity dut is end entity;\n", encoding="utf-8")

    cdc = build_cdc_cmd(
        sim,
        "dut",
        tmp_path / "cdc",
        [str(dut)],
        related_clocks=["clk_a,clk_b"],
        sdc=tmp_path / "c.sdc",
        waive=["sync_ff"],
        async_inputs=True,
        generics={"G_W": 8},
    )
    assert cdc[:4] == [sim.binary, "cdc", "--top", "dut"]
    assert "--related-clocks" in cdc and "clk_a,clk_b" in cdc
    assert "--sdc" in cdc and "--waive" in cdc and "--async-inputs" in cdc
    assert "-gG_W=8" in cdc and "--json" in cdc

    chaos = build_chaos_cmd(
        sim,
        "tb_dut",
        tmp_path / "chaos",
        [str(dut)],
        scope="tb_dut.u_dut",
        at="20ns",
        stop="500ns",
        xprop=True,
        rdw=True,
        seeds=3,
        qual=["rst_n=1"],
        observe="dout",
        generics=["G_MODE=1"],
    )
    assert chaos[:4] == [sim.binary, "chaos", "--top", "tb_dut"]
    assert "--xprop" in chaos and "--rdw" in chaos
    assert "--seeds" in chaos and chaos[chaos.index("--seeds") + 1] == "3"
    assert "--qual" in chaos and "rst_n=1" in chaos
    assert "--observe" in chaos and "dout" in chaos
    assert "-gG_MODE=1" in chaos and "--json" in chaos

    sl = build_slice_cmd(
        sim,
        "tb_dut",
        tmp_path / "slice",
        [str(dut)],
        sig="cnt",
        at="100ns",
        stop="200ns",
        depth=4,
        inject="seu",
        bit=1,
        at_inject="25ns",
        generics={"G_W": 8},
    )
    assert sl[:4] == [sim.binary, "slice", "--top", "tb_dut"]
    assert "--sig" in sl and "cnt" in sl
    assert "--inject" in sl and "seu" in sl
    assert "--bit" in sl and "1" in sl
    assert "--at-inject" in sl and "25ns" in sl
    assert "-gG_W=8" in sl and "--json" in sl

    why = build_why_cmd(sim, "tb_dut", tmp_path / "why", [str(dut)], generics={"g_FAIL": 1})
    assert "-gg_FAIL=1" in why
    mut = build_mutate_cmd(sim, "tb_dut", tmp_path / "mut", [str(dut)], generics={"g_W": 4})
    assert "-gg_W=4" in mut
    flt = build_fault_cmd(
        sim,
        "tb_dut",
        tmp_path / "flt",
        [str(dut)],
        coi_prune=False,
        generics={"g_W": 4},
    )
    assert "--coi-prune" not in flt
    assert "-gg_W=4" in flt


def test_why_payload_to_cone_and_counterfactual() -> None:
    payload = {
        "ok": True,
        "mode": "root_cause",
        "top": "tb_tbf_core",
        "failed": True,
        "fail_time_ns": 120,
        "curing_causes_count": 1,
        "causes": [
            {
                "signal": ".tb_tbf_core.w_count",
                "time_fs": 45_000_000,
                "time_ns": 45,
                "kind": "hold_prev",
                "original_val": "7",
                "counterfactual_val": "0",
                "file": "tb_tbf_core.vhd",
                "line": 55,
            }
        ],
    }
    cone = why_payload_to_cone(payload)
    assert cone is not None
    norm = normalize_cone(cone)
    assert norm["signal"] == ".tb_tbf_core.w_count"
    assert norm["depth"] == 1
    assert norm["events"][0]["time_fs"] == 45_000_000
    assert norm["events"][0]["time_ps"] == 45_000

    cf = why_payload_to_counterfactual(payload)
    assert cf["proven"] is True
    assert cf["fail_ns"] == 120
    assert cf["mode"] == "forkline_cow"
    assert "PROVEN TRIGGER" in cf["line"]

    empty_cf = why_payload_to_counterfactual({"ok": True, "causes": []})
    assert empty_cf["proven"] is False
    assert why_payload_to_cone({"ok": True, "causes": []}) is None


def test_run_rewind_forkline_single_pass_mock(tmp_path: Path) -> None:
    assert select_mode("forkline") == "forkline_flight_recorder"

    pass_calls: list[tuple[list[str], dict[str, str]]] = []

    def pass_runner(cmd, env):
        pass_calls.append((list(cmd), dict(env)))
        return 0, "PASS\n"

    wd_pass = tmp_path / "wd_pass"
    rc_pass, res_pass = run_rewind("tb_demo", "forkline", wd_pass, runner=pass_runner)
    assert rc_pass == 0
    assert len(pass_calls) == 1
    assert pass_calls[0][1]["TBF_WAVE"] == "0"
    assert pass_calls[0][1]["TBF_FORKLINE_WAVE_ON_ERROR"] == str((wd_pass / "fail.vcd").resolve())
    assert res_pass.mode == "forkline_flight_recorder"
    assert res_pass.failed is False
    assert res_pass.replay_wall_s == 0.0
    assert res_pass.wave_file is None

    fail_calls: list[list[str]] = []

    def fail_runner(cmd, env):
        fail_calls.append(list(cmd))
        woe = Path(env["TBF_FORKLINE_WAVE_ON_ERROR"])
        woe.parent.mkdir(parents=True, exist_ok=True)
        woe.write_text("$date today $end\n", encoding="utf-8")
        return 1, "FAIL\n"

    wd_fail = tmp_path / "wd_fail"
    rc_fail, res_fail = run_rewind("tb_demo", "forkline", wd_fail, runner=fail_runner)
    assert rc_fail == 1
    assert len(fail_calls) == 1
    assert res_fail.mode == "forkline_flight_recorder"
    assert res_fail.failed is True
    assert res_fail.replay_wall_s == 0.0
    assert res_fail.wave_file == str((wd_fail / "fail.vcd").resolve())
    assert "replay=0" in res_fail.line

    def err_runner(cmd, _env):
        return 2, "TOOL ERROR\n"

    rc_err, res_err = run_rewind("tb_demo", "forkline", tmp_path / "wd_err", runner=err_runner)
    assert rc_err == 2
    assert "ERROR" in res_err.line


def test_cmd_forkline_fuzz_oracle_replay_mock(tmp_path: Path, monkeypatch, capsys) -> None:
    dut = tmp_path / "tiny_dut.vhd"
    dut.write_text("entity tiny_dut is end entity;\n", encoding="utf-8")
    repro = tmp_path / "repro_tb.vhd"
    repro.write_text("entity tb_repro is end entity;\ntrace\n", encoding="utf-8")

    def fake_fuzz(top, workdir, **_kw):
        return ForklineNativeResult(
            subcommand="fuzz",
            argv=["forkline", "fuzz", "--top", top],
            returncode=1,
            payload={
                "top": top,
                "iterations": 15,
                "final_coverage": {"stmt_hit": 3, "stmt_total": 4, "br_hit": 2, "br_total": 4},
                "findings_count": 1,
                "findings": [{"cycle": 5, "kind": "assert"}],
                "repro_tb": str(repro),
            },
            stdout="",
            stderr="",
        )

    oracle_calls: list[list[str]] = []

    class Done:
        returncode = 1
        stdout = "oracle failed at assert\n"
        stderr = ""

    def fake_subproc(cmd, **_kw):
        oracle_calls.append(list(cmd))
        return Done()

    monkeypatch.setattr("tbf.forkline_native.run_forkline_fuzz", fake_fuzz)
    monkeypatch.setattr("tbf.commands.forkline_cmds.subprocess.run", fake_subproc)

    capsys.readouterr()
    rc = main(
        [
            "verify",
            "fuzz",
            "tiny_dut",
            "--sim",
            "forkline",
            "--src",
            str(dut),
            "--workdir",
            str(tmp_path / "fuzz_wd"),
            "--oracle",
            "nvc",
            "--format",
            "json",
        ]
    )
    assert rc == 1
    out = json.loads(capsys.readouterr().out)
    assert oracle_calls
    oracle_cmd = oracle_calls[0]
    assert oracle_cmd[1:6] == ["-m", "tbf", "run", "tb_repro", "--sim", "nvc"][:5]
    assert "--legacy" in oracle_cmd
    assert str(dut.resolve()) in oracle_cmd and str(repro.resolve()) in oracle_cmd
    assert out["oracle"]["sim"] == "nvc"
    assert out["oracle"]["entity"] == "tb_repro"
    assert out["oracle"]["confirmed"] is True


@pytest.mark.skipif(not _forkline_ready(), reason=FORKLINE_MISSING)
def test_live_forkline_rewind_triage_and_whatif(tmp_path: Path, capsys) -> None:
    wd_pass = tmp_path / "rw_pass"
    rc_pass = main(["run", "tb_tbf_core", "--sim", "forkline", "--rewind", "--workdir", str(wd_pass)])
    assert rc_pass == 0
    s_pass = json.loads((wd_pass / "tbf_summary.json").read_text(encoding="utf-8"))
    assert s_pass["rewind"]["mode"] == "forkline_flight_recorder"
    assert s_pass["rewind"]["failed"] is False
    assert s_pass["rewind"]["replay_wall_s"] == 0.0
    assert not (wd_pass / "fail.vcd").exists()

    wd_fail = tmp_path / "rw_fail"
    rc_fail = main(
        ["run", "tb_tbf_core", "--sim", "forkline", "-g", "g_FAIL=1", "--rewind", "--workdir", str(wd_fail)]
    )
    assert rc_fail == 1
    s_fail = json.loads((wd_fail / "tbf_summary.json").read_text(encoding="utf-8"))
    assert s_fail["rewind"]["mode"] == "forkline_flight_recorder"
    assert s_fail["rewind"]["failed"] is True
    assert s_fail["rewind"]["replay_wall_s"] == 0.0
    assert (wd_fail / "fail.vcd").is_file() and (wd_fail / "fail.vcd").stat().st_size > 0
    assert (wd_fail / "tbf_cone.json").is_file()
    assert s_fail["counterfactual"]["proven"] is True

    capsys.readouterr()
    wd_vrw = tmp_path / "verify_rw"
    rc_vrw = main(["verify", "rewind", "tb_tbf_core", "--sim", "forkline", "--workdir", str(wd_vrw), "--format", "json"])
    assert rc_vrw == 0
    vrw = json.loads(capsys.readouterr().out)
    assert vrw["status"] == "PASS"
    assert vrw["rewind"]["mode"] == "forkline_flight_recorder"

    capsys.readouterr()
    wd_tri = tmp_path / "triage"
    rc_tri = main(
        [
            "run",
            "tb_tbf_core",
            "--sim",
            "forkline",
            "-g",
            "g_FAIL=1",
            "--triage",
            "--workdir",
            str(wd_tri),
            "--format",
            "json",
        ]
    )
    assert rc_tri == 1
    tri_out = json.loads(capsys.readouterr().out)
    assert (wd_tri / "tbf_cone.json").is_file()
    assert "causal_cone" in tri_out
    assert tri_out["counterfactual"]["proven"] is True

    capsys.readouterr()
    wd_wi = tmp_path / "whatif"
    rc_wi = main(
        [
            "verify",
            "whatif",
            "tb_tbf_core",
            "--sim",
            "forkline",
            "-g",
            "g_FAIL=1",
            "--workdir",
            str(wd_wi),
            "--format",
            "json",
        ]
    )
    assert rc_wi == 0
    wi_out = json.loads(capsys.readouterr().out)
    assert wi_out["mode"] == "forkline_cow"
    assert wi_out["proven"] is True
    wi_sum = json.loads((wd_wi / "tbf_summary.json").read_text(encoding="utf-8"))
    assert wi_sum["counterfactual"]["proven"] is True
    assert "causal_cone" in wi_sum


@pytest.mark.skipif(not _forkline_ready(), reason=FORKLINE_MISSING)
def test_live_forkline_cdc_and_chaos(tmp_path: Path, capsys) -> None:
    cdc_bad = tmp_path / "cdc_bad.vhd"
    cdc_bad.write_text(
        """library ieee;
use ieee.std_logic_1164.all;
entity cdc_bad is
  port (
    clk_a : in  std_logic;
    clk_b : in  std_logic;
    din   : in  std_logic;
    dout  : out std_logic
  );
end entity;
architecture rtl of cdc_bad is
  signal r_a : std_logic := '0';
  signal r_b : std_logic := '0';
begin
  process (clk_a)
  begin
    if rising_edge(clk_a) then
      r_a <= din;
    end if;
  end process;
  process (clk_b)
  begin
    if rising_edge(clk_b) then
      r_b <= r_a;
    end if;
  end process;
  dout <= r_b;
end architecture;
""",
        encoding="utf-8",
    )
    capsys.readouterr()
    wd_bad = tmp_path / "cdc_bad_wd"
    rc_bad = main(
        [
            "verify",
            "cdc",
            "cdc_bad",
            "--src",
            str(cdc_bad),
            "--workdir",
            str(wd_bad),
            "--format",
            "json",
        ]
    )
    assert rc_bad == 1
    out_bad = json.loads(capsys.readouterr().out)
    assert out_bad["findings_total"] > 0
    assert (wd_bad / "tbf_cdc.json").is_file()

    capsys.readouterr()
    wd_rel = tmp_path / "cdc_rel_wd"
    rc_rel = main(
        [
            "verify",
            "cdc",
            "cdc_bad",
            "--src",
            str(cdc_bad),
            "--related-clocks",
            "clk_a:clk_b",
            "--workdir",
            str(wd_rel),
            "--format",
            "json",
        ]
    )
    assert rc_rel == 0
    out_rel = json.loads(capsys.readouterr().out)
    assert out_rel["findings_total"] == 0

    cdc_ok = tmp_path / "cdc_ok.vhd"
    cdc_ok.write_text(
        """library ieee;
use ieee.std_logic_1164.all;
entity cdc_ok is
  port (
    clk  : in  std_logic;
    din  : in  std_logic;
    dout : out std_logic
  );
end entity;
architecture rtl of cdc_ok is
  signal r1, r2 : std_logic := '0';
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
    capsys.readouterr()
    wd_ok = tmp_path / "cdc_ok_wd"
    rc_ok = main(
        [
            "verify",
            "cdc",
            "cdc_ok",
            "--src",
            str(cdc_ok),
            "--workdir",
            str(wd_ok),
            "--format",
            "json",
        ]
    )
    assert rc_ok == 0
    out_ok = json.loads(capsys.readouterr().out)
    assert out_ok["findings_total"] == 0

    chaos_tb = tmp_path / "tb_chaos_demo.vhd"
    chaos_tb.write_text(
        """library ieee;
use ieee.std_logic_1164.all;
use std.env.all;
entity tb_chaos_demo is
end entity;
architecture sim of tb_chaos_demo is
  signal clk  : std_logic := '0';
  signal din  : std_logic := '1';
  signal q    : std_logic;
begin
  process (clk)
  begin
    if rising_edge(clk) then
      q <= din;
    end if;
  end process;
  process
  begin
    wait for 10 ns;
    clk <= '1';
    wait for 10 ns;
    assert q = '1' report "expected q=1 after clock" severity failure;
    finish;
  end process;
end architecture;
""",
        encoding="utf-8",
    )
    capsys.readouterr()
    wd_ch = tmp_path / "chaos_wd"
    rc_ch = main(
        [
            "verify",
            "chaos",
            "tb_chaos_demo",
            "--src",
            str(chaos_tb),
            "--workdir",
            str(wd_ch),
            "--stop-time",
            "100ns",
            "--xprop",
            "--seeds",
            "2",
            "--format",
            "json",
        ]
    )
    assert rc_ch in (0, 1)
    ch_out = json.loads(capsys.readouterr().out)
    assert "targets_count" in ch_out and "divergences_count" in ch_out
    assert (wd_ch / "tbf_chaos.json").is_file()


@pytest.mark.skipif(not _forkline_ready(), reason=FORKLINE_MISSING)
def test_live_forkline_fault_campaign_and_fuzz(tmp_path: Path, capsys) -> None:
    dut = tmp_path / "reg_logic.vhd"
    dut.write_text(
        """library ieee;
use ieee.std_logic_1164.all;
entity reg_logic is
  port (
    clk : in  std_logic;
    a   : in  std_logic;
    b   : in  std_logic;
    q   : out std_logic
  );
end entity;
architecture rtl of reg_logic is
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
    tb = tmp_path / "tb_reg_logic.vhd"
    tb.write_text(
        """library ieee;
use ieee.std_logic_1164.all;
use std.env.all;
entity tb_reg_logic is
end entity;
architecture sim of tb_reg_logic is
  signal clk, a, b, q : std_logic := '0';
begin
  u_dut: entity work.reg_logic port map (clk => clk, a => a, b => b, q => q);
  process
  begin
    a <= '0'; b <= '0';
    wait for 5 ns; clk <= '1'; wait for 5 ns; clk <= '0';
    assert q = '1' report "expected q=1 for 0,0" severity failure;
    a <= '1'; b <= '0';
    wait for 5 ns; clk <= '1'; wait for 5 ns; clk <= '0';
    assert q = '0' report "expected q=0 for 1,0" severity failure;
    a <= '1'; b <= '1';
    wait for 5 ns; clk <= '1'; wait for 5 ns; clk <= '0';
    assert q = '1' report "expected q=1 for 1,1" severity failure;
    finish;
  end process;
end architecture;
""",
        encoding="utf-8",
    )

    capsys.readouterr()
    wd_flt = tmp_path / "flt_wd"
    rc_flt = main(
        [
            "verify",
            "fault",
            "tb_reg_logic",
            "--sim",
            "forkline",
            "--model",
            "sa0",
            "--src",
            str(dut),
            "--src",
            str(tb),
            "--workdir",
            str(wd_flt),
            "--stop-time",
            "100ns",
            "--format",
            "json",
        ]
    )
    assert rc_flt == 0
    flt_out = json.loads(capsys.readouterr().out)
    assert flt_out["model"] == "sa0"
    assert flt_out["total_faults"] >= 1
    assert flt_out["undetected"] == 0
    assert (wd_flt / "tbf_fault.json").is_file()

    capsys.readouterr()
    wd_cmp = tmp_path / "cmp_wd"
    rc_cmp = main(
        [
            "verify",
            "fault",
            "tb_reg_logic",
            "--sim",
            "forkline",
            "--campaign",
            "--dut",
            str(dut),
            "--src",
            str(dut),
            "--src",
            str(tb),
            "--workdir",
            str(wd_cmp),
            "--stop-time",
            "100ns",
            "--format",
            "json",
        ]
    )
    assert rc_cmp == 0
    cmp_out = json.loads(capsys.readouterr().out)
    assert cmp_out["mode"] == "forkline_mutate"
    assert cmp_out["total_mutants"] >= 1
    assert (wd_cmp / "tbf_mutate.json").is_file()
    assert (wd_cmp / "campaign.json").is_file()
    assert (wd_cmp / "campaign.html").is_file()
    camp_doc = json.loads((wd_cmp / "campaign.json").read_text(encoding="utf-8"))
    assert camp_doc["sims"] == ["forkline"]
    assert "forkline" in camp_doc["scores"]["tb_reg_logic"]

    fuzz_dut = tmp_path / "tiny_fsm.vhd"
    fuzz_dut.write_text(
        """library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
entity tiny_fsm is
  port (
    clk  : in  std_logic;
    rst  : in  std_logic;
    en   : in  std_logic;
    din  : in  std_logic_vector(3 downto 0);
    dout : out std_logic_vector(3 downto 0)
  );
end entity;
architecture rtl of tiny_fsm is
  signal acc : unsigned(3 downto 0) := (others => '0');
begin
  process (clk)
  begin
    if rising_edge(clk) then
      if rst = '1' then
        acc <= (others => '0');
      elsif en = '1' then
        if unsigned(din) > 5 then
          acc <= acc + 1;
        else
          acc <= acc + 2;
        end if;
      end if;
    end if;
  end process;
  dout <= std_logic_vector(acc);
end architecture;
""",
        encoding="utf-8",
    )
    capsys.readouterr()
    wd_fz = tmp_path / "fz_wd"
    rc_fz = main(
        [
            "verify",
            "fuzz",
            "tiny_fsm",
            "--sim",
            "forkline",
            "--src",
            str(fuzz_dut),
            "--workdir",
            str(wd_fz),
            "--budget",
            "1s",
            "--iterations",
            "20",
            "--clock",
            "clk",
            "--reset",
            "rst",
            "--format",
            "json",
        ]
    )
    assert rc_fz == 0
    fz_out = json.loads(capsys.readouterr().out)
    assert fz_out["mode"] == "forkline_fuzz"
    assert fz_out["iterations"] >= 1
    assert fz_out["final_coverage"]["stmt_total"] >= 1
    assert (wd_fz / "tbf_fuzz.json").is_file()


def test_rewind_invoke_forwards_stop_legacy_and_start_cwd(tmp_path: Path, monkeypatch) -> None:
    import argparse
    from tbf import rewind

    seen: dict = {}

    def fake_run_rewind(tb, sim, workdir, **kwargs):
        seen.update({"tb": tb, "sim": sim, "workdir": workdir, **kwargs})
        res = rewind.RewindResult(
            mode="forkline_flight_recorder",
            failed=False,
            fail_ns=None,
            soak_wall_s=0.01,
            replay_wall_s=0.0,
            wave_file=None,
            cone_path=None,
            replay_workdir=None,
            line="tbf: rewind PASS tb_demo sim=forkline mode=forkline_flight_recorder",
        )
        return 0, res

    monkeypatch.setattr(rewind, "run_rewind", fake_run_rewind)
    args = argparse.Namespace(
        tb="tb_demo",
        sim="forkline",
        workdir=str(tmp_path / "wd"),
        src=["dut.vhd"],
        generic=["G_W=4"],
        accel="off",
        format="json",
        _stop_time="25us",
        legacy=True,
        _start_cwd=tmp_path,
    )
    rc = rewind.cmd_run_rewind(args)
    assert rc == 0
    assert seen["stop_time"] == "25us"
    assert seen["legacy"] is True
    assert seen["start_cwd"] == tmp_path

    cmd = rewind._inner_cmd(
        "tb_demo",
        "forkline",
        tmp_path / "soak",
        ["dut.vhd"],
        ["G_W=4"],
        "off",
        None,
        stop_time="25us",
        legacy=True,
    )
    assert "--stop-time" in cmd and cmd[cmd.index("--stop-time") + 1] == "25us"
    assert "--legacy" in cmd


@pytest.mark.skipif(
    not (_forkline_ready() and get_sim("nvc").available()),
    reason="forkline and nvc required for live oracle replay test",
)
def test_live_forkline_fuzz_with_nvc_oracle_replay(tmp_path: Path, capsys) -> None:
    buggy = tmp_path / "fuzz_bug.vhd"
    buggy.write_text(
        """library ieee;
use ieee.std_logic_1164.all;
entity fuzz_bug is
  port (
    clk : in  std_logic;
    rst : in  std_logic;
    a   : in  std_logic;
    b   : in  std_logic;
    y   : out std_logic
  );
end entity;
architecture rtl of fuzz_bug is
  signal r_y : std_logic := '0';
begin
  process (clk)
  begin
    if rising_edge(clk) then
      if rst = '1' then
        r_y <= '0';
      else
        assert not (a = '1' and b = '1')
          report "FUZZ_BUG_HIT" severity failure;
        r_y <= a and b;
      end if;
    end if;
  end process;
  y <= r_y;
end architecture;
""",
        encoding="utf-8",
    )
    capsys.readouterr()
    wd = tmp_path / "fuzz_oracle_wd"
    rc = main(
        [
            "verify",
            "fuzz",
            "fuzz_bug",
            "--sim",
            "forkline",
            "--src",
            str(buggy),
            "--workdir",
            str(wd),
            "--budget",
            "2s",
            "--iterations",
            "64",
            "--seed",
            "3",
            "--clock",
            "clk",
            "--reset",
            "rst",
            "--oracle",
            "nvc",
            "--format",
            "json",
        ]
    )
    assert rc == 1
    out = json.loads(capsys.readouterr().out)
    assert out["findings_count"] >= 1
    assert out["oracle"] is not None
    assert out["oracle"]["sim"] == "nvc"
    assert Path(out["oracle"]["repro_tb"]).is_file()
    assert out["oracle"]["confirmed"] is True

