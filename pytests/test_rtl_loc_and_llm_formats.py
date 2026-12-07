"""Unit tests for RTL file:line/snippet localization (`tbf.rtl_loc`) and compact `--format llm` digests."""

from __future__ import annotations

import json
from pathlib import Path

from tbf.cli import main
from tbf.forkline_native import ForklineNativeResult
from tbf.rtl_loc import (
    compact_path,
    locate_entity_output_assignment,
    locate_psl_assertions,
    locate_signal,
    read_source_line,
)


def test_rtl_loc_helpers(tmp_path: Path) -> None:
    sub = tmp_path / "rtl"
    sub.mkdir()
    outside = tmp_path.parent / "outside_loc_dummy.vhd"

    assert compact_path(None, tmp_path) == ""
    assert compact_path(sub / "cnt.vhd", tmp_path) == "rtl/cnt.vhd"
    assert compact_path(outside, tmp_path) == f"{tmp_path.parent.name}/outside_loc_dummy.vhd"

    dut = sub / "counter.vhd"
    dut.write_text(
        "\n".join(
            [
                "library ieee;",
                "use ieee.std_logic_1164.all;",
                "entity counter is",
                "  port (clk : in std_logic; dout : out std_logic);",
                "end entity;",
                "architecture rtl of counter is",
                "  -- r_arm <= '1'; comment noise must be ignored",
                "  signal r_arm : std_logic;",
                "begin",
                "  process (clk) begin",
                "    if rising_edge(clk) then",
                "      r_arm <= not r_arm;",
                "    end if;",
                "  end process;",
                "  dout <= r_arm;",
                "  -- psl default clock is rising_edge(clk);",
                "  -- psl safety_chk: assert always (dout = '0');",
                "end architecture;",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    other = sub / "other.vhd"
    other.write_text(
        "entity other is port (q : out std_logic); end entity;\n"
        "architecture rtl of other is signal r_arm : std_logic := '0'; begin q <= r_arm; end architecture;\n",
        encoding="utf-8",
    )
    tb_top = sub / "tb_top.vhd"
    tb_top.write_text(
        "library ieee; use ieee.std_logic_1164.all;\n"
        "entity tb_top is end entity;\n"
        "architecture sim of tb_top is signal clk, dout : std_logic := '0'; begin\n"
        "  u_counter: entity work.counter port map (clk => clk, dout => dout);\n"
        "end architecture;\n",
        encoding="utf-8",
    )

    snip = read_source_line(dut, 12)
    assert snip == "12 | r_arm <= not r_arm;"
    assert read_source_line(dut, 0) is None
    assert read_source_line(dut, 999) is None
    assert read_source_line(sub / "missing.vhd", 1) is None

    # Pass 1: Signal locator skips comment noise (line 7) and finds declaration (line 8) inside matching unit via u_counter instance
    loc_sig = locate_signal(".tb_top.u_counter.r_arm", [str(other), str(dut), str(tb_top)], base_cwd=tmp_path)
    assert loc_sig is not None
    assert Path(loc_sig["file"]) == dut.resolve()
    assert loc_sig["display_file"] == "rtl/counter.vhd"
    assert loc_sig["line"] == 8
    assert "signal r_arm" in loc_sig["snippet"]

    # Pass 2: Falls back to assignment when signal is not declared locally in the file
    assign_only = sub / "assign_only.vhd"
    assign_only.write_text(
        "entity assign_only is end entity;\n"
        "architecture rtl of assign_only is begin\n"
        "  -- ext_sig <= '0';\n"
        "  ext_sig <= '1';\n"
        "end architecture;\n",
        encoding="utf-8",
    )
    loc_assign = locate_signal(".tb.u.ext_sig", [str(assign_only)], base_cwd=tmp_path)
    assert loc_assign is not None
    assert loc_assign["line"] == 4
    assert "ext_sig <= '1';" in loc_assign["snippet"]

    # PSL assertion locator finds line 17 assert (not default clock) and extracts property
    psl_hits = locate_psl_assertions([str(other), str(dut)], top="counter", base_cwd=tmp_path)
    assert len(psl_hits) == 1
    assert psl_hits[0]["line"] == 17
    assert psl_hits[0]["display_file"] == "rtl/counter.vhd"
    assert "always (dout = '0')" in psl_hits[0]["property"]

    # Entity output assignment locator finds `dout <= r_arm;` at line 15 in counter
    out_loc = locate_entity_output_assignment("counter", ["dout"], [str(other), str(dut)], base_cwd=tmp_path)
    assert out_loc is not None
    assert out_loc["line"] == 15
    assert out_loc["port"] == "dout"
    assert "dout <= r_arm;" in out_loc["snippet"]

    # Single-line entity & architecture forms also localize accurately
    mini = sub / "mini.vhd"
    mini.write_text(
        "entity mini is port (a : in std_logic; q : out std_logic); end entity;\n"
        "architecture rtl of mini is begin q <= a; end architecture;\n",
        encoding="utf-8",
    )
    mini_loc = locate_entity_output_assignment("mini", ["q"], [str(mini)], base_cwd=tmp_path)
    assert mini_loc is not None
    assert mini_loc["line"] == 2
    assert mini_loc["port"] == "q"
    assert "q <= a;" in mini_loc["snippet"]

    ent_only = sub / "ent_only.vhd"
    ent_only.write_text(
        "entity ent_only is port (a : in std_logic; q : out std_logic); end entity;\n",
        encoding="utf-8",
    )
    ent_only_loc = locate_entity_output_assignment("ent_only", ["q"], [str(ent_only)], base_cwd=tmp_path)
    assert ent_only_loc is not None
    assert ent_only_loc["line"] == 1
    assert ent_only_loc["port"] == "q"


def test_forkline_cdc_chaos_fault_fuzz_llm_digests(tmp_path: Path, monkeypatch, capsys) -> None:
    dut = tmp_path / "cdc_ch_dut.vhd"
    dut.write_text(
        "\n".join(
            [
                "library ieee;",
                "use ieee.std_logic_1164.all;",
                "entity cdc_ch_dut is",
                "  port (clk_a, clk_b, din : in std_logic; q : out std_logic);",
                "end entity;",
                "architecture rtl of cdc_ch_dut is",
                "  signal r_stage : std_logic;",
                "begin",
                "  process (clk_a) begin if rising_edge(clk_a) then r_stage <= din; end if; end process;",
                "  process (clk_b) begin if rising_edge(clk_b) then q <= r_stage; end if; end process;",
                "end architecture;",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)

    # 1. CDC --format llm enriches missing snippet and bounds output <=12 lines
    monkeypatch.setattr(
        "tbf.forkline_native.run_forkline_cdc",
        lambda *_a, **_k: ForklineNativeResult(
            subcommand="cdc",
            argv=["forkline", "cdc", str(dut)],
            returncode=1,
            payload={
                "findings_total": 1,
                "crossings_total": 1,
                "waived": 0,
                "findings": [{"kind": "unsync_crossing", "file": str(dut), "line": 10, "src": "clk_a", "dst": "clk_b", "message": "1-FF crossing"}],
            },
            stdout="{}",
            stderr="",
        ),
    )
    capsys.readouterr()
    rc_cdc = main(["verify", "cdc", "cdc_ch_dut", "--src", str(dut), "--workdir", str(tmp_path / "wd_cdc"), "--format", "llm"])
    out_cdc = capsys.readouterr().out.strip().splitlines()
    assert rc_cdc == 1
    assert len(out_cdc) <= 12
    assert out_cdc[0].startswith("CDC FAIL")
    assert any("cdc_ch_dut.vhd:10" in ln for ln in out_cdc)
    assert any(ln.startswith("src:") and "q <= r_stage;" in ln for ln in out_cdc)

    # 2. CHAOS --format llm resolves culprit via locate_signal when file/line absent
    monkeypatch.setattr(
        "tbf.forkline_native.run_forkline_chaos",
        lambda *_a, **_k: ForklineNativeResult(
            subcommand="chaos",
            argv=["forkline", "chaos", str(dut)],
            returncode=1,
            payload={
                "seeds": 4,
                "xprop": True,
                "rdw": False,
                "divergences_count": 1,
                "rdw_collisions": 0,
                "divergences": [{"path": ".tb.u_dut.r_stage", "first_time_ns": 20, "culprits": [".tb.u_dut.r_stage"]}],
            },
            stdout="{}",
            stderr="",
        ),
    )
    capsys.readouterr()
    rc_ch = main(["verify", "chaos", "tb_cdc_ch", "--src", str(dut), "--workdir", str(tmp_path / "wd_ch"), "--format", "llm"])
    out_ch = capsys.readouterr().out.strip().splitlines()
    assert rc_ch == 1
    assert len(out_ch) <= 12
    assert out_ch[0].startswith("CHAOS FAIL")
    assert any("cdc_ch_dut.vhd:7" in ln for ln in out_ch)
    assert any(ln.startswith("src:") and "signal r_stage" in ln for ln in out_ch)

    # 3. FAULT --campaign parses Forkline `results` (incl. survived_distinguishable) & emits ADEQUACY LLM digest
    monkeypatch.setattr("tbf.forkline_native.find_smt_solver", lambda _p=None: (None, None))
    monkeypatch.setattr(
        "tbf.forkline_native.run_forkline_mutate",
        lambda *_a, **_k: ForklineNativeResult(
            subcommand="mutate",
            argv=["forkline", "mutate", str(dut)],
            returncode=1,
            payload={
                "total_mutants": 4,
                "killed": 3,
                "survived": 0,
                "survived_distinguishable": 1,
                "equivalent_proved": 0,
                "mutation_score_pct": 75.0,
                "ok": False,
                "results": [
                    {
                        "id": 1,
                        "file": dut.name,
                        "line": 9,
                        "operator": "RVR",
                        "original_line": "r_stage <= din;",
                        "mutated_line": "r_stage <= not din;",
                        "status": "survived_distinguishable",
                    }
                ],
            },
            stdout="{}",
            stderr="",
        ),
    )
    capsys.readouterr()
    rc_mut = main(
        [
            "verify",
            "fault",
            "tb_cdc_ch",
            "--sim",
            "forkline",
            "--campaign",
            "--dut",
            str(dut),
            "--src",
            str(dut),
            "--min-score",
            "90",
            "--workdir",
            str(tmp_path / "wd_mut"),
            "--format",
            "llm",
        ]
    )
    out_mut = capsys.readouterr().out.strip().splitlines()
    assert rc_mut == 1
    assert len(out_mut) <= 12
    assert out_mut[0].startswith("ADEQUACY FAIL")
    assert "survived=1" in out_mut[0]
    assert any("cdc_ch_dut.vhd:9 [RVR]" in ln for ln in out_mut)
    assert any(ln.startswith("src:") and "r_stage <= din;" in ln for ln in out_mut)

    # 4. Single FAULT --sim forkline --format llm
    monkeypatch.setattr(
        "tbf.forkline_native.run_forkline_fault",
        lambda *_a, **_k: ForklineNativeResult(
            subcommand="fault",
            argv=["forkline", "fault", str(dut)],
            returncode=1,
            payload={"model": "seu", "total_faults": 2, "detected": 1, "undetected": 1, "coverage_pct": 50.0, "ok": False},
            stdout="{}",
            stderr="",
        ),
    )
    capsys.readouterr()
    rc_flt = main(["verify", "fault", "tb_cdc_ch", "--sim", "forkline", "--src", str(dut), "--workdir", str(tmp_path / "wd_flt"), "--format", "llm"])
    out_flt = capsys.readouterr().out.strip().splitlines()
    assert rc_flt == 1
    assert len(out_flt) <= 12
    assert out_flt[0].startswith("FAULT FAIL")

    # 5. FUZZ --sim forkline --format llm resolves finding/source snippet <=12 lines
    monkeypatch.setattr(
        "tbf.forkline_native.run_forkline_fuzz",
        lambda *_a, **_k: ForklineNativeResult(
            subcommand="fuzz",
            argv=["forkline", "fuzz", str(dut)],
            returncode=1,
            payload={
                "iterations": 120,
                "findings_count": 1,
                "final_coverage": {"stmt_hit": 5, "stmt_total": 6, "br_hit": 2, "br_total": 2},
                "findings": [{"kind": "assert_failure", "cycle": 7, "file": dut.name, "line": 10, "message": "assert tripped"}],
            },
            stdout="{}",
            stderr="",
        ),
    )
    capsys.readouterr()
    rc_fz = main(["verify", "fuzz", "cdc_ch_dut", "--sim", "forkline", "--src", str(dut), "--workdir", str(tmp_path / "wd_fz"), "--format", "llm"])
    out_fz = capsys.readouterr().out.strip().splitlines()
    assert rc_fz == 1
    assert len(out_fz) <= 12
    assert out_fz[0].startswith("FUZZ FAIL")
    assert any("cdc_ch_dut.vhd:10" in ln for ln in out_fz)
    assert any(ln.startswith("src:") and "q <= r_stage;" in ln for ln in out_fz)


def test_forkline_verify_cmds_llm_digests(tmp_path: Path, monkeypatch, capsys) -> None:
    dut = tmp_path / "verify_dut.vhd"
    dut.write_text(
        "\n".join(
            [
                "library ieee;",
                "use ieee.std_logic_1164.all;",
                "entity verify_dut is",
                "  port (clk, rst, a : in std_logic; y : out std_logic);",
                "end entity;",
                "architecture rtl of verify_dut is",
                "  signal r_x : std_logic := '0';",
                "begin",
                "  process (clk) begin if rising_edge(clk) then r_x <= a; end if; end process;",
                "  y <= r_x;",
                "  -- psl default clock is rising_edge(clk);",
                "  -- psl p_safe: assert always (y = '0');",
                "end architecture;",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    impl_dut = tmp_path / "verify_impl.vhd"
    impl_dut.write_text(
        "library ieee; use ieee.std_logic_1164.all;\n"
        "entity verify_impl is port (clk, rst, a : in std_logic; y : out std_logic); end entity;\n"
        "architecture rtl of verify_impl is begin\n"
        "  y <= not a;\n"
        "end architecture;\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("tbf.forkline_native.find_smt_solver", lambda _p=None: ("z3", "/usr/bin/z3"))

    # FORMAL --psl fail
    monkeypatch.setattr(
        "tbf.forkline_native.run_forkline_formal",
        lambda *_a, **_k: ForklineNativeResult(
            subcommand="formal",
            argv=["forkline", "formal", str(dut)],
            returncode=1,
            payload={"solver": "z3", "solver_status": "sat", "psl_props": 1, "failing_property": "always (y = '0')", "witness_cycle": 3},
            stdout="{}",
            stderr="",
        ),
    )
    capsys.readouterr()
    rc_f = main(["verify", "formal", "--sim", "forkline", "--top", "verify_dut", "--psl", "--src", str(dut), "--workdir", str(tmp_path / "wd_frm"), "--format", "llm"])
    out_f = capsys.readouterr().out.strip().splitlines()
    assert rc_f == 1
    assert len(out_f) <= 12
    assert out_f[0].startswith("FORMAL FAIL")
    assert any("verify_dut.vhd:12" in ln for ln in out_f)
    assert any(ln.startswith("src:") and "p_safe" in ln for ln in out_f)

    # EQ fail
    monkeypatch.setattr(
        "tbf.forkline_native.run_forkline_eq",
        lambda *_a, **_k: ForklineNativeResult(
            subcommand="eq",
            argv=["forkline", "eq", str(dut), str(impl_dut)],
            returncode=1,
            payload={"status": "not_equivalent", "solver": "z3", "cycles": 4, "wall_ms": 12, "matched_inputs": ["a"], "matched_outputs": ["y"]},
            stdout="{}",
            stderr="",
        ),
    )
    capsys.readouterr()
    rc_eq = main(["verify", "eq", "--ref", "verify_dut", "--impl", "verify_impl", "--src", str(dut), "--src", str(impl_dut), "--workdir", str(tmp_path / "wd_eq"), "--format", "llm"])
    out_eq = capsys.readouterr().out.strip().splitlines()
    assert rc_eq == 1
    assert len(out_eq) <= 12
    assert out_eq[0].startswith("EQ FAIL")
    assert any("impl: verify_impl.vhd:4" in ln for ln in out_eq)
    assert any("ref: verify_dut.vhd:10" in ln for ln in out_eq)
    assert any(ln.startswith("src:") and "y <= not a;" in ln for ln in out_eq)

    # SLICE
    monkeypatch.setattr(
        "tbf.forkline_native.run_forkline_slice",
        lambda *_a, **_k: ForklineNativeResult(
            subcommand="slice",
            argv=["forkline", "slice", str(dut)],
            returncode=0,
            payload={
                "sig": ".tb.u.r_x",
                "hops": [
                    {"time_ns": 15, "path": ".tb.u.r_x", "kind": "assign", "file": str(dut), "line": 9},
                ],
            },
            stdout="{}",
            stderr="",
        ),
    )
    capsys.readouterr()
    rc_sl = main(["verify", "slice", "tb_v", "--sig", ".tb.u.r_x", "--src", str(dut), "--workdir", str(tmp_path / "wd_sl"), "--format", "llm"])
    out_sl = capsys.readouterr().out.strip().splitlines()
    assert rc_sl == 0 and len(out_sl) <= 12 and out_sl[0].startswith("SLICE PASS")
    assert any(ln.startswith("src:") and "r_x <= a;" in ln for ln in out_sl)

    # DIFF
    monkeypatch.setattr(
        "tbf.forkline_native.run_forkline_diff",
        lambda *_a, **_k: ForklineNativeResult(
            subcommand="diff",
            argv=["forkline", "diff", str(dut)],
            returncode=0,
            payload={
                "t_div_ns": 15,
                "class": "control",
                "root": {"path": ".tb.u.r_x", "t_ns": 15, "file": str(dut), "line": 9},
                "chain": [{"time_ns": 15, "path": ".tb.u.r_x", "file": str(dut), "line": 9}],
            },
            stdout="{}",
            stderr="",
        ),
    )
    capsys.readouterr()
    rc_df = main(["verify", "diff", "tb_v", "--inject", ".tb.u.r_x", "--at", "10ns", "--src", str(dut), "--workdir", str(tmp_path / "wd_df"), "--format", "llm"])
    out_df = capsys.readouterr().out.strip().splitlines()
    assert rc_df == 0 and len(out_df) <= 12 and out_df[0].startswith("DIFF PASS")
    assert any(ln.startswith("src:") and "r_x <= a;" in ln for ln in out_df)

    # FIX
    monkeypatch.setattr(
        "tbf.forkline_native.run_forkline_fix",
        lambda *_a, **_k: ForklineNativeResult(
            subcommand="fix",
            argv=["forkline", "fix", str(dut)],
            returncode=0,
            payload={
                "status": "fixed",
                "candidates_tried": 5,
                "patches": [
                    {
                        "file": dut.name,
                        "line": 10,
                        "rule": "invert_fix",
                        "original_line": "  y <= r_x;",
                        "patched_line": "  y <= not r_x;",
                    }
                ],
            },
            stdout="{}",
            stderr="",
        ),
    )
    capsys.readouterr()
    rc_fx = main(["verify", "fix", "verify_dut", "--src", str(dut), "--workdir", str(tmp_path / "wd_fx"), "--format", "llm"])
    out_fx = capsys.readouterr().out.strip().splitlines()
    assert rc_fx == 0 and len(out_fx) <= 12 and out_fx[0].startswith("FIX PASS")
    assert any(ln.lstrip().startswith("- ") for ln in out_fx) and any(ln.lstrip().startswith("+ ") for ln in out_fx)

    # MINE
    monkeypatch.setattr(
        "tbf.forkline_native.run_forkline_mine",
        lambda *_a, **_k: ForklineNativeResult(
            subcommand="mine",
            argv=["forkline", "mine", str(dut)],
            returncode=0,
            payload={"invariants_count": 2, "invariants": [{"kind": "one_hot", "expr": "y = '0' or r_x = '1'"}]},
            stdout="{}",
            stderr="",
        ),
    )
    capsys.readouterr()
    rc_mn = main(["verify", "mine", "tb_v", "--src", str(dut), "--workdir", str(tmp_path / "wd_mn"), "--format", "llm"])
    out_mn = capsys.readouterr().out.strip().splitlines()
    assert rc_mn == 0 and len(out_mn) <= 12 and out_mn[0].startswith("MINE PASS")

    # HW-REPLAY
    cap = tmp_path / "cap.csv"
    cap.write_text("t_ns,a\n0,0\n10,1\n", encoding="utf-8")
    monkeypatch.setattr(
        "tbf.forkline_native.run_forkline_hw_replay",
        lambda *_a, **_k: ForklineNativeResult(
            subcommand="hw-replay",
            argv=["forkline", "hw-replay", str(dut)],
            returncode=1,
            payload={"cycles": 20, "mismatches": 1, "first_mismatch": {"cycle": 4, "signal": "y", "expected": "1", "actual": "0"}},
            stdout="{}",
            stderr="",
        ),
    )
    capsys.readouterr()
    rc_hw = main(["verify", "hw-replay", "verify_dut", "--capture", str(cap), "--src", str(dut), "--workdir", str(tmp_path / "wd_hw"), "--format", "llm"])
    out_hw = capsys.readouterr().out.strip().splitlines()
    assert rc_hw == 1 and len(out_hw) <= 12 and out_hw[0].startswith("HW-REPLAY FAIL")

    # CLOSE
    fcov = tmp_path / "dut.fcov.json"
    fcov.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(
        "tbf.forkline_native.run_forkline_close",
        lambda *_a, **_k: ForklineNativeResult(
            subcommand="close",
            argv=["forkline", "close", str(dut)],
            returncode=0,
            payload={"holes_found": 2, "sat_witnesses": 1, "replay_verified": 1, "unsat_unreachable": 1, "holes": [{"signal": "r_x", "target_state": "'1'", "status": "verified"}]},
            stdout="{}",
            stderr="",
        ),
    )
    capsys.readouterr()
    rc_cl = main(["verify", "close", "verify_dut", "--cov", str(fcov), "--src", str(dut), "--workdir", str(tmp_path / "wd_cl"), "--format", "llm"])
    out_cl = capsys.readouterr().out.strip().splitlines()
    assert rc_cl == 0 and len(out_cl) <= 12 and out_cl[0].startswith("CLOSE PASS")
